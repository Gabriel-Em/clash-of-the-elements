"""Building blocks shared by the screens."""

import html
from collections import deque
from collections.abc import Callable, Iterable, Sequence

import pygame
from pygame_gui import UI_TEXT_ENTRY_FINISHED, UIManager
from pygame_gui.core import ObjectID, UIContainer
from pygame_gui.elements import UIButton, UICheckBox, UILabel, UIPanel, UITextBox, UITextEntryLine, UIWindow

from clash.cards import Card
from clash.client import match_texts as texts
from clash.client import typesetting
from clash.client.card_faces import ASPECT
from clash.client.drawing import card_image, draw_panel
from clash.client.look import GOLD, GREEN, RED
from clash.client.preferences import SafeguardAsking
from clash.client.style import Typeface
from clash.client.style import font as typeface_font
from clash.protocol.messages import MAX_CHAT_LENGTH, ChatLine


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


class TextField(UITextEntryLine):
    """A text field that the game draws itself. Where a click, a drag or a double click puts the cursor comes from where
    the game drew each letter, as the widget's own layout measures with another typeface at another size; typing, the
    keys that move the cursor, and copying and pasting stay the widget's."""

    def __init__(self, rect: pygame.Rect, ui: UIManager):
        super().__init__(rect, ui)
        # set by whatever draws it: the gap between letters nearest to a point across the field, in the design's units
        self.index_at: Callable[[float], int] | None = None
        # where the last click put the cursor, for telling a double click
        self._clicked_at: int | None = None

    def _process_mouse_button_event(self, event: pygame.Event) -> bool:
        pressed = event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_LEFT
        if not (pressed and self.index_at and self.is_enabled):
            return super()._process_mouse_button_event(event)
        index = self.index_at(self.ui_manager.calculate_scaled_mouse_position(event.pos)[0])
        # on the same gap soon after the first, which the widget can't tell, as it measures the letters otherwise
        double = self.double_click_timer < self.ui_manager.get_double_click_time() and index == self._clicked_at
        consumed = super()._process_mouse_button_event(event)
        if not consumed:
            return False
        if double and self.text:
            self.selection_in_progress = False
            self._select_nearest_word_from_text_index(min(index, len(self.text) - 1))
            self._clicked_at = None
        else:
            self.edit_position, self.select_range = index, [index, index]
            self.selection_in_progress = True
            self.double_click_timer = 0.0
            self._clicked_at = index
        self.cursor_has_moved_recently = True
        return True

    def _select_text_to_mouse_pos(self, scaled_mouse_pos) -> None:
        if not self.index_at:
            super()._select_text_to_mouse_pos(scaled_mouse_pos)
            return
        self._select_to(self.index_at(scaled_mouse_pos[0]))

    def _set_selection_from_new_mouseclick_position(self, scaled_mouse_pos) -> bool:
        if not self.index_at:
            return super()._set_selection_from_new_mouseclick_position(scaled_mouse_pos)
        self._select_to(self.index_at(scaled_mouse_pos[0]))
        return True

    def _select_to(self, index: int) -> None:
        if index != self.edit_position:
            self.edit_position = index
            self.select_range = [self.select_range[0], index]
            self.cursor_has_moved_recently = True


class CheckBox(UICheckBox):
    """Can also be ticked by clicking on its text."""

    def hover_point(self, hover_x: float, hover_y: float) -> bool:
        return super().hover_point(hover_x, hover_y) or self.text_label.hover_point(hover_x, hover_y)


class SentChat:
    """The player's messages that the server hasn't answered yet. It answers them in the order in which they were sent,
    each with the line that everyone gets or with a refusal."""

    def __init__(self):
        self._unanswered: deque[str] = deque()

    def sent(self, text: str) -> None:
        self._unanswered.append(text)

    def answered(self) -> str | None:
        """The message that the answer is about, unless it was sent from another screen."""
        return self._unanswered.popleft() if self._unanswered else None

    def give_back(self, field: UITextEntryLine) -> None:
        """Puts the refused message back where it was written, unless something else is being written there by now."""
        text = self.answered()
        if text and not field.get_text():
            field.set_text(text)
            field.edit_position = len(text)


class ChatPanel:
    def __init__(
        self,
        ui: UIManager,
        rect: Sequence[int],
        title: str,
        lines: Iterable[ChatLine],
        send: Callable[[str], None],
        own_name: str,
    ):
        self._send = send
        self._own_name = own_name
        self._sent = SentChat()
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
        for line in lines:
            if line.sender == self._own_name:
                self._sent.answered()
        self._append("".join(_to_html(line) for line in lines))

    def refused(self, reason: str) -> None:
        self._sent.give_back(self.field)
        self._append(f'<font color="{RED}">{html.escape(reason)}</font><br>')

    def _append(self, text: str) -> None:
        self._text.append_html_text(text)
        if self._text.scroll_bar:
            self._text.scroll_bar.set_scroll_from_start_percentage(1.0)

    def submit(self) -> None:
        text = self.field.get_text().strip()
        if text:
            self._sent.sent(text)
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
    return "".join(
        f"<b>{html.escape(span.text)}</b>" if span.style is bold else html.escape(span.text) for span in spans
    )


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


class SettingsPanel(UIWindow):
    """What the player can set during a match. Nothing else can be used until it is closed. What it shows is read from
    the preferences whenever it is drawn."""

    WIDTH, HEIGHT = 1180, 750
    # of the questions about the match, on the left; what moves is set on the right
    COLUMN = 700
    CLOSE = pygame.Rect(0, 0, 160, 44)

    def __init__(
        self,
        ui: UIManager,
        change_auto_advance: Callable[[], None],
        change_early_attack: Callable[[], None],
        choose_asking: Callable[[SafeguardAsking], None],
        change_reduced_motion: Callable[[], None],
        change_fast_animations: Callable[[], None],
        closed: Callable[[], None],
    ):
        rect = pygame.Rect(0, 0, self.WIDTH, self.HEIGHT)
        rect.center = ui.window_resolution[0] // 2, ui.window_resolution[1] // 2
        super().__init__(rect, ui, draggable=False, always_on_top=True)
        width = self.COLUMN
        self._closed = closed
        # their texts are drawn by the game; the widgets are the places to click
        self.auto_advance = add_button(
            ui, (28, 70, width, 92), texts.AUTO_ADVANCE_TITLE, change_auto_advance, None, self
        )
        self.early_attack = add_button(
            ui, (28, 170, width, 92), texts.EARLY_ATTACK_TITLE, change_early_attack, None, self
        )
        self.asking: dict[SafeguardAsking, UIButton] = {}
        for index, asking in enumerate(SafeguardAsking):
            title = texts.SAFEGUARD_ASKING[asking][0]
            area = (28, 332 + index * 112, width, 102)
            self.asking[asking] = add_button(ui, area, title, lambda asking=asking: choose_asking(asking), None, self)
        right = (28 + width + 20, 0, self.WIDTH - width - 80, 112)
        self.reduced_motion = add_button(
            ui, (right[0], 70, right[2], right[3]), texts.REDUCED_MOTION_TITLE, change_reduced_motion, None, self
        )
        self.fast_animations = add_button(
            ui, (right[0], 190, right[2], right[3]), texts.FAST_ANIMATIONS_TITLE, change_fast_animations, None, self
        )
        close = (self.WIDTH - 28 - self.CLOSE.width, self.HEIGHT - 70, self.CLOSE.width, self.CLOSE.height)
        self.close_button = add_button(ui, close, "Close", self.close, "primary", self)
        self.set_blocking(True)

    def close(self) -> None:
        self.kill()
        self._closed()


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
            "",
            pygame.Rect(28, 64, self.WIDTH - 60, height - 140 - field_height),
            ui,
            container=self,
            object_id=style("plain_text"),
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
