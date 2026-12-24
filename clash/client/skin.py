"""Widgets in the look of the UI kit.

pygame_gui still does what widgets do (the mouse, the keyboard, editing text), but it can only stretch images, so what
they look like is drawn here.
"""

import functools
import weakref
from collections.abc import Callable
from enum import StrEnum

import pygame
from pygame_gui.elements import UIButton

from clash.client import match_texts as texts
from clash.client import style
from clash.client.painter import Painter
from clash.client.preferences import Preferences, SafeguardAsking, Speed
from clash.client.style import Typeface
from clash.client.widgets import CheckBox, Dialog, SettingsPanel, TextField

# the size that the theme gives text fields, with the font and padding that pygame_gui finds the caret with
FIELD_FONT, FIELD_PADDING = 19, 10
CARET_BLINK = 530


class Kind(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    DANGER = "danger"


GLOWS = {Kind.PRIMARY: style.GOLD, Kind.SECONDARY: style.CYAN, Kind.DANGER: style.DANGER}


# in milliseconds, for a button that was pressed to flash
PRESSED_FLASH = 320
# the buttons that were held when last drawn, and when each was let go; forgotten with the buttons
_held: weakref.WeakSet[UIButton] = weakref.WeakSet()
_let_go: weakref.WeakKeyDictionary[UIButton, int] = weakref.WeakKeyDictionary()


def _released(button: UIButton) -> float:
    """From 1 to 0, how strongly a button that was pressed and let go just now flashes."""
    now = pygame.time.get_ticks()
    if button.held:
        _held.add(button)
    elif button in _held:
        _held.discard(button)
        _let_go[button] = now
    if button not in _let_go:
        return 0.0
    since = now - _let_go[button]
    return max(0.0, 1 - since / PRESSED_FLASH) if since >= 0 else 0.0


def draw_button(
    painter: Painter,
    button: UIButton,
    kind: Kind,
    icon: str | None = None,
    pulse: float = 0.0,
    calm: bool = False,
    waits: bool = False,
) -> None:
    """The pulse, from 0 to 1, is for the button that is the next thing to do. A calm button doesn't answer a mouse
    that merely passes over it. A button that waits looks unavailable, although a press on it is answered."""
    if not button.visible:
        return
    available = button.is_enabled and not waits
    hovered = button.hovered and not calm and not waits
    rect = pygame.Rect(button.rect)
    flash = _released(button)
    state = ""
    label_color = style.TEXT
    if not available:
        state, label_color = "_disabled", style.FAINT_TEXT
    elif button.held:
        state = "_pressed"
        rect.move_ip(0, 3)
    elif hovered:
        state = "_hover"
    if available and (pulse or hovered) and not button.held:
        strength = 0.75 if hovered else 0.3 + 0.5 * pulse
        painter.halo(rect.center, rect.size, GLOWS[kind], 22, strength=strength)
    opacity = 1.0 if available else 0.45
    border = min(26, rect.height // 2)
    painter.nine_slice(f"btn_{kind}{state}_9slice", rect, border, opacity)
    if flash:
        # it was just pressed: a flash that spreads from it and fades
        spread = round(10 + 26 * (1 - flash))
        painter.halo(rect.center, rect.size, GLOWS[kind], spread, strength=flash)
        painter.halo(rect.center, rect.size, "white", 8, strength=0.6 * flash)

    size = min(25, round(rect.height * 0.42))
    middle = rect.centery - _label_drop(painter.pixels(size)) / painter.scale
    if icon:
        side = round(rect.height * 0.46)
        area = pygame.Rect(rect.left + 18, rect.centery - side // 2, side, side)
        painter.image(f"icons/{icon}.png", area, color=label_color)
        # between the icon and the inside of the right border
        left, right = area.right + 6, rect.right - border
        position = (left + right) // 2, middle
        painter.text(button.text, position, size, label_color, Typeface.DISPLAY, "center", max_width=right - left)
    else:
        position = rect.centerx, middle
        painter.text(button.text, position, size, label_color, Typeface.DISPLAY, "center", max_width=rect.width - 22)


@functools.lru_cache(maxsize=64)
def _label_drop(pixels: int) -> float:
    """How far below the middle of its line a label looks to lie, in pixels: a line has room for accents above the
    capitals, and most letters are small ones, so the eye finds the middle halfway between theirs and the capitals'."""
    font = style.font(Typeface.DISPLAY, pixels)

    def middle(glyph: str) -> float:
        ink = font.render(glyph, True, "white").get_bounding_rect()
        return (ink.top + ink.bottom) / 2

    return (middle("H") + middle("x")) / 2 - font.size("H")[1] / 2


def draw_icon_button(painter: Painter, button: UIButton, icon: str, calm: bool = False) -> None:
    if not button.visible:
        return
    hovered = button.hovered and not calm
    state = "_pressed" if button.held else "_hover" if hovered else ""
    rect = pygame.Rect(button.rect)
    if hovered:
        painter.halo(rect.center, rect.size, style.CYAN, 12, strength=0.5)
    painter.image(f"ui/icon_button{state}.png", rect)
    painter.image(f"icons/{icon}.png", rect.inflate(-rect.width // 2, -rect.height // 2))


def draw_field(painter: Painter, field: TextField, placeholder: str = "") -> None:
    if not field.visible:
        return
    rect = pygame.Rect(field.rect)
    if field.is_focused:
        painter.halo(rect.center, rect.size, style.CYAN, 10, strength=0.35)
    painter.nine_slice("input_9slice", rect, 14)

    # measured with the font that the text is drawn in, at the size of the window's pixels, so that the caret and the
    # selection stay where the letters are, however many there are
    font = style.font(Typeface.BODY, painter.pixels(FIELD_FONT))

    def width(part: str) -> float:
        return font.size(part)[0] / painter.scale

    room = rect.width - 2 * FIELD_PADDING
    text = field.get_text()
    start = 0
    while start < field.edit_position and width(text[start : field.edit_position]) > room:
        start += 1
    end = len(text)
    while end > start and width(text[start:end]) > room:
        end -= 1
    left = rect.left + FIELD_PADDING

    def index_at(x: float) -> int:
        # of the letters that show, the gap nearest to the point; beyond them, the first or the last
        return min(range(start, end + 1), key=lambda index: abs(left + width(text[start:index]) - x))

    field.index_at = index_at

    first, last = sorted(field.select_range)
    first, last = max(first, start), min(last, end)
    if field.is_focused and first < last:
        selected = pygame.Rect(round(left + width(text[start:first])), rect.top + 8, 0, rect.height - 16)
        selected.width = round(width(text[first:last]))
        painter.fill(selected, style.CYAN, 0.35)
    if text:
        painter.text(text[start:end], (left, rect.centery), FIELD_FONT, style.TEXT, Typeface.BODY)
    elif placeholder and not field.is_focused:
        painter.text(placeholder, (left, rect.centery), FIELD_FONT, style.FAINT_TEXT, Typeface.BODY)
    if field.is_focused and pygame.time.get_ticks() // CARET_BLINK % 2 == 0:
        caret = left + width(text[start : field.edit_position])
        painter.fill(pygame.Rect(round(caret), rect.top + 10, 2, rect.height - 20), style.CYAN)


def draw_dialog(painter: Painter, dialog: Dialog) -> None:
    painter.shade(0.62)
    rect = pygame.Rect(dialog.rect)
    painter.panel(rect, opacity=1.0)
    painter.text(dialog.title, (rect.left + 30, rect.top + 40), style.HEADING, style.GOLD, Typeface.DISPLAY)
    body = pygame.Rect(rect.left + 30, rect.top + 70, rect.width - 60, rect.height - 142)
    if dialog.hide_box:
        # which lies between the text and the buttons
        body.height -= 44
    painter.paragraph(dialog.text, body, style.BODY)
    if dialog.hide_box:
        draw_check_box(painter, dialog.hide_box)
    for index, button in enumerate(dialog.buttons):
        draw_button(painter, button, Kind.PRIMARY if index == 0 else Kind.SECONDARY)


def draw_settings(
    painter: Painter, panel: SettingsPanel, preferences: Preferences, asks_early_attack: bool
) -> None:
    painter.shade(0.62)
    rect = pygame.Rect(panel.rect)
    painter.panel(rect, opacity=1.0)
    painter.text(texts.SETTINGS_TITLE, (rect.left + 30, rect.top + 40), style.HEADING, style.GOLD, Typeface.DISPLAY)

    def row(button: UIButton, title: str, text: str, drawn: Callable[[pygame.Rect, bool], None], on: bool) -> None:
        area = pygame.Rect(button.rect)
        painter.nine_slice("tooltip_9slice", area, 14, opacity=0.85 if on else 0.55)
        if button.hovered:
            painter.halo(area.center, area.size, style.CYAN, 10, strength=0.3)
        mark = pygame.Rect(area.left + 20, area.centery - 15, 30, 30)
        drawn(mark, button.hovered)
        color = style.GOLD if on else style.TEXT
        painter.text(title, (area.left + 72, area.top + 26), style.BODY, color, Typeface.DISPLAY)
        words = pygame.Rect(area.left + 72, area.top + 46, area.width - 92, area.height - 54)
        painter.paragraph(text, words, style.SMALL, style.SOFT_TEXT, smallest=14)

    def check_box(button: UIButton, title: str, text: str, on: bool) -> None:
        def box(mark: pygame.Rect, hovered: bool) -> None:
            painter.nine_slice("input_9slice", mark, 8)
            if on:
                painter.fill(mark.inflate(-12, -12), style.CYAN)

        row(button, title, text, box, on)

    check_box(panel.auto_advance, texts.AUTO_ADVANCE_TITLE, texts.AUTO_ADVANCE_TEXT, preferences.auto_advance)
    check_box(panel.early_attack, texts.EARLY_ATTACK_TITLE, texts.EARLY_ATTACK_TEXT, asks_early_attack)
    check_box(
        panel.reduced_motion, texts.REDUCED_MOTION_TITLE, texts.REDUCED_MOTION_TEXT, preferences.reduced_motion
    )
    fast = preferences.animation_speed is Speed.FAST
    check_box(panel.fast_animations, texts.FAST_ANIMATIONS_TITLE, texts.FAST_ANIMATIONS_TEXT, fast)
    heading = panel.asking[SafeguardAsking.ALWAYS].rect
    painter.text(texts.SAFEGUARDS_TITLE, (rect.left + 30, heading.top - 24), style.BODY, style.TEXT, Typeface.DISPLAY)
    for asking, button in panel.asking.items():
        chosen = preferences.safeguard_asking is asking
        title, text = texts.SAFEGUARD_ASKING[asking]

        def radio(mark: pygame.Rect, hovered: bool, chosen: bool = chosen) -> None:
            painter.image(f"ui/icon_button{'_hover' if chosen else ''}.png", mark)
            if chosen:
                painter.halo(mark.center, mark.size, style.CYAN, 8, strength=0.7)
                painter.image("icons/icon_confirm.png", mark.inflate(-10, -10), color=style.CYAN)

        row(button, title, text, radio, chosen)
    draw_button(painter, panel.close_button, Kind.PRIMARY)


def draw_check_box(painter: Painter, box: CheckBox) -> None:
    rect = pygame.Rect(box.rect)
    if box.hovered:
        painter.halo(rect.center, rect.size, style.CYAN, 8, strength=0.35)
    painter.nine_slice("input_9slice", rect, 8)
    if box.is_checked:
        painter.fill(rect.inflate(-10, -10), style.CYAN)
    painter.text(box.text, (rect.right + 12, rect.centery), style.BODY, style.TEXT)
