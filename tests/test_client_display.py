"""The window and what is drawn into it. SDL's dummy driver gives a real window and renderer, without a screen."""

import re
import subprocess
import sys
from pathlib import Path

import pygame
import pytest
from table import ME, Table
from window import FakeConnection, NoLogins, NoScreen

from clash.client import cursors, render_check, skin
from clash.client import painter as painter_module
from clash.client.app import App
from clash.client.board import collection
from clash.client.card_faces import Face
from clash.client.cursors import Cursor
from clash.client.display import Display, cover, fit, initial_window_size, to_canvas
from clash.client.hidden_notices import HiddenNotices
from clash.client.look import LOGICAL_SIZE
from clash.client.painter import Painter
from clash.client.preferences import Preferences
from clash.client.screens.login import LoginScreen
from clash.client.screens.match import MatchScreen
from clash.client.screens.register import RegisterScreen
from clash.protocol import messages as m
from clash.rules import view_for

CLIENT = Path(__file__).parent.parent / "clash"
CANVAS = (1600, 900)


@pytest.fixture
def shown():
    shown = Display("Test", CANVAS, size=(1000, 700), hidden=True, vsync=False)
    yield shown
    shown.close()


# geometry


@pytest.mark.parametrize(
    ("window", "expected"),
    [
        ((1600, 900), (0, 0, 1600, 900)),
        ((1280, 720), (0, 0, 1280, 720)),
        ((2560, 1440), (0, 0, 2560, 1440)),
        ((1920, 1200), (0, 60, 1920, 1080)),
        ((2560, 900), (480, 0, 1600, 900)),
        ((800, 800), (0, 175, 800, 450)),
        ((1, 1), (0, 0, 1, 1)),
    ],
)
def test_picture_keeps_its_proportions(window, expected):
    assert tuple(fit(CANVAS, window)) == expected


@pytest.mark.parametrize(
    ("window", "point", "expected"),
    [
        ((1600, 900), (123, 456), (123, 456)),
        ((800, 450), (400, 225), (800, 450)),
        ((1920, 1200), (0, 60), (0, 0)),
        ((1920, 1200), (960, 600), (800, 450)),
        ((2560, 900), (480, 10), (0, 10)),
        ((2560, 900), (100, 10), (-380, 10)),
        ((1920, 1200), (0, 0), (0, -50)),
        ((3200, 1800), (3199, 1799), (1599, 899)),
    ],
)
def test_points_of_the_window_are_found_on_the_canvas(window, point, expected):
    assert to_canvas(point, CANVAS, window) == expected


@pytest.mark.parametrize("window", [(0, 0), (0, 500), (500, 0)])
def test_minimized_window_breaks_nothing(window):
    assert fit(CANVAS, window).width >= 1
    assert to_canvas((5, 5), CANVAS, window)


@pytest.mark.parametrize(
    ("screen", "window"),
    [
        ((1920, 1080), (1600, 900)),
        ((2560, 1440), (2133, 1200)),
        ((3840, 2160), (3200, 1800)),
        ((1920, 1200), (1600, 900)),
        ((3440, 1440), (2133, 1200)),
        ((1280, 720), (1066, 600)),
        ((800, 600), (960, 540)),
    ],
)
def test_first_window_fits_the_screen(screen, window):
    assert initial_window_size(screen) == window


# the window


@pytest.mark.parametrize(
    ("window", "expected"),
    [((1920, 1080), (0, 0, 1920, 1080)), ((1920, 1200), (-107, 0, 2133, 1200)), ((2560, 1080), (0, -180, 2560, 1440))],
)
def test_background_fills_windows_of_every_shape(window, expected):
    assert tuple(cover((2560, 1440), window)) == expected


@pytest.mark.parametrize(
    "window",
    [
        (1920, 1080),
        (2560, 1440),
        (1280, 720),
        (1920, 1009),
        (1920, 1200),
        (2560, 1080),
        (3440, 1440),
        (1280, 1024),
        (960, 1400),
    ],
)
def test_middle_of_the_board_in_the_background_stays_on_the_middle_of_the_board(window):
    # the middle of the board is at 472 of 1080
    covering = cover((2560, 1440), window, 472 / 1080)
    board = fit((1920, 1080), window)

    assert abs((covering.top + 472 * covering.height / 1080) - (board.top + 472 * board.height / 1080)) <= 1.5
    assert abs(covering.centerx - window[0] / 2) <= 1
    assert covering.left <= 0 and covering.top <= 0 and covering.right >= window[0] and covering.bottom >= window[1]
    assert covering.width / covering.height == pytest.approx(16 / 9, abs=0.01)


@pytest.mark.parametrize("window", [(0, 0), (0, 500), (500, 0), (1, 1)])
def test_minimized_window_still_has_a_background(window):
    covering = cover((2560, 1440), window, 472 / 1080)

    assert covering.width >= 1 and covering.height >= 1


@pytest.mark.parametrize("name", ["match_arena_1", "match_arena_2"])
@pytest.mark.parametrize("size", [(1920, 1200), (2560, 1080), (1920, 1009)])
def test_match_draws_the_line_of_its_background_where_the_middle_of_the_board_is(size, name, monkeypatch):
    picture = pygame.Surface((2560, 1440))
    # a line at 472 of 1080, which is 629 of 1440
    picture.fill("red", (0, 621, 2560, 17))
    source = painter_module._source
    monkeypatch.setattr(
        painter_module, "_source", lambda file: picture if file == f"backgrounds/{name}.jpg" else source(file)
    )
    display = Display("Test", CANVAS, size=size, hidden=True, vsync=False)
    try:
        app = App(display, FakeConnection, NoLogins(), HiddenNotices(None), Preferences(None))
        app.profile = m.Profile("alice", "Alice", "alice@example.com", 0, 0)
        app.show(MatchScreen, m.MatchState("Bobby", view_for(Table().match, ME), (), None, name))
        app.screen._stage.advance(60)

        app.draw()

        board = fit((1920, 1080), size)
        # between the inspector and the ribbon, where nothing covers it
        x, y = board.left + 366 * board.width // 1920, board.top + 472 * board.height // 1080
        assert display.pixel((x, y))[0] > 150
    finally:
        display.close()


def test_canvas_is_shown_between_black_bars(shown):
    shown.canvas.fill((200, 30, 40))

    shown.draw_canvas()

    assert shown.pixel((500, 350))[:3] == pytest.approx((200, 30, 40), abs=2)
    assert shown.pixel((500, 20))[:3] == (0, 0, 0)


def test_texture_keeps_transparency_and_can_add_light(shown):
    half = pygame.Surface((8, 8), pygame.SRCALPHA)
    half.fill((255, 0, 0, 128))
    light = pygame.Surface((8, 8))
    light.fill((0, 100, 0))

    shown.clear()
    shown.draw(shown.texture(half), center=(500, 350), size=(100, 100))
    assert shown.pixel((500, 350))[:3] == pytest.approx((128, 0, 0), abs=2)
    shown.draw(shown.texture(light, additive=True), center=(500, 350), size=(100, 100))

    assert shown.pixel((500, 350))[:3] == pytest.approx((128, 100, 0), abs=2)


def test_events_are_moved_onto_the_canvas(shown):
    moved = shown.on_canvas(pygame.Event(pygame.MOUSEBUTTONDOWN, pos=(500, 350), button=3), CANVAS)
    key = pygame.Event(pygame.KEYDOWN, key=pygame.K_a)

    assert (moved.type, moved.pos, moved.button) == (pygame.MOUSEBUTTONDOWN, (800, 450), 3)
    assert shown.on_canvas(key, CANVAS) is key


def test_title_can_be_changed(shown):
    shown.set_title("Clash of the Elements - Alice")

    assert shown.title == "Clash of the Elements - Alice"


def test_window_goes_to_borderless_fullscreen_and_back(shown):
    assert not shown.is_fullscreen

    shown.toggle_fullscreen()
    assert shown.is_fullscreen

    shown.toggle_fullscreen()
    assert not shown.is_fullscreen
    assert shown.size == (1000, 700)


def test_f11_switches_fullscreen_on_and_off_also_over_a_question(shown):
    app = App(shown, FakeConnection, NoLogins(), HiddenNotices(None), Preferences(None))
    app.connected = True
    app.screen = None
    app.show(LoginScreen)
    app.dialog = skin_dialog = object()

    for expected in (True, False):
        pygame.event.post(pygame.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0, unicode="", scancode=0))
        app.step(0.02)
        assert shown.is_fullscreen is expected
    assert app.dialog is skin_dialog


def test_client_is_used_with_the_mouse_in_a_window_of_another_shape(shown, monkeypatch):
    app = App(shown, FakeConnection, NoLogins(), HiddenNotices(None), Preferences(None))
    app.connected = True
    app.screen = None
    app.show(LoginScreen)

    def in_window(rect):
        area = fit(LOGICAL_SIZE, (1000, 700))
        x, y = rect.center
        return area.left + x * area.width // 1600, area.top + y * area.height // 900

    def click(position):
        monkeypatch.setattr(pygame.mouse, "get_pos", lambda: position)
        for event_type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.Event(event_type, pos=position, button=1, rel=(0, 0), buttons=(0, 0, 0)))
            app.step(0.02)
            app.step(0.02)
            app.draw()
            shown.draw_canvas()

    pygame.event.clear()
    click(in_window(app.screen.username.rect))
    pygame.event.post(pygame.Event(pygame.TEXTINPUT, text="alice"))
    app.step(0.02)
    assert app.screen.username.get_text() == "alice"

    click(in_window(app.screen.register_button.rect))

    assert isinstance(app.screen, RegisterScreen)
    assert app.running


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (2560, 1440)])
def test_match_is_drawn_in_the_pixels_of_the_window(size, monkeypatch):
    display = Display("Test", CANVAS, size=size, hidden=True, vsync=False)
    try:
        app = App(display, FakeConnection, NoLogins(), HiddenNotices(None), Preferences(None))
        app.profile = m.Profile("alice", "Alice", "alice@example.com", 0, 0)
        table = Table(mine={"battle": ["Zrul"], "hand": ["June"]})
        app.show(MatchScreen, m.MatchState("Bobby", view_for(table.match, ME), (), None, "match_arena_1"))
        app.screen._stage.advance(60)
        made = []
        texture = display.texture
        monkeypatch.setattr(
            display,
            "texture",
            lambda surface, additive=False: made.append(surface.get_size()) or texture(surface, additive),
        )

        app.draw()

        # the creature in the battle zone and the card in the inspector, pixel for pixel
        scale = size[0] / 1920
        for width in (156, 320):
            assert any(abs(w - width * scale) <= 1 and abs(h - width * 1.4 * scale) <= 2 for w, h in made), width
        assert max(display.pixel((size[0] // 2, size[1] // 2))[:3]) > 20
    finally:
        display.close()


def test_painter_keeps_its_textures_within_their_budget():
    painter = Painter(NoScreen(), max_bytes=400_000)

    for width in range(40, 200):
        painter.card(None, Face.COMPACT, (500, 500), (width, width * 1.4))

    assert 0 < painter.textures.bytes_used <= 400_000


def test_pre_rendered_card_images_are_not_used():
    pattern = re.compile(r"image_path|CARD_BACK_IMAGE|IMAGES_DIR|cards/images")

    assert not [path.name for path in CLIENT.rglob("*.py") if pattern.search(path.read_text(encoding="utf-8"))]


def test_only_one_module_uses_the_experimental_renderer():
    users = [path.name for path in CLIENT.rglob("*.py") if re.search(r"_sdl2", path.read_text(encoding="utf-8"))]

    assert users == ["display.py"]


def test_rendering_check_draws_everything_and_reports():
    report = render_check.measure(size=(640, 360), frames=5, hidden=True)

    assert report.frames == 5
    assert 0 < report.median_ms <= report.slow_ms


def test_client_starts_without_a_display_from_set_mode():
    # in a process of its own, because the tests' display already allows converting surfaces
    code = (
        "import os; os.environ['SDL_VIDEODRIVER'] = 'dummy'\n"
        "from clash.client.display import Display, initialize\n"
        "from clash.client import drawing, look\n"
        "initialize()\n"
        "display = Display('Test', look.LOGICAL_SIZE, hidden=True, vsync=False)\n"
        "display.canvas.blit(drawing.card_image(1, (181, 253)).convert_alpha(), (0, 0))\n"
        "display.draw_canvas()\n"
        "display.present()\n"
        "import pygame\n"
        "assert not [e for e in pygame.event.get() if e.type == pygame.QUIT]\n"
        "print('started')\n"
    )

    run = subprocess.run([sys.executable, "-B", "-c", code], cwd=CLIENT.parent, capture_output=True, text=True)

    assert run.stdout.splitlines()[-1:] == ["started"], run.stderr


def test_collecting_a_closed_windows_textures_does_not_destroy_those_of_the_next_window():
    # in a process of its own, because SDL frees memory that may then be in use
    code = """
import gc, os
os.environ["SDL_VIDEODRIVER"] = "dummy"
from clash.client.display import Display, initialize
initialize()
import pygame

class Holder:
    pass

image = pygame.Surface((64, 64), pygame.SRCALPHA)
previous = None
for number in range(20):
    display = Display("Test", (320, 180), size=(640, 360), hidden=True, vsync=False)
    # in a cycle, as screens and the app are
    holder = Holder()
    holder.itself, holder.display = holder, display
    holder.textures = [display.texture(image) for _ in range(40)]
    if previous:
        previous.display.close()
        previous = None
        gc.collect()
        textures = holder.textures + [display.texture(image) for _ in range(60)]
        for texture in textures:
            display.draw(texture, (50, 50), (20, 20))
        display.draw_canvas()
        display.present()
        holder.textures = textures
    previous = holder
print("no texture was lost")
"""

    run = subprocess.run([sys.executable, "-B", "-c", code], cwd=CLIENT.parent, capture_output=True, text=True)

    assert (run.returncode, run.stdout.splitlines()[-1:]) == (0, ["no texture was lost"]), run.stderr


# the mouse cursor


class SystemCursor:
    """The cursor that the operating system shows, which the dummy driver can't make."""

    def __init__(self):
        self.shown = pygame.Cursor(pygame.SYSTEM_CURSOR_ARROW)
        self.changes = 0

    def set(self, *cursor):
        self.shown = pygame.Cursor(*cursor)
        self.changes += 1

    def get(self):
        return self.shown


@pytest.fixture
def system_cursor(monkeypatch, tmp_path):
    # without any drawn cursors
    monkeypatch.setattr(cursors, "FOLDER", tmp_path)
    cursors.make.cache_clear()
    cursor = SystemCursor()
    monkeypatch.setattr(pygame.mouse, "set_cursor", cursor.set)
    monkeypatch.setattr(pygame.mouse, "get_cursor", cursor.get)
    return cursor


def test_cursor_set_by_someone_else_is_put_back(shown, system_cursor):
    shown.set_cursor(Cursor.DEFAULT)
    # the widgets show a text cursor of their own over a text field, and a new screen's widgets don't know about it
    pygame.mouse.set_cursor(pygame.SYSTEM_CURSOR_IBEAM)

    shown.set_cursor(Cursor.DEFAULT)

    assert system_cursor.shown == pygame.Cursor(pygame.SYSTEM_CURSOR_ARROW)


def test_cursor_that_is_already_shown_is_left_alone(shown, system_cursor):
    for _ in range(5):
        shown.set_cursor(Cursor.DEFAULT)

    assert system_cursor.changes == 0


def test_text_field_shows_the_text_cursor_of_the_system_until_one_is_drawn(shown, system_cursor):
    shown.set_cursor(Cursor.TEXT)
    assert system_cursor.shown == pygame.Cursor(pygame.SYSTEM_CURSOR_IBEAM)

    shown.set_cursor(Cursor.POINT)
    assert system_cursor.shown == pygame.Cursor(pygame.SYSTEM_CURSOR_ARROW)


# text, in windows whose pixels don't fall on whole units of the design


class RecordingDisplay:
    """A window of 1793 by 1009 pixels, as a maximized one on a screen of 1920 by 1080, that keeps what is drawn."""

    size = (1793, 1009)

    def __init__(self):
        self.drawn, self.filled = [], []

    def texture(self, surface, additive=False):
        return surface

    def draw(self, texture, center, size, angle=0.0, opacity=1.0, color="white"):
        self.drawn.append((texture, center, size))

    def fill(self, rect, color, opacity=1.0):
        self.filled.append(rect)

    def clear(self):
        pass


def window_painter():
    display = RecordingDisplay()
    painter = Painter(display)
    painter.begin()
    assert painter.scale != round(painter.scale)
    return painter, display


class TurnRecordingDisplay(RecordingDisplay):
    """A window of a given height that keeps what is drawn, with the angle."""

    def __init__(self, height):
        super().__init__()
        self.size = (1920, height)
        self.angles = []

    def draw(self, texture, center, size, angle=0.0, opacity=1.0, color="white"):
        super().draw(texture, center, size, angle, opacity, color)
        self.angles.append(angle)


@pytest.mark.parametrize("height", range(960, 1081, 6))
@pytest.mark.parametrize("angle", [90, 180, 270])
def test_card_turned_by_quarters_is_drawn_from_a_turned_image_and_never_rotated_by_the_graphics_card(height, angle):
    """Rotating by the graphics card puts a card on half a pixel when its width and height are of different parity in
    the pixels of the window, which blurs it."""
    display = TurnRecordingDisplay(height)
    painter = Painter(display)
    painter.begin()
    card = next(card for card in collection().values() if card.name == "Volta")
    painter.card(card, Face.COMPACT, (960, 300), (140, 196))
    painter.card(card, Face.COMPACT, (960, 300), (140, 196), angle)

    [(upright, _, upright_size), (turned, _, size)] = display.drawn
    assert display.angles == [0.0, 0.0]
    # turned clockwise, which no other turn of the image does
    expected = pygame.transform.rotate(upright, -angle)
    assert turned.get_size() == expected.get_size()
    assert pygame.image.tobytes(turned, "RGBA") == pygame.image.tobytes(expected, "RGBA")
    # at the size of the image, which rounding the height of the card separately would stretch by a pixel
    assert (round(upright_size[0]), round(upright_size[1])) == upright.get_size()
    assert (round(size[0]), round(size[1])) == turned.get_size()


def test_card_turned_by_another_angle_is_still_rotated_by_the_graphics_card():
    display = TurnRecordingDisplay(1080)
    painter = Painter(display)
    painter.begin()

    painter.card(None, Face.COMPACT, (960, 300), (140, 196), 17.0)

    assert display.angles == [17.0]


def test_text_is_drawn_at_the_size_it_was_written_in_so_it_is_never_stretched():
    painter, display = window_painter()

    painter.text("Fluffy offers", (300, 200), 19)

    [(texture, _, size)] = display.drawn
    assert size == texture.get_size()


def test_text_that_grows_by_a_letter_stays_where_it_begins():
    painter, display = window_painter()
    lefts = []
    for length in range(1, 16):
        display.drawn.clear()
        painter.text("hello fffffffffff"[:length], (300, 200), 19)
        [(_, center, size)] = display.drawn
        lefts.append(center[0] - size[0] / 2)

    assert max(lefts) - min(lefts) <= 0.5


class Field:
    """What drawing a text field reads of it."""

    visible = is_focused = True

    def __init__(self, text):
        self.rect = pygame.Rect(100, 100, 400, 42)
        self.edit_position = len(text)
        self.select_range = (0, 0)
        self._text = text

    def get_text(self):
        return self._text


@pytest.mark.parametrize("text", ["f", "ffffff", "ffffffffffffffff", "Waiting for a reply"])
def test_text_cursor_stays_right_after_the_last_letter(text, monkeypatch):
    painter, display = window_painter()
    # the cursor is shown, not in the blank half of its blink
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 0)

    skin.draw_field(painter, Field(text))

    texture, center, size = display.drawn[-1]
    text_right = center[0] + size[0] / 2
    caret = display.filled[-1]
    assert abs(caret.left - text_right) <= 1.5


class Recorded:
    """A texture that keeps where the window drew it."""

    def __init__(self):
        self.drawn = []
        self.sdl = self
        self.color = self.alpha = None

    def draw(self, dstrect, angle=0.0):
        self.drawn.append(pygame.Rect(dstrect))


@pytest.mark.parametrize("width", [57, 58, 59, 60, 61])
def test_window_draws_a_texture_from_the_edge_it_is_given_whether_its_width_is_odd_or_even(width):
    display = Display("Test", CANVAS, size=(1920, 1010), hidden=True, vsync=False)
    try:
        texture = Recorded()
        # as text is placed: from its left edge, on whole pixels
        display.draw(texture, (300 + width / 2, 200 + 23 / 2), (width, 23))
    finally:
        display.close()

    assert texture.drawn == [pygame.Rect(300, 200, width, 23)]


# the discs around a portrait


def test_disc_images_are_a_disc_a_ring_and_a_glow_around_it():
    radius, soft = 100, 20
    middle = radius + soft

    def alpha(image, dx, dy):
        return image.get_at((middle + dx, middle + dy)).a

    fill = painter_module._disc_image(radius, soft, "fill")
    ring = painter_module._disc_image(radius, soft, "ring")
    glow = painter_module._disc_image(radius, soft, "glow")

    assert fill.get_size() == ring.get_size() == glow.get_size() == (2 * (radius + soft),) * 2
    assert alpha(fill, 0, 0) == 255 and alpha(fill, radius - 3, 0) == 255 and alpha(fill, radius + 3, 0) == 0
    assert alpha(fill, 0, -radius + 3) == 255 and alpha(fill, 0, radius + 3) == 0
    # the corner of the square around it is empty
    assert alpha(fill, radius - 5, radius - 5) == 0
    assert alpha(ring, radius - 1, 0) > 0 and alpha(ring, radius // 2, 0) == 0
    # the glow leaves the inside dark and lights what is just outside the edge
    assert alpha(glow, 0, 0) == 0 and alpha(glow, radius // 2, 0) == 0
    assert alpha(glow, radius + 4, 0) > 20 and alpha(glow, 0, -radius - 4) > 20


def test_background_of_a_match_is_not_asked_for_again_in_every_frame(monkeypatch):
    painter = Painter(NoScreen())
    painter.background("match_arena_1")
    asked = []
    original = painter_module._source
    monkeypatch.setattr(painter_module, "_source", lambda name: asked.append(name) or original(name))

    for _ in range(3):
        painter.background("match_arena_1")

    assert asked == []
