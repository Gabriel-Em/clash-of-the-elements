"""Measures whether this computer draws a busy match fast enough: python -m clash.client.render_check

The scene is the background, 60 cards, 8 turning cards, 500 particles, 6 large effects and a text field.
"""

import argparse
import random
import statistics
import time
from dataclasses import dataclass

import pygame
import pygame_gui

from clash.client import assets, look
from clash.client.display import Display, fit, initialize

DESIGN_SIZE = (1920, 1080)
# 60 frames per second
BUDGET_MS = 1000 / 60
# while textures and shaders are still being prepared
WARM_UP_FRAMES = 10


@dataclass(frozen=True)
class Report:
    size: tuple[int, int]
    frames: int
    median_ms: float
    # 95 of 100 frames are faster
    slow_ms: float


class Scene:
    def __init__(self, display: Display):
        self._display = display
        self._random = random.Random(1)
        self._background = display.texture(assets.load_image("backgrounds/match_arena_1.jpg"))
        card = assets.load_image("frames/creature_fire.png")
        self._card = display.texture(pygame.transform.smoothscale(card, (256, 358)))
        self._particle = display.texture(assets.load_image("vfx/vfx_glow.png"), additive=True)
        self._effect = display.texture(assets.load_image("vfx/vfx_impact.png"), additive=True)
        self._places = [
            (self._random.uniform(100, 1820), self._random.uniform(100, 980), self._random.uniform(0, 360))
            for _ in range(500)
        ]
        self._ui = pygame_gui.UIManager(display.canvas.get_size(), look.THEME)
        self._field = pygame_gui.elements.UITextEntryLine(pygame.Rect(600, 420, 400, 50), self._ui)
        self._field.set_text("Type here")
        self._ui.set_focus_set(self._field)

    def handle_event(self, event: pygame.Event) -> None:
        self._ui.process_events(self._display.on_canvas(event, self._display.canvas.get_size()))

    def draw(self, seconds: float) -> None:
        display = self._display
        display.canvas.fill("#0c1220")
        self._ui.update(seconds)
        self._ui.draw_ui(display.canvas)
        display.draw_canvas()

        area = fit(DESIGN_SIZE, display.size)
        scale = area.width / DESIGN_SIZE[0]

        def put(texture, x, y, width, height, angle=0.0, opacity=1.0):
            center = area.left + x * scale, area.top + y * scale
            display.draw(texture, center, (width * scale, height * scale), angle, opacity)

        put(self._background, 960, 540, *DESIGN_SIZE, opacity=0.8)
        turn = time.perf_counter() * 60
        for x, y, _ in self._places[:60]:
            put(self._card, x, y, 128, 179)
        for x, y, angle in self._places[60:68]:
            put(self._card, x, y, 160, 224, angle + turn)
        for x, y, _ in self._places:
            put(self._particle, x, y, 64, 64, opacity=0.4)
        for x, y, angle in self._places[68:74]:
            put(self._effect, x, y, 384, 384, angle + turn, 0.5)


def measure(size: tuple[int, int], frames: int, hidden: bool) -> Report:
    display = Display("Rendering check", look.LOGICAL_SIZE, size=size, hidden=hidden, vsync=False)
    try:
        scene = Scene(display)
        times = []
        for number in range(WARM_UP_FRAMES + frames):
            for event in pygame.event.get():
                scene.handle_event(event)
            started = time.perf_counter()
            scene.draw(1 / 60)
            # reading a pixel waits until the graphics card is done
            display.pixel((0, 0))
            display.present()
            if number >= WARM_UP_FRAMES:
                times.append((time.perf_counter() - started) * 1000)
        times.sort()
        return Report(size, frames, statistics.median(times), times[min(len(times) - 1, len(times) * 95 // 100)])
    finally:
        display.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m clash.client.render_check", description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=int, default=300, help="for each size (default: %(default)s)")
    parser.add_argument("--hidden", action="store_true", help="don't show the window")
    arguments = parser.parse_args()

    initialize()
    too_slow = False
    try:
        for size in ((1280, 720), (1920, 1080), (2560, 1440)):
            report = measure(size, arguments.frames, arguments.hidden)
            too_slow |= report.slow_ms > BUDGET_MS
            print(
                f"{size[0]}x{size[1]}: median {report.median_ms:.1f} ms, 95% of frames within {report.slow_ms:.1f} ms",
                flush=True,
            )
    finally:
        pygame.quit()
    print("Too slow for 60 frames per second." if too_slow else "Fast enough for 60 frames per second.")
    raise SystemExit(int(too_slow))


if __name__ == "__main__":
    main()
