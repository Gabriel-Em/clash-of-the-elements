"""Colours, the theme of the widgets and the background."""

import functools

import pygame

# everything is laid out at this size; the display scales it to the real window
LOGICAL_SIZE = (1600, 900)

TEXT = "#e8e4d8"
MUTED_TEXT = "#97a0b3"
GOLD = "#e2b65b"
GREEN = "#7fd18b"
RED = "#ef8a7d"

ELEMENT_COLORS = {
    "Air": (196, 204, 214),
    "Earth": (88, 168, 92),
    "Ether": (150, 104, 190),
    "Fire": (226, 100, 48),
    "Water": (70, 140, 206),
}

ROUNDED = {"shape": "rounded_rectangle", "shape_corner_radius": "6", "border_width": "1", "shadow_width": "0"}
BODY_FONT = {"name": "noto_sans", "size": "17"}

BIG_TEXT = {
    "font": {"name": "noto_sans", "size": "64", "bold": "1"},
    "misc": {"text_horiz_alignment": "center"},
}
PLAIN_TEXT = {
    "colours": {"dark_bg": "#00000000", "normal_border": "#00000000"},
    "misc": {"border_width": "0", "padding": "0,0"},
}

THEME = {
    "defaults": {
        "colours": {
            "dark_bg": "#0c1220",
            "disabled_dark_bg": "#0c1220",
            "normal_bg": "#24304a",
            "hovered_bg": "#31415f",
            "active_bg": "#1b2539",
            "selected_bg": "#3b5078",
            "disabled_bg": "#182032",
            "normal_text": TEXT,
            "hovered_text": "#ffffff",
            "active_text": "#ffffff",
            "selected_text": "#ffffff",
            "disabled_text": "#5f6a80",
            "normal_border": "#3a4a6b",
            "hovered_border": GOLD,
            "active_border": GOLD,
            "selected_border": GOLD,
            "disabled_border": "#263149",
            "text_cursor": GOLD,
        },
        "font": BODY_FONT,
        "misc": ROUNDED,
    },
    "button": {"font": {"name": "noto_sans", "size": "18", "bold": "1"}, "misc": ROUNDED},
    "@primary": {
        "colours": {
            "normal_bg": "#b8862f",
            "hovered_bg": "#d19c3f",
            "active_bg": "#96691d",
            "normal_text": "#ffffff",
            "normal_border": GOLD,
            "hovered_border": "#ffe2a3",
        }
    },
    "panel": {
        "colours": {"dark_bg": "#141c2ee8", "normal_border": "#2c3a57"},
        "misc": ROUNDED | {"shape_corner_radius": "10"},
    },
    "label": {"font": BODY_FONT, "misc": {"text_horiz_alignment": "left"}},
    "@title": {"font": {"name": "noto_sans", "size": "40", "bold": "1"}, "colours": {"normal_text": GOLD}},
    "@heading": {"font": {"name": "noto_sans", "size": "22", "bold": "1"}, "colours": {"normal_text": GOLD}},
    "@name": {"font": {"name": "noto_sans", "size": "26", "bold": "1"}},
    "@player": {"font": {"name": "noto_sans", "size": "20", "bold": "1"}},
    "@centered": {"misc": {"text_horiz_alignment": "center"}},
    "@victory": BIG_TEXT | {"colours": {"normal_text": GOLD}},
    "@defeat": BIG_TEXT | {"colours": {"normal_text": RED}},
    "@draw": BIG_TEXT | {"colours": {"normal_text": TEXT}},
    "@muted": {"colours": {"normal_text": MUTED_TEXT}},
    "@good": {"font": {"name": "noto_sans", "size": "20", "bold": "1"}, "colours": {"normal_text": GREEN}},
    "@bad": {"colours": {"normal_text": RED}},
    "text_entry_line": {"font": {"name": "noto_sans", "size": "19"}, "misc": ROUNDED | {"padding": "8,4"}},
    "text_box": {"font": BODY_FONT, "misc": ROUNDED | {"padding": "10,8"}},
    "selection_list": {"misc": {"list_item_height": "34"}},
    "selection_list.button": {
        "font": {"name": "noto_sans", "size": "18"},
        "misc": {
            "shape": "rectangle",
            "text_horiz_alignment": "left",
            "text_horiz_alignment_padding": "12",
            "border_width": "0",
        },
        "colours": {"normal_bg": "#0c1220"},
    },
    "window": {
        "colours": {"dark_bg": "#18223a", "normal_border": GOLD},
        "misc": ROUNDED | {"enable_title_bar": "0", "enable_close_button": "0", "shape_corner_radius": "10"},
    },
    "@plain_text": PLAIN_TEXT,
    "@prompt": PLAIN_TEXT | {"font": {"name": "noto_sans", "size": "16"}},
    "@details": PLAIN_TEXT | {"font": {"name": "noto_sans", "size": "15"}},
}


# bold text inside text boxes, which the theme does not load by itself
EXTRA_FONTS = [
    {"name": "noto_sans", "point_size": size, "style": "bold", "antialiased": "1"} for size in (15, 17)
]


@functools.cache
def create_background() -> pygame.Surface:
    """A dark gradient with a glow for each of the five elements along the bottom."""
    width, height = LOGICAL_SIZE
    # drawn small and scaled up, which also makes it soft
    small = pygame.Surface((160, 90))
    for y in range(90):
        small.fill(pygame.Color(22, 30, 52).lerp((7, 9, 18), y / 89), (0, y, 160, 1))

    for index, color in enumerate(ELEMENT_COLORS.values()):
        glow = pygame.Surface((90, 90))
        for radius in range(44, 0, -1):
            strength = ((45 - radius) / 45) ** 2 * 0.32
            pygame.draw.circle(glow, [round(channel * strength) for channel in color], (45, 45), radius)
        small.blit(glow, (index * 32 + 16 - 45, 92 - 45), special_flags=pygame.BLEND_RGB_ADD)
    medium = pygame.transform.gaussian_blur(pygame.transform.smoothscale(small, (width // 4, height // 4)), 6)
    return pygame.transform.smoothscale(medium, (width, height))
