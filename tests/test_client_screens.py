
import pygame
import pytest
from table import ANY_DECK, CARDS, ME, Table
from window import Window

from clash.client import countdown
from clash.client.connection import Disconnected
from clash.client.countdown import Countdown
from clash.client.cursors import Cursor
from clash.client.screens.lobby import LobbyScreen
from clash.client.screens.login import SHOWN_CARDS, LoginScreen
from clash.client.screens.match import MatchScreen
from clash.client.screens.register import RegisterScreen
from clash.client.screens.rejoin import RejoinScreen
from clash.client.screens.result import ResultScreen
from clash.client.screens.room import RoomScreen
from clash.protocol import messages as m
from clash.rules import EndReason, view_for

PROFILE = m.Profile("alice", "Alice", "alice@example.com", 3, 1)
DECKS = (
    m.DeckInfo(5, "Same name", ANY_DECK),
    m.DeckInfo(6, "Unfinished", {1: 4}),
    m.DeckInfo(7, "Same name", ANY_DECK),
)


@pytest.fixture
def window():
    window = Window()
    window.connect()
    return window


@pytest.fixture
def lobby(window):
    window.receive(m.LoggedIn(PROFILE, DECKS, None), lobby_state())
    return window


@pytest.fixture
def room(lobby):
    lobby.receive(room_state(guest="Bobby"))
    return lobby


@pytest.fixture
def match(room):
    room.receive(match_state())
    return room


def lobby_state(*rooms, users=(m.OnlineUser("Alice", m.UserStatus.LOBBY),)):
    return m.LobbyState(tuple(users), tuple(rooms))


def room_state(guest=None, owner_ready=False, guest_ready=False, deck_id=None, owner="Alice"):
    return m.RoomState(1, owner, guest, owner_ready, guest_ready, deck_id)


def match_state(seconds_left=None, chat=(), arena="match_arena_1"):
    return m.MatchState("Bobby", view_for(Table().match, ME), chat, seconds_left, arena)


def line(text, sender="Bobby"):
    return m.ChatLine(sender, text)


# logging in


def test_logging_in_with_the_keyboard(window):
    window.fill("alice", "password")
    window.press(pygame.K_RETURN)

    assert window.sent == [m.Login("alice", "password", take_over=False)]


def test_logging_in_with_the_mouse_does_not_take_over_a_session(window):
    window.click_at(window.app.screen.username.rect.center)
    window.type("alice")
    window.click_at(window.app.screen.password.rect.center)
    window.type("password")
    window.click("Log in")

    assert window.sent == [m.Login("alice", "password", take_over=False)]


def test_cursor_shows_what_can_be_typed_into_and_clicked(window):
    def cursor_at(position):
        pygame.mouse.set_pos(position)
        window.frames()
        return window.app.display.cursor

    assert cursor_at(window.app.screen.fields[0].rect.center) == Cursor.TEXT
    assert cursor_at(window.button("Log in").rect.center) == Cursor.POINT
    assert cursor_at((5, 5)) == Cursor.DEFAULT


def test_password_is_not_readable(window):
    window.fill("alice", "password")

    field = window.app.screen.password
    assert field.get_text() == "password"
    assert "password" not in field.drawable_shape.theming["text"]


def test_login_is_sent_once_while_waiting_for_the_answer(window):
    window.fill("alice", "password")
    window.press(pygame.K_RETURN)
    window.press(pygame.K_RETURN)
    window.click("Log in")

    assert len(window.sent) == 1


def test_empty_fields_are_not_sent(window):
    window.fill("alice")
    window.press(pygame.K_RETURN)

    assert window.sent == []
    assert window.shows("Enter your username and password.")


def test_refused_login_can_be_tried_again(window):
    window.fill("alice", "wrong")
    window.press(pygame.K_RETURN)
    window.receive(m.Rejected("Login", "The username or password is wrong."))
    assert window.shows("The username or password is wrong.")

    window.click("Log in")

    assert len(window.sent) == 2


def test_shift_tab_goes_back_to_the_previous_field(window):
    window.fill("ali", "password")
    window.press(pygame.K_TAB, pygame.KMOD_SHIFT)
    window.type("ce")

    assert window.app.screen.username.get_text() == "alice"


def test_account_in_use_is_taken_over_only_after_confirming(window):
    window.fill("alice", "password")
    window.press(pygame.K_RETURN)
    window.receive(m.AlreadyLoggedIn())
    assert window.shows("Already logged in")

    window.click("Cancel")
    assert len(window.sent) == 1
    window.press(pygame.K_RETURN)
    window.receive(m.AlreadyLoggedIn())
    window.click("Log in here")

    assert window.sent[-1] == m.Login("alice", "password", take_over=True)
    assert len(window.sent) == 3


def test_nothing_can_be_sent_before_the_connection_is_made():
    window = Window()
    window.frames()
    assert window.shows("Connecting to the server...")
    window.fill("alice", "password")
    window.press(pygame.K_RETURN)
    window.click("Log in")
    assert window.sent == []

    window.connect()
    window.click("Log in")

    assert len(window.sent) == 1


def test_connecting_can_be_tried_again():
    window = Window()
    window.receive(Disconnected())
    assert window.shows("The server can't be reached.")

    window.click("Try again")
    assert len(window.connections) == 2
    assert not window.shows("Try again")
    window.connect()

    assert window.shows("Connected.")
    assert isinstance(window.app.screen, LoginScreen)


# registering


def test_registering_leads_back_to_the_login_with_the_username_filled_in(window):
    window.click("Create an account")
    assert isinstance(window.app.screen, RegisterScreen)
    window.fill("new_user", "Newbie", "password", "password", "new@example.com")
    window.click("Create account")
    assert window.sent == [m.Register("new_user", "Newbie", "password", "new@example.com")]

    window.receive(m.Registered())
    assert window.shows("Your account was created.")
    window.type("password")
    window.press(pygame.K_RETURN)

    assert window.sent[-1] == m.Login("new_user", "password")


def test_different_passwords_are_noticed_before_sending(window):
    window.click("Create an account")
    window.fill("new_user", "Newbie", "password", "passwort", "new@example.com")
    window.press(pygame.K_RETURN)

    assert window.sent == []
    assert window.shows("The two passwords are different.")


def test_every_problem_with_a_registration_is_shown(window):
    window.click("Create an account")
    window.click("Create account")
    window.receive(m.Rejected("Register", "Username is too short.\nEmail is not valid."))

    assert window.shows("Username is too short.")
    assert window.shows("Email is not valid.")
    window.click("Create account")
    assert len(window.sent) == 2


def test_going_back_from_registering(window):
    window.click("Create an account")
    window.click("Back")

    assert isinstance(window.app.screen, LoginScreen)


# lobby


def test_lobby_shows_profile_users_and_rooms(lobby):
    users = [m.OnlineUser("Alice", m.UserStatus.LOBBY), m.OnlineUser("Bobby", m.UserStatus.ROOM)]
    lobby.receive(lobby_state(m.RoomInfo(4, "Bobby", None, False), users=users))

    for text in ("Alice", "3 won, 1 lost", "Online (2)", "Bobby  (in a room)", "Waiting for a player"):
        assert lobby.shows(text)


def test_lobby_is_redrawn_once_for_all_that_arrives_between_two_frames(lobby):
    room = m.RoomInfo(4, "Bobby", None, False)
    before = lobby_state(room)
    in_between = lobby_state(room, m.RoomInfo(5, "Carol", None, False))
    lobby.receive(before)
    button = lobby.app.screen.join_buttons[4]

    lobby.receive(in_between, before)

    assert lobby.app.screen.join_buttons[4] is button

    lobby.receive(before, in_between)

    assert lobby.shows("Carol")


def test_creating_and_joining_rooms(lobby):
    lobby.click("Create room")
    lobby.receive(lobby_state(m.RoomInfo(4, "Bobby", None, False)))
    lobby.click("Join")

    assert lobby.sent == [m.CreateRoom(), m.JoinRoom(4)]


@pytest.mark.parametrize("in_progress", [False, True])
def test_full_rooms_cannot_be_joined(lobby, in_progress):
    lobby.receive(lobby_state(m.RoomInfo(4, "Bobby", "Carol", in_progress)))

    lobby.click("Join")

    assert lobby.sent == []


def test_refusal_is_shown_in_a_dialog_that_blocks_everything_else(lobby):
    lobby.receive(m.Rejected("CreateRoom", "You need a complete deck."))
    assert lobby.shows("You need a complete deck.")
    lobby.click("Create room")
    assert lobby.sent == []

    lobby.press(pygame.K_RETURN)

    assert not lobby.shows("You need a complete deck.")
    lobby.click("Create room")
    assert lobby.sent == [m.CreateRoom()]


def test_room_list_stays_where_it_was_scrolled_to(lobby):
    rooms = [m.RoomInfo(number, f"Owner{number}", None, False) for number in range(1, 21)]
    lobby.receive(lobby_state(*rooms))
    container = lobby.app.screen._room_list
    container.vert_scroll_bar.set_scroll_from_start_percentage(0.5)
    lobby.frames()
    top = lobby.app.screen.join_buttons[10].rect.top

    lobby.receive(lobby_state(*rooms, m.RoomInfo(21, "Owner21", None, False)))

    assert abs(lobby.app.screen.join_buttons[10].rect.top - top) < 60


def test_lobby_chat(lobby):
    lobby.click_at(lobby.app.screen.chat.field.rect.center)
    lobby.type("  hello ")
    lobby.press(pygame.K_RETURN)
    assert lobby.sent == [m.SendChat("hello")]
    assert lobby.app.screen.chat.field.get_text() == ""
    lobby.press(pygame.K_RETURN)
    assert len(lobby.sent) == 1

    lobby.receive(m.LobbyChat(line("hi there")))

    assert lobby.shows("Bobby: hi there")


def open_lobby(window):
    window.receive(m.LoggedIn(PROFILE, DECKS, None), lobby_state())
    return m.LobbyChat


def open_room(window):
    open_lobby(window)
    window.receive(room_state(guest="Bobby"))
    return m.RoomChat


def open_match(window):
    open_room(window)
    window.receive(match_state())
    return m.RoomChat


def say(window, text):
    window.click_at(window.app.screen.chat.field.rect.center)
    window.type(text)
    window.press(pygame.K_RETURN)


WAIT = m.Rejected("SendChat", "Wait a moment.", temporary=True)


@pytest.mark.parametrize("opened", [open_lobby, open_room, open_match])
def test_refused_chat_message_is_explained_in_the_chat_and_given_back(window, opened):
    update = opened(window)
    say(window, "first")
    say(window, "second")

    window.receive(update(line("first", sender="Alice")), update(line("and me")), WAIT)

    assert window.app.dialog is None
    assert window.shows("Wait a moment.")
    assert window.app.screen.chat.field.get_text() == "second"
    window.press(pygame.K_RETURN)
    assert window.sent[-1] == m.SendChat("second")


@pytest.mark.parametrize("opened", [open_lobby, open_match])
def test_refused_chat_message_does_not_replace_what_is_typed_meanwhile(window, opened):
    opened(window)
    say(window, "first")
    window.type("next")

    window.receive(WAIT)

    assert window.app.screen.chat.field.get_text() == "next"


@pytest.mark.parametrize(
    "text", ["<b>bold</b>", "</font> <img src='x'>", "a < b && c", "100%{name}", "%s {0}", "ăîșț ñ", "x" * 150, "&lt;"]
)
def test_chat_shows_exactly_what_was_written(lobby, text):
    lobby.receive(m.LobbyChat(line(text)))

    shown = next(shown for shown in lobby.texts() if shown.startswith("Bobby: "))
    # a word that is too long for one line is split with hyphens
    assert shown.replace("--", "") == f"Bobby: {text}"


def test_chat_shows_the_newest_lines(lobby):
    for number in range(40):
        lobby.receive(m.LobbyChat(line(f"message {number}")))

    bar = lobby.app.screen.chat._text.scroll_bar
    assert bar.start_percentage + bar.visible_percentage == pytest.approx(1.0, abs=0.02)


def test_lobby_chat_is_still_there_after_visiting_a_room(lobby):
    lobby.receive(m.LobbyChat(line("remember me")))
    lobby.receive(room_state())
    assert not lobby.shows("remember me")

    lobby.receive(m.RoomLeft(closed=False))

    assert lobby.shows("remember me")


def test_quit(lobby):
    lobby.click("Quit")

    assert not lobby.app.running


# room


def test_getting_ready(lobby):
    lobby.receive(room_state())
    assert isinstance(lobby.app.screen, RoomScreen)
    lobby.click_at(lobby.app.screen.ready_button.rect.center)
    assert lobby.sent == []

    lobby.receive(room_state(guest="Bobby"))
    assert lobby.shows("Choose a deck first")
    lobby.click_at(lobby.app.screen.ready_button.rect.center)
    assert lobby.sent == []

    lobby.receive(room_state(guest="Bobby", deck_id=5))
    lobby.click("I'm ready")
    lobby.receive(room_state(guest="Bobby", deck_id=5, owner_ready=True))
    assert lobby.shows("Ready")
    lobby.click("I'm not ready")

    assert lobby.sent == [m.SetReady(True), m.SetReady(False)]


def test_guest_sees_their_own_ready_button(lobby):
    lobby.receive(room_state(owner="Bobby", guest="Alice", owner_ready=True, deck_id=5))

    lobby.click("I'm ready")

    assert lobby.sent == [m.SetReady(True)]


def test_deck_is_chosen_even_if_two_have_the_same_name(room):
    buttons = [button for button in room._visible(type(room.button("Leave"))) if button.text == "Same name"]
    assert len(buttons) == 2
    assert not room.shows("Unfinished")

    room.click_at(buttons[1].rect.center)
    room.click_at(buttons[0].rect.center)

    assert room.sent == [m.ChooseDeck(7), m.ChooseDeck(5)]


def test_room_chat_and_leaving(room):
    room.receive(m.RoomChat(line("good luck")))
    assert room.shows("Bobby: good luck")
    room.click("Leave")
    assert room.sent == [m.LeaveRoom()]

    room.receive(m.RoomLeft(closed=False))

    assert isinstance(room.app.screen, LobbyScreen)
    assert not room.app.dialog


def test_room_closed_by_its_owner(room):
    room.receive(m.RoomLeft(closed=True))

    assert isinstance(room.app.screen, LobbyScreen)
    assert room.shows("The owner left the room.")


def test_next_room_starts_with_an_empty_chat(room):
    room.receive(m.RoomChat(line("old news")), m.RoomLeft(closed=False))

    room.receive(m.RoomState(2, "Alice", None, False, False, None))

    assert not room.shows("old news")


# match


def test_match_keeps_the_room_chat(room):
    room.receive(match_state(chat=(line("good luck"),)))

    assert isinstance(room.app.screen, MatchScreen)
    assert room.shows("Bobby: good luck")
    room.receive(m.RoomChat(line("my turn")))
    assert room.shows("my turn")


def test_surrendering_asks_first(match):
    match.click("Surrender")
    match.press(pygame.K_ESCAPE)
    assert match.sent == []

    match.click("Surrender")
    match.click("Surrender")

    assert match.sent == [m.Surrender()]


def test_pause_is_shown_until_the_opponent_is_back(match):
    match.receive(m.OpponentDisconnected(170))
    assert match.shows("Bobby was disconnected and has 2:50 to come back")

    match.receive(m.OpponentReconnected())

    assert not match.shows("to come back")


@pytest.mark.parametrize("arena", ["match_arena_1", "match_arena_2"])
def test_match_is_played_in_the_arena_that_the_server_names(lobby, arena):
    lobby.receive(room_state(guest="Bobby"))
    lobby.receive(match_state(arena=arena))

    assert lobby.app.screen._arena == arena


def test_match_that_is_rejoined_is_played_in_the_arena_that_the_server_names(match):
    match.receive(Disconnected())
    match.connect()
    match.receive(m.LoggedIn(PROFILE, DECKS, m.MatchToRejoin("Bobby", 50)))
    match.receive(match_state(arena="match_arena_2"))

    assert match.app.screen._arena == "match_arena_2"


def test_match_goes_on_when_the_pause_is_over(match):
    match.receive(m.OpponentDisconnected(5))
    assert match.app.screen.controls.paused

    match.receive(m.OpponentDisconnected(0))

    assert not match.app.screen.controls.paused
    assert match.shows("Bobby was disconnected. Their turns are short until they are back.")
    assert match.shows("To attack")
    match.receive(m.OpponentReconnected())
    assert not match.shows("was disconnected")


def test_rejoining_a_match_that_goes_on_says_so():
    window = Window()
    window.connect()

    window.receive(m.LoggedIn(PROFILE, DECKS, m.MatchToRejoin("Bobby", 0)))

    assert window.shows("The match goes on without you, with short turns for you.")


def test_time_waits_for_the_animations():
    assert str(Countdown(75, starts_in=3)) == "1:15"
    assert str(Countdown(75, running=False)) == "1:15"


def test_time_is_counted_down_from_when_it_starts(monkeypatch):
    now = [500.0]
    monkeypatch.setattr(countdown.time, "monotonic", lambda: now[0])
    waiting, running, stopped = Countdown(75, starts_in=3), Countdown(75), Countdown(75, running=False)

    now[0] += 10

    assert [str(waiting), str(running), str(stopped)] == ["1:08", "1:05", "1:15"]


def test_clock_shows_whose_time_runs(match):
    match.receive(m.ClockChanged(ME, 65_000, 0, True))
    assert match.app.screen.clock_text == "Your time 1:05"

    match.receive(m.ClockChanged(1 - ME, 9_000, 0, False))

    assert match.app.screen.clock_text == "Their time 0:09"


def test_a_clock_of_more_than_a_day_is_not_shown(match):
    match.receive(m.ClockChanged(ME, 65_000, 0, True))
    assert match.app.screen.clock_text

    match.receive(m.ClockChanged(ME, 10_000_000_000, 0, True))

    assert match.app.screen.clock_text == ""

    assert str(Countdown(180)) == "3:00"
    assert str(Countdown(61)) == "1:01"
    assert str(Countdown(-5)) == "0:00"


@pytest.mark.parametrize(
    ("outcome", "reason", "title", "explanation"),
    [
        (m.Outcome.VICTORY, EndReason.ATTACK, "VICTORY", "Your attack got through"),
        (m.Outcome.VICTORY, EndReason.SURRENDER, "VICTORY", "Your opponent surrendered"),
        (m.Outcome.DEFEAT, EndReason.ATTACK, "DEFEAT", "Your opponent's attack got through"),
        (m.Outcome.DEFEAT, EndReason.SURRENDER, "DEFEAT", "You surrendered"),
        (m.Outcome.DRAW, EndReason.DRAW, "DRAW", "10 turns passed without a battle"),
        (m.Outcome.ABANDONED, None, "MATCH ABANDONED", "Both players left"),
        (m.Outcome.ABANDONED, None, "MATCH ABANDONED", "the server had an error"),
    ],
)
def test_end_of_a_match(match, outcome, reason, title, explanation):
    match.receive(m.MatchEnded(outcome, reason), m.ProfileChanged(m.Profile("alice", "Alice", "a@example.com", 4, 1)))
    assert isinstance(match.app.screen, ResultScreen)
    assert match.shows(title)
    assert match.shows(explanation)
    assert match.shows("You have won 4 and lost 1 matches.")

    match.click("Back to lobby")

    assert isinstance(match.app.screen, LobbyScreen)
    assert match.shows("4 won, 1 lost")


def test_rejoining_is_the_only_way_forward(window):
    window.receive(m.LoggedIn(PROFILE, DECKS, m.MatchToRejoin("Bobby", 125)))
    assert isinstance(window.app.screen, RejoinScreen)
    assert window.shows("You are playing against Bobby.")
    assert window.shows("It goes on without you in 2:05")
    assert [text for text in window.texts() if text in ("Create room", "Back", "Quit")] == []

    window.click("Rejoin")
    assert window.sent == [m.Rejoin()]
    window.receive(match_state(seconds_left=60))

    assert isinstance(window.app.screen, MatchScreen)
    assert window.shows("to come back")


def test_match_that_ends_before_rejoining(window):
    window.receive(m.LoggedIn(PROFILE, DECKS, m.MatchToRejoin("Bobby", 5)))

    window.receive(m.MatchEnded(m.Outcome.DEFEAT, EndReason.ATTACK))

    assert isinstance(window.app.screen, ResultScreen)
    assert window.shows("Your opponent's attack got through to you.")


# losing the connection


@pytest.mark.parametrize("screen", ["lobby", "room", "match"])
def test_lost_connection_leads_to_the_login_and_connects_again(request, screen):
    window = request.getfixturevalue(screen)

    window.receive(Disconnected())
    assert isinstance(window.app.screen, LoginScreen)
    assert window.shows("The connection to the server was lost.")
    assert len(window.connections) == 2
    window.press(pygame.K_RETURN)
    window.connect()
    window.fill("alice", "password")
    window.press(pygame.K_RETURN)

    assert window.sent == [m.Login("alice", "password")]


def test_player_is_told_when_the_session_was_taken_over(lobby):
    lobby.receive(m.SessionTakenOver(), Disconnected())

    assert isinstance(lobby.app.screen, LoginScreen)
    assert lobby.shows("logged in from another place")


def test_chat_of_the_previous_user_is_gone_after_logging_in_again(lobby):
    lobby.receive(m.LobbyChat(line("private")), Disconnected())
    lobby.connect()

    lobby.receive(m.LoggedIn(PROFILE, DECKS, None))

    assert not lobby.shows("private")


def test_cards_on_the_login_screen_exist():
    elements = {card.name: card.element for card in CARDS.values()}
    assert all(elements[name] == element for element, name in SHOWN_CARDS.items())
