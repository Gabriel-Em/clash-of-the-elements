"""Starts a server and two clients whose players meet in a match at once, for trying cards out.

    uv run python -m tools.duel Deaths Blocking
    uv run python -m tools.duel --position rockoz_dies
    uv run python -m tools.duel --list

With two testing decks, the match is dealt from them in the order that they give, and the first deck is PlayerOne's,
who begins, in the left window. With a position (a file of `tools/positions`), the match starts in the middle of play
as the file says, without time limits and without counting for anyone's record. The server keeps its accounts in a
database that is thrown away at the end. Closing either window, or Ctrl+C here, ends all three.
"""

import argparse
import contextlib
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pygame

from clash.cards import load_cards
from clash.cards.decks import load_testing_decks
from clash.client.app import TITLE, App
from clash.client.connection import Connected, Connection, Disconnected, VersionMismatch
from clash.client.display import MINIMUM_WINDOW, Display, initialize
from clash.client.hidden_notices import HIDDEN_NOTICES_FILE, HiddenNotices
from clash.client.look import LOGICAL_SIZE
from clash.client.preferences import PREFERENCES_FILE, Preferences
from clash.client.remembered_login import LoginStore
from clash.protocol import messages as m
from clash.rules.position import InvalidPosition, load_position
from clash.server.create_test_accounts import ACCOUNTS, PASSWORD, create_test_accounts
from clash.server.database import open_database

ROOT = Path(__file__).parent.parent
POSITIONS = Path(__file__).parent / "positions"
# in seconds
SERVER_START_TIME = 20
GAP = 10


class Seat:
    """What one of the two players sends to get into the match: log in, open or join the room, choose a deck, be ready.
    Their decks don't matter, as the server deals the testing decks."""

    def __init__(self, owner: bool):
        self._owner = owner
        self._username, self._nickname = ACCOUNTS[0 if owner else 1]
        self._owner_nickname = ACCOUNTS[0][1]
        self._deck: int | None = None
        self._joined = False
        # each once: the room can change again before the server has them, and a second "ready" could come after
        # the match has replaced the room
        self._chose = self._readied = False
        self._playing = False

    def follow(self, update: m.Update | Connected) -> list[m.Request]:
        """What to send after this update."""
        if self._playing:
            return []
        match update:
            case Connected():
                return [m.Login(self._username, PASSWORD)]
            case m.LoggedIn(decks=decks):
                self._deck = decks[0].id
                return [m.CreateRoom()] if self._owner else []
            case m.LobbyState(rooms=rooms) if not self._owner and not self._joined:
                for room in rooms:
                    if room.owner == self._owner_nickname and room.guest is None and not room.in_progress:
                        self._joined = True
                        return [m.JoinRoom(room.id)]
            case m.RoomState(deck_id=None) if not self._chose:
                self._chose = True
                return [m.ChooseDeck(self._deck)]
            case m.RoomState(deck_id=deck_id, owner_ready=owner_ready, guest_ready=guest_ready) if deck_id is not None:
                if not self._readied and not (owner_ready if self._owner else guest_ready):
                    self._readied = True
                    return [m.SetReady(True)]
            case m.MatchState():
                self._playing = True
        return []


class DuelApp(App):
    """The client, driven into the match by its seat."""

    def __init__(self, seat: Seat, *arguments):
        self._seat = seat
        super().__init__(*arguments)

    def _handle_update(self, update: m.Update | Connected | VersionMismatch | Disconnected) -> None:
        super()._handle_update(update)
        for request in self._seat.follow(update):
            self.send(request)


def main() -> None:
    testing_decks = sorted(load_testing_decks(load_cards()))
    positions = sorted(path.stem for path in POSITIONS.glob("*.json"))
    parser = argparse.ArgumentParser(prog="python -m tools.duel", description=__doc__.splitlines()[0])
    parser.add_argument("decks", nargs="*", metavar="DECK", help=f"two of: {', '.join(testing_decks)}")
    parser.add_argument(
        "--position", choices=positions, help="starts in the middle of play instead: " + ", ".join(positions)
    )
    parser.add_argument("--list", action="store_true", help="lists the positions with what each is for")
    # what the two windows are started with
    parser.add_argument("--seat", choices=("owner", "guest"), help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--window", type=int, nargs=4, help=argparse.SUPPRESS)
    parser.add_argument("--folder", type=Path, help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.seat:
        play(arguments.seat == "owner", arguments.port, arguments.window, arguments.folder)
        return
    if arguments.list:
        list_positions(positions)
        return
    if arguments.position:
        if arguments.decks:
            parser.error("name a position or two testing decks, not both")
        duel(["--position", str(POSITIONS / f"{arguments.position}.json")])
        return
    if len(arguments.decks) != 2 or not set(arguments.decks) <= set(testing_decks):
        parser.error(f"name two testing decks, of: {', '.join(testing_decks)}, or a position")
    duel(["--scenario", *arguments.decks])


def list_positions(names: list[str]) -> None:
    cards = load_cards()
    for name in names:
        try:
            description = load_position(POSITIONS / f"{name}.json", cards).description
        except InvalidPosition as error:
            description = f"can't be used: {error}"
        print(f"{name}: {description}")


def duel(start: list[str]) -> None:
    """The arguments with which the server starts every match."""
    # also when the terminal closes or the duel is told to stop, it ends the server and the windows first
    for ending in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, _stop)
    with tempfile.TemporaryDirectory(prefix="duel_") as folder:
        database = Path(folder) / "duel.sqlite3"
        cards = load_cards()
        with contextlib.closing(open_database(database, cards)) as db:
            create_test_accounts(db, cards)
        port = _free_port()
        command = [sys.executable, "-m", "clash.server", "--port", str(port), "--database", str(database)]
        server = subprocess.Popen([*command, *start], cwd=ROOT, stdout=subprocess.PIPE, text=True)
        processes = [server]
        try:
            _wait_until_listening(server)
            for owner, window in zip((True, False), _windows()):
                seat = "owner" if owner else "guest"
                seat_folder = Path(folder) / seat
                seat_folder.mkdir()
                command = [sys.executable, "-m", "tools.duel", "--seat", seat, "--port", str(port)]
                command += ["--window", *map(str, window), "--folder", str(seat_folder)]
                processes.append(subprocess.Popen(command, cwd=ROOT))
            # until one of them ends
            while all(process.poll() is None for process in processes):
                time.sleep(0.2)
        except KeyboardInterrupt:
            pass
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait()


def play(owner: bool, port: int, window: list[int], folder: Path) -> None:
    """One of the two windows."""
    # Ctrl+C in the terminal reaches every process of the duel; the one that started the others ends them
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    nickname = ACCOUNTS[0 if owner else 1][1]
    server = f"ws://127.0.0.1:{port}"
    initialize()
    try:
        pygame.key.set_repeat(400, 35)
        x, y, width, height = window
        display = Display(f"{TITLE} - {nickname}", LOGICAL_SIZE, (width, height))
        display.move_to((x, y))
        # the player's own choices of what to see, but no remembered login of theirs
        logins = LoginStore(folder / "remembered_login.json", server)
        notices, preferences = HiddenNotices(HIDDEN_NOTICES_FILE), Preferences(PREFERENCES_FILE)
        app = DuelApp(Seat(owner), display, lambda: Connection(server), logins, notices, preferences)
        try:
            app.run()
            app.connection.close()
            app.connection.wait_until_closed()
        finally:
            display.close()
    finally:
        pygame.quit()


def _stop(signal_number: int, frame: object) -> None:
    raise KeyboardInterrupt


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until_listening(server: subprocess.Popen) -> None:
    deadline = time.monotonic() + SERVER_START_TIME
    while time.monotonic() < deadline:
        line = server.stdout.readline()
        if not line:
            raise SystemExit(f"The server stopped before it listened, with exit code {server.wait()}.")
        if line.startswith("Listening"):
            return
    raise SystemExit(f"The server didn't listen within {SERVER_START_TIME} seconds.")


def _windows() -> list[tuple[int, int, int, int]]:
    """Side by side on the screen, as large as fits, or overlapping at their smallest."""
    pygame.display.init()
    try:
        screen_width, screen_height = pygame.display.get_desktop_sizes()[0]
    finally:
        pygame.display.quit()
    width = max(MINIMUM_WINDOW[0], (screen_width - 3 * GAP) // 2)
    height = max(MINIMUM_WINDOW[1], min(width * 9 // 16, screen_height - 8 * GAP))
    top = 4 * GAP
    return [(GAP, top, width, height), (max(GAP, screen_width - GAP - width), top, width, height)]


if __name__ == "__main__":
    main()
