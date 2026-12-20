"""The client: what it knows about the player, which screen is shown, and the main loop."""

import logging
from collections import deque
from collections.abc import Callable, Sequence
from typing import Any

import pygame
import pygame_gui

from clash.client import look, skin
from clash.client.connection import Connected, Connection, Disconnected, VersionMismatch
from clash.client.display import Display
from clash.client.hidden_notices import HiddenNotices, Notice
from clash.client.painter import Painter
from clash.client.preferences import Preferences
from clash.client.remembered_login import LoginStore, RememberedLogin
from clash.client.screens.base import Screen
from clash.client.screens.lobby import LobbyScreen
from clash.client.screens.login import LoginScreen
from clash.client.screens.match import MatchScreen
from clash.client.screens.rejoin import RejoinScreen
from clash.client.screens.result import ResultScreen
from clash.client.screens.room import RoomScreen
from clash.client.widgets import Dialog
from clash.protocol import messages as m
from clash.protocol.messages import CHAT_HISTORY

TITLE = "Clash of the Elements"
FRAMES_PER_SECOND = 60
UNREACHABLE = "The server can't be reached."
UPDATE_GAME = "Update your game to play on this server."
UPDATE_SERVER = "This server needs to be updated."
NOT_SAVED = "Your choice could not be saved on this computer, so it only lasts until you close the game."

logger = logging.getLogger(__name__)


class _Widgets(pygame_gui.UIManager):
    """pygame_gui asks pygame for the mouse, which is in pixels of the window and not of the canvas."""

    def __init__(self, size: tuple[int, int], pointer: Callable[[tuple[int, int]], tuple[int, int]]):
        self._pointer = pointer
        self._size = size
        super().__init__(size, look.THEME)

    def _update_mouse_position(self) -> None:
        self.mouse_position = self._pointer(self._size)


class App:
    def __init__(
        self,
        display: Display,
        connect: Callable[[], Connection],
        logins: LoginStore,
        notices: HiddenNotices,
        preferences: Preferences,
    ):
        self.display = display
        self.surface = display.canvas
        self.painter = Painter(display)
        # one for each size that screens are laid out in
        self._widgets: dict[tuple[int, int], _Widgets] = {}
        self.ui = self._widgets_for(Screen.SIZE)
        self.background = look.create_background()
        self.running = True
        self.dialog: Dialog | None = None

        self.profile: m.Profile | None = None
        self.decks: tuple[m.DeckInfo, ...] = ()
        self.lobby = m.LobbyState((), ())
        self.lobby_chat: deque[m.ChatLine] = deque(maxlen=CHAT_HISTORY)
        self.room: m.RoomState | None = None
        self.room_chat: deque[m.ChatLine] = deque(maxlen=CHAT_HISTORY)

        self.logins = logins
        self.notices = notices
        self.preferences = preferences
        self._connect = connect
        self.connection = connect()
        self.connected = False
        # why the server is about to close the connection, if it said so
        self._farewell: str | None = None
        # why the server can't be played on, if that is known
        self._problem: str | None = None

        self.screen: Screen = LoginScreen(self)

    # main loop

    def run(self) -> None:
        clock = pygame.time.Clock()
        while self.running:
            self.step(clock.tick(FRAMES_PER_SECOND) / 1000)
            self.draw()
            self.display.present()

    def step(self, seconds: float) -> None:
        for update in self.connection.poll():
            self._handle_update(update)
        for event in pygame.event.get():
            # one after the other, because an event can show a screen of another size
            self._handle_event(self.display.on_canvas(event, self.screen.SIZE))
        self.screen.update(seconds)
        self.ui.update(seconds)

    def draw(self) -> None:
        self.display.set_cursor(self.screen.cursor())
        if self.screen.DRAWS_NATIVELY:
            self.painter.begin()
            self.screen.draw_natively(self.painter)
            if self.dialog:
                skin.draw_dialog(self.painter, self.dialog)
            return
        self.painter.texts = []
        self.surface.blit(self.background, (0, 0))
        self.screen.draw(self.surface)
        self.ui.draw_ui(self.surface)
        self.display.draw_canvas()

    def _handle_event(self, event: pygame.Event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
            return
        if event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
            self.display.toggle_fullscreen()
            return
        dialog = self.dialog
        if dialog and event.type in (pygame.KEYDOWN, pygame.TEXTINPUT):
            # without its own text field, one behind the dialog may still have the focus
            if not (event.type == pygame.KEYDOWN and dialog.handle_key(event.key)) and dialog.field:
                self.ui.process_events(event)
            return

        used_by_widget = self.ui.process_events(event)
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL) and (used_by_widget or dialog):
            # what the screen draws itself lies behind the widgets
            return
        self.screen.handle_event(event)

    # for the screens

    def show(self, screen: type[Screen], *arguments: Any) -> None:
        self.ui.clear_and_reset()
        self.dialog = None
        self.ui = self._widgets_for(screen.SIZE)
        self.screen = screen(self, *arguments)

    def pointer(self) -> tuple[int, int]:
        """The mouse, in the positions of the screen."""
        return self.display.pointer(self.screen.SIZE)

    def _widgets_for(self, size: tuple[int, int]) -> _Widgets:
        if size not in self._widgets:
            self._widgets[size] = _Widgets(size, self.display.pointer)
            self._widgets[size].preload_fonts(look.EXTRA_FONTS)
        return self._widgets[size]

    def send(self, request: m.Request) -> None:
        self.connection.send(request)

    def tell(self, title: str, text: str) -> None:
        self.ask(title, text, [("OK", None)])

    def prompt(self, title: str, text: str, button: str, max_length: int, submit: Callable[[str], None]) -> None:
        """Asks for a line of text."""
        buttons = [(button, lambda: submit(dialog.answer)), ("Cancel", None)]
        dialog = self.ask(title, text, buttons, max_length)

    def ask(
        self,
        title: str,
        text: str,
        buttons: Sequence[tuple[str, Callable[[], None] | None]],
        max_answer_length: int = 0,
        hideable: bool = False,
    ) -> Dialog:
        if self.dialog:
            self.dialog.kill()
        focused = next((field for field in self.screen.fields if field.is_focused), None)

        def closed() -> None:
            self.dialog = None
            if focused:
                self.screen.focus(focused)

        self.dialog = Dialog(self.ui, title, text, buttons, closed, max_answer_length, hideable)
        return self.dialog

    def reconnect(self) -> None:
        self.connection.close()
        self.connected = False
        self.connection = self._connect()

    def quit(self) -> None:
        self.running = False

    def remember_login(self, username: str, token: str | None) -> None:
        """Without a token, the login of this user is forgotten, but not the one of another user."""
        try:
            if token:
                self.logins.save(RememberedLogin(username, token))
            elif (remembered := self.logins.load()) and remembered.username == username:
                self.logins.forget()
        except OSError as error:
            logger.warning("Could not change the remembered login: %s", error)
            self.tell("Remember me", "Your choice could not be saved on this computer.")

    def hide_notice(self, notice: Notice, then: Callable[[], None] | None = None) -> None:
        """If that can't be saved, it stays hidden for as long as the client runs. `then` is what follows, after the
        player has been told."""
        try:
            self.notices.hide(notice)
        except OSError as error:
            logger.warning("Could not save the hidden notice: %s", error)
            self.ask("Don't ask again", NOT_SAVED, [("OK", then)])
            return
        if then:
            then()

    def save_preference(self, title: str, change: Callable[[], None]) -> None:
        """The change holds also if it can't be saved, and then the player is told."""
        try:
            change()
        except OSError as error:
            logger.warning("Could not save the preferences: %s", error)
            self.tell(title, NOT_SAVED)

    # updates from the server

    def _handle_update(self, update: m.Update | Connected | VersionMismatch | Disconnected) -> None:
        match update:
            case Connected():
                self.connected = True
            case VersionMismatch(client_is_older=client_is_older):
                self._problem = UPDATE_GAME if client_is_older else UPDATE_SERVER
                return
            case Disconnected():
                self._connection_lost()
                return
            case m.SessionTakenOver():
                self._farewell = "Your account was logged in from another place."
            case m.LoggedIn():
                self.profile, self.decks = update.profile, update.decks
                self.display.set_title(f"{TITLE} - {self.profile.nickname}")
                if update.match:
                    self.show(RejoinScreen, update.match)
                else:
                    self.show(LobbyScreen)
                self.remember_login(self.profile.username, update.remember_token)
            case m.ProfileChanged(profile=profile):
                self.profile = profile
            case m.DecksChanged(decks=decks):
                self.decks = decks
            case m.LobbyState():
                self.lobby = update
            case m.LobbyChat(line=line):
                self.lobby_chat.append(line)
            case m.RoomState():
                entered = not self.room or self.room.id != update.id
                self.room = update
                if entered:
                    self.room_chat.clear()
                    self.show(RoomScreen)
            case m.RoomChat(line=line):
                self.room_chat.append(line)
            case m.RoomLeft(closed=closed):
                self.room = None
                self.show(LobbyScreen)
                if closed:
                    self.tell("Room closed", "The owner left the room.")
            case m.MatchState():
                self.room = None
                self.room_chat.clear()
                self.room_chat.extend(update.chat)
                self.show(MatchScreen, update)
            case m.MatchEnded(outcome=outcome, reason=reason):
                self.screen.when_ready(lambda: self.show(ResultScreen, outcome, reason))
        self.screen.handle_update(update)

    def _connection_lost(self) -> None:
        was_connected = self.connected
        self.connected = False
        if isinstance(self.screen, LoginScreen) and not was_connected:
            self.screen.show_unreachable(self._problem or UNREACHABLE)
            self._problem = None
            return

        farewell = self._farewell or "The connection to the server was lost."
        self._farewell = None
        self.profile = None
        self.room = None
        self.lobby_chat.clear()
        self.display.set_title(TITLE)
        self.reconnect()
        self.show(LoginScreen)
        self.tell("Disconnected", farewell)
