"""Cards as images, from their artwork, frame and data, made for the size they are shown at.

All measures are those of the frames, which are 750 pixels wide, and are scaled from there.
"""

import functools
import json
import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import pygame

from clash.cards import Card, CardType
from clash.client import assets, style, typesetting
from clash.client.style import Typeface

FOCAL_POINTS_FILE = Path(__file__).parent / "focal_points.json"

FRAME_WIDTH = 750
ASPECT = 1.4
# where the artwork shows through, slightly larger so that no gap is left at the edge of the frame
FULL_ART = (74, 152, 602, 442)
COMPACT_ART = (74, 78, 602, 900)
COST = (113, 107)
NAME = (230, 76, 338, 60)
TYPE_LINE = (96, 610, 558, 52)
# of its capitals, a little below the middle of the band: a highlight along its top makes that look higher. Judged by
# eye, it looks centered at the first on the inspected card, up to 427 pixels wide, and at the second on an enlarged
# card, from 540 pixels wide; in between it moves from one to the other
TYPE_MIDDLE = {427: 639.0, 540: 636.0}
# inside the dark panel behind the rules (x 84 to 664, y 682 to 967), with a margin
RULES_BOX = (104, 698, 540, 253)
RULES_MARGIN = (20, 16)
# with the bevel around it, whose slanted left edge is never left of x 444
POWER_PLATE = (444, 906, 254, 106)
# the middle of the plate with the power, between its bright borders, which the eye goes by
COMPACT_PLATE = (375, 965)
# on full cards a little lower: the eye goes by the dark inside of the plate, whose bevel is thicker at the top
POWER_MIDDLE = 968
SAFEGUARD_SOCKET = (375, 525)

NAME_SIZES = range(46, 18, -1)
# between the words of a name, by the height of the font: about a third of its size
NAME_WORD_GAP = 0.28
RULES_SIZES = range(42, 17, -1)
# from one line of rules to the next, by the size of the font; the font's own spacing is wider than a card has room for
RULES_LEADING = 1.3

_sources = assets.ImageCache(max_bytes=96 * 1024 * 1024)
_frames = assets.ImageCache(max_bytes=96 * 1024 * 1024)


class Face(StrEnum):
    # everything that is printed on the card
    FULL = "full"
    # artwork, cost, element and power
    COMPACT = "compact"
    # small, with the element first
    MANA = "mana"


@dataclass(frozen=True)
class Rules:
    lines: tuple[typesetting.Line, ...]
    line_height: int
    # of the font, in pixels
    size: int
    left: int
    top: int

    def line_rects(self) -> Iterator[pygame.Rect]:
        for line in self.lines:
            yield pygame.Rect(self.left, self.top + line.top, line.width, self.line_height)


@functools.cache
def focal_points() -> Mapping[str, tuple[float, float]]:
    """By slug. What has to stay visible when an artwork is cropped; the middle if it isn't listed."""
    points = json.loads(FOCAL_POINTS_FILE.read_text(encoding="utf-8"))
    return {slug: (x, y) for slug, (x, y) in points.items()}


def crop(image: tuple[int, int], window: tuple[int, int], focus: tuple[float, float]) -> pygame.Rect:
    """The part of the image that fills the window, with the focus as close to its middle as possible."""
    scale = min(image[0] / window[0], image[1] / window[1])
    width, height = round(window[0] * scale), round(window[1] * scale)
    left = max(0, min(image[0] - width, round(focus[0] * image[0] - width / 2)))
    top = max(0, min(image[1] - height, round(focus[1] * image[1] - height / 2)))
    return pygame.Rect(left, top, width, height)


# where things are, at a width


def name_box(width: int) -> pygame.Rect:
    return _scaled(NAME, width)


def power_plate(width: int) -> pygame.Rect:
    return _scaled(POWER_PLATE, width)


def rules_box(width: int) -> pygame.Rect:
    return _scaled(RULES_BOX, width)


def _scaled(measures: tuple[int, ...], width: int) -> pygame.Rect:
    k = width / FRAME_WIDTH
    left, top, box_width, box_height = measures
    return pygame.Rect(round(left * k), round(top * k), round(box_width * k), round(box_height * k))


def _point(measures: tuple[int, int], width: int) -> tuple[int, int]:
    return round(measures[0] * width / FRAME_WIDTH), round(measures[1] * width / FRAME_WIDTH)


def _exact_point(measures: tuple[int, int], width: int) -> tuple[float, float]:
    """Unrounded, for text that is placed by its letters and rounded only once."""
    return measures[0] * width / FRAME_WIDTH, measures[1] * width / FRAME_WIDTH


def _pixels(size: float, width: int) -> int:
    return max(1, round(size * width / FRAME_WIDTH))


# text


def fit_name(name: str, width: int) -> tuple[pygame.Font, str]:
    room = name_box(width).width
    for size in NAME_SIZES:
        font = style.font(Typeface.DISPLAY, _pixels(size, width))
        if _name_width(font, name) <= room:
            return font, name
    while name and _name_width(font, f"{name}…") > room:
        name = name[:-1]
    return font, f"{name}…"


def draw_name(font: pygame.Font, name: str) -> pygame.Surface:
    """Word by word, because the font's own space is so narrow that some names read as one word."""
    image = pygame.Surface((_name_width(font, name), font.get_height()), pygame.SRCALPHA)
    x = 0
    for word in name.split(" "):
        # pygame refuses to draw what is narrower than a pixel
        if font.size(word)[0]:
            image.blit(font.render(word, True, style.TEXT), (x, 0))
        x += font.size(word)[0] + _word_gap(font)
    return image


def _name_width(font: pygame.Font, name: str) -> int:
    words = name.split(" ")
    return sum(font.size(word)[0] for word in words) + _word_gap(font) * (len(words) - 1)


def _word_gap(font: pygame.Font) -> int:
    return round(font.get_height() * NAME_WORD_GAP)


def lay_out_rules(card: Card, width: int) -> Rules:
    """As large as fits into the box, keeping the margin of the box from the plate with the power too."""
    box = rules_box(width)
    plate = power_plate(width) if card.power else None
    if plate:
        margin_x, margin_y = _point(RULES_MARGIN, width)
        plate = pygame.Rect(
            plate.left - margin_x, plate.top - margin_y, plate.width + margin_x, plate.height + margin_y
        )
    spans = typesetting.without_reminders(typesetting.parse(card.text))

    def room(top: int, height: int) -> int:
        line = pygame.Rect(box.left, box.top + top, box.width, height)
        return plate.left - box.left if plate and line.colliderect(plate) else box.width

    for size in RULES_SIZES:
        pixels = _pixels(size, width)
        paragraph = typesetting.wrap(
            spans,
            lambda text_style: _rules_font(text_style, pixels),  # noqa: B023 (called at once)
            room,
            round(pixels * RULES_LEADING),
        )
        if paragraph.fits_width and paragraph.height <= box.height:
            break
    return Rules(paragraph.lines, paragraph.line_height, pixels, box.left, box.top)


def _rules_font(text_style: typesetting.Style, pixels: int) -> pygame.Font:
    bold = text_style is typesetting.Style.KEYWORD
    return style.font(Typeface.BODY_BOLD if bold else Typeface.BODY, pixels)


RULES_COLORS = {
    typesetting.Style.PLAIN: style.TEXT,
    typesetting.Style.KEYWORD: style.KEYWORD,
    typesetting.Style.REMINDER: style.SOFT_TEXT,
}


# images


def render(
    card: Card,
    face: Face,
    width: int,
    focus: tuple[float, float] | None = None,
    power: int | None = None,
    cost: int | None = None,
) -> pygame.Surface:
    """The focus is what the artwork is cropped around, instead of the card's focal point. A creature that has more or
    less power than is printed shows its power in green or red."""
    image = _blank(width)
    element = card.element.lower()
    full = face is Face.FULL
    window = _scaled(FULL_ART if full else COMPACT_ART, width)
    _draw_art(image, card.slug, window, focus or focal_points().get(card.slug, (0.5, 0.5)))
    frame = card.type if full else "compact"
    image.blit(_frame(f"{frame}_{element}", width), (0, 0))
    cost = card.cost if cost is None else cost
    size = _pixels(96 if full else 112, width)
    lowered = [style.GOOD] if cost < card.cost else []
    _centered(image, str(cost), Typeface.DISPLAY_HEAVY, size, _point(COST, width), *lowered)

    if full:
        _draw_printing(image, card, width, power)
        return image
    if face is Face.MANA:
        # power means nothing there
        _draw_element(image, element, window, round(width * 0.62))
        return image
    if card.power:
        shown, color = _power_shown(card, power)
        _centered(
            image, shown, Typeface.DISPLAY, _pixels(74, width), _exact_point(COMPACT_PLATE, width), color, ink=True
        )
    elif card.type is CardType.SPELL:
        size = _pixels(62, width)
        _centered(image, "SPELL", Typeface.DISPLAY, size, _exact_point(COMPACT_PLATE, width), style.SOFT_TEXT, ink=True)
    return image


def render_back(width: int) -> pygame.Surface:
    image = _blank(width)
    image.blit(_frame("card_back", width), (0, 0))
    return image


def render_safeguard(width: int, number: int) -> pygame.Surface:
    image = _blank(width)
    image.blit(_frame("safeguard_back", width), (0, 0))
    size = _pixels(168 if number < 10 else 128, width)
    _centered(image, str(number), Typeface.DISPLAY, size, _point(SAFEGUARD_SOCKET, width), "#9aeaff")
    return image


def _blank(width: int) -> pygame.Surface:
    return pygame.Surface((width, round(width * ASPECT)), pygame.SRCALPHA)


def _frame(name: str, width: int) -> pygame.Surface:
    size = width, round(width * ASPECT)

    def scale() -> pygame.Surface:
        source = _sources.get(name, lambda: assets.load_image(f"frames/{name}.png"))
        return pygame.transform.smoothscale(source, size)

    return _frames.get((name, size), scale)


def _draw_art(image: pygame.Surface, slug: str, window: pygame.Rect, focus: tuple[float, float]) -> None:
    if not window.width or not window.height:
        return
    art = _sources.get(("art", slug), lambda: pygame.image.load(assets.card_art(slug)))
    part = art.subsurface(crop(art.get_size(), window.size, focus))
    # smoothscale needs 24 or 32 bits, which every artwork has
    image.blit(pygame.transform.smoothscale(part, window.size), window)


def _draw_element(image: pygame.Surface, element: str, window: pygame.Rect, side: int) -> None:
    name = f"icons/element_{element}_color.png"
    emblem = pygame.transform.smoothscale(_sources.get(name, lambda: assets.load_image(name)), (side, side))
    image.blit(emblem, emblem.get_rect(center=window.center))


def _draw_printing(image: pygame.Surface, card: Card, width: int, power: int | None) -> None:
    font, name = fit_name(card.name, width)
    title = draw_name(font, name)
    image.blit(title, title.get_rect(center=name_box(width).center))

    kind = f"{card.element} Creature · {card.race}" if card.race else f"{card.element} Spell"
    box = _scaled(TYPE_LINE, width)
    size = _pixels(34, width)
    while size > 1 and style.font(Typeface.BODY_BOLD, size).size(kind)[0] > box.width:
        size -= 1
    font = style.font(Typeface.BODY_BOLD, size)
    capital = font.render("H", True, "white").get_bounding_rect()
    printed = font.render(kind, True, style.SOFT_TEXT)
    # by the capitals, so that descenders don't lift the line
    top = math.floor(_type_middle(width) * width / FRAME_WIDTH - (capital.top + capital.bottom) / 2 + 0.5)
    image.blit(printed, (box.centerx - printed.get_width() // 2, top))

    rules = lay_out_rules(card, width)
    for line in rules.lines:
        for piece in line.pieces:
            font = _rules_font(piece.style, rules.size)
            # pygame refuses to draw what is narrower than a pixel, which a space is at tiny sizes
            if font.size(piece.text)[0]:
                text = font.render(piece.text, True, RULES_COLORS[piece.style])
                image.blit(text, (rules.left + piece.x, rules.top + line.top))

    if card.power:
        center = _exact_point((593, POWER_MIDDLE), width)
        shown, color = _power_shown(card, power)
        _centered(image, shown, Typeface.DISPLAY, _pixels(58, width), center, color, ink=True)


def _power_shown(card: Card, power: int | None) -> tuple[str, str]:
    """The text of the power and its color: the printed one as it is, a changed one in green or red."""
    if power is None or power == card.power:
        return str(card.power), style.TEXT
    return str(power), style.GOOD if power > card.power else style.DANGER


def _type_middle(width: int) -> float:
    """On the frame, for a card this many pixels wide."""
    (small, at_small), (large, at_large) = TYPE_MIDDLE.items()
    share = min(1.0, max(0.0, (width - small) / (large - small)))
    return at_small + (at_large - at_small) * share


def _centered(
    image: pygame.Surface,
    text: str,
    typeface: Typeface,
    pixels: int,
    center: tuple[float, float],
    color: str = style.TEXT,
    ink: bool = False,
) -> None:
    """By default the font's line is centered, which leaves room for descenders. `ink` centers the letters
    themselves, for a panel that capitals and digits should fill evenly."""
    rendered = style.font(typeface, pixels).render(text, True, color)
    if ink:
        letters = rendered.get_bounding_rect()
        left = round(center[0] - letters.width / 2) - letters.left
        top = round(center[1] - letters.height / 2) - letters.top
        image.blit(rendered, (left, top))
    else:
        image.blit(rendered, rendered.get_rect(center=(round(center[0]), round(center[1]))))
