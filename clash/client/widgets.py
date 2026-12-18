"""Building blocks shared by the screens."""

import html
from collections.abc import Callable, Iterable, Sequence

import pygame
from pygame_gui import UI_TEXT_ENTRY_FINISHED, UIManager
from pygame_gui.core import ObjectID, UIContainer
from pygame_gui.elements import UIButton, UICheckBox, UILabel, UIPanel, UITextBox, UITextEntryLine, UIWindow

from clash.cards import Card
from clash.client import typesetting
from clash.client.card_faces import ASPECT
from clash.client.drawing import card_image, draw_panel
from clash.client.look import GOLD, GREEN
from clash.client.style import Typeface
from clash.client.style import font as typeface_font
from clash.protocol.messages import ChatLine

MAX_CHAT_LENGTH = 150


def style(name: str | None) -> ObjectID | None:
    """Refers to one of the "@" entries of the theme."""
    return ObjectID(class_id=f"@{name}") if name else None


def add_label(
    ui: UIManager, rect: Sequence[int], text: str, look: str | None = None, container: UIContainer | None = None
) -> UILabel:
    return UILabel(pygame.Rect(rect), text, ui, container=container, object_id=style(look))


def set_fitting_text(label: UILabel, text: str) -> None:
    """Cuts off text that is too long for the label, such as a long nickname."""
    width = label.rect.width - 4
    if label.font.size(text)[0] > width:
        while label.font.size(text + "…")[0] > width:
            text = text[:-1]
        text += "…"
    label.set_text(text)


def add_button(
    ui: UIManager,
    rect: Sequence[int],
    text: str,
    command: Callable[[], None],
    look: str | None = None,
    container: UIContainer | None = None,
) -> UIButton:
    # UIButton passes the number of the mouse button to a command that accepts an argument, even an optional one
    return UIButton(
        pygame.Rect(rect), text, ui, container=container, object_id=style(look), command=lambda: command()
    )


def add_field(
    ui: UIManager, rect: Sequence[int], max_length: int, hidden: bool = False, container: UIContainer | None = None
) -> UITextEntryLine:
    field = UITextEntryLine(pygame.Rect(rect), ui, container=container)
    field.set_text_length_limit(max_length)
    if hidden:
        field.set_text_hidden()
    return field


class CheckBox(UICheckBox):
    """Can also be ticked by clicking on its text."""

    def hover_point(self, hover_x: float, hover_y: float) -> bool:
        return super().hover_point(hover_x, hover_y) or self.text_label.hover_point(hover_x, hover_y)


class ChatPanel:
    def __init__(
        self,
        ui: UIManager,
        rect: Sequence[int],
        title: str,
        lines: Iterable[ChatLine],
        send: Callable[[str], None],
    ):
        self._send = send
        self.panel = UIPanel(pygame.Rect(rect), manager=ui)
        width, height = self.panel.get_container().get_size()
        add_label(ui, (20, 10, width - 40, 34), title, "heading", self.panel)
        margin, button_width = (16, 96) if width > 300 else (8, 62)
        self._text = UITextBox(
            "", pygame.Rect(margin, 50, width - 2 * margin, height - 112), ui, container=self.panel
        )
        field_width = width - button_width - 3 * margin
        self.field = add_field(ui, (margin, height - 54, field_width, 40), MAX_CHAT_LENGTH, container=self.panel)
        button = width - button_width - margin, height - 54, button_width, 40
        add_button(ui, button, "Send", self.submit, container=self.panel)
        self.add(*lines)

    def add(self, *lines: ChatLine) -> None:
        if not lines:
            return
        # appended, never passed as the text of the box: that text is looked up in the library's translations
        self._text.append_html_text("".join(_to_html(line) for line in lines))
        if self._text.scroll_bar:
            self._text.scroll_bar.set_scroll_from_start_percentage(1.0)

    def submit(self) -> None:
        text = self.field.get_text().strip()
        if text:
            self._send(text)
            self.field.set_text("")

    def handle_event(self, event: pygame.Event) -> None:
        if event.type == UI_TEXT_ENTRY_FINISHED and event.ui_element is self.field:
            self.submit()


def _to_html(line: ChatLine) -> str:
    return f'<font color="{GOLD}"><b>{html.escape(line.sender)}</b></font>: {html.escape(line.text)}<br>'


def _rules_html(text: str) -> str:
    """As printed on the card: keywords in bold, and their explanations left to the tooltips."""
    spans = typesetting.without_reminders(typesetting.parse(text))
    bold = typesetting.Style.KEYWORD
    return "".join(f"<b>{html.escape(span.text)}</b>" if span.style is bold else html.escape(span.text) for span in spans)


class CardPreview:
    """A large image of one card, and everything that is printed on it as text."""

    PADDING = 12

    def __init__(self, ui: UIManager, rect: Sequence[int]):
        self._rect = pygame.Rect(rect)
        width = self._rect.width - 2 * self.PADDING
        self._image_size = width, round(width * ASPECT)
        top = self._rect.top + self._image_size[1] + 2 * self.PADDING
        self.card: Card | None = None
        self._notes: Sequence[str] = ()
        self._text = UITextBox(
            "",
            pygame.Rect(self._rect.left + self.PADDING, top, width, self._rect.bottom - self.PADDING - top),
            ui,
            object_id=style("details"),
        )

    def show(self, card: Card, notes: Sequence[str] = ()) -> None:
        """The notes are shown below what is printed on the card."""
        if card is self.card and notes == self._notes:
            return
        self.card, self._notes = card, notes
        lines = [
            f'<font color="{GOLD}"><b>{html.escape(card.name)}</b></font>',
            f"<b>Type:</b> {card.type.capitalize()}   <b>Element:</b> {card.element}",
            f"<b>Cost:</b> {card.cost}" + (f"   <b>Power:</b> {card.power}" if card.power else ""),
        ]
        if card.race:
            lines.append(f"<b>Race:</b> {html.escape(card.race)}")
        self._text.clear()
        lines += ["", _rules_html(card.text)]
        if notes:
            lines += ["", *(f'<font color="{GREEN}">{html.escape(note)}</font>' for note in notes)]
        self._text.append_html_text("<br>".join(lines))

    def draw(self, surface: pygame.Surface) -> None:
        draw_panel(surface, self._rect)
        if self.card:
            position = self._rect.left + self.PADDING, self._rect.top + self.PADDING
            surface.blit(card_image(self.card.id, self._image_size), position)


class Dialog(UIWindow):
    """A message in the middle of the window. Nothing else can be used until one of its buttons is pressed."""

    WIDTH = 560
    BUTTON_WIDTH = 160
    # what a label has around it on its button
    BUTTON_PADDING = 48

    def __init__(
        self,
        ui: UIManager,
        title: str,
        text: str,
        buttons: Sequence[tuple[str, Callable[[], None] | None]],
        closed: Callable[[], None],
        max_answer_length: int = 0,
        hideable: bool = False,
    ):
        """The first button is also pressed by Enter, and the last one by Escape.

        With a maximum length, the dialog has a text field, whose text is in `answer` once a button was pressed. A
        hideable one has a box to tick for not being shown again, whose state is in `hidden` once a button was pressed.
        """
        field_height = 56 if max_answer_length else 0
        field_height += 44 if hideable else 0
        height = 190 + field_height + 26 * (text.count("\n") + len(text) // 55)
        rect = pygame.Rect(0, 0, self.WIDTH, height)
        rect.center = ui.window_resolution[0] // 2, ui.window_resolution[1] // 2
        super().__init__(rect, ui, draggable=False, always_on_top=True)
        self.title = title
        self.text = text

        add_label(ui, (28, 20, self.WIDTH - 60, 36), title, "heading", self)
        body = UITextBox(
            "", pygame.Rect(28, 64, self.WIDTH - 60, height - 140 - field_height), ui, container=self, object_id=style("plain_text")
        )
        body.append_html_text(html.escape(text))

        self.answer = ""
        self.field = None
        if max_answer_length:
            self.field = add_field(ui, (28, height - 128, self.WIDTH - 60, 42), max_answer_length, container=self)
        self.hidden = False
        self.hide_box = None
        if hideable:
            self.hide_box = CheckBox(pygame.Rect(28, height - 112, 24, 24), "Don't ask again", ui, self)

        self._closed = closed
        self._commands = [command for _, command in buttons]
        self._held = 0.0
        # in the order of the arguments
        self.buttons: list[UIButton] = []
        font = typeface_font(Typeface.DISPLAY, 18)
        right = self.WIDTH - 30
        for index, (label, _) in enumerate(reversed(buttons)):
            choice = len(buttons) - 1 - index
            width = max(self.BUTTON_WIDTH, font.size(label)[0] + self.BUTTON_PADDING)
            button = add_button(
                ui,
                (right - width, height - 64, width, 42),
                label,
                lambda choice=choice: self.choose(choice),
                "primary" if choice == 0 else None,
                self,
            )
            right -= width + 12
            self.buttons.insert(0, button)
        self.set_blocking(True)
        if self.field:
            ui.set_focus_set(self.field)

    def hold(self, seconds: float) -> None:
        """For so long the first button takes no press, so that the second click of a double click doesn't press it."""
        self._held = seconds
        self.buttons[0].disable()

    def update(self, time_delta: float) -> None:
        super().update(time_delta)
        if self._held:
            self._held = max(0.0, self._held - time_delta)
            if not self._held:
                self.buttons[0].enable()

    def dismiss(self) -> None:
        """Closes it as if it had never been asked."""
        self.kill()
        self._closed()

    def choose(self, choice: int) -> None:
        if self.field:
            self.answer = self.field.get_text()
        if self.hide_box:
            self.hidden = self.hide_box.is_checked
        self.kill()
        self._closed()
        if self._commands[choice]:
            self._commands[choice]()

    def handle_key(self, key: int) -> bool:
        """Returns whether the key pressed a button."""
        if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if not self._held:
                self.choose(0)
        elif key == pygame.K_ESCAPE:
            self.choose(-1)
        else:
            return False
        return True
