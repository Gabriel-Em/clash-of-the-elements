"""The board of a match: where every card lies, and how it is drawn."""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import pygame

from clash.cards import Zone
from clash.client.drawing import card_image, draw_glow, draw_panel, draw_text
from clash.client.look import GOLD, LOGICAL_SIZE, MUTED_TEXT, TEXT
from clash.client.match_controls import MatchControls
from clash.rules import CardView, MatchView, SideView
from clash.rules.match import STARTING_SAFEGUARDS

LEFT, WIDTH = 324, 992

# every size has the proportions of the card images
BATTLE_CARD = 82, 113
MANA_CARD = 67, 93
SMALL_CARD = 73, 101
HAND_CARD = 113, 156
GRAVEYARD_CARD = 109, 150



@dataclass(frozen=True)
class Highlight:
    color: str
    # width of the solid frame and of the light around it
    frame: int
    reach: int
    pulses: bool = False


CLICKABLE = Highlight("#35c8ff", frame=4, reach=24, pulses=True)
SELECTED = Highlight("#ffc933", frame=6, reach=30)
ATTACKER = Highlight("#ff4f40", frame=5, reach=26)
ATTACKED = Highlight("#ff9330", frame=5, reach=26)


def _row(top: int, height: int, left: int = LEFT, width: int = WIDTH) -> pygame.Rect:
    return pygame.Rect(left, top, width, height)


# zone rectangles of the opponent and of this player; on each side, the mana zone is farthest from the middle
OPPONENT_ZONES = {
    Zone.MANA: _row(10, 106),
    Zone.GRAVEYARD: _row(122, 112, LEFT, 96),
    Zone.DECK: _row(122, 112, LEFT + 102, 96),
    Zone.SAFEGUARDS: _row(122, 112, LEFT + 204, WIDTH - 204),
    Zone.BATTLE: _row(240, 124),
}
OWN_ZONES = {
    Zone.BATTLE: _row(368, 124),
    Zone.SAFEGUARDS: _row(498, 112, LEFT, WIDTH - 204),
    Zone.DECK: _row(498, 112, LEFT + WIDTH - 198, 96),
    Zone.GRAVEYARD: _row(498, 112, LEFT + WIDTH - 96, 96),
    Zone.MANA: _row(616, 106),
    Zone.HAND: _row(728, 164),
}
GRAVEYARD_VIEW = pygame.Rect(LEFT + 6, 70, WIDTH - 12, 780)

TINTS = {
    Zone.BATTLE: "#4a1f2bb0",
    Zone.MANA: "#1d3b2cb0",
    Zone.SAFEGUARDS: "#1d2f55b0",
    Zone.HAND: "#2b2f3db0",
    Zone.DECK: "#1b2233b0",
    Zone.GRAVEYARD: "#1b2233b0",
}
TITLES = {Zone.BATTLE: "BATTLE ZONE", Zone.MANA: "MANA", Zone.SAFEGUARDS: "SAFEGUARDS", Zone.HAND: "HAND"}


@dataclass(frozen=True)
class PlacedCard:
    view: CardView
    rect: pygame.Rect
    # before turning an engaged card
    size: tuple[int, int]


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


def _place(cards: Iterable[CardView], area: pygame.Rect, size: tuple[int, int], centered: bool) -> list[PlacedCard]:
    cards = list(cards)
    sizes = [size[::-1] if card.engaged else size for card in cards]
    rects = spread(area.inflate(-24, 0), sizes, 10, centered)
    return [PlacedCard(card, rect, size) for card, rect in zip(cards, rects)]


def _place_safeguards(cards: Iterable[CardView], area: pygame.Rect) -> list[PlacedCard]:
    """Each lies at the place of its number. There are places for at least as many as a match starts with."""
    # by number and not by age, so that none is completely covered where they overlap
    cards = sorted(cards, key=lambda card: card.safeguard_number)
    count = max([STARTING_SAFEGUARDS, *(card.safeguard_number for card in cards)])
    places = spread(area.inflate(-24, 0), [SMALL_CARD] * count, 48, centered=True)
    return [PlacedCard(card, places[card.safeguard_number - 1], SMALL_CARD) for card in cards]


class Board:
    """Shows one view of the match. Cards that lie on top of others come later in `cards`."""

    def __init__(self, view: MatchView):
        self._view = view
        self.cards: list[PlacedCard] = []
        for side, zones in ((view.opponent, OPPONENT_ZONES), (view.own, OWN_ZONES)):
            self.cards += _place(side.mana, zones[Zone.MANA], MANA_CARD, centered=False)
            self.cards += _place_safeguards(side.safeguards, zones[Zone.SAFEGUARDS])
            self.cards += _place(side.battle, zones[Zone.BATTLE], BATTLE_CARD, centered=True)
            self.cards += _place(side.graveyard[-1:], zones[Zone.GRAVEYARD], SMALL_CARD, centered=True)
        self.cards += _place(view.own.hand, OWN_ZONES[Zone.HAND], HAND_CARD, centered=True)

    def card_at(self, position: tuple[int, int]) -> PlacedCard | None:
        return _topmost(self.cards, position)

    def is_graveyard(self, position: tuple[int, int]) -> bool:
        return any(zones[Zone.GRAVEYARD].collidepoint(position) for zones in (OPPONENT_ZONES, OWN_ZONES))

    def draw(
        self,
        surface: pygame.Surface,
        controls: MatchControls,
        hovered: int | None,
        hidden: frozenset[int] = frozenset(),
    ) -> None:
        """Hidden cards are left out, because something else draws them."""
        for side, zones in ((self._view.opponent, OPPONENT_ZONES), (self._view.own, OWN_ZONES)):
            for zone, rect in zones.items():
                _draw_zone(surface, zone, rect)
            _draw_deck(surface, zones[Zone.DECK], side.deck_count)

        _draw_cards(surface, [card for card in self.cards if card.view.uid not in hidden], controls, hovered)
        for side, zones in ((self._view.opponent, OPPONENT_ZONES), (self._view.own, OWN_ZONES)):
            if side.graveyard:
                _draw_count(surface, zones[Zone.GRAVEYARD], str(len(side.graveyard)))


class GraveyardView:
    """All the cards of both graveyards, in front of the board."""

    CARDS_PER_ROW = 20

    def __init__(self, view: MatchView):
        self._view = view
        self.cards: list[PlacedCard] = []
        for side, top in ((view.opponent, GRAVEYARD_VIEW.top + 66), (view.own, GRAVEYARD_VIEW.top + 436)):
            self._place_side(side, top)

    def _place_side(self, side: SideView, top: int) -> None:
        for start in range(0, len(side.graveyard), self.CARDS_PER_ROW):
            row = pygame.Rect(GRAVEYARD_VIEW.left, top, GRAVEYARD_VIEW.width, GRAVEYARD_CARD[1])
            self.cards += _place(side.graveyard[start:][: self.CARDS_PER_ROW], row, GRAVEYARD_CARD, centered=False)
            top += GRAVEYARD_CARD[1] + 8

    def card_at(self, position: tuple[int, int]) -> PlacedCard | None:
        return _topmost(self.cards, position)

    def draw(self, surface: pygame.Surface, controls: MatchControls, hovered: int | None) -> None:
        shade = pygame.Surface((WIDTH + 8, LOGICAL_SIZE[1]), pygame.SRCALPHA)
        shade.fill("#05070dc0")
        surface.blit(shade, (LEFT - 4, 0))
        draw_panel(surface, GRAVEYARD_VIEW)
        for side, title, top in (
            (self._view.opponent, "Your opponent's graveyard", GRAVEYARD_VIEW.top + 34),
            (self._view.own, "Your graveyard", GRAVEYARD_VIEW.top + 404),
        ):
            draw_text(surface, f"{title} ({len(side.graveyard)})", (GRAVEYARD_VIEW.left + 14, top), 22, GOLD, bold=True)
        _draw_cards(surface, self.cards, controls, hovered)


def _topmost(cards: Sequence[PlacedCard], position: tuple[int, int]) -> PlacedCard | None:
    return next((placed for placed in reversed(cards) if placed.rect.collidepoint(position)), None)


# drawing


def _draw_zone(surface: pygame.Surface, zone: Zone, rect: pygame.Rect) -> None:
    tint = pygame.Surface(rect.size, pygame.SRCALPHA)
    pygame.draw.rect(tint, TINTS[zone], tint.get_rect(), border_radius=8)
    pygame.draw.rect(tint, "#3a4a6b", tint.get_rect(), width=1, border_radius=8)
    surface.blit(tint, rect)
    if zone in TITLES:
        draw_text(surface, TITLES[zone], (rect.right - 8, rect.top + 10), 11, MUTED_TEXT, bold=True, anchor="midright")


def _draw_deck(surface: pygame.Surface, rect: pygame.Rect, count: int) -> None:
    if count:
        card = pygame.Rect((0, 0), SMALL_CARD)
        card.center = rect.center
        # a thicker pile for a fuller deck
        for layer in range(min(3, (count + 9) // 10), 0, -1):
            pygame.draw.rect(surface, "#05070d", card.move(-2 * layer, 2 * layer), border_radius=3)
        surface.blit(card_image(None, SMALL_CARD), card)
    _draw_count(surface, rect, str(count))


def _draw_count(surface: pygame.Surface, rect: pygame.Rect, count: str) -> None:
    label = pygame.Rect(0, 0, 40, 26)
    label.midbottom = rect.centerx, rect.bottom - 8
    pygame.draw.rect(surface, "#0c1220", label, border_radius=13)
    draw_text(surface, count, label.center, 17, TEXT, bold=True, anchor="center")


def _draw_cards(
    surface: pygame.Surface, cards: Sequence[PlacedCard], controls: MatchControls, hovered: int | None
) -> None:
    highlights = _highlights(controls)
    # the card under the mouse comes to the front, so that it can be seen among overlapping ones
    for placed in sorted(cards, key=lambda placed: placed.view.uid == hovered):
        _draw_card(surface, placed, controls, highlights.get(placed.view.uid), placed.view.uid == hovered)


def _highlights(controls: MatchControls) -> Mapping[int, Highlight]:
    """By uid."""
    if controls.busy:
        return {}
    highlights = {controls.choice.source: ATTACKER} if controls.choice else {}
    highlights |= {uid: CLICKABLE for uid in controls.clickable}
    decision = controls.view.decision
    if decision and decision.attack_target:
        highlights |= {uid: ATTACKED for uid in decision.attacked} | {decision.source: ATTACKER}
    return highlights | {uid: SELECTED for uid in controls.selected}


def _draw_card(
    surface: pygame.Surface,
    placed: PlacedCard,
    controls: MatchControls,
    highlight: Highlight | None,
    hovered: bool,
) -> None:
    card, rect = placed.view, placed.rect
    is_revealed = controls.revealed_card is not None and card.uid == controls.choice.source
    image = card_image(controls.revealed_card if is_revealed else card.card, placed.size)
    if card.engaged:
        image = pygame.transform.rotate(image, -90)
    if highlight:
        # once every 1.2 seconds
        phase = pygame.time.get_ticks() / 1200 * 2 * math.pi
        strength = 0.75 + 0.25 * math.sin(phase) if highlight.pulses else 1.0
        draw_glow(surface, rect, highlight.color, highlight.reach, highlight.frame, strength)
    surface.blit(image, rect)
    if controls.choice and not highlight:
        # everything that can't be chosen steps back
        shade = pygame.Surface(rect.size, pygame.SRCALPHA)
        shade.fill("#05070d90")
        surface.blit(shade, rect)

    if card.safeguard_number:
        _draw_mark(surface, (rect.left + 14, rect.top + 14), str(card.safeguard_number), "#24304a")
    if card.summoning_sick:
        _draw_mark(surface, (rect.right - 13, rect.bottom - 13), "zz", "#5a4a86")
    if card.mana_on_destroy:
        _draw_mark(surface, (rect.right - 13, rect.top + 13), "M", "#2f7a45")

    if hovered:
        pygame.draw.rect(surface, TEXT, rect.inflate(2, 2), width=2, border_radius=4)
    if controls.choice and controls.choice.ordered and card.uid in controls.selected:
        _draw_mark(surface, rect.center, str(controls.selected.index(card.uid) + 1), "#96691d", radius=20)


def _draw_mark(
    surface: pygame.Surface, center: tuple[int, int], text: str, color: pygame.typing.ColorLike, radius: int = 11
) -> None:
    pygame.draw.circle(surface, color, center, radius)
    pygame.draw.circle(surface, TEXT, center, radius, width=1)
    draw_text(surface, text, center, radius + 2, TEXT, bold=True, anchor="center")
