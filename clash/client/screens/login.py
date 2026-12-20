import functools

import pygame
from pygame_gui import UI_CHECK_BOX_CHECKED, UI_CHECK_BOX_UNCHECKED, UI_TEXT_ENTRY_CHANGED, UI_TEXT_ENTRY_FINISHED
from pygame_gui.elements import UIPanel

from clash.cards import Element, load_cards
from clash.client import card_faces
from clash.client.connection import Connected
from clash.client.screens.base import Screen
from clash.client.screens.register import RegisterScreen
from clash.client.widgets import CheckBox, add_button, add_field, add_label, style
from clash.protocol import messages as m

PANEL = pygame.Rect(950, 170, 520, 560)
# stands for the password of a remembered login; nobody can type this character
HIDDEN_PASSWORD = "\ue000" * 8
# one card of every element, shown as a hand of cards
SHOWN_CARDS = {
    Element.AIR: "Baraq",
    Element.EARTH: "Siorvys, Forest Aegis",
    Element.FIRE: "Eliondrox",
    Element.WATER: "June",
    Element.ETHER: "Rockoz",
}


class LoginScreen(Screen):
    def __init__(self, app, username: str = "", notice: str = ""):
        super().__init__(app)
        self._waiting = False
        panel = UIPanel(PANEL, manager=self.ui)
        add_label(self.ui, (40, 30, 440, 56), "Clash of the Elements", "title", panel)
        add_label(self.ui, (40, 120, 400, 28), "Username", "muted", panel)
        self.username = add_field(self.ui, (40, 150, 434, 44), 30, container=panel)
        add_label(self.ui, (40, 208, 400, 28), "Password", "muted", panel)
        self.password = add_field(self.ui, (40, 238, 434, 44), 30, hidden=True, container=panel)
        self.remember = CheckBox(pygame.Rect(40, 298, 24, 24), "Remember me", self.ui, panel)
        self.login_button = add_button(self.ui, (40, 340, 434, 48), "Log in", self.log_in, "primary", panel)
        self.register_button = add_button(
            self.ui, (40, 400, 434, 48), "Create an account", lambda: app.show(RegisterScreen), container=panel
        )
        self.status = add_label(self.ui, (40, 462, 434, 30), "", "muted", panel)
        self.retry_button = add_button(self.ui, (40, 500, 150, 42), "Try again", self.retry, container=panel)
        self.retry_button.hide()

        self._remembered = None if username else app.logins.load()
        if self._remembered:
            username = self._remembered.username
            self.password.set_text(HIDDEN_PASSWORD)
            self.remember.set_state(True)
        self.username.set_text(username)
        self.fields = [self.username, self.password]
        self.focus(self.password if username else self.username)
        self._cards = _create_fan()
        self._set_status(notice)

    def log_in(self, take_over: bool = False) -> None:
        if not self.app.connected or self._waiting:
            return
        self._check_remembered()
        if self._remembered:
            self._send(m.LoginRemembered(self._remembered.token, take_over, self.remember.is_checked))
            return
        username, password = self.username.get_text(), self.password.get_text()
        if not username or not password:
            self._set_status("Enter your username and password.", "bad")
            return
        self._send(m.Login(username, password, take_over, self.remember.is_checked))

    def _send(self, request: m.Login | m.LoginRemembered) -> None:
        self._waiting = True
        self._set_status("Logging in...")
        self.app.send(request)

    def _check_remembered(self) -> None:
        """The remembered login is only used as long as neither its username nor its password has been edited."""
        if self._remembered and (self.username.get_text(), self.password.get_text()) != (
            self._remembered.username,
            HIDDEN_PASSWORD,
        ):
            self._drop_remembered()

    def _drop_remembered(self) -> None:
        self._remembered = None
        self.password.set_text(self.password.get_text().replace(HIDDEN_PASSWORD[0], ""))

    def retry(self) -> None:
        self.retry_button.hide()
        self.app.reconnect()
        self._set_status()
        self.focus(self.password if self.username.get_text() else self.username)

    def show_unreachable(self, reason: str) -> None:
        self._waiting = False
        self._set_status(reason, "bad")
        self.retry_button.show()

    def _set_status(self, text: str = "", look: str = "muted") -> None:
        """Without a text, shows the state of the connection."""
        if not text:
            text = "Connected." if self.app.connected else "Connecting to the server..."
        self.status.change_object_id(style(look))
        self.status.set_text(text)
        for button in (self.login_button, self.register_button):
            if self.app.connected and not self._waiting:
                button.enable()
            else:
                button.disable()

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        if event.type == UI_TEXT_ENTRY_FINISHED and event.ui_element in self.fields:
            self.log_in()
        elif event.type == UI_TEXT_ENTRY_CHANGED and event.ui_element in self.fields:
            self._check_remembered()
        elif event.type in (UI_CHECK_BOX_CHECKED, UI_CHECK_BOX_UNCHECKED):
            # otherwise Enter would change the box again instead of logging in
            self.focus(self.password if self.username.get_text() else self.username)

    def handle_update(self, update: m.Update | Connected) -> None:
        match update:
            case Connected():
                self._set_status()
            case m.Rejected(request=request, reason=reason, temporary=temporary):
                self._waiting = False
                if request == m.LoginRemembered.__name__ and self._remembered and not temporary:
                    self.app.remember_login(self._remembered.username, None)
                    self._drop_remembered()
                    self.focus(self.password)
                self._set_status(reason, "bad")
            case m.AlreadyLoggedIn():
                self._waiting = False
                self._set_status()
                self.app.ask(
                    "Already logged in",
                    "This account is being used somewhere else. Do you want to log it out there and continue here?",
                    [("Log in here", lambda: self.log_in(take_over=True)), ("Cancel", None)],
                )

    def draw(self, surface: pygame.Surface) -> None:
        surface.blit(self._cards, (0, 0))


@functools.cache
def _create_fan() -> pygame.Surface:
    cards = {card.name: card for card in load_cards().values()}
    fan = pygame.Surface((960, 900), pygame.SRCALPHA)
    pivot = pygame.Vector2(475, 1130)
    for index, name in enumerate(SHOWN_CARDS.values()):
        angle = (index - 2) * 10
        image = card_faces.render(cards[name], card_faces.Face.FULL, 362)
        # drawn at its full size, because rotating and shrinking at once looks best
        rotated = pygame.transform.rotozoom(image, -angle, 0.78)
        fan.blit(rotated, rotated.get_rect(center=pivot + pygame.Vector2(0, -690).rotate(angle)))
    return fan
