from collections.abc import Callable
from typing import TYPE_CHECKING

import pygame
from pygame_gui.elements import UIButton, UITextEntryLine

from clash.client import look
from clash.client.connection import Connected
from clash.client.cursors import Cursor
from clash.protocol import messages as m

if TYPE_CHECKING:
    from clash.client.app import App
    from clash.client.painter import Painter


class Screen:
    """Creates its widgets when it is made. They are removed when another screen is shown."""

    # what its positions refer to
    SIZE: tuple[int, int] = look.LOGICAL_SIZE
    # whether it draws in the pixels of the window, instead of on the canvas
    DRAWS_NATIVELY = False

    def __init__(self, app: App):
        self.app = app
        self.ui = app.ui
        # the text fields that Tab goes through
        self.fields: list[UITextEntryLine] = []

    def handle_event(self, event: pygame.Event) -> None:
        if event.type == pygame.KEYDOWN and event.key == pygame.K_TAB and self.fields:
            focused = [field.is_focused for field in self.fields]
            step = -1 if event.mod & pygame.KMOD_SHIFT else 1
            current = focused.index(True) if True in focused else -step
            self.focus(self.fields[(current + step) % len(self.fields)])

    def focus(self, field: UITextEntryLine) -> None:
        self.ui.set_focus_set(field)
        # typing continues after what is already there
        field.edit_position = len(field.get_text())
        field.cursor_has_moved_recently = True

    def handle_update(self, update: m.Update | Connected) -> None:
        """Called after the app has stored the update."""
        if isinstance(update, m.Rejected):
            self.app.tell("Not possible", update.reason)

    def update(self, seconds: float) -> None:
        """Called every frame, with the time since the last one."""

    def when_ready(self, action: Callable[[], None]) -> None:
        """Does something that leaves this screen, once the screen has shown everything that it has to show."""
        action()

    def mouse_position(self) -> tuple[int, int] | None:
        """None while a widget or a dialog is in front of what the screen draws."""
        if self.app.dialog or self.ui.get_hovering_any_element():
            return None
        return self.app.pointer()

    def cursor(self) -> Cursor:
        """What a click at the mouse would do. Screens that draw things to click add those."""
        for element in self.ui.get_sprite_group().sprites():
            if not (element.visible and element.hovered):
                continue
            if isinstance(element, UITextEntryLine):
                return Cursor.TEXT
            if isinstance(element, UIButton) and element.is_enabled:
                return Cursor.POINT
        return Cursor.DEFAULT

    def draw(self, surface: pygame.Surface) -> None:
        """Draws what lies between the background and the widgets."""

    def draw_natively(self, painter: Painter) -> None:
        """For screens that draw natively: draws all of it, the widgets too."""
        raise NotImplementedError
