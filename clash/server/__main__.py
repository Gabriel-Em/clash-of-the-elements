import argparse
import asyncio
import contextlib
import logging
import sqlite3
import ssl
from datetime import date
from pathlib import Path

from clash.cards import load_cards
from clash.cards.decks import in_order, load_testing_decks
from clash.protocol import DEFAULT_PORT
from clash.rules.position import InvalidPosition, Position, load_position
from clash.server.app import LOOPBACK, load_server_certificate, run_server
from clash.server.backup import back_up
from clash.server.database import DEFAULT_DATABASE, DatabaseTooNew

# in seconds, how often it is seen to whether a new day needs its backup
BACKUP_INTERVAL = 60 * 60

logger = logging.getLogger(__name__)


async def run(
    host: str,
    port: int,
    database: Path,
    backups: Path,
    tls: ssl.SSLContext | None,
    scenario: tuple[list[int], list[int]] | None,
    position: Position | None,
) -> None:
    async with run_server(host, port, database, tls=tls, scenario=scenario, position=position) as server:
        print(f"Listening on {'wss' if tls else 'ws'}://{host}:{port}. Press Ctrl+C to stop.", flush=True)
        backing_up = asyncio.create_task(_keep_backed_up(database, backups))
        try:
            await server.serve_forever()
        finally:
            backing_up.cancel()


async def _keep_backed_up(database: Path, backups: Path) -> None:
    while True:
        try:
            await asyncio.to_thread(back_up, database, backups, date.today())
        except (OSError, sqlite3.Error):
            # the server goes on, and tries again
            logger.exception("Could not back up %s into %s", database, backups)
        await asyncio.sleep(BACKUP_INTERVAL)


def main():
    parser = argparse.ArgumentParser(prog="python -m clash.server", description="Runs the game server.")
    parser.add_argument(
        "--host", default="127.0.0.1", help="address to listen on (default: %(default)s, this computer)"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="default: %(default)s")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help="default: %(default)s")
    parser.add_argument(
        "--backups", type=Path, help="folder for daily copies of the database (default: backups, next to the database)"
    )
    parser.add_argument("--certificate", type=Path, help="encrypts the connections, together with --key")
    parser.add_argument("--key", type=Path, help="the private key of the certificate")
    cards = load_cards()
    testing_decks = load_testing_decks(cards)
    starts = parser.add_mutually_exclusive_group()
    starts.add_argument(
        "--scenario",
        nargs=2,
        metavar=("FIRST", "SECOND"),
        choices=sorted(testing_decks),
        help="starts every match with these testing decks, the dearest cards as safeguards and then the cheapest "
        "first, the owner of the room first: " + ", ".join(sorted(testing_decks)),
    )
    starts.add_argument(
        "--position",
        type=Path,
        metavar="FILE",
        help="starts every match in the middle of play, as the file says, without time limits and without counting for "
        "anyone's record: for trying cards out, and only on this computer",
    )
    arguments = parser.parse_args()
    scenario = (
        tuple(in_order(testing_decks[name], cards) for name in arguments.scenario) if arguments.scenario else None
    )
    position = None
    if arguments.position:
        if arguments.host not in LOOPBACK:
            parser.error(
                "--position is only for this computer, so --host must be one of " + ", ".join(sorted(LOOPBACK))
            )
        try:
            position = load_position(arguments.position, cards)
        except InvalidPosition as error:
            parser.error(str(error))
    if bool(arguments.certificate) != bool(arguments.key):
        parser.error("--certificate and --key are needed together")
    tls = None
    if arguments.certificate:
        try:
            tls = load_server_certificate(arguments.certificate, arguments.key)
        except OSError as error:
            parser.error(f"can't use {arguments.certificate} with {arguments.key}: {error}")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not tls and arguments.host not in ("127.0.0.1", "::1", "localhost"):
        logging.warning("Without --certificate and --key, passwords cross the network unencrypted.")
    if scenario:
        logging.warning("Every match is dealt from the testing decks %s and %s.", *arguments.scenario)
    if position:
        logging.warning("Every match starts from %s, has no time limit and counts for nobody.", arguments.position)
    backups = arguments.backups or arguments.database.parent / "backups"
    # before the database is opened, which may update it
    if arguments.database.exists():
        try:
            back_up(arguments.database, backups, date.today())
        except (OSError, sqlite3.Error) as error:
            parser.error(f"can't back up {arguments.database} into {backups}: {error}")
    try:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(run(arguments.host, arguments.port, arguments.database, backups, tls, scenario, position))
    except DatabaseTooNew as error:
        parser.error(f"can't use {arguments.database}: {error}")


if __name__ == "__main__":
    main()
