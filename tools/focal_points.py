"""Sets the point of each artwork that its crops are centered on, while showing the card at every size it is drawn at.

The arrow keys nudge the point (with Shift, five times as far), and a click or a drag on the artwork puts it there.
Page Up, Page Down and Tab go from card to card, R puts the point back in the middle, S saves, Escape quits.
The points are saved to clash/client/focal_points.json.
"""

import argparse
import json
from collections.abc import Mapping

import pygame

from clash.client import assets, card_faces, layout, style
from clash.client.card_faces import Face
from clash.client.style import Typeface
from tools.gallery import listed_cards

MIDDLE = (0.5, 0.5)
STEP, BIG_STEP = 0.01, 0.05
WINDOW = (1600, 900)
ARTWORK = pygame.Rect(30, 70, 640, 640)
# where each face is shown, and how wide
SHOWN = (
    (Face.FULL, 320, (720, 70)),
    (Face.COMPACT, 230, (1070, 70)),
    (Face.FULL, layout.HAND_WIDTH, (1330, 70)),
    (Face.COMPACT, layout.BATTLE_WIDTH, (1330, 340)),
    (Face.MANA, layout.MANA_WIDTH, (1500, 340)),
)
CROPS = ((card_faces.FULL_ART, style.GOLD), (card_faces.COMPACT_ART, style.CYAN))
HELP = (
    "Arrows nudge the point, with Shift further. A click or a drag on the artwork puts it there.",
    "Page Up, Page Down and Tab change the card. R: back to the middle. S: save. Escape: quit.",
)


def nudge(point: tuple[float, float], dx: float, dy: float) -> tuple[float, float]:
    return _clamped(point[0] + dx), _clamped(point[1] + dy)


def point_at(position: tuple[int, int], area: pygame.Rect) -> tuple[float, float]:
    """The point of the artwork shown in the area that lies at the position."""
    return _clamped((position[0] - area.left) / area.width), _clamped((position[1] - area.top) / area.height)


def _clamped(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 2)


def to_json(points: Mapping[str, tuple[float, float]]) -> str:
    """In the file's format: sorted, one card per line, and without the cards whose point is the middle."""
    lines = [f"  {json.dumps(slug)}: [{x}, {y}]" for slug, (x, y) in sorted(points.items()) if (x, y) != MIDDLE]
    return "{\n" + ",\n".join(lines) + "\n}\n"


class Editor:
    def __init__(self) -> None:
        self.cards = listed_cards()
        self.points = dict(card_faces.focal_points())
        self.index = 0
        self.unsaved = False
        self.warned = False
        self._artworks: dict[str, pygame.Surface] = {}

    @property
    def point(self) -> tuple[float, float]:
        return self.points.get(self.cards[self.index].slug, MIDDLE)

    def move(self, point: tuple[float, float]) -> None:
        self.points[self.cards[self.index].slug] = point
        self.unsaved = True

    def save(self) -> None:
        card_faces.FOCAL_POINTS_FILE.write_text(to_json(self.points), encoding="utf-8")
        self.unsaved = False

    def handle(self, event: pygame.Event) -> bool:
        """False when the editor is to be closed."""
        if event.type == pygame.QUIT:
            return False
        if (
            event.type == pygame.MOUSEBUTTONDOWN
            and event.button == pygame.BUTTON_LEFT
            and ARTWORK.collidepoint(event.pos)
        ):
            self.move(point_at(event.pos, ARTWORK))
        elif event.type == pygame.MOUSEMOTION and event.buttons[0] and ARTWORK.collidepoint(event.pos):
            self.move(point_at(event.pos, ARTWORK))
        elif event.type == pygame.KEYDOWN:
            return self._key(event)
        return True

    def _key(self, event: pygame.Event) -> bool:
        if event.key == pygame.K_ESCAPE:
            if self.unsaved and not self.warned:
                self.warned = True
                return True
            return False
        self.warned = False
        step = BIG_STEP if event.mod & pygame.KMOD_SHIFT else STEP
        arrows = {
            pygame.K_LEFT: (-step, 0),
            pygame.K_RIGHT: (step, 0),
            pygame.K_UP: (0, -step),
            pygame.K_DOWN: (0, step),
        }
        if event.key in arrows:
            self.move(nudge(self.point, *arrows[event.key]))
        elif event.key in (pygame.K_PAGEDOWN, pygame.K_TAB):
            backwards = event.key == pygame.K_TAB and event.mod & pygame.KMOD_SHIFT
            self.index = (self.index + (-1 if backwards else 1)) % len(self.cards)
        elif event.key == pygame.K_PAGEUP:
            self.index = (self.index - 1) % len(self.cards)
        elif event.key == pygame.K_r:
            self.move(MIDDLE)
        elif event.key == pygame.K_s:
            self.save()
        return True

    def draw(self, screen: pygame.Surface) -> None:
        card = self.cards[self.index]
        screen.fill(style.SHADE)
        state = "not saved" if self.unsaved else "saved"
        x, y = self.point
        title = f"{self.index + 1}/{len(self.cards)}  {card.name} ({card.slug})  point {x:.2f}, {y:.2f}  {state}"
        _write(screen, title, (30, 22), Typeface.DISPLAY, 26, style.GOLD)
        if self.warned:
            _write(screen, "Not saved. S saves, Escape again quits.", (900, 22), Typeface.DISPLAY, 26, style.DANGER)

        artwork = self._artwork(card.slug)
        screen.blit(pygame.transform.smoothscale(artwork, ARTWORK.size), ARTWORK)
        size = artwork.get_size()
        for (_, _, width, height), color in CROPS:
            crop = card_faces.crop(size, (width, height), self.point)
            shown = pygame.Rect(
                ARTWORK.left + crop.left * ARTWORK.width // size[0],
                ARTWORK.top + crop.top * ARTWORK.height // size[1],
                crop.width * ARTWORK.width // size[0],
                crop.height * ARTWORK.height // size[1],
            )
            pygame.draw.rect(screen, color, shown, 3)
        dot = ARTWORK.left + self.point[0] * ARTWORK.width, ARTWORK.top + self.point[1] * ARTWORK.height
        pygame.draw.circle(screen, "black", dot, 9)
        pygame.draw.circle(screen, style.DANGER, dot, 6)

        for face, width, position in SHOWN:
            screen.blit(card_faces.render(card, face, width, focus=self.point), position)
        for number, line in enumerate(HELP):
            _write(screen, line, (30, 740 + 34 * number), Typeface.BODY, 22, style.TEXT)
        _write(
            screen,
            "Gold: the full card's window. Cyan: the battle zone's.",
            (30, 820),
            Typeface.BODY,
            22,
            style.SOFT_TEXT,
        )

    def _artwork(self, slug: str) -> pygame.Surface:
        if slug not in self._artworks:
            self._artworks[slug] = pygame.image.load(assets.card_art(slug))
        return self._artworks[slug]


def _write(
    screen: pygame.Surface, text: str, position: tuple[int, int], typeface: Typeface, size: int, color: str
) -> None:
    screen.blit(style.font(typeface, size).render(text, True, color), position)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tools.focal_points", description=__doc__.splitlines()[0])
    parser.parse_args()
    pygame.init()
    screen = pygame.display.set_mode(WINDOW)
    pygame.display.set_caption("Focal points")
    editor = Editor()
    clock = pygame.time.Clock()
    running = True
    while running:
        for event in pygame.event.get():
            running = running and editor.handle(event)
        editor.draw(screen)
        pygame.display.flip()
        clock.tick(30)
    pygame.quit()


if __name__ == "__main__":
    main()
