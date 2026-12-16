"""The only place that knows where the game's images and fonts are, and a cache that keeps images within a budget."""

from collections import OrderedDict
from collections.abc import Callable, Hashable, KeysView
from pathlib import Path

import pygame

# next to the package, both in the repository and in the packaged client
ASSETS = (Path(__file__).resolve().parents[2] / "assets").resolve()


class MissingAsset(Exception):
    pass


def path(name: str) -> Path:
    """The file with this name relative to the assets, for example "backgrounds/match.jpg"."""
    file = (ASSETS / name).resolve()
    if not file.is_relative_to(ASSETS) or not file.is_file():
        raise MissingAsset(f"there is no asset {name!r} in {ASSETS}")
    return file


def card_art(card_id: str) -> Path:
    """The id is the one of the card list, such as "fire_hulor". It begins with the element."""
    element, _, _ = card_id.partition("_")
    return path(f"card_art/{element}/{card_id}.jpg")


def load_image(name: str) -> pygame.Surface:
    return pygame.image.load(path(name))


class ImageCache:
    """Keeps the images that were used last, up to a number of bytes."""

    def __init__(self, max_bytes: int):
        if max_bytes <= 0:
            raise ValueError("a cache needs room for at least one byte")
        self._max_bytes = max_bytes
        self._images: OrderedDict[Hashable, pygame.Surface] = OrderedDict()
        self.bytes_used = 0

    def keys(self) -> KeysView[Hashable]:
        return self._images.keys()

    def get(self, key: Hashable, make: Callable[[], pygame.Surface]) -> pygame.Surface:
        if key in self._images:
            self._images.move_to_end(key)
            return self._images[key]

        image = make()
        size = _byte_size(image)
        if size <= self._max_bytes:
            while self.bytes_used + size > self._max_bytes:
                _, removed = self._images.popitem(last=False)
                self.bytes_used -= _byte_size(removed)
            self._images[key] = image
            self.bytes_used += size
        return image


def _byte_size(image: pygame.Surface) -> int:
    return image.get_pitch() * image.get_height()
