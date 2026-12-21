"""Complete client windows, used with mouse and keyboard, talking to a real server."""

import asyncio
import contextlib
import random
import threading
import time
from pathlib import Path

import pygame
import pytest
from table import CARDS
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect
from window import Window

from clash.cards import Zone
from clash.client import connection as client_connection
from clash.client.connection import Connected, Connection, Disconnected, VersionMismatch
from clash.client.hidden_notices import Notice
from clash.client.layout import OPPONENT_PORTRAIT, OWN_ZONES
from clash.client.remembered_login import LoginStore
from clash.client.screens.lobby import LobbyScreen
from clash.client.screens.login import LoginScreen
from clash.client.screens.match import MatchScreen
from clash.client.screens.rejoin import RejoinScreen
from clash.client.screens.result import ResultScreen
from clash.client.screens.room import RoomScreen
from clash.client.settings import load_settings
from clash.protocol import PROTOCOL_VERSION
from clash.rules import DecisionKind, Phase
from clash.server import accounts, deck_storage
from clash.server.app import load_server_certificate, run_server
from clash.server.create_test_accounts import create_test_accounts
from clash.server.database import open_database
from clash.server.rate_limit import RateLimits

CERTIFICATES = Path(__file__).parent / "certificates"


class ServerThread:
    """Runs a server in the background, so that the test itself can be the thread of the windows."""

    def __init__(self, database, port=0, seed=1, tls=None):
        self._database = database
        self._tls = tls
        self._seed = seed
        self._started = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run(port)))
        self._thread.start()
        assert self._started.wait(10)

    async def _run(self, port):
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        async with run_server(
            "127.0.0.1", port, self._database, random.Random(self._seed), tls=self._tls, rates=RateLimits.unlimited()
        ) as server:
            self.port = server.sockets[0].getsockname()[1]
            self._started.set()
            await self._stop.wait()

    def stop(self):
        if not self._thread.is_alive():
            return
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)
        assert not self._thread.is_alive()


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "test.sqlite3"
    with contextlib.closing(open_database(path, CARDS)) as db:
        create_test_accounts(db, CARDS)
    return path


@pytest.fixture
def server(database):
    server = ServerThread(database)
    yield server
    server.stop()


@pytest.fixture
def open_window(server):
    windows = []

    def open_one():
        window = Window(lambda: Connection(f"ws://127.0.0.1:{server.port}"))
        windows.append(window)
        window.wait_for(lambda: window.app.connected)
        return window

    yield open_one
    for window in windows:
        close(window)


def close(window):
    window.app.connection.close()
    window.app.connection.wait_until_closed()


def is_on(window, screen):
    return lambda: isinstance(window.app.screen, screen)


def log_in(window, username):
    window.fill(username, "password")
    window.press(pygame.K_RETURN)


def test_two_players_from_the_login_to_a_match_and_back(open_window):
    one, two = open_window(), open_window()
    for window, username in ((one, "player_one"), (two, "player_two")):
        log_in(window, username)
        window.wait_for(is_on(window, LobbyScreen))
    one.wait_for(lambda: one.shows("Online (2)"))

    # lobby chat
    one.click_at(one.app.screen.chat.field.rect.center)
    one.type("anyone here?")
    one.press(pygame.K_RETURN)
    two.wait_for(lambda: two.shows("PlayerOne: anyone here?"))

    # room
    one.click("Create room")
    one.wait_for(is_on(one, RoomScreen))
    two.wait_for(lambda: two.shows("Waiting for a player"))
    two.click("Join")
    two.wait_for(is_on(two, RoomScreen))
    one.wait_for(lambda: one.shows("PlayerTwo"))
    two.click_at(two.app.screen.chat.field.rect.center)
    two.type("hi!")
    two.press(pygame.K_RETURN)
    one.wait_for(lambda: one.shows("PlayerTwo: hi!"))

    # getting ready
    for window, deck in ((one, "Blitz"), (two, "Fortress")):
        window.click(deck)
        window.wait_for(lambda: window.shows("I'm ready"))
        window.click("I'm ready")
    for window in (one, two):
        window.wait_for(is_on(window, MatchScreen))
        assert window.shows("PlayerTwo: hi!")

    # one player's window closes, and they come back in a new one
    close(two)
    one.wait_for(lambda: one.shows("to come back"))
    two = open_window()
    log_in(two, "player_two")
    two.wait_for(is_on(two, RejoinScreen))
    two.click("Rejoin")
    two.wait_for(is_on(two, MatchScreen))
    one.wait_for(lambda: not one.shows("to come back"))

    # the end
    two.click("Surrender")
    two.click("Surrender")
    for window, result, record in ((one, "VICTORY", "1 won, 0 lost"), (two, "DEFEAT", "0 won, 1 lost")):
        window.wait_for(is_on(window, ResultScreen))
        assert window.shows(result)
        window.click("Back to lobby")
        window.wait_for(lambda: window.shows(record))


# cards for every kind of choice: effects in all zones, blocking, two safeguards at once, and Safeguard Active
DECK_WITH_EVERY_CHOICE = {
    card.id: 4
    for card in CARDS.values()
    if card.name
    in {
        "Decadence of Life", "Murriephan, The Puny", "Cyclonius", "Ejzif", "Lydia Von Stein",
        "Elemental Burn", "Hulor", "Glynrid", "Jollish", "Rockoz",
    }
}


def select_mana(window, card):
    """By hand: one of the card's element, and then from the first."""
    controls = window.app.screen.controls
    ready = controls.view.actions.ready_mana
    of_element = next(uid for uid in ready if controls.card(uid).element == controls.card(card).element)
    others = [uid for uid in ready if uid != of_element][: controls.cost(card) - 1]
    controls.moves.clear_selection()
    for uid in sorted([of_element, *others], key=ready.index):
        window.click_at(window.card_position(uid))
        assert uid in controls.moves.selected


def attack(window, attack):
    """With an arrow: onto the opponent's hand, a creature, or as many safeguards as it breaks, one click for each
    further one."""
    start = window.card_position(attack.attacker)
    if attack.player:
        window.move(start, OPPONENT_PORTRAIT.center)
    elif attack.creatures:
        window.move(start, window.card_position(attack.creatures[0]))
    else:
        safeguards = [card.uid for card in window.app.screen.controls.view.opponent.safeguards][: attack.safeguards]
        window.move(start, window.card_position(safeguards[0]))
        for uid in safeguards[1:]:
            window.click_at(window.card_position(uid))


def play_one_step(window):
    """Does something sensible on the match screen, only with the mouse. Returns what had to be chosen, if anything."""
    screen = window.app.screen
    controls = screen.controls
    buttons = controls.buttons
    # a single card for an effect has no button: it is chosen by its click
    if not buttons and not (controls.choice and controls.choice.at_once and not controls.waiting):
        return None

    if usable := controls.moves.usable:
        zone = Zone.MANA if controls.view.phase is Phase.MANA else Zone.BATTLE
        if zone is Zone.BATTLE:
            select_mana(window, usable[0])
        window.move(window.card_position(usable[0]), OWN_ZONES[zone].center)
        assert not controls.moves.refusal, controls.moves.refusal
        return None

    decision = controls.view.decision
    if decision and decision.kind is DecisionKind.BLOCK and decision.player == controls.view.player:
        if decision.options and not controls.waiting:
            # the Defender onto the guard on what is attacked
            screen = window.app.screen
            window.move(window.card_position(decision.options[0]), screen.overlays.guards(screen.board)[0].center)
            return ("block", True)
    elif controls.view.phase is Phase.ATTACK and controls.can_move and controls.view.actions.attacks:
        attack(window, controls.view.actions.attacks[0])
        assert not controls.moves.refusal, controls.moves.refusal
        return None

    choice = controls.choice
    wanted = max(1, choice.minimum) if choice else 1
    # what has the element of the card that asks comes first
    element = getattr(controls._cards.get(controls._visible[choice.source].card), "element", None) if choice else None
    candidates = sorted(
        (uid for uid in controls.clickable if uid not in controls.selected),
        key=lambda uid: getattr(controls._cards.get(controls._visible[uid].card), "element", None) != element,
    )
    kind = None
    if decision and choice:
        zone = controls._visible[decision.options[0]] if decision.options else None
        kind = (str(decision.kind), str(decision.effect.zone) if decision.effect else bool(zone))
    asked = decision.number if decision else None
    for uid in candidates[: wanted - len(controls.selected)]:
        window.click_at(window.card_position(uid))
        # a single card for an effect is chosen by its click, and the server may have answered already
        now = controls.view.decision
        if controls.waiting or not now or now.number != asked:
            return kind
        assert uid in controls.selected

    enabled = [button.text for button in controls.buttons if button.enabled]
    button = window.button(enabled[0])
    if not button.is_enabled:
        # End turn doesn't take a press in the first half second
        return None
    window.click(enabled[0])
    return kind


def match_window(port, by_clicks=False):
    window = Window(lambda: Connection(f"ws://127.0.0.1:{port}"), auto_advance=True, by_clicks=by_clicks)
    for notice in Notice:
        window.app.notices.hide(notice)
    return window


# in seconds
WHOLE_MATCH_TIME = 120


@pytest.mark.slow
@pytest.mark.parametrize("by_clicks", [False, True], ids=["by dragging", "by clicking"])
def test_whole_match_is_played_with_the_mouse_and_interrupted(tmp_path, by_clicks):
    database = tmp_path / "test.sqlite3"
    with contextlib.closing(open_database(database, CARDS)) as db:
        password_hash = accounts.hash_password("password")
        for name in ("first", "second"):
            user = accounts.create_user(db, name, name, f"{name}@example.com", password_hash)
            deck_id = deck_storage.create_deck(db, user.id, "Deck")
            deck_storage.save_deck(db, user.id, deck_id, DECK_WITH_EVERY_CHOICE, CARDS)
    # the decks are shuffled so that every kind of choice comes up
    server = ServerThread(database, seed=27)
    windows = [match_window(server.port, by_clicks) for _ in range(2)]
    try:
        for window, name in zip(windows, ("first", "second")):
            window.wait_for(lambda: window.app.connected)
            log_in(window, name)
            window.wait_for(is_on(window, LobbyScreen))
        windows[0].click("Create room")
        windows[1].wait_for(lambda: windows[1].shows("Waiting for a player"))
        windows[1].click("Join")
        for window in windows:
            window.wait_for(is_on(window, RoomScreen))
            window.click("Deck")
            window.wait_for(lambda: window.shows("I'm ready") or window.shows("Waiting for a player"))
        for window in windows:
            window.wait_for(lambda: window.shows("I'm ready"))
            window.click("I'm ready")
        for window in windows:
            window.wait_for(is_on(window, MatchScreen))

        choices = set()
        interrupted = False
        # a whole match takes about 15 seconds; a move that the mouse doesn't make would keep it going for ever
        deadline = time.monotonic() + WHOLE_MATCH_TIME
        while all(isinstance(window.app.screen, MatchScreen) for window in windows):
            assert time.monotonic() < deadline, "the match stopped going on"
            for number, window in enumerate(windows):
                window.frames(1)
                if not isinstance(window.app.screen, MatchScreen):
                    continue
                controls = window.app.screen.controls
                if controls.view.decision and controls.choice and not interrupted:
                    before = controls.view
                    close(window)
                    windows[1 - number].wait_for(lambda: windows[1 - number].shows("to come back"))
                    assert not windows[1 - number].app.screen.controls.buttons
                    window = windows[number] = match_window(server.port, by_clicks)
                    window.wait_for(lambda: window.app.connected)
                    log_in(window, ("first", "second")[number])
                    window.wait_for(is_on(window, RejoinScreen))
                    window.click("Rejoin")
                    window.wait_for(is_on(window, MatchScreen))
                    assert window.app.screen.controls.view == before
                    interrupted = True
                choices.add(play_one_step(window))
                assert not window.app.dialog, window.app.dialog.text

        for window in windows:
            window.wait_for(is_on(window, ResultScreen))
        assert sorted(text for window in windows for text in window.texts() if text in ("VICTORY", "DEFEAT")) == [
            "DEFEAT",
            "VICTORY",
        ]
        assert interrupted
        assert choices - {None} >= {
            ("block", True),
            ("order_safeguards", True),
            ("reveal_safeguard", True),
            ("reveal_safeguard", False),
            ("choose_cards", "battle"),
            ("choose_cards", "mana"),
            ("choose_cards", "graveyard"),
        }, choices
    finally:
        for window in windows:
            close(window)
        server.stop()


def test_new_player_registers_and_needs_a_deck_first(open_window):
    window = open_window()
    window.click("Create an account")
    window.fill("new_user", "Newbie", "short", "short", "new@example.com")
    window.press(pygame.K_RETURN)
    window.wait_for(lambda: window.shows("Password must have 8 to 30 characters."))
    for field in (window.app.screen.repeated_password, window.app.screen.password):
        field.set_text("")
    window.click_at(window.app.screen.password.rect.center)
    window.fill("password", "password")
    window.press(pygame.K_RETURN)
    window.wait_for(is_on(window, LoginScreen))

    window.type("password")
    window.press(pygame.K_RETURN)
    window.wait_for(is_on(window, LobbyScreen))
    window.click("Create room")

    window.wait_for(lambda: window.shows("You need a complete deck"))


def test_new_player_builds_a_deck_and_plays_with_it_after_logging_in_again(open_window):
    window = open_window()
    window.click("Create an account")
    window.fill("new_user", "Newbie", "password", "password", "new@example.com")
    window.press(pygame.K_RETURN)
    window.wait_for(is_on(window, LoginScreen))
    window.type("password")
    window.press(pygame.K_RETURN)
    window.wait_for(is_on(window, LobbyScreen))

    window.click("Collection")
    window.click("Create deck")
    window.type("First deck")
    window.press(pygame.K_RETURN)
    window.wait_for(lambda: window.app.decks)
    for card_id in range(1, 11):
        for _ in range(4):
            window.click_at(window.app.screen.card_rects()[card_id].center)
    window.click("Save")
    window.wait_for(lambda: sum(window.app.decks[0].cards.values()) == 40)
    close(window)

    window = open_window()
    log_in(window, "new_user")
    window.wait_for(is_on(window, LobbyScreen))
    window.click("Create room")
    window.wait_for(is_on(window, RoomScreen))
    window.click("First deck")

    window.wait_for(lambda: window.app.room.deck_id == window.app.decks[0].id)


def test_remembered_player_logs_in_with_one_click_in_the_next_window(server, tmp_path):
    address = f"ws://127.0.0.1:{server.port}"
    for is_first in (True, False):
        window = Window(lambda: Connection(address), LoginStore(tmp_path / "remembered_login.json", address))
        window.wait_for(lambda: window.app.connected)
        if is_first:
            window.fill("player_one", "password")
            window.click_at(window.app.screen.remember.rect.center)
        window.click("Log in")
        window.wait_for(is_on(window, LobbyScreen))
        close(window)
    assert "password" not in (tmp_path / "remembered_login.json").read_text()


def test_taking_over_a_session_from_another_window(open_window):
    old, new = open_window(), open_window()
    log_in(old, "player_one")
    old.wait_for(is_on(old, LobbyScreen))
    log_in(new, "player_one")
    new.wait_for(lambda: new.shows("Already logged in"))

    new.click("Log in here")

    new.wait_for(is_on(new, LobbyScreen))
    old.wait_for(is_on(old, LoginScreen))
    assert old.shows("logged in from another place")


def test_server_that_stops_and_starts_again(open_window, server, database):
    window = open_window()
    log_in(window, "player_one")
    window.wait_for(is_on(window, LobbyScreen))

    server.stop()
    window.wait_for(is_on(window, LoginScreen))
    window.press(pygame.K_RETURN)
    window.wait_for(lambda: window.shows("The server can't be reached."))

    restarted = ServerThread(database, server.port)
    try:
        window.click("Try again")
        window.wait_for(lambda: window.app.connected)
        log_in(window, "player_one")
        window.wait_for(is_on(window, LobbyScreen))
        close(window)
    finally:
        restarted.stop()


def test_connection_reports_that_there_is_no_server():
    # port 1 is never used by a server of the game
    connection = Connection("ws://127.0.0.1:1")
    connection.wait_until_closed()

    assert connection.poll() == [Disconnected()]
    connection.close()


@pytest.fixture
def encrypted_server(database):
    tls = load_server_certificate(CERTIFICATES / "server.crt", CERTIFICATES / "server.key")
    server = ServerThread(database, tls=tls)
    yield server
    server.stop()


def settings_for(tmp_path, address, certificate=None):
    path = tmp_path / "client_settings.toml"
    trusted = f"certificate = '{CERTIFICATES / certificate}'" if certificate else ""
    path.write_text(f'server = "{address}"\n{trusted}')
    return load_settings(path)


def test_playing_over_an_encrypted_connection(encrypted_server, tmp_path):
    settings = settings_for(tmp_path, f"wss://127.0.0.1:{encrypted_server.port}", "server.crt")
    window = Window(lambda: Connection(settings.server, settings.tls))
    window.wait_for(lambda: window.app.connected)

    log_in(window, "player_one")

    window.wait_for(is_on(window, LobbyScreen))
    close(window)


@pytest.mark.parametrize(
    "scheme, certificate",
    [
        # a server with another certificate, even if it carries the same name
        ("wss", "other.crt"),
        # only certificates from known authorities
        ("wss", None),
        # without encryption
        ("ws", None),
    ],
)
def test_client_does_not_talk_to_a_server_it_can_not_trust(encrypted_server, tmp_path, caplog, scheme, certificate):
    settings = settings_for(tmp_path, f"{scheme}://127.0.0.1:{encrypted_server.port}", certificate)
    connection = Connection(settings.server, settings.tls)
    connection.wait_until_closed()

    assert connection.poll() == [Disconnected()]
    assert "Could not connect" in caplog.text
    assert ("certificate verify failed" in caplog.text) == (scheme == "wss")


def test_closing_a_connection_says_goodbye(server):
    connection = Connection(f"ws://127.0.0.1:{server.port}")
    connection.close()
    connection.wait_until_closed()

    assert connection.poll() == [Connected(), Disconnected()]


@pytest.mark.parametrize(
    ("difference", "client_is_older", "message"),
    [(-1, True, "Update your game to play on this server."), (1, False, "This server needs to be updated.")],
)
def test_other_version_is_explained(server, monkeypatch, difference, client_is_older, message):
    monkeypatch.setattr(client_connection, "PROTOCOL_VERSION", PROTOCOL_VERSION + difference)
    address = f"ws://127.0.0.1:{server.port}"
    connection = Connection(address)
    connection.wait_until_closed()
    assert connection.poll() == [VersionMismatch(client_is_older), Disconnected()]

    window = Window(lambda: Connection(address))
    window.wait_for(lambda: window.shows(message))

    assert not window.app.connected
    assert window.button("Try again")


@pytest.mark.parametrize("headers", [{}, {"Clash-Protocol": "newest"}, {"Clash-Protocol": "999999999999999999999"}])
def test_client_without_the_right_version_is_turned_away(server, headers):
    with pytest.raises(InvalidStatus) as refusal:
        connect(f"ws://127.0.0.1:{server.port}", additional_headers=headers)

    assert refusal.value.response.status_code == 426
    assert refusal.value.response.headers["Clash-Protocol"] == str(PROTOCOL_VERSION)


def test_server_that_does_not_tell_its_version_is_explained():
    started = threading.Event()
    running = {}

    async def run():
        running.update(loop=asyncio.get_running_loop(), stop=asyncio.Event())
        async with serve(lambda connection: connection.wait_closed(), "127.0.0.1", 0) as server:
            running["port"] = server.sockets[0].getsockname()[1]
            started.set()
            await running["stop"].wait()

    thread = threading.Thread(target=lambda: asyncio.run(run()))
    thread.start()
    try:
        assert started.wait(10)
        connection = Connection(f"ws://127.0.0.1:{running['port']}")
        connection.wait_until_closed()

        assert connection.poll() == [VersionMismatch(client_is_older=False), Disconnected()]
    finally:
        running["loop"].call_soon_threadsafe(running["stop"].set)
        thread.join(10)
