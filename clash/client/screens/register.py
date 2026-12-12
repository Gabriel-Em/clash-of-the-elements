import pygame
from pygame_gui import UI_TEXT_ENTRY_FINISHED
from pygame_gui.elements import UIPanel

from clash.client.screens.base import Screen
from clash.client.widgets import add_button, add_field, add_label
from clash.protocol import messages as m

FIELDS = [
    ("Username", "5 to 30 letters, digits and _", 30, False),
    ("Nickname", "shown to other players", 30, False),
    ("Password", "8 to 30 characters", 30, True),
    ("Repeat the password", "", 30, True),
    ("Email", "", 100, False),
]


class RegisterScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        self._waiting = False
        panel = UIPanel(pygame.Rect(520, 60, 560, 780), manager=self.ui)
        add_label(self.ui, (40, 24, 480, 56), "Create an account", "title", panel)
        for index, (name, hint, max_length, hidden) in enumerate(FIELDS):
            top = 96 + index * 86
            add_label(self.ui, (40, top, 474, 28), f"{name} ({hint})" if hint else name, "muted", panel)
            self.fields.append(add_field(self.ui, (40, top + 30, 474, 44), max_length, hidden, panel))
        self.username, self.nickname, self.password, self.repeated_password, self.email = self.fields

        # up to one line for every problem
        self.problems = [add_label(self.ui, (40, 532 + line * 26, 474, 26), "", "bad", panel) for line in range(4)]
        self.register_button = add_button(
            self.ui, (40, 656, 474, 48), "Create account", self.register, "primary", panel
        )
        add_button(self.ui, (40, 714, 474, 42), "Back", self.go_back, container=panel)
        self.focus(self.username)

    def register(self) -> None:
        if self._waiting:
            return
        if self.password.get_text() != self.repeated_password.get_text():
            self._show_problems("The two passwords are different.")
            return
        self._waiting = True
        self.register_button.disable()
        self._show_problems("")
        self.app.send(
            m.Register(
                self.username.get_text(), self.nickname.get_text(), self.password.get_text(), self.email.get_text()
            )
        )

    def go_back(self, username: str = "", notice: str = "") -> None:
        # imported here because the login screen leads to this one
        from clash.client.screens.login import LoginScreen

        self.app.show(LoginScreen, username, notice)

    def _show_problems(self, text: str) -> None:
        lines = text.split("\n")
        for index, label in enumerate(self.problems):
            label.set_text(lines[index] if index < len(lines) else "")

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        if event.type == UI_TEXT_ENTRY_FINISHED and event.ui_element in self.fields:
            self.register()

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.Registered():
                self.go_back(self.username.get_text(), "Your account was created. You can log in now.")
            case m.Rejected(reason=reason):
                self._waiting = False
                self.register_button.enable()
                self._show_problems(reason)
