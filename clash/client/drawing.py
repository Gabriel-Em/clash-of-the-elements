"""Fonts, card images and shapes for everything that is drawn without widgets."""

import functools
from pathlib import Path

import pygame
import pygame_gui

from clash.cards import load_cards
from clash.client import card_faces
from clash.client.assets import ImageCache

FONTS_DIR = Path(pygame_gui.__file__).parent / "data"
# cards are scaled to many sizes while they move
_scaled_cards = ImageCache(max_bytes=128 * 1024 * 1024)


@functools.cache
def font(size: int, bold: bool = False) -> pygame.Font:
    """The same typeface that the widgets use."""
    return pygame.Font(FONTS_DIR / f"NotoSans-{'Bold' if bold else 'Regular'}.ttf", size)


_cards = functools.cache(load_cards)


def card_image(card_id: int | None, size: tuple[int, int]) -> pygame.Surface:
    """Without an id, the back of a card."""

    def make() -> pygame.Surface:
        if card_id is None:
            image = card_faces.render_back(size[0])
        else:
            image = card_faces.render(_cards()[card_id], card_faces.Face.FULL, size[0])
        return image if image.get_size() == size else pygame.transform.smoothscale(image, size)

    return _scaled_cards.get((card_id, size), make)


def draw_text(
    surface: pygame.Surface,
    text: str,
    position: tuple[int, int],
    size: int,
    color: pygame.typing.ColorLike,
    bold: bool = False,
    anchor: str = "midleft",
) -> pygame.Rect:
    """The anchor is the point of the text that lies at the position, for example "center"."""
    image = font(size, bold).render(text, True, color)
    return surface.blit(image, image.get_rect(**{anchor: position}))


@functools.lru_cache(maxsize=64)
def _panel(size: tuple[int, int]) -> pygame.Surface:
    panel = pygame.Surface(size, pygame.SRCALPHA)
    pygame.draw.rect(panel, "#141c2ee8", panel.get_rect(), border_radius=10)
    pygame.draw.rect(panel, "#2c3a57", panel.get_rect(), width=1, border_radius=10)
    return panel


def draw_panel(surface: pygame.Surface, rect: pygame.Rect) -> None:
    """Looks like the panels of the widgets."""
    surface.blit(_panel(rect.size), rect)
