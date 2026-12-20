import re
import subprocess
import sys
from pathlib import Path

import pygame
import pytest

from clash.client import assets, cursors, drawing
from clash.client.cursors import Cursor
from tools.package_windows_client import add_program

ROOT = Path(__file__).parent.parent
CARD_LIST = (ROOT / "docs" / "cards.md").read_text(encoding="utf-8")
CARD_IDS = re.findall(r"^\| `([a-z0-9_]+)` \|", CARD_LIST, re.MULTILINE)
SHIPPED = {"avatars", "backgrounds", "card_art", "cursors", "fonts", "frames", "icons", "ui", "vfx"}


def square(side):
    return pygame.Surface((side, side), depth=32)


# finding files


def test_every_cursor_is_described_with_a_hotspot_on_its_canvas():
    described = cursors.described()

    assert set(described) == set(Cursor)
    for hotspot in described.values():
        assert all(0 <= value < cursors.CANVAS for value in hotspot)


# where the tip of each pointed cursor is drawn, on its canvas
@pytest.mark.parametrize(("cursor", "tip"), [(Cursor.DEFAULT, (4, 5)), (Cursor.POINT, (5, 5))])
def test_pointed_cursor_clicks_at_its_tip(cursor, tip):
    x, y = cursors.described()[cursor]

    assert abs(x - tip[0]) <= 1 and abs(y - tip[1]) <= 1


def test_forbidden_cursor_is_a_sign_that_clicks_at_its_middle():
    assert cursors.described()[Cursor.FORBIDDEN] == (cursors.CANVAS // 2, cursors.CANVAS // 2)


def drawn_cursor(folder, name):
    image = pygame.Surface((cursors.CANVAS, cursors.CANVAS), pygame.SRCALPHA)
    image.fill((255, 0, 0, 255))
    pygame.image.save(image, folder / f"cursor_{name}.png")


@pytest.fixture
def cursor_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(cursors, "FOLDER", tmp_path)
    cursors.make.cache_clear()
    yield tmp_path
    cursors.make.cache_clear()


def test_cursor_is_drawn_from_its_file_at_the_size_asked_for(cursor_folder):
    drawn_cursor(cursor_folder, "target")

    made = cursors.make(Cursor.TARGET, 32)

    # the reticle's hotspot is the middle of its canvas
    assert made.type == "color"
    assert made.data[0] == (16, 16)
    assert made.data[1].get_size() == (32, 32)


def test_missing_cursor_is_replaced_by_the_default_one(cursor_folder):
    drawn_cursor(cursor_folder, "default")

    (hotspot, image), (default_hotspot, default_image) = cursors.make(Cursor.ATTACK, 48).data, cursors.make(
        Cursor.DEFAULT, 48
    ).data
    assert hotspot == default_hotspot == (3, 3)
    assert pygame.image.tobytes(image, "RGBA") == pygame.image.tobytes(default_image, "RGBA")


def test_without_any_files_the_cursor_of_the_system_stays(cursor_folder):
    assert cursors.make(Cursor.POINT, 32) is None
    assert cursors.make(Cursor.DEFAULT, 32) is None


@pytest.mark.parametrize(
    ("window", "size"), [((1280, 720), 32), ((1920, 1080), 32), ((2560, 1440), 48), ((3840, 2160), 48)]
)
def test_cursors_grow_on_large_windows(window, size):
    assert cursors.size_for(window) == size


def test_every_card_of_the_list_has_its_art_and_nothing_else_does():
    found = {assets.card_art(card_id) for card_id in CARD_IDS}

    assert len(found) == 100
    assert found == set((ROOT / "assets" / "card_art").glob("*/*.jpg"))


def test_art_lies_in_the_folder_of_its_element():
    assert assets.card_art("fire_hulor") == ROOT / "assets" / "card_art" / "fire" / "fire_hulor.jpg"


@pytest.mark.parametrize("name", ["backgrounds/none.jpg", "frames", "", "../pyproject.toml", "/etc/hostname"])
def test_missing_asset_is_an_error_that_names_it(name):
    with pytest.raises(assets.MissingAsset, match=re.escape(repr(name))):
        assets.path(name)


def test_unknown_card_is_an_error():
    with pytest.raises(assets.MissingAsset, match="fire_nobody"):
        assets.card_art("fire_nobody")


@pytest.mark.parametrize("name", ["match_arena_1", "match_arena_2"])
def test_line_of_each_match_background_lies_where_the_middle_of_the_board_is(name):
    image = assets.load_image(f"backgrounds/{name}.jpg")
    rows = range(600, 660)

    assert image.get_size() == (2560, 1440)
    # all along it, so that a slanted line doesn't pass either
    for left in range(440, 2120, 120):
        light = [sum(sum(image.get_at((x, y))[:3]) for x in range(left, left + 120, 8)) for y in rows]
        bright = [y for y, value in zip(rows, light) if value >= (max(light) + min(light)) / 2]
        # 472 of 1080 is 629.3 of 1440
        assert abs((bright[0] + bright[-1] + 1) / 2 - 629.3) <= 2, (left, bright)


def test_image_keeps_its_transparency():
    frame = assets.load_image("frames/creature_fire.png")

    assert frame.get_size() == (750, 1050)
    # the window for the art, and the box for the text
    assert (frame.get_at((375, 525)).a, frame.get_at((375, 800)).a) == (0, 255)


def test_assets_folder_can_be_a_link(tmp_path):
    add_program(tmp_path / "program")
    (tmp_path / "program" / "assets").rename(tmp_path / "elsewhere")
    try:
        (tmp_path / "program" / "assets").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except OSError:
        pytest.skip("this system doesn't allow links")
    code = (
        f"import sys; sys.path.insert(0, {str(tmp_path / 'program')!r}); import clash.client.assets as assets; "
        "print(assets.card_art('fire_hulor'))"
    )

    run = subprocess.run([sys.executable, "-B", "-c", code], cwd=tmp_path, capture_output=True, text=True)

    assert run.stdout.splitlines()[-1:] == [str(tmp_path / "elsewhere" / "card_art" / "fire" / "fire_hulor.jpg")]


# keeping images


def test_image_is_made_once():
    cache, made = assets.ImageCache(max_bytes=10_000), []

    def make():
        made.append(square(10))
        return made[-1]

    assert cache.get("a", make) is cache.get("a", make)
    assert len(made) == 1
    assert cache.bytes_used == 400


def test_least_recently_used_image_goes_first():
    cache = assets.ImageCache(max_bytes=1200)
    first = cache.get("a", lambda: square(10))
    cache.get("b", lambda: square(10))
    cache.get("c", lambda: square(10))
    assert cache.get("a", lambda: square(1)) is first

    cache.get("d", lambda: square(10))

    assert (cache.bytes_used, set(cache.keys())) == (1200, {"a", "c", "d"})


def test_cache_that_is_exactly_full_keeps_everything():
    cache = assets.ImageCache(max_bytes=800)

    for key in "ab":
        cache.get(key, lambda: square(10))

    assert set(cache.keys()) == {"a", "b"}


def test_image_that_is_larger_than_the_cache_is_returned_but_not_kept():
    cache = assets.ImageCache(max_bytes=1000)
    kept = cache.get("small", lambda: square(10))

    assert cache.get("large", lambda: square(100)).get_size() == (100, 100)

    assert (cache.bytes_used, set(cache.keys())) == (400, {"small"})
    assert cache.get("small", lambda: square(1)) is kept


def test_failed_image_is_not_remembered():
    cache = assets.ImageCache(max_bytes=1000)

    with pytest.raises(assets.MissingAsset):
        cache.get("a", lambda: assets.load_image("missing.png"))

    assert cache.get("a", lambda: square(10)).get_width() == 10


@pytest.mark.parametrize("size", [0, -1])
def test_cache_needs_room(size):
    with pytest.raises(ValueError):
        assets.ImageCache(max_bytes=size)


def test_card_images_in_many_sizes_do_not_fill_the_memory(monkeypatch):
    cache = assets.ImageCache(max_bytes=200_000)
    monkeypatch.setattr(drawing, "_scaled_cards", cache)

    for width in range(40, 160):
        assert drawing.card_image(1, (width, width * 7 // 5)).get_width() == width

    assert 0 < cache.bytes_used <= 200_000


# the package for Windows


def test_package_contains_the_client_and_its_assets_but_neither_server_nor_audio(tmp_path):
    add_program(tmp_path)

    assert {folder.name for folder in (tmp_path / "assets").iterdir()} == SHIPPED
    assert not (tmp_path / "clash" / "server").exists()
    # the client draws the cards from their artwork
    assert not (tmp_path / "clash" / "cards" / "images").exists()
    copied = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert not [path for path in copied if path.name == ".gitkeep" or path.suffix in (".pyc", ".mp3", ".ogg")]
    for folder in SHIPPED:
        original = {path.name for path in (ROOT / "assets" / folder).rglob("*.*") if path.name != ".gitkeep"}
        packaged = {path.name for path in (tmp_path / "assets" / folder).rglob("*.*")}
        assert packaged == {name for name in original if ":" not in name}, folder
    # the licenses have to come along with the fonts
    assert len(list((tmp_path / "assets" / "fonts").glob("*-OFL.txt"))) == 2


def test_packaged_client_finds_its_own_assets(tmp_path):
    add_program(tmp_path)
    code = (
        f"import sys; sys.path.insert(0, {str(tmp_path)!r}); import clash.client.app, clash.client.assets as assets; "
        "print(assets.card_art('water_june'))"
    )

    run = subprocess.run([sys.executable, "-B", "-c", code], cwd=tmp_path, capture_output=True, text=True, check=True)

    expected = tmp_path / "assets" / "card_art" / "water" / "water_june.jpg"
    assert run.stdout.splitlines()[-1] == str(expected)


@pytest.mark.parametrize("side", [107, 206, 228, 304, 455])
def test_ring_of_the_avatar_frame_is_not_cut_off_by_the_edges_of_its_image(side):
    frame = pygame.transform.smoothscale(assets.load_image("ui/avatar_frame.png"), (side, side))

    ring = frame.get_bounding_rect(min_alpha=100)

    assert ring.left >= 1 and ring.top >= 1
    assert ring.right <= side - 1 and ring.bottom <= side - 1
