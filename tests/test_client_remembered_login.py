import pygame
import pytest
from test_client_screens import DECKS, PROFILE
from window import Window

from clash.client.remembered_login import LoginStore, RememberedLogin
from clash.client.screens.login import LoginScreen
from clash.protocol import messages as m

SERVER = "ws://127.0.0.1:8765"
ALICE = RememberedLogin("alice", "token")


@pytest.fixture
def store(tmp_path):
    return LoginStore(tmp_path / "remembered_login.json", SERVER)


def start(store):
    window = Window(logins=store)
    window.connect()
    return window


# the file


def test_login_is_kept_until_it_is_forgotten(store, tmp_path):
    assert store.load() is None
    store.save(ALICE)
    assert LoginStore(tmp_path / "remembered_login.json", SERVER).load() == ALICE

    store.forget()

    assert store.load() is None
    store.forget()


def test_login_is_never_used_for_another_server(store, tmp_path):
    store.save(ALICE)

    assert LoginStore(tmp_path / "remembered_login.json", "ws://example.com:8765").load() is None


@pytest.mark.parametrize(
    "content", ["", "{", "[]", "5", "{}", '{"server": "ws://127.0.0.1:8765", "username": "alice"}', "\udcff"]
)
def test_damaged_file_is_reported_and_not_used(store, tmp_path, caplog, content):
    (tmp_path / "remembered_login.json").write_bytes(content.encode("utf-8", "surrogateescape"))

    assert store.load() is None
    assert "remembered_login.json" in caplog.text


def test_only_the_owner_can_read_the_file(store, tmp_path):
    store.save(ALICE)

    assert (tmp_path / "remembered_login.json").stat().st_mode & 0o077 == 0


# the login screen


def test_login_is_remembered_when_the_box_is_ticked(store):
    window = start(store)
    window.fill("alice", "password")
    window.click_at(window.app.screen.remember.text_label.rect.center)
    window.press(pygame.K_RETURN)
    assert window.sent == [m.Login("alice", "password", remember=True)]
    window.receive(m.LoggedIn(PROFILE, DECKS, None, "token"))

    assert store.load() == ALICE


def test_next_start_only_needs_enter(store):
    store.save(ALICE)
    window = start(store)
    screen = window.app.screen
    assert screen.username.get_text() == "alice"
    assert len(screen.password.get_text()) == 8
    assert screen.remember.is_checked

    window.press(pygame.K_RETURN)

    assert window.sent == [m.LoginRemembered("token")]


def test_account_in_use_is_taken_over_with_the_remembered_login(store):
    store.save(ALICE)
    window = start(store)
    window.click("Log in")
    window.receive(m.AlreadyLoggedIn())

    window.click("Log in here")

    assert window.sent[-1] == m.LoginRemembered("token", take_over=True)


def test_typing_a_password_replaces_the_remembered_one(store):
    store.save(ALICE)
    window = start(store)

    window.type("password")
    window.click("Log in")

    assert window.sent == [m.Login("alice", "password", remember=True)]


def test_deleting_one_character_of_the_remembered_password_removes_all_of_it(store):
    store.save(ALICE)
    window = start(store)

    window.press(pygame.K_BACKSPACE)

    assert window.app.screen.password.get_text() == ""


def test_another_username_needs_its_own_password(store):
    store.save(ALICE)
    window = start(store)
    window.press(pygame.K_TAB)
    window.type("2")
    window.click("Log in")
    assert window.sent == []
    assert window.shows("Enter your username and password.")

    window.click_at(window.app.screen.password.rect.center)
    window.type("password")
    window.click("Log in")

    assert window.sent == [m.Login("alice2", "password", remember=True)]


def test_login_is_forgotten_when_the_box_is_unticked(store):
    store.save(ALICE)
    window = start(store)
    window.click_at(window.app.screen.remember.rect.center)
    window.click("Log in")
    assert window.sent == [m.LoginRemembered("token", remember=False)]
    assert store.load() == ALICE

    window.receive(m.LoggedIn(PROFILE, DECKS, None))

    assert store.load() is None


def test_login_of_another_account_stays_remembered(store):
    store.save(RememberedLogin("bobby", "token"))
    window = start(store)

    window.receive(m.LoggedIn(PROFILE, DECKS, None))

    assert store.load() == RememberedLogin("bobby", "token")


def test_login_that_the_server_does_not_know_any_more(store):
    store.save(ALICE)
    window = start(store)
    window.click("Log in")

    window.receive(m.Rejected("LoginRemembered", "This login is no longer valid. Enter your password."))

    assert isinstance(window.app.screen, LoginScreen)
    assert window.shows("no longer valid")
    assert store.load() is None
    window.type("password")
    window.click("Log in")
    assert window.sent[-1] == m.Login("alice", "password", remember=True)


def test_login_that_is_refused_for_now_stays_remembered(store):
    store.save(ALICE)
    window = start(store)
    window.click("Log in")

    window.receive(m.Rejected("LoginRemembered", "Wait a moment.", temporary=True))

    assert window.shows("Wait a moment.")
    assert store.load() == ALICE
    window.click("Log in")
    assert window.sent[-1] == m.LoginRemembered("token")


def test_player_is_told_when_the_login_can_not_be_saved(tmp_path):
    window = start(LoginStore(tmp_path / "missing" / "remembered_login.json", SERVER))

    window.receive(m.LoggedIn(PROFILE, DECKS, None, "token"))

    assert window.shows("could not be saved")
    assert window.shows("Alice")
