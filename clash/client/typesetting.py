"""Breaks text with keywords and reminders into lines. Knows nothing about drawing."""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Style(StrEnum):
    PLAIN = "plain"
    KEYWORD = "keyword"
    REMINDER = "reminder"


@dataclass(frozen=True)
class Span:
    text: str
    style: Style = Style.PLAIN


@dataclass(frozen=True)
class Piece:
    text: str
    style: Style
    # from the left end of the line
    x: int


@dataclass(frozen=True)
class Line:
    pieces: tuple[Piece, ...]
    top: int
    width: int


@dataclass(frozen=True)
class Paragraph:
    lines: tuple[Line, ...]
    line_height: int
    # no line had to be wider than there was room
    fits_width: bool

    @property
    def height(self) -> int:
        return len(self.lines) * self.line_height


class Font(Protocol):
    def size(self, text: str) -> tuple[int, int]: ...

    def get_linesize(self) -> int: ...


# **keyword** and *(reminder)* as in the card list, [keyword] and (reminder) as in the plain texts
MARKS = re.compile(r"\*\*(.+?)\*\*|\*(\(.+?\))\*|\[(.+?)\]|(\(.+?\))")


def parse(text: str) -> list[Span]:
    spans = []
    position = 0
    for mark in MARKS.finditer(text):
        if mark.start() > position:
            spans.append(Span(text[position : mark.start()]))
        starred, starred_reminder, bracketed, reminder = mark.groups()
        if starred or bracketed:
            spans.append(Span(starred or bracketed, Style.KEYWORD))
        else:
            spans.append(Span(starred_reminder or reminder, Style.REMINDER))
        position = mark.end()
    if position < len(text):
        spans.append(Span(text[position:]))
    return spans


def without_reminders(spans: Iterable[Span]) -> list[Span]:
    """Without the explanations of keywords, together with the spaces before them, as tooltips explain keywords."""
    kept: list[Span] = []
    for span in spans:
        if span.style is not Style.REMINDER:
            kept.append(span)
            continue
        while kept and not kept[-1].text.strip():
            kept.pop()
        if kept:
            kept[-1] = Span(kept[-1].text.rstrip(" "), kept[-1].style)
    return kept


def wrap(
    spans: Iterable[Span],
    font_for: Callable[[Style], Font],
    width_at: Callable[[int, int], int],
    line_height: int | None = None,
    break_words: bool = False,
) -> Paragraph:
    """The width may differ from line to line: `width_at` gets the top and the height of a line. Without a line
    height, lines are as far apart as the fonts put them. A word too wide for any line overflows its own, or with
    `break_words` is broken between letters, beginning where its line has room left."""
    fonts = {style: font_for(style) for style in Style}
    line_height = line_height or max(font.get_linesize() for font in fonts.values())

    def measure(parts: Sequence[Span]) -> int:
        # joined as they are drawn, because kerning makes the sum of words differ from their line
        return sum(fonts[part.style].size(part.text)[0] for part in _joined(parts))

    lines: list[Line] = []
    fits = True
    line: list[Span] = []
    for space, word in _words(spans):
        candidate = [*line, *([space] if line and space else []), *word]
        width = measure(candidate)
        room = width_at(len(lines) * line_height, line_height)
        if break_words and measure(word) > width_at((len(lines) + 1) * line_height, line_height):
            line = [*line, *([space] if line and space else [])]
            for letter in (Span(character, part.style) for part in word for character in part.text):
                if line and measure([*line, letter]) > width_at(len(lines) * line_height, line_height):
                    lines.append(_set(line, fonts, len(lines) * line_height))
                    line = []
                line.append(letter)
            continue
        if line and width > room:
            lines.append(_set(line, fonts, len(lines) * line_height))
            candidate = list(word)
            width = measure(candidate)
            room = width_at(len(lines) * line_height, line_height)
        line = candidate
        fits = fits and width <= room
    if line:
        lines.append(_set(line, fonts, len(lines) * line_height))
    return Paragraph(tuple(lines), line_height, fits)


def _words(spans: Iterable[Span]) -> list[tuple[Span | None, list[Span]]]:
    """Every word with the space before it. A word can change its style, as in "Circuit:"."""
    words: list[tuple[Span | None, list[Span]]] = []
    space = None
    attached = False
    for span in spans:
        for part in re.split(r"( +)", span.text):
            if part.isspace():
                space, attached = Span(" ", span.style), False
            elif part:
                if attached:
                    words[-1][1].append(Span(part, span.style))
                else:
                    words.append((space, [Span(part, span.style)]))
                    space, attached = None, True
    return words


def _set(line: Sequence[Span], fonts: dict[Style, Font], top: int) -> Line:
    # neighbors of one style are measured and drawn together
    pieces = []
    x = 0
    for span in _joined(line):
        pieces.append(Piece(span.text, span.style, x))
        x += fonts[span.style].size(span.text)[0]
    return Line(tuple(pieces), top, x)


def _joined(spans: Iterable[Span]) -> list[Span]:
    """Neighbors of one style as one span."""
    joined: list[Span] = []
    for span in spans:
        if joined and joined[-1].style is span.style:
            joined[-1] = Span(joined[-1].text + span.text, span.style)
        else:
            joined.append(span)
    return joined
