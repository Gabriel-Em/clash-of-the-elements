"""Connects the game server to the network."""

import asyncio
import contextlib
import logging
import random
import secrets
import ssl
from collections.abc import AsyncIterator, Sequence
from http import HTTPStatus
from pathlib import Path

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from clash.cards import load_cards
from clash.protocol import PROTOCOL_VERSION, VERSION_HEADER, ProtocolError, decode_request, encode, messages
from clash.rules.position import Position
from clash.server.clock import TimeLimits
from clash.server.database import open_database
from clash.server.game_server import GameServer, Session
from clash.server.rate_limit import RateLimits

# in seconds; a connection that stops answering is noticed after at most the sum of these
PING_INTERVAL = 10
PING_TIMEOUT = 10
CLOSE_TIMEOUT = 1

# the addresses that only this computer can connect to
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
MAX_REQUEST_BYTES = 16 * 1024
# a client that falls this many messages behind is disconnected
MAX_QUEUED_UPDATES = 1000

logger = logging.getLogger(__name__)


def load_server_certificate(certificate: Path, key: Path) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(certificate, key)
    return context


@contextlib.asynccontextmanager
async def run_server(
    host: str,
    port: int,
    database: Path | str,
    rng: random.Random | None = None,
    limits: TimeLimits = TimeLimits(),
    tls: ssl.SSLContext | None = None,
    scenario: tuple[Sequence[int], Sequence[int]] | None = None,
    position: Position | None = None,
    rates: RateLimits = RateLimits(),
) -> AsyncIterator[Server]:
    """Accepts connections for as long as the context is active. They are only encrypted with `tls`. A scenario and a
    position are described with GameServer; a position is only played on this computer."""
    if position and host not in LOOPBACK:
        raise ValueError(f"a position is only played on this computer, not on {host!r}")
    cards = load_cards()
    with contextlib.closing(open_database(database, cards)) as db:
        loop = asyncio.get_running_loop()
        game = GameServer(db, cards, rng or secrets.SystemRandom(), loop, limits, scenario, position, rates)

        async with serve(
            lambda connection: _serve_client(game, connection),
            host,
            port,
            ssl=tls,
            process_request=_check_version,
            process_response=_tell_version,
            max_size=MAX_REQUEST_BYTES,
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
            close_timeout=CLOSE_TIMEOUT,
        ) as server:
            yield server
        # when all connections are gone, and before the database closes
        game.close()


def _check_version(connection: ServerConnection, request: Request) -> Response | None:
    if request.headers.get_all(VERSION_HEADER) == [str(PROTOCOL_VERSION)]:
        return None
    return connection.respond(HTTPStatus.UPGRADE_REQUIRED, "The client and the server have different versions.\n")


def _tell_version(connection: ServerConnection, request: Request, response: Response) -> None:
    """Also called for responses that refuse the connection."""
    response.headers[VERSION_HEADER] = str(PROTOCOL_VERSION)


async def _serve_client(game: GameServer, connection: ServerConnection) -> None:
    updates = asyncio.Queue()

    def send(update: messages.Update) -> None:
        if updates.qsize() < MAX_QUEUED_UPDATES:
            updates.put_nowait(update)
        else:
            connection.transport.abort()

    # sent from a separate task, so that a slow client never holds up the others
    session = Session(send, close=lambda: updates.put_nowait(None))
    sender = asyncio.create_task(_send_updates(connection, updates))
    try:
        async for text in connection:
            await _handle_text(game, session, text)
    except ConnectionClosed:
        pass
    except Exception:
        # a bug in one request must not stop the server; the client can log in again and rejoin its match
        logger.exception("Error while serving %s", session.user or connection.remote_address)
    finally:
        game.disconnected(session)
        sender.cancel()


async def _handle_text(game: GameServer, session: Session, text: str | bytes) -> None:
    try:
        if isinstance(text, bytes):
            raise ProtocolError("expected a text message")
        request = decode_request(text)
    except ProtocolError as error:
        game.reject_unreadable(session, str(error))
        return
    await game.handle(session, request)


async def _send_updates(connection: ServerConnection, updates: asyncio.Queue) -> None:
    with contextlib.suppress(ConnectionClosed):
        while (update := await updates.get()) is not None:
            await connection.send(encode(update))
        await connection.close()
