"""The viewer that plays one animation over and over, in `tools/animations.py`."""

import pygame
import pytest
from window import NoScreen

from clash.client import match_overlays
from clash.client.painter import Painter
from clash.client.preferences import Speed
from tools.animations import KEYS, SCENARIOS, Viewer

FRAME = 1 / 30


def play(viewer, seconds):
    """Returns the cues given while the time passes, and whether anything was being shown."""
    cues, busy = [], False
    for _ in range(round(seconds / FRAME)):
        viewer.step(FRAME)
        viewer.draw()
        cues += viewer.cues
        busy = busy or viewer.is_playing
    return cues, busy


def press(viewer, key):
    viewer.handle(pygame.Event(pygame.KEYDOWN, key=key))


@pytest.mark.parametrize("name", [scenario.name for scenario in SCENARIOS if not scenario.idle])
def test_every_animation_of_the_viewer_plays_on_the_match_screen(name):
    viewer = Viewer(NoScreen())
    viewer.choose(next(index for index, scenario in enumerate(SCENARIOS) if scenario.name == name))

    cues, busy = play(viewer, 6.0)

    # particles are no matter of the match, so the screen shows nothing for them
    assert busy or cues or len(viewer.particles)


def test_animation_starts_over_once_it_has_ended():
    viewer = Viewer(NoScreen())
    viewer.choose(next(index for index, scenario in enumerate(SCENARIOS) if scenario.name == "Summon a creature"))

    cues, _ = play(viewer, 12.0)

    assert cues.count("card_landed") >= 2


def test_pausing_holds_the_animation_and_a_single_step_moves_it_on():
    viewer = Viewer(NoScreen())
    viewer.choose(next(index for index, scenario in enumerate(SCENARIOS) if scenario.name == "Summon a creature"))
    play(viewer, 0.9)
    press(viewer, pygame.K_SPACE)
    held = viewer.elapsed

    play(viewer, 2.0)
    assert viewer.elapsed == held
    press(viewer, pygame.K_PERIOD)
    viewer.step(FRAME)
    assert viewer.elapsed > held


def test_keys_change_the_animation_and_how_it_is_shown():
    viewer = Viewer(NoScreen())

    press(viewer, pygame.K_RIGHT)
    assert viewer.index == 1
    press(viewer, pygame.K_LEFT)
    press(viewer, pygame.K_LEFT)
    assert viewer.index == len(SCENARIOS) - 1
    press(viewer, pygame.K_r)
    assert viewer.app.preferences.reduced_motion
    press(viewer, pygame.K_s)
    assert viewer.pace == 0.25


def choose(viewer, name):
    viewer.choose(next(index for index, scenario in enumerate(SCENARIOS) if scenario.name == name))


@pytest.mark.parametrize("name", [scenario.name for scenario in SCENARIOS if not (scenario.particles or scenario.idle)])
def test_every_animation_also_plays_on_the_other_players_screen(name):
    viewer = Viewer(NoScreen())
    choose(viewer, name)
    viewer.step(FRAME)
    mine = viewer.app.screen
    press(viewer, pygame.K_v)

    cues, busy = play(viewer, 6.0)

    assert viewer.app.screen.controls.view.player != mine.controls.view.player
    assert busy or cues


def test_slow_and_fast_take_each_others_place():
    viewer = Viewer(NoScreen())

    press(viewer, pygame.K_s)
    press(viewer, pygame.K_f)
    assert (viewer.pace, viewer.app.preferences.animation_speed) == (1.0, Speed.FAST)
    press(viewer, pygame.K_s)
    assert (viewer.pace, viewer.app.preferences.animation_speed) == (0.25, Speed.NORMAL)


def test_the_mouse_is_nothing_to_the_screen_of_the_viewer(monkeypatch):
    """An arrow that follows the mouse while something is chosen would only be in the way, as the script chooses."""
    viewer = Viewer(NoScreen())
    choose(viewer, "Look at safeguards")
    arrows = []
    monkeypatch.setattr(match_overlays, "draw_arrow", lambda painter, start, end, length: arrows.append(end))
    viewer.step(0.3)
    viewer.draw()

    assert viewer.app.screen.controls.choice
    assert not arrows


def test_every_key_of_the_viewer_is_listed_on_the_screen(monkeypatch):
    viewer = Viewer(NoScreen())
    written = []
    original = Painter.text
    monkeypatch.setattr(
        Painter,
        "text",
        lambda painter, text, *arguments, **options: (
            written.append(text) or original(painter, text, *arguments, **options)
        ),
    )

    viewer.draw()

    assert {key for key, _ in KEYS} <= set(written)
    assert {meaning for _, meaning in KEYS} <= set(written)


def test_the_reckless_creature_of_the_viewer_rocks_while_it_is_watched():
    viewer = Viewer(NoScreen())
    choose(viewer, "Reckless creature")
    turned = []
    for _ in range(round(3.0 / FRAME)):
        viewer.step(FRAME)
        turned.append(viewer.app.screen.controls.shake)

    assert min(turned) < 0 < max(turned)
