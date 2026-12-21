"""Where everything lies in a match, in the units of the design. Pure arithmetic, without any drawing."""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import pygame

from clash.cards import Card, Element, Zone
from clash.client import style
from clash.client.card_faces import ASPECT, Face
from clash.rules import CardView, SideView, battle_row
from clash.rules.match import STARTING_SAFEGUARDS

SCREEN = pygame.Rect((0, 0), style.DESIGN_SIZE)

# the board, between the plates and the inspector on the left and the controls on the right
BOARD_LEFT, BOARD_WIDTH = 356, 1220
BACK_ROW_HEIGHT = 138
# from the middle line to the back row, so that the cards lie halfway between them
BATTLE_HEIGHT = 250


def _board(top: int, height: int, left: int = BOARD_LEFT, width: int = BOARD_WIDTH) -> pygame.Rect:
    return pygame.Rect(left, top, width, height)


def _back_row(top: int) -> dict[Zone, pygame.Rect]:
    return {
        Zone.MANA: _board(top, BACK_ROW_HEIGHT, 356, 314),
        # around the middle of the board, though what lies on its left is wider than what lies on its right
        Zone.SAFEGUARDS: _board(top, BACK_ROW_HEIGHT, 672, 588),
        # with its pile halfway between five safeguards and the graveyard
        Zone.DECK: _board(top, BACK_ROW_HEIGHT, 1301, 110),
        Zone.GRAVEYARD: _board(top, BACK_ROW_HEIGHT, 1462, 114),
    }


# the safeguards lie behind the battle zone, as seen from the middle. The middle lies above the middle of the screen:
# the opponent's hand shows only by half, and the own hand almost in full
OPPONENT_ZONES = _back_row(76) | {Zone.BATTLE: _board(218, BATTLE_HEIGHT)}
OWN_ZONES = {Zone.BATTLE: _board(476, BATTLE_HEIGHT)} | _back_row(730) | {Zone.HAND: _board(872, 208)}

# where the opponent's hand hangs in from the top, which an arrow attacks the opponent on, also without cards in it
OPPONENT_HAND = pygame.Rect(626, 0, 680, OPPONENT_ZONES[Zone.MANA].top - 8)

RIBBON = pygame.Rect(392, 432, 1148, 80)
# between its gems and between its lines of light: one row of text as wide as it gets, or two small ones
RIBBON_TEXT = RIBBON.inflate(-88, -36)
# on the line that the background draws through the middle
ROPE = pygame.Rect(392, 470, 1148, 5)
# across the board where the two sides meet, at the height of the ribbon's middle
MIDDLE_LINE = pygame.Rect(250, RIBBON.centery - 1, 1340, 2)

OPPONENT_PLATE = pygame.Rect(18, 20, 320, 124)
OWN_PLATE = pygame.Rect(18, 936, 320, 124)
INSPECTED_CARD = pygame.Rect(18, 160, 320, 448)
INSPECTOR_NOTES = pygame.Rect(18, 620, 320, 300)
TURN_PANEL = pygame.Rect(1590, 20, 310, 216)
# the one that passes never moves; the others are stacked above it
PASS_BUTTON = pygame.Rect(1601, 435, 288, 74)
ACTION_BUTTONS = (pygame.Rect(1601, 314, 288, 62), pygame.Rect(1601, 244, 288, 62))
CHAT = pygame.Rect(1590, 618, 310, 378)
SURRENDER = pygame.Rect(1700, 1008, 200, 52)
SETTINGS = pygame.Rect(1634, 1008, 52, 52)

TRAY = pygame.Rect(BOARD_LEFT, 84, BOARD_WIDTH, 900)
OPPONENT_TRAY_TOP = TRAY.top + 74
OWN_TRAY_TOP = TRAY.top + 510
TRAY_ROW = 20

# card widths; heights follow from the proportions of the frames
BATTLE_WIDTH, BATTLE_MINIMUM = 140, 100
MANA_WIDTH, MANA_SMALL_WIDTH = 88, 48
# up to this many, mana lies in one row
MANA_ONE_ROW = 7
BACK_ROW_WIDTH = 94
SAFEGUARD_GAP = 20
HAND_WIDTH = 156
RAISED_WIDTH = 264
TRAY_WIDTH = 124
ENLARGED_WIDTH = 540
OPPONENT_HAND_WIDTH = 92
ENGAGED_ANGLE = 90.0
FAN_ANGLE = 6.0
FAN_DROP = 14
# a held card leans as if it pointed away from this spot far below the middle of the hand, and never further than this
TILT_PIVOT = (OWN_ZONES[Zone.HAND].centerx, SCREEN.bottom + 700)
MAX_TILT = 30.0

ELEMENT_ORDER = {element: index for index, element in enumerate(Element)}


def card_size(width: int) -> tuple[int, int]:
    return width, round(width * ASPECT)


# a broken safeguard that its owner looks at, large and on the left of the middle of the board
REVEALED_WIDTH = 250
REVEALED = pygame.Rect((0, 0), card_size(REVEALED_WIDTH))
REVEALED.center = (620, RIBBON.centery)
# where the ribbon writes meanwhile: to the right of that card
RIBBON_TEXT_BESIDE = pygame.Rect(
    REVEALED.right + 20, RIBBON_TEXT.top, RIBBON_TEXT.right - REVEALED.right - 20, RIBBON_TEXT.height
)


class Round(pygame.Rect):
    """The square around a circle, whose points are only those of the circle."""

    @property
    def radius(self) -> float:
        return self.width / 2

    def collidepoint(self, *point) -> bool:
        x, y = point[0] if len(point) == 1 else point
        return (x - self.centerx) ** 2 + (y - self.centery) ** 2 <= self.radius**2


def round_at(center: tuple[int, int], diameter: int) -> Round:
    rect = Round(0, 0, diameter, diameter)
    rect.center = center
    return rect


# the player's portrait in its round frame, as large as it comes to meet a direct attack. At rest it lies in the row of
# the back row of its side where the safeguards would be, which a player with none left no longer has, clear of the
# cards of the battle zone
PORTRAIT_SIZE = 220
OPPONENT_PORTRAIT = round_at((OPPONENT_HAND.centerx, 120), PORTRAIT_SIZE)
# in the middle of what lies under the battle zone: the back row of the player and the hand, with no safeguards and a
# hand that has slid away
OWN_PORTRAIT = round_at(
    (OWN_ZONES[Zone.HAND].centerx, (OWN_ZONES[Zone.BATTLE].bottom + SCREEN.bottom) // 2), PORTRAIT_SIZE
)
# how far the cards of the hand slide away while the portrait comes: the own ones down, the opponent's ones up
HAND_SLIDE = 250
OPPONENT_HAND_SLIDE = 130


# how far a guard reaches around what it guards: a rectangle around a card, a circle around the portrait
GUARD_MARGIN = 6
# where a Defender is dragged to block an attack on the player
OWN_GUARD = round_at(OWN_PORTRAIT.center, PORTRAIT_SIZE + 2 * GUARD_MARGIN)


def portrait(own: bool, progress: float = 1.0) -> Round:
    """Where the portrait is while it slides in from the edge of the screen: out of view at 0, at rest at 1."""
    rest = OWN_PORTRAIT if own else OPPONENT_PORTRAIT
    hidden = SCREEN.bottom - rest.top if own else -rest.bottom
    return round_at((rest.centerx, rest.centery + round(hidden * (1 - progress))), PORTRAIT_SIZE)


@dataclass(frozen=True, eq=False)
class PlacedCard:
    view: CardView
    zone: Zone
    # of an engaged card, the rectangle after turning it
    rect: pygame.Rect
    # before turning
    size: tuple[int, int]
    face: Face
    # clockwise, in degrees
    angle: float = 0.0
    # overlapped by its neighbor, which hides what is in its middle
    crowded: bool = False
    # a destroyed card that is still seen in the battle zone, with the power that it had
    fallen_power: int | None = None

    def contains(self, point: tuple[int, int]) -> bool:
        turned = math.radians(-self.angle)
        x, y = point[0] - self.rect.centerx, point[1] - self.rect.centery
        along, down = x * math.cos(turned) - y * math.sin(turned), x * math.sin(turned) + y * math.cos(turned)
        width, height = self.size
        return -width / 2 <= along < width / 2 and -height / 2 <= down < height / 2


def topmost(cards: Sequence[PlacedCard], point: tuple[int, int]) -> PlacedCard | None:
    """Cards that lie on top of others come later."""
    return next((placed for placed in reversed(cards) if placed.contains(point)), None)


def spread(area: pygame.Rect, sizes: Sequence[tuple[int, int]], gap: int, centered: bool) -> list[pygame.Rect]:
    """Places cards in a row. If there is not enough room, they overlap evenly and all stay inside the area."""
    if not sizes:
        return []
    steps = [width + gap for width, _ in sizes[:-1]]
    last_width = sizes[-1][0]
    room = area.width - last_width
    scale = min(1.0, room / sum(steps)) if steps else 1.0
    left = area.left + (max(0, room - sum(steps)) // 2 if centered else 0)

    rects = []
    offset = 0.0
    for index, (width, height) in enumerate(sizes):
        rects.append(pygame.Rect(round(left + offset), area.centery - height // 2, width, height))
        offset += steps[index] * scale if index < len(steps) else 0
    return rects


def place_side(side: SideView, own: bool, cards: Mapping[int, Card]) -> list[PlacedCard]:
    """Everything of one player that lies on the board."""
    zones = OWN_ZONES if own else OPPONENT_ZONES
    # a destroyed card that is still in the battle zone isn't seen where it went yet
    fallen = {card.uid: card.power for card in side.fallen}
    mana = [card for card in side.mana if card.uid not in fallen]
    pile = pile_of(side)[-1:]
    return [
        *_place_mana(mana_order(mana, cards), zones[Zone.MANA]),
        *_place_safeguards(side.safeguards, zones[Zone.SAFEGUARDS]),
        *(
            replace(placed, fallen_power=fallen.get(placed.view.uid))
            for placed in _place_battle(battle_row(side), zones[Zone.BATTLE])
        ),
        *_row(pile, Zone.GRAVEYARD, zones[Zone.GRAVEYARD], BACK_ROW_WIDTH, Face.COMPACT, 0, True),
    ]


def pile_of(side: SideView) -> list[CardView]:
    """The cards that are seen in the graveyard."""
    fallen = {card.uid for card in side.fallen}
    return [card for card in side.graveyard if card.uid not in fallen]


def mana_order(mana: Iterable[CardView], cards: Mapping[int, Card]) -> list[CardView]:
    """By element, and within an element in the order it was played, so that engaging and readying move nothing."""
    return sorted(mana, key=lambda view: ELEMENT_ORDER[cards[view.card].element])


def _row(
    views: Sequence[CardView], zone: Zone, area: pygame.Rect, width: int, face: Face, gap: int, centered: bool
) -> list[PlacedCard]:
    size = card_size(width)
    sizes = [size[::-1] if view.engaged else size for view in views]
    rects = spread(area, sizes, gap, centered)
    return [
        PlacedCard(view, zone, rect, size, face, ENGAGED_ANGLE if view.engaged else 0.0)
        for view, rect in zip(views, rects)
    ]


def _place_mana(views: Sequence[CardView], area: pygame.Rect) -> list[PlacedCard]:
    inner = area.inflate(-8, 0)
    if len(views) <= MANA_ONE_ROW:
        return _row(views, Zone.MANA, inner, MANA_WIDTH, Face.MANA, 6, False)
    in_first = (len(views) + 1) // 2
    placed = []
    for index, part in enumerate((views[:in_first], views[in_first:])):
        half = pygame.Rect(inner.left, inner.top + index * inner.height // 2, inner.width, inner.height // 2)
        placed += _row(part, Zone.MANA, half, MANA_SMALL_WIDTH, Face.MANA, 4, False)
    return placed


def _place_safeguards(views: Iterable[CardView], area: pygame.Rect) -> list[PlacedCard]:
    """Each lies at the place of its number. There are places for at least as many as a match starts with."""
    # by number and not by age, so that none is completely covered where they overlap
    views = sorted(views, key=lambda view: view.safeguard_number)
    count = max([STARTING_SAFEGUARDS, *(view.safeguard_number for view in views)])
    size = card_size(BACK_ROW_WIDTH)
    places = spread(area.inflate(-8, 0), [size] * count, SAFEGUARD_GAP, centered=True)
    # a little overlap still leaves the number in the middle to be seen
    crowded = places[1].left - places[0].left < size[0] * 0.64
    return [
        PlacedCard(view, Zone.SAFEGUARDS, places[view.safeguard_number - 1], size, Face.COMPACT, crowded=crowded)
        for view in views
    ]


def _place_battle(views: Sequence[CardView], area: pygame.Rect) -> list[PlacedCard]:
    if not views:
        return []
    inner = area.inflate(-24, 0)
    gap = 14
    engaged = sum(view.engaged for view in views)
    # widths of one card that all cards together take
    units = len(views) - engaged + engaged * ASPECT
    width = math.floor((inner.width - gap * (len(views) - 1)) / units) - 1
    width = max(BATTLE_MINIMUM, min(BATTLE_WIDTH, width))
    return _row(views, Zone.BATTLE, inner, width, Face.COMPACT, gap, True)


def place_hand(views: Sequence[CardView]) -> list[PlacedCard]:
    """A fan, of which the screen shows the top."""
    size = card_size(HAND_WIDTH)
    area = OWN_ZONES[Zone.HAND].inflate(-40, 0)
    middle = (len(views) - 1) / 2
    placed = []
    for index, (view, rect) in enumerate(zip(views, spread(area, [size] * len(views), -22, centered=True))):
        # -1 at the left end, 1 at the right
        place = (index - middle) / max(middle, 2)
        rect.top = OWN_ZONES[Zone.HAND].top + round(abs(place) ** 2 * FAN_DROP)
        placed.append(PlacedCard(view, Zone.HAND, rect, size, Face.FULL, place * FAN_ANGLE))
    return placed


def guards_on(attacked: Sequence[pygame.Rect]) -> list[pygame.Rect]:
    """Where a Defender is dragged to block: on each attacked card, a little larger than it, or for an attack on the
    player, on their portrait."""
    if attacked:
        return [rect.inflate(2 * GUARD_MARGIN, 2 * GUARD_MARGIN) for rect in attacked]
    return [OWN_GUARD]


def held_tilt(point: tuple[float, float]) -> float:
    """The angle of a card held at this point: straight in front of the hand, leaning to the side it is moved to."""
    across, up = point[0] - TILT_PIVOT[0], TILT_PIVOT[1] - point[1]
    angle = math.degrees(math.atan2(across, up))
    return max(-MAX_TILT, min(MAX_TILT, angle))


def raised(placed: PlacedCard) -> PlacedCard:
    """A card of the hand while the mouse is on it."""
    rect = pygame.Rect((0, 0), card_size(RAISED_WIDTH))
    rect.midbottom = placed.rect.centerx, SCREEN.bottom - 6
    return PlacedCard(placed.view, placed.zone, rect, rect.size, placed.face)


def opponent_hand(count: int) -> list[tuple[pygame.Rect, float]]:
    """Backs that hang in from the top, with their angles."""
    size = card_size(OPPONENT_HAND_WIDTH)
    area = pygame.Rect(0, 0, 680, size[1])
    area.centerx = OPPONENT_ZONES[Zone.BATTLE].centerx
    rects = spread(area, [size] * count, -26, centered=True)
    middle = (count - 1) / 2
    backs = []
    for index, rect in enumerate(rects):
        place = (index - middle) / max(middle, 2)
        rect.bottom = OPPONENT_ZONES[Zone.MANA].top - 12 - round(abs(place) ** 2 * 10)
        backs.append((rect, -place * FAN_ANGLE))
    return backs


def deck_pile(rect: pygame.Rect, count: int) -> list[pygame.Rect]:
    """The cards that show of a deck, from the bottom one, which lies in line with the row, each a little up and to
    the left. An empty deck shows none."""
    if not count:
        return []
    layers = min(3, (count + 9) // 10)
    return [rect.move(-3 * layer, -2 * layer) for layer in range(layers + 1)]


def deck_top(rect: pygame.Rect, count: int) -> pygame.Rect:
    pile = deck_pile(rect, count)
    return pile[-1] if pile else rect


def place_tray(views: Sequence[CardView], top: int) -> list[PlacedCard]:
    size = card_size(TRAY_WIDTH)
    placed = []
    for start in range(0, len(views), TRAY_ROW):
        area = pygame.Rect(TRAY.left + 24, top, TRAY.width - 48, size[1])
        row = views[start : start + TRAY_ROW]
        for view, rect in zip(row, spread(area, [size] * len(row), 10, centered=False)):
            placed.append(PlacedCard(view, Zone.GRAVEYARD, rect, size, Face.FULL))
        top += size[1] + 12
    return placed


def avatar(plate: pygame.Rect) -> pygame.Rect:
    return pygame.Rect(plate.left + 8, plate.centery - 52, 104, 104)
