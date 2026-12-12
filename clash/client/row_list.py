"""A scrolling list of rows that is drawn without widgets, so it can change on every click without being rebuilt."""

from collections.abc import Sequence
from dataclasses import dataclass

import pygame

from clash.client.drawing import draw_text, font
from clash.client.look import GOLD, TEXT

BACKGROUND = "#0c1220"
BORDER = "#3a4a6b"
HOVERED = "#24304a"
SELECTED = "#3b5078"


@dataclass(frozen=True)
class Row:
    key: int
    text: str
    # shown at the right end
    note: str = ""
    note_color: str = TEXT
    # the colour of a strip at the left end
    strip: tuple[int, int, int] | None = None


class RowList:
    def __init__(self, rect: pygame.Rect, row_height: int):
        self.rect = rect
        self._row_height = row_height
        self._rows: Sequence[Row] = ()
        self._scroll = 0
        self.selected: int | None = None

    def set_rows(self, rows: Sequence[Row]) -> None:
        self._rows = rows
        self._scroll_to(self._scroll)

    def scroll(self, rows: int) -> None:
        """Positive numbers scroll up, like the mouse wheel."""
        self._scroll_to(self._scroll - rows * self._row_height)

    def _scroll_to(self, position: int) -> None:
        hidden_height = len(self._rows) * self._row_height - self.rect.height
        self._scroll = max(0, min(position, hidden_height))

    def show(self, key: int) -> None:
        """Scrolls as little as possible to make the row visible."""
        top = self._index_of(key) * self._row_height
        self._scroll_to(max(top + self._row_height - self.rect.height, min(self._scroll, top)))

    def row_at(self, position: tuple[int, int]) -> int | None:
        """The key of the row at this position."""
        if not self.rect.collidepoint(position):
            return None
        index = (position[1] - self.rect.top + self._scroll) // self._row_height
        return self._rows[index].key if index < len(self._rows) else None

    def rect_of(self, key: int) -> pygame.Rect:
        top = self.rect.top + self._index_of(key) * self._row_height - self._scroll
        return pygame.Rect(self.rect.left, top, self.rect.width, self._row_height)

    def _index_of(self, key: int) -> int:
        return next(index for index, row in enumerate(self._rows) if row.key == key)

    def draw(self, surface: pygame.Surface, hovered: int | None) -> None:
        pygame.draw.rect(surface, BACKGROUND, self.rect, border_radius=6)
        previous_clip = surface.get_clip()
        surface.set_clip(self.rect)
        for row in self._rows:
            rect = self.rect_of(row.key)
            if rect.colliderect(self.rect):
                self._draw_row(surface, row, rect, row.key == hovered)
        surface.set_clip(previous_clip)
        self._draw_scroll_bar(surface)
        pygame.draw.rect(surface, BORDER, self.rect, width=1, border_radius=6)

    def _draw_row(self, surface: pygame.Surface, row: Row, rect: pygame.Rect, hovered: bool) -> None:
        if row.key == self.selected or hovered:
            pygame.draw.rect(surface, SELECTED if row.key == self.selected else HOVERED, rect)
        if row.strip:
            pygame.draw.rect(surface, row.strip, (rect.left + 6, rect.top + 4, 5, rect.height - 8), border_radius=2)

        note_left = rect.right - 16
        if row.note:
            note_left = draw_text(
                surface, row.note, (rect.right - 16, rect.centery), 16, row.note_color, bold=True, anchor="midright"
            ).left
        left = rect.left + (22 if row.strip else 12)
        draw_text(surface, _shorten(row.text, note_left - 10 - left), (left, rect.centery), 16, TEXT)

    def _draw_scroll_bar(self, surface: pygame.Surface) -> None:
        total = len(self._rows) * self._row_height
        if total <= self.rect.height:
            return
        height = max(24, self.rect.height * self.rect.height // total)
        top = self.rect.top + (self.rect.height - height) * self._scroll // (total - self.rect.height)
        pygame.draw.rect(surface, GOLD, (self.rect.right - 7, top + 2, 4, height - 4), border_radius=2)


def _shorten(text: str, width: int) -> str:
    if font(16).size(text)[0] <= width:
        return text
    while font(16).size(text + "…")[0] > width:
        text = text[:-1]
    return text + "…"
