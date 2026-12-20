"""The window and the graphics card.

This is the only module that uses pygame's SDL renderer, whose API is experimental: the version of pygame-ce is pinned
because of it, and nothing else may depend on how it looks.
"""

import os
import weakref
from collections.abc import Sequence

import pygame
from pygame._sdl2 import video

from clash.client import cursors
from clash.client.cursors import Cursor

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


def cover(content: Point, container: Point, middle: float = 0.5) -> pygame.Rect:
    """The smallest rectangle with the proportions of the content that fills the container and has the same middle as
    `fit`. The middle is how far down the content that lies, as a fraction, and across it is always half of it."""
    width, height = max(1, container[0]), max(1, container[1])
    fitted = fit(content, container)
    at = fitted.top + middle * fitted.height
    # enough to reach both edges from there
    tall = max(at / middle, (height - at) / (1 - middle))
    scale = max(width / content[0], tall / content[1])
    covering = pygame.Rect(0, 0, max(width, round(content[0] * scale)), max(height, round(content[1] * scale)))
    top = round(at - middle * covering.height)
    covering.topleft = (width - covering.width) // 2, max(height - covering.height, min(0, top))
    return covering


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
    """A window, which can show a canvas of a fixed size or be drawn to in its own pixels."""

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
        self.is_fullscreen = False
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

    def toggle_fullscreen(self) -> None:
        """Between the window and the whole screen, without a border and at the screen's own resolution."""
        if self.is_fullscreen:
            self._window.set_windowed()
        else:
            self._window.set_fullscreen(desktop=True)
        self.is_fullscreen = not self.is_fullscreen

    def move_to(self, position: tuple[int, int]) -> None:
        """Of the window's top left corner, on the desktop."""
        self._window.position = position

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

    def set_cursor(self, cursor: Cursor) -> None:
        """The widgets set cursors of their own as well, so what is compared is the cursor that is shown."""
        wanted = cursors.make(cursor, cursors.size_for(self.size)) or cursors.system(cursor)
        if pygame.mouse.get_cursor() != wanted:
            try:
                pygame.mouse.set_cursor(wanted)
            except pygame.error:
                # a video driver without a mouse, like the dummy one of saved galleries, has no system cursors
                if wanted.type != "system":
                    raise

    def pointer(self, size: tuple[int, int]) -> tuple[int, int]:
        """The mouse, in a picture of this size that is fitted into the window."""
        return to_canvas(pygame.mouse.get_pos(), size, self._window.size)

    def on_canvas(self, event: pygame.Event, size: tuple[int, int]) -> pygame.Event:
        """The event with its position in a picture of this size that is fitted into the window."""
        if "pos" not in event.dict:
            return event
        position = to_canvas(event.pos, size, self._window.size)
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
        self,
        texture: Texture,
        center: Point,
        size: Point,
        angle: float = 0.0,
        opacity: float = 1.0,
        color: pygame.typing.ColorLike = "white",
    ) -> None:
        """Clockwise by the angle. The color multiplies the texture's."""
        width, height = round(size[0]), round(size[1])
        # from its corner: a rectangle placed by a rounded middle would move by a pixel whenever its width or its
        # height changes between odd and even, as text that is typed does
        area = pygame.Rect(round(center[0] - width / 2), round(center[1] - height / 2), width, height)
        texture.sdl.color = pygame.Color(color)
        texture.sdl.alpha = max(0, min(255, round(255 * opacity)))
        texture.sdl.draw(dstrect=area, angle=angle)

    def fill(self, rect: pygame.Rect, color: pygame.typing.ColorLike, opacity: float = 1.0) -> None:
        fill = pygame.Color(color)
        fill.a = max(0, min(255, round(255 * opacity)))
        self._renderer.draw_color = fill
        self._renderer.draw_blend_mode = pygame.BLENDMODE_BLEND
        self._renderer.fill_rect(rect)

    def draw_canvas(self) -> None:
        self.clear()
        self._canvas_texture.update(self.canvas)
        self._canvas_texture.draw(dstrect=fit(self.canvas.get_size(), self.size))

    def pixel(self, position: tuple[int, int]) -> pygame.Color:
        """Of what has been drawn and not yet presented. Waits until the graphics card has drawn it."""
        return self._renderer.to_surface(area=pygame.Rect(position, (1, 1))).get_at((0, 0))

    def picture(self) -> pygame.Surface:
        """All that has been drawn and not yet presented."""
        return self._renderer.to_surface()

    def present(self) -> None:
        self._renderer.present()


def _allow_converting_surfaces() -> None:
    # Surface.convert needs to know the format of the screen, which pygame only learns from a window's surface, and a
    # window that has a renderer can't have one
    if pygame.display.get_surface() is None:
        window = pygame.Window(size=(1, 1), hidden=True)
        window.get_surface()
        window.destroy()
