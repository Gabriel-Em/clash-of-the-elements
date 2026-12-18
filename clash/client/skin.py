"""Widgets in the look of the UI kit.

pygame_gui still does what widgets do (the mouse, the keyboard, editing text), but it can only stretch images, so what
they look like is drawn here.
"""

import functools
from enum import StrEnum

import pygame
from pygame_gui.elements import UIButton, UITextEntryLine

from clash.client import drawing, style
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.client.widgets import CheckBox, Dialog

# the size that the theme gives text fields, with the font and padding that pygame_gui finds the caret with
FIELD_FONT, FIELD_PADDING = 19, 10
CARET_BLINK = 530


class Kind(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"
    DANGER = "danger"


GLOWS = {Kind.PRIMARY: style.GOLD, Kind.SECONDARY: style.CYAN, Kind.DANGER: style.DANGER}


def draw_button(painter: Painter, button: UIButton, kind: Kind, icon: str | None = None, pulse: float = 0.0) -> None:
    """The pulse, from 0 to 1, is for the button that is the next thing to do."""
    if not button.visible:
        return
    rect = pygame.Rect(button.rect)
    state = ""
    label_color = style.TEXT
    if not button.is_enabled:
        state, label_color = "_disabled", style.FAINT_TEXT
    elif button.held:
        state = "_pressed"
        rect.move_ip(0, 3)
    elif button.hovered:
        state = "_hover"
    if button.is_enabled and (pulse or button.hovered) and not button.held:
        strength = 0.75 if button.hovered else 0.3 + 0.5 * pulse
        painter.halo(rect.center, rect.size, GLOWS[kind], 22, strength=strength)
    opacity = 1.0 if button.is_enabled else 0.45
    border = min(26, rect.height // 2)
    painter.nine_slice(f"btn_{kind}{state}_9slice", rect, border, opacity)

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


def draw_toggle(painter: Painter, button: UIButton, area: pygame.Rect, icon: str, on: bool) -> None:
    """The button is the icon; its text lies beside it in the area, and only the icon lights up."""
    if not button.visible:
        return
    painter.nine_slice("tooltip_9slice", area, 14, opacity=0.7)
    rect = pygame.Rect(button.rect)
    glow = (0.7 if on else 0.0) + (0.3 if button.hovered else 0.0)
    if glow:
        painter.halo(rect.center, rect.size, style.CYAN, 12, strength=glow)
    painter.image(f"ui/icon_button{'_hover' if on else ''}.png", rect)
    painter.image(f"icons/{icon}.png", rect.inflate(-14, -14), color=style.CYAN if on else style.FAINT_TEXT)
    painter.text(button.text, (rect.right + 12, area.centery), style.SMALL, style.TEXT)


def draw_icon_button(painter: Painter, button: UIButton, icon: str) -> None:
    if not button.visible:
        return
    state = "_pressed" if button.held else "_hover" if button.hovered else ""
    rect = pygame.Rect(button.rect)
    if button.hovered:
        painter.halo(rect.center, rect.size, style.CYAN, 12, strength=0.5)
    painter.image(f"ui/icon_button{state}.png", rect)
    painter.image(f"icons/{icon}.png", rect.inflate(-rect.width // 2, -rect.height // 2))


def draw_field(painter: Painter, field: UITextEntryLine, placeholder: str = "") -> None:
    if not field.visible:
        return
    rect = pygame.Rect(field.rect)
    if field.is_focused:
        painter.halo(rect.center, rect.size, style.CYAN, 10, strength=0.35)
    painter.nine_slice("input_9slice", rect, 14)

    # in the widget's own typeface, so that a click puts the caret where it is seen
    font = drawing.font(FIELD_FONT)
    room = rect.width - 2 * FIELD_PADDING
    text = field.get_text()
    start = 0
    while start < field.edit_position and font.size(text[start : field.edit_position])[0] > room:
        start += 1
    end = len(text)
    while end > start and font.size(text[start:end])[0] > room:
        end -= 1
    left = rect.left + FIELD_PADDING

    first, last = sorted(field.select_range)
    first, last = max(first, start), min(last, end)
    if field.is_focused and first < last:
        selected = pygame.Rect(left + font.size(text[start:first])[0], rect.top + 8, 0, rect.height - 16)
        selected.width = font.size(text[first:last])[0]
        painter.fill(selected, style.CYAN, 0.35)
    if text:
        painter.text(text[start:end], (left, rect.centery), FIELD_FONT, style.TEXT, Typeface.BODY)
    elif placeholder and not field.is_focused:
        painter.text(placeholder, (left, rect.centery), FIELD_FONT, style.FAINT_TEXT, Typeface.BODY)
    if field.is_focused and pygame.time.get_ticks() // CARET_BLINK % 2 == 0:
        caret = left + font.size(text[start : field.edit_position])[0]
        painter.fill(pygame.Rect(caret, rect.top + 10, 2, rect.height - 20), style.CYAN)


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


def draw_check_box(painter: Painter, box: CheckBox) -> None:
    rect = pygame.Rect(box.rect)
    if box.hovered:
        painter.halo(rect.center, rect.size, style.CYAN, 8, strength=0.35)
    painter.nine_slice("input_9slice", rect, 8)
    if box.is_checked:
        painter.fill(rect.inflate(-10, -10), style.CYAN)
    painter.text(box.text, (rect.right + 12, rect.centery), style.BODY, style.TEXT)
