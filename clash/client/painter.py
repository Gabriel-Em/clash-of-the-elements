"""Draws in the units of the design at the pixels of the window, so that everything is sharp at every size."""

import functools
import math
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any

import pygame

from clash.cards import Card
from clash.client import assets, card_faces, style, typesetting
from clash.client.card_faces import Face
from clash.client.display import Display, cover, fit
from clash.client.style import Typeface

TEXTURE_BYTES = 256 * 1024 * 1024
# how much of each end of an image of the UI kit is ornament, across and down, in its pixels
ORNAMENTS = {"banner_3slice": (150, 78), "panel_9slice": (64, 64), "tooltip_9slice": (28, 28)}
BUTTON_ORNAMENT = (34, 32)
PANEL_BORDER = 30
# the halo around a card is soft, so a fraction of the pixels is enough
HALO_DETAIL = 4
# how many times the blurred glow of a disc is added to itself
GLOW_BOOST = 2

type Color = pygame.typing.ColorLike
type Point = tuple[float, float]

# how finely a streak is made from side to side, and how much of its length each of its ends takes to fade
STREAK_COLUMNS = 128
STREAK_FADE = 0.2
# what the image of the avatar frame leaves clear around its ring, for each unit of the ring's width
FRAME_MARGIN = 8 / 496


class TextureCache:
    """Keeps the textures that were used last, up to a number of bytes."""

    def __init__(self, max_bytes: int):
        self._max_bytes = max_bytes
        self._kept: OrderedDict[Hashable, tuple[Any, int]] = OrderedDict()
        self.bytes_used = 0

    def get(self, key: Hashable, make: Callable[[], tuple[Any, int]]) -> Any:
        """`make` returns a texture and its size in bytes."""
        if key in self._kept:
            self._kept.move_to_end(key)
            return self._kept[key][0]
        texture, size = make()
        self._kept[key] = texture, size
        self.bytes_used += size
        while self.bytes_used > self._max_bytes and len(self._kept) > 1:
            _, (_, removed) = self._kept.popitem(last=False)
            self.bytes_used -= removed
        return texture


class Painter:
    def __init__(self, display: Display, max_bytes: int = TEXTURE_BYTES):
        self._display = display
        self.textures = TextureCache(max_bytes)
        # what was written in this frame, for tests and for whatever reads the screen
        self.texts: list[str] = []
        self._set_size(style.DESIGN_SIZE)

    def begin(self) -> None:
        self._set_size(self._display.size)
        self.texts = []
        self._display.clear()

    def _set_size(self, size: tuple[int, int]) -> None:
        self._window = size
        self._area = fit(style.DESIGN_SIZE, size)
        self.scale = self._area.width / style.DESIGN_SIZE[0]

    def pixels(self, length: float) -> int:
        return max(1, round(length * self.scale))

    def _to_window(self, point: Point) -> Point:
        return self._area.left + point[0] * self.scale, self._area.top + point[1] * self.scale

    def _texture(self, key: Hashable, make: Callable[[], pygame.Surface], additive: bool = False) -> Any:
        def create() -> tuple[Any, int]:
            surface = make()
            return self._display.texture(surface, additive), surface.get_width() * surface.get_height() * 4

        return self.textures.get((key, additive), create)

    def _draw(
        self,
        texture: Any,
        rect: pygame.Rect,
        angle: float = 0.0,
        opacity: float = 1.0,
        color: Color = "white",
    ) -> None:
        size = rect.width * self.scale, rect.height * self.scale
        center = rect.left + rect.width / 2, rect.top + rect.height / 2
        self._display.draw(texture, self._to_window(center), size, angle, opacity, color)

    # shapes and images

    def background(self, name: str, middle: float = 0.5) -> None:
        """Fills the whole window, also beside the design. What is this far down the image, as a fraction, stays as
        far down the design in windows of every shape."""
        path = f"backgrounds/{name}.jpg"
        area = cover(_size(path), self._window, middle)
        texture = self._texture((name, area.size), lambda: pygame.transform.smoothscale(_source(path), area.size))
        self._display.draw(texture, area.center, area.size)

    def shade(self, opacity: float) -> None:
        self._display.fill(pygame.Rect((0, 0), self._window), style.SHADE, opacity)

    def fill(self, rect: pygame.Rect, color: Color, opacity: float = 1.0) -> None:
        left, top = self._to_window(rect.topleft)
        area = pygame.Rect(round(left), round(top), self.pixels(rect.width), self.pixels(rect.height))
        self._display.fill(area, color, opacity)

    def image(
        self,
        name: str,
        rect: pygame.Rect,
        angle: float = 0.0,
        opacity: float = 1.0,
        color: Color = "white",
    ) -> None:
        """An asset, scaled for exactly the pixels it is shown at."""
        size = self.pixels(rect.width), self.pixels(rect.height)
        texture = self._texture((name, size), lambda: pygame.transform.smoothscale(_source(name), size))
        self._draw(texture, rect, angle, opacity, color)

    def light(
        self, name: str, center: Point, size: Point, angle: float = 0.0, opacity: float = 1.0, color: Color = "white"
    ) -> None:
        """One of the effects, which are light on black and are added to what is below."""
        texture = self._texture(name, lambda: _source(f"vfx/vfx_{name}.png"), additive=True)
        rect = pygame.Rect(0, 0, round(size[0]), round(size[1]))
        rect.center = round(center[0]), round(center[1])
        self._draw(texture, rect, angle, opacity, color)

    def avatar_frame(self, rect: pygame.Rect) -> None:
        """The frame of an avatar, with its ring reaching to the edges of the rect."""
        margin = round(rect.width * FRAME_MARGIN)
        self.image("ui/avatar_frame.png", rect.inflate(2 * margin, 2 * margin))

    def portrait(self, avatar: str, rect: pygame.Rect) -> None:
        side = self.pixels(rect.width)
        self._draw(self._texture(("portrait", avatar, side), lambda: _portrait(avatar, side)), rect)

    def disc(
        self,
        center: Point,
        radius: float,
        color: Color,
        fill: float = 0.0,
        ring: float = 0.0,
        light: float = 0.0,
        reach: float = 20,
        fill_color: Color = style.SHADE,
    ) -> None:
        """A disc. Each of the three is how strong it is: the inside, in `fill_color`; a ring along its edge; and a glow
        around the edge that leaves the inside as it is."""
        pixels, soft = self.pixels(radius), self.pixels(reach)
        reach_in_units = soft / self.scale
        area = pygame.Rect(0, 0, round(2 * (radius + reach_in_units)), round(2 * (radius + reach_in_units)))
        area.center = round(center[0]), round(center[1])
        for kind, strength, tint in (("fill", fill, fill_color), ("ring", ring, color)):
            if strength:
                texture = self._texture((kind, pixels, soft), lambda: _disc_image(pixels, soft, kind))  # noqa: B023 (called at once)
                self._draw(texture, area, opacity=strength, color=tint)
        if light:
            glow = self._texture(("glow", pixels, soft), lambda: _disc_image(pixels, soft, "glow"), True)
            self._draw(glow, area, opacity=light, color=color)

    def streak(self, center: Point, size: Point, color: Color, opacity: float = 1.0, additive: bool = True) -> None:
        """A band of light, brightest along its middle and fading out above, below and towards its ends. Without
        `additive`, it covers what is below, as a shadow does."""
        height = max(2, self.pixels(size[1]))
        texture = self._texture(("streak", height), lambda: _streak(height), additive)
        rect = pygame.Rect(0, 0, round(size[0]), round(size[1]))
        rect.center = round(center[0]), round(center[1])
        self._draw(texture, rect, 0.0, opacity, color)

    def halo(
        self,
        center: Point,
        size: Point,
        color: Color,
        reach: int,
        angle: float = 0.0,
        strength: float = 1.0,
        hollow: bool = False,
    ) -> None:
        """Light around a rectangle. A hollow halo leaves the rectangle itself dark, for what doesn't cover it."""
        inner = max(1, round(size[0] / HALO_DETAIL)), max(1, round(size[1] / HALO_DETAIL))
        soft = max(1, round(reach / HALO_DETAIL))
        texture = self._texture(("halo", inner, soft, hollow), lambda: _halo(inner, soft, hollow), additive=True)
        rect = pygame.Rect(0, 0, round(size[0] + 2 * reach), round(size[1] + 2 * reach))
        rect.center = round(center[0]), round(center[1])
        self._draw(texture, rect, angle, strength, color)

    def shadow(self, center: Point, size: Point, reach: int, angle: float = 0.0, strength: float = 1.0) -> None:
        """A soft dark patch the shape of a rectangle, as a card casts on the board when it is lifted off it: it darkens
        what is below instead of adding light to it."""
        inner = max(1, round(size[0] / HALO_DETAIL)), max(1, round(size[1] / HALO_DETAIL))
        soft = max(1, round(reach / HALO_DETAIL))
        texture = self._texture(("halo", inner, soft, False), lambda: _halo(inner, soft, False))
        rect = pygame.Rect(0, 0, round(size[0] + 2 * reach), round(size[1] + 2 * reach))
        rect.center = round(center[0]), round(center[1])
        self._draw(texture, rect, angle, strength, style.SHADE)

    def nine_slice(
        self, name: str, rect: pygame.Rect, border: int, opacity: float = 1.0, color: Color = "white"
    ) -> None:
        """An image of the UI kit whose corners keep their shape. `border` is how large they are on the screen."""
        self._draw(self._sliced(name, rect, border), rect, 0.0, opacity, color)

    def panel(self, rect: pygame.Rect, opacity: float = 0.88) -> None:
        self.nine_slice("panel_9slice", rect, PANEL_BORDER, opacity)

    def prepare_panel(self, rect: pygame.Rect) -> None:
        self._sliced("panel_9slice", rect, PANEL_BORDER)

    def _sliced(self, name: str, rect: pygame.Rect, border: int) -> Any:
        size = self.pixels(rect.width), self.pixels(rect.height)
        corner = ORNAMENTS.get(name, BUTTON_ORNAMENT)
        down = min(self.pixels(border), size[1] // 2)
        edge = min(down * corner[0] // corner[1], size[0] // 2), down

        def make() -> pygame.Surface:
            return nine_slice(_source(f"ui/{name}.png"), size, corner, edge)

        return self._texture((name, size, edge), make)

    # cards

    def card(
        self,
        card: Card | None,
        face: Face,
        center: Point,
        size: Point,
        angle: float = 0.0,
        opacity: float = 1.0,
        color: Color = "white",
        made_for: float | None = None,
        power: int | None = None,
        cost: int | None = None,
    ) -> None:
        """Without a card, its back. A moving card keeps the image that was made for one width. A creature that has more
        or less power than is printed shows it."""
        turns = _quarter_turns(angle)
        texture = self._card_texture(card, face, self.pixels(made_for or size[0]), power, turns, cost)
        if made_for is None:
            size = self._native(size)
        if turns:
            size, angle = _turned(size, turns), 0.0
        self._draw_centered(texture, center, size, angle, opacity, color)

    def prepare_card(self, card: Card | None, face: Face, width: float) -> None:
        """Makes the image now, so that the frame in which the card appears doesn't have to."""
        self._card_texture(card, face, self.pixels(width))

    def _card_texture(
        self,
        card: Card | None,
        face: Face,
        width: int,
        power: int | None = None,
        turns: int = 0,
        cost: int | None = None,
    ) -> Any:
        """Of the card as it lies, or turned clockwise by quarters, which is made by turning the image: a card that
        the graphics card rotates lies on half a pixel whenever its width and height in pixels differ by an odd
        number, which blurs it."""
        if card is None:
            return self._texture(("back", width, turns), lambda: _turned_image(card_faces.render_back(width), turns))
        printed = card.slug, card.name, card.cost, card.power, card.text
        # the printed power is the same image as no power at all
        power = None if power == card.power else power
        cost = None if cost == card.cost else cost
        return self._texture(
            (printed, face, width, power, turns, cost),
            lambda: _turned_image(card_faces.render(card, face, width, power=power, cost=cost), turns),
        )

    def safeguard(
        self,
        number: int,
        center: Point,
        size: Point,
        angle: float = 0.0,
        color: Color = "white",
        made_for: float | None = None,
        opacity: float = 1.0,
    ) -> None:
        width = self.pixels(made_for or size[0])
        turns = _quarter_turns(angle)
        texture = self._texture(
            ("safeguard", number, width, turns),
            lambda: _turned_image(card_faces.render_safeguard(width, number), turns),
        )
        if made_for is None:
            size = self._native(size)
        if turns:
            size, angle = _turned(size, turns), 0.0
        self._draw_centered(texture, center, size, angle, 1.0, color)

    def _native(self, size: Point) -> Point:
        """The size of a card in the pixels of its image. Rounding its width and its height separately from the
        window's scale can make the height one pixel more than the image's, which stretches it and softens it."""
        width = self.pixels(size[0])
        height = round(width * card_faces.ASPECT)
        if abs(size[1] * self.scale - height) < 2:
            return width / self.scale, height / self.scale
        return size

    def _draw_centered(
        self, texture: Any, center: Point, size: Point, angle: float, opacity: float, color: Color
    ) -> None:
        scaled = size[0] * self.scale, size[1] * self.scale
        self._display.draw(texture, self._to_window(center), scaled, angle, opacity, color)

    # text

    def text(
        self,
        text: str,
        position: Point,
        size: float,
        color: Color = style.TEXT,
        typeface: Typeface = Typeface.BODY,
        anchor: str = "midleft",
        max_width: int | None = None,
        opacity: float = 1.0,
    ) -> pygame.Rect:
        """The anchor is the point of the text that lies at the position. Text that is too wide is cut off."""
        if not text:
            return pygame.Rect(round(position[0]), round(position[1]), 0, 0)
        self.texts.append(text)
        font = style.font(typeface, self.pixels(size))
        shown = _cut(text, font, self.pixels(max_width)) if max_width else text
        width, height = font.size(shown)
        texture = self._texture(("text", shown, typeface, self.pixels(size)), lambda: font.render(shown, True, "white"))
        rect = pygame.Rect(0, 0, round(width / self.scale), round(height / self.scale))
        setattr(rect, anchor, (round(position[0]), round(position[1])))
        # at the size it was written in and on whole pixels, as stretching it to whole units of the design would make
        # each letter that is added squeeze or widen the rest
        x, y = self._to_window(position)
        drawn = pygame.Rect(0, 0, width, height)
        setattr(drawn, anchor, (round(x), round(y)))
        self._display.draw(
            texture, (drawn.left + width / 2, drawn.top + height / 2), (width, height), 0.0, opacity, color
        )
        return rect

    def number(self, text: str, center: Point, size: float, color: Color, typeface: Typeface) -> None:
        """In the middle by its ink, as the line of a font has room below for descenders, which digits don't have.
        Where that falls between two pixels it is the lower one, as higher looks off."""
        self.texts.append(text)
        pixels = self.pixels(size)
        font = style.font(typeface, pixels)
        texture = self._texture(("text", text, typeface, pixels), lambda: font.render(text, True, "white"))
        width, height = font.size(text)
        ink = _ink(text, typeface, pixels)
        x, y = self._to_window(center)
        left = math.floor(x - (ink.left + ink.right) / 2 + 0.5)
        top = math.ceil(y - (ink.top + ink.bottom) / 2)
        self._display.draw(texture, (left + width // 2, top + height // 2), (width, height), 0.0, 1.0, color)

    def paragraph_height(self, text: str, width: float, size: float) -> float:
        """How high the text is when it is wrapped to the width at this size."""
        font = style.font(Typeface.BODY, self.pixels(size))
        wrapped = typesetting.wrap(
            [typesetting.Span(text)], lambda _: font, lambda top, line_height: self.pixels(width)
        )
        return len(wrapped.lines) * wrapped.line_height / self.scale

    def paragraph(
        self,
        text: str,
        rect: pygame.Rect,
        size: float,
        color: Color = style.TEXT,
        smallest: float = 14,
        centered: bool = False,
    ) -> None:
        """Wrapped, and as much smaller as it has to be to fit."""
        if not text:
            return
        self.texts.append(text)
        spans = [typesetting.Span(text)]
        width, height = self.pixels(rect.width), self.pixels(rect.height)
        while True:
            font = style.font(Typeface.BODY, self.pixels(size))
            wrapped = typesetting.wrap(spans, lambda _: font, lambda top, line_height: width)  # noqa: B023 (called at once)
            if (wrapped.fits_width and wrapped.height <= height) or size <= smallest:
                break
            size -= 1

        line_height = wrapped.line_height / self.scale
        top = rect.centery - len(wrapped.lines) * line_height / 2 if centered else rect.top
        for index, line in enumerate(wrapped.lines):
            words = "".join(piece.text for piece in line.pieces)
            key = "text", words, Typeface.BODY, self.pixels(size)
            texture = self._texture(key, lambda: font.render(words, True, "white"))  # noqa: B023 (called at once)
            area = pygame.Rect(rect.left, 0, round(line.width / self.scale), round(line_height))
            area.top = round(top + index * line_height)
            if centered:
                area.centerx = rect.centerx
            self._draw(texture, area, color=color)


def nine_slice(
    source: pygame.Surface, size: tuple[int, int], corner: tuple[int, int], edge: tuple[int, int]
) -> pygame.Surface:
    """Corners of the source become edges of the result, the rest is stretched along its direction."""
    width, height = source.get_size()
    result = pygame.Surface(size, pygame.SRCALPHA)
    source_x = (0, corner[0], width - corner[0], width)
    source_y = (0, corner[1], height - corner[1], height)
    target_x = (0, edge[0], size[0] - edge[0], size[0])
    target_y = (0, edge[1], size[1] - edge[1], size[1])
    for column in range(3):
        for row in range(3):
            area = pygame.Rect(
                target_x[column],
                target_y[row],
                target_x[column + 1] - target_x[column],
                target_y[row + 1] - target_y[row],
            )
            if not area.width or not area.height:
                continue
            part = pygame.Rect(
                source_x[column],
                source_y[row],
                source_x[column + 1] - source_x[column],
                source_y[row + 1] - source_y[row],
            )
            result.blit(pygame.transform.smoothscale(source.subsurface(part), area.size), area)
    return result


@functools.lru_cache(maxsize=128)
def _quarter_turns(angle: float) -> int:
    """How many quarters clockwise an angle is, if it is a whole number of them, and 0 if it isn't a turn at all."""
    return round(angle / 90) % 4 if angle % 90 == 0 else 0


def _turned(size: Point, turns: int) -> tuple[float, float]:
    return (size[1], size[0]) if turns % 2 else (size[0], size[1])


def _turned_image(image: pygame.Surface, turns: int) -> pygame.Surface:
    return pygame.transform.rotate(image, -90 * turns) if turns else image


def _source(name: str) -> pygame.Surface:
    return assets.load_image(name)


@functools.cache
def _size(name: str) -> tuple[int, int]:
    """Of an image, which is wanted in every frame without the image itself."""
    return _source(name).get_size()


def _portrait(avatar: str, side: int) -> pygame.Surface:
    portrait = pygame.Surface((side, side), pygame.SRCALPHA)
    portrait.blit(pygame.transform.smoothscale(_source(f"avatars/{avatar}.jpg"), (side, side)), (0, 0))
    mask = pygame.Surface((side, side), pygame.SRCALPHA)
    pygame.draw.aacircle(mask, "white", (side // 2, side // 2), max(1, side // 2 - 1))
    portrait.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return portrait


def _halo(inner: tuple[int, int], soft: int, hollow: bool) -> pygame.Surface:
    halo = pygame.Surface((inner[0] + 2 * soft, inner[1] + 2 * soft), pygame.SRCALPHA)
    halo.fill((255, 255, 255, 0))
    pygame.draw.rect(halo, "white", (soft, soft, *inner), border_radius=3)
    halo = pygame.transform.gaussian_blur(halo, max(1, soft // 2))
    if hollow:
        # the blur spreads light inwards too, which the inside must not show
        pygame.draw.rect(halo, (255, 255, 255, 0), (soft, soft, *inner), border_radius=3)
    return halo


def _streak(height: int) -> pygame.Surface:
    """Drawn wider than it is made, which keeps it smooth, as it only changes slowly from side to side."""
    streak = pygame.Surface((STREAK_COLUMNS, height), pygame.SRCALPHA)
    for x in range(STREAK_COLUMNS):
        along = min(1.0, min(x, STREAK_COLUMNS - 1 - x) / (STREAK_COLUMNS * STREAK_FADE))
        for y in range(height):
            across = math.exp(-(((y + 0.5 - height / 2) / (height / 5)) ** 2))
            streak.set_at((x, y), (255, 255, 255, round(255 * along * across)))
    return streak


def _disc_image(radius: int, soft: int, kind: str) -> pygame.Surface:
    """A disc with `soft` pixels around it: all of it (`fill`), its edge (`ring`), or a glow around its edge that
    leaves its inside clear (`glow`)."""
    side = 2 * (radius + soft)
    image = pygame.Surface((side, side), pygame.SRCALPHA)
    middle = side // 2, side // 2
    if kind == "ring":
        pygame.draw.circle(image, "white", middle, radius, width=max(2, radius // 50))
    else:
        pygame.draw.circle(image, "white", middle, radius)
    if kind == "glow":
        image = pygame.transform.gaussian_blur(image, max(1, soft // 2))
        # a blur is faint where it begins to fade; adding it to itself makes the light strong at the edge and still soft
        for _ in range(GLOW_BOOST):
            image.blit(image, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)
        # the blur spreads light inwards too, which the inside must not show
        pygame.draw.circle(image, (255, 255, 255, 0), middle, radius)
    return image


@functools.lru_cache(maxsize=512)
def _ink(text: str, typeface: Typeface, pixels: int) -> pygame.Rect:
    return style.font(typeface, pixels).render(text, True, "white").get_bounding_rect()


def _cut(text: str, font: pygame.Font, width: int) -> str:
    if font.size(text)[0] <= width:
        return text
    while text and font.size(f"{text}…")[0] > width:
        text = text[:-1]
    return f"{text}…"
