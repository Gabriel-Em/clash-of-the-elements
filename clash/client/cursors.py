"""The mouse cursors, drawn from the files in assets/cursors and described in its cursors.json."""

import functools
import json
from collections.abc import Mapping
from enum import StrEnum

import pygame

from clash.client import assets

FOLDER = assets.ASSETS / "cursors"
DESCRIPTION = assets.ASSETS / "cursors" / "cursors.json"
# the side of a drawn cursor, in pixels
CANVAS = 64
SMALL, LARGE = 32, 48
# from this height of the window on, cursors are drawn large
LARGE_FROM = 1200


class Cursor(StrEnum):
    DEFAULT = "default"
    POINT = "point"
    GRAB = "grab"
    GRABBING = "grabbing"
    ATTACK = "attack"
    TARGET = "target"
    BLOCK = "block"
    LOOK = "look"
    FORBIDDEN = "forbidden"
    GRABBING_FORBIDDEN = "grabbing_forbidden"
    INSPECT = "inspect"
    TEXT = "text"
    WAIT = "wait"


def system(cursor: Cursor) -> pygame.Cursor:
    """The cursor of the system that stands in while none is drawn."""
    return pygame.Cursor(pygame.SYSTEM_CURSOR_IBEAM if cursor is Cursor.TEXT else pygame.SYSTEM_CURSOR_ARROW)


@functools.cache
def described() -> Mapping[Cursor, tuple[int, int]]:
    """The hotspot of each cursor, in pixels of its canvas."""
    cursors = json.loads(DESCRIPTION.read_text(encoding="utf-8"))["cursors"]
    return {Cursor(name): tuple(entry["hotspot"]) for name, entry in cursors.items()}


def size_for(window: tuple[int, int]) -> int:
    return LARGE if window[1] > LARGE_FROM else SMALL


@functools.cache
def make(cursor: Cursor, size: int) -> pygame.Cursor | None:
    """The files are drawn by hand and arrive one by one, so a missing one is replaced by the default cursor, and that
    one by the arrow of the system, which is None."""
    for shown in (cursor, Cursor.DEFAULT):
        file = FOLDER / f"cursor_{shown}.png"
        if file.is_file():
            image = pygame.transform.smoothscale(pygame.image.load(file), (size, size))
            x, y = described()[shown]
            return pygame.Cursor((x * size // CANVAS, y * size // CANVAS), image)
    return None
