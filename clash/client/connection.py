"""The connection to the server. It lives in its own thread, so that the window never waits for the network."""

import asyncio
import contextlib
import logging
import queue
import ssl
import threading
from dataclasses import dataclass

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus, InvalidURI
from websockets.http11 import Response

from clash.protocol import PROTOCOL_VERSION, VERSION_HEADER, ProtocolError, decode_update, encode
from clash.protocol.messages import Request, Update

CONNECT_TIMEOUT = 5
# in seconds; a server that stops answering is noticed after at most the sum of these
PING_INTERVAL = 10
PING_TIMEOUT = 10
CLOSE_TIMEOUT = 1

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Connected:
    pass


@dataclass(frozen=True)
class VersionMismatch:
    """The server can't be played on with this client. Disconnected follows."""

    client_is_older: bool


@dataclass(frozen=True)
class Disconnected:
    """The last thing a connection reports, also when it could not be made at all."""


class Connection:
    """Starts connecting at once. All methods are for the thread of the window, and none of them waits."""

    def __init__(self, address: str, tls: ssl.SSLContext | None = None):
        """For wss addresses, `tls` says which certificates to trust. By default, those the operating system trusts."""
        self._address = address
        self._tls = tls
        self._inbox: queue.SimpleQueue[Connected | VersionMismatch | Disconnected | Update] = queue.SimpleQueue()
        self._loop = asyncio.new_event_loop()
        # text to send; None closes the connection
        self._outbox: asyncio.Queue[str | None] = asyncio.Queue()
        self._thread = threading.Thread(target=self._run, name="connection", daemon=True)
        self._thread.start()

    def poll(self) -> list[Connected | VersionMismatch | Disconnected | Update]:
        """What arrived since the last call."""
        arrived = []
        with contextlib.suppress(queue.Empty):
            while True:
                arrived.append(self._inbox.get_nowait())
        return arrived

    def send(self, request: Request) -> None:
        self._put(encode(request))

    def close(self) -> None:
        self._put(None)

    def wait_until_closed(self) -> None:
        """For when the program ends: gives the thread time to say goodbye to the server."""
        self._thread.join(2 * CLOSE_TIMEOUT)

    def _put(self, text: str | None) -> None:
        # the loop is closed once the connection is gone, which is reported through poll
        with contextlib.suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._outbox.put_nowait, text)

    def _run(self) -> None:
        try:
            with asyncio.Runner(loop_factory=lambda: self._loop) as runner:
                runner.run(self._communicate())
        except (OSError, InvalidHandshake, InvalidURI) as error:
            logger.warning("Could not connect to %s: %s", self._address, error)
            if isinstance(error, InvalidStatus) and VERSION_HEADER in error.response.headers:
                self._report_mismatch(error.response)
        except ConnectionClosed as error:
            logger.info("Connection closed: %s", error)
        except ProtocolError:
            logger.exception("The server sent something that this client does not understand")
        finally:
            self._inbox.put(Disconnected())

    async def _communicate(self) -> None:
        async with connect(
            self._address,
            **({"ssl": self._tls} if self._tls else {}),
            additional_headers={VERSION_HEADER: str(PROTOCOL_VERSION)},
            open_timeout=CONNECT_TIMEOUT,
            ping_interval=PING_INTERVAL,
            ping_timeout=PING_TIMEOUT,
            close_timeout=CLOSE_TIMEOUT,
        ) as connection:
            if connection.response.headers.get_all(VERSION_HEADER) != [str(PROTOCOL_VERSION)]:
                self._report_mismatch(connection.response)
                return
            self._inbox.put(Connected())
            sender = asyncio.create_task(self._send_requests(connection))
            try:
                async for text in connection:
                    self._inbox.put(decode_update(text))
            finally:
                sender.cancel()

    def _report_mismatch(self, response: Response) -> None:
        versions = response.headers.get_all(VERSION_HEADER)
        # a server that doesn't tell is from before versions were checked
        client_is_older = len(versions) == 1 and versions[0].isdecimal() and int(versions[0]) > PROTOCOL_VERSION
        self._inbox.put(VersionMismatch(client_is_older))

    async def _send_requests(self, connection: ClientConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            while (text := await self._outbox.get()) is not None:
                await connection.send(text)
            await connection.close()
