"""The design tokens of the match: colors, fonts, text sizes and timings. Places and spacing are in the layout."""

import functools
from enum import StrEnum

import pygame

from clash.cards import Element
from clash.client import assets

# everything in a match is laid out in these units and drawn at the pixels of the window
DESIGN_SIZE = (1920, 1080)

# colors
TEXT = "#eef3f8"
SOFT_TEXT = "#b4c2d2"
FAINT_TEXT = "#7f90a6"
KEYWORD = "#f3cd7a"
GOLD = "#f0be5f"
CYAN = "#4dd6ff"
DANGER = "#ff5a48"
WARNING = "#ff9b3d"
GOOD = "#62dc8c"
SHADE = "#03070e"
ELEMENTS = {
    Element.AIR: "#bfe3ff",
    Element.EARTH: "#62dc7a",
    Element.ETHER: "#b27cff",
    Element.FIRE: "#ff7a36",
    Element.WATER: "#3fadff",
}

# font sizes
HUGE = 64
TITLE = 34
HEADING = 26
BODY = 22
SMALL = 18

# seconds
PULSE = 1.2
URGENT_TIME = 10
# the last seconds of a turn burn along the middle of the board
ROPE_TIME = 20


class Typeface(StrEnum):
    # headings and numbers
    DISPLAY = "Exo2-Bold"
    DISPLAY_HEAVY = "Exo2-ExtraBold"
    BODY = "SourceSans3-Regular"
    BODY_BOLD = "SourceSans3-Bold"


@functools.lru_cache(maxsize=512)
def font(typeface: Typeface, pixels: int) -> pygame.Font:
    return pygame.Font(assets.path(f"fonts/{typeface}.ttf"), max(1, pixels))
