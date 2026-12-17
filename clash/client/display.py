"""The window and the graphics card.

This is the only module that uses pygame's SDL renderer, whose API is experimental: the version of pygame-ce is pinned
because of it, and nothing else may depend on how it looks.
"""

import os
import weakref
from collections.abc import Sequence

import pygame
from pygame._sdl2 import video

# as little as the game can still be used at
MINIMUM_WINDOW = (960, 540)

type Point = Sequence[float]


class Texture:
    """An image on the graphics card. It becomes unusable when its display closes."""

    __slots__ = ("sdl", "__weakref__")

    def __init__(self, sdl: video.Texture):
        self.sdl: video.Texture | None = sdl


def initialize() -> None:
    """Instead of pygame.init, because both settings only work before it."""
    # without this, Windows enlarges the finished picture on scaled screens, which blurs it
    os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")
    os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "linear")
    pygame.init()


def fit(content: Point, container: Point) -> pygame.Rect:
    """The largest rectangle with the proportions of the content, in the middle of the container."""
    width, height = max(1, container[0]), max(1, container[1])
    scale = min(width / content[0], height / content[1])
    fitted = pygame.Rect(0, 0, max(1, round(content[0] * scale)), max(1, round(content[1] * scale)))
    fitted.topleft = (width - fitted.width) // 2, (height - fitted.height) // 2
    return fitted


def to_canvas(point: Point, canvas: Point, window: Point) -> tuple[int, int]:
    """Where a point of the window lies on the canvas. It can be outside, in the bars around it."""
    area = fit(canvas, window)
    return (
        int((point[0] - area.left) * canvas[0] // area.width),
        int((point[1] - area.top) * canvas[1] // area.height),
    )


def initial_window_size(screen: Point) -> tuple[int, int]:
    """16:9, on five sixths of the screen."""
    width, height = screen
    if width * 9 <= height * 16:
        size = width * 5 // 6, width * 5 * 9 // (6 * 16)
    else:
        size = height * 5 * 16 // (6 * 9), height * 5 // 6
    return MINIMUM_WINDOW if size[0] < MINIMUM_WINDOW[0] else size


class Display:
    """A window with a canvas, which is enlarged or reduced to fit and keeps its proportions."""

    def __init__(
        self,
        title: str,
        canvas_size: tuple[int, int],
        size: tuple[int, int] | None = None,
        hidden: bool = False,
        vsync: bool = True,
    ):
        """Without a size, the window fits the screen."""
        _allow_converting_surfaces()
        size = size or initial_window_size(pygame.display.get_desktop_sizes()[0])
        self._window = pygame.Window(title, size, resizable=True, hidden=hidden)
        if size[0] >= MINIMUM_WINDOW[0] and size[1] >= MINIMUM_WINDOW[1]:
            self._window.minimum_size = MINIMUM_WINDOW
        self._renderer = video.Renderer(self._window, vsync=vsync)
        self._textures: weakref.WeakSet[Texture] = weakref.WeakSet()
        self.canvas = pygame.Surface(canvas_size)
        self._canvas_texture = video.Texture(
            self._renderer, canvas_size, streaming=True, scale_quality=video.SCALEQUALITY_LINEAR
        )

    # the window

    @property
    def title(self) -> str:
        return self._window.title

    def set_title(self, title: str) -> None:
        self._window.title = title

    @property
    def size(self) -> tuple[int, int]:
        """Of what is drawn, in pixels."""
        return self._renderer.get_viewport().size

    def close(self) -> None:
        # Destroying the window frees its textures in SDL. Any that Python still had would be freed again later, which
        # can destroy the textures of the next window, so all are released first.
        for texture in list(self._textures):
            texture.sdl = None
        self._canvas_texture = None
        self._window.destroy()

    # the mouse

    def pointer(self) -> tuple[int, int]:
        """The mouse, on the canvas."""
        return to_canvas(pygame.mouse.get_pos(), self.canvas.get_size(), self._window.size)

    def on_canvas(self, event: pygame.Event) -> pygame.Event:
        """The event with its position on the canvas."""
        if "pos" not in event.dict:
            return event
        position = to_canvas(event.pos, self.canvas.get_size(), self._window.size)
        return pygame.Event(event.type, event.dict | {"pos": position})

    # drawing, in pixels of the window

    def clear(self) -> None:
        self._renderer.draw_color = (0, 0, 0, 255)
        self._renderer.clear()

    def texture(self, surface: pygame.Surface, additive: bool = False) -> Texture:
        sdl = video.Texture.from_surface(self._renderer, surface)
        sdl.blend_mode = pygame.BLENDMODE_ADD if additive else pygame.BLENDMODE_BLEND
        texture = Texture(sdl)
        self._textures.add(texture)
        return texture

    def draw(
        self, texture: Texture, center: Point, size: Point, angle: float = 0.0, opacity: float = 1.0
    ) -> None:
        area = pygame.Rect(0, 0, round(size[0]), round(size[1]))
        area.center = round(center[0]), round(center[1])
        texture.sdl.alpha = round(255 * opacity)
        texture.sdl.draw(dstrect=area, angle=angle)

    def draw_canvas(self) -> None:
        self.clear()
        self._canvas_texture.update(self.canvas)
        self._canvas_texture.draw(dstrect=fit(self.canvas.get_size(), self.size))

    def pixel(self, position: tuple[int, int]) -> pygame.Color:
        """Of what has been drawn and not yet presented. Waits until the graphics card has drawn it."""
        return self._renderer.to_surface(area=pygame.Rect(position, (1, 1))).get_at((0, 0))

    def present(self) -> None:
        self._renderer.present()


def _allow_converting_surfaces() -> None:
    # Surface.convert needs to know the format of the screen, which pygame only learns from a window's surface, and a
    # window that has a renderer can't have one
    if pygame.display.get_surface() is None:
        window = pygame.Window(size=(1, 1), hidden=True)
        window.get_surface()
        window.destroy()
