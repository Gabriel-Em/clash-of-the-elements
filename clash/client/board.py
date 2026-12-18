"""The board of a match: the cards of one view, where the layout puts them, and how they are drawn."""

import functools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import pygame

from clash.cards import Card, Zone, load_cards
from clash.client import layout, style
from clash.client.keywords import keywords_of
from clash.client.layout import OPPONENT_HAND, OPPONENT_ZONES, OWN_ZONES, PlacedCard
from clash.client.match_controls import MatchControls
from clash.client.match_moves import Area
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.rules import MatchView

# a card that can't be chosen steps back
DIMMED = "#56606e"
# icons of keywords on a card in the battle zone
MARK_SIDE = 30
MOST_MARKS = 3


@functools.cache
def collection() -> Mapping[int, Card]:
    return load_cards()


@dataclass(frozen=True)
class Highlight:
    color: str
    reach: int
    pulses: bool = False


CLICKABLE = Highlight(style.CYAN, reach=24, pulses=True)
SELECTED = Highlight(style.GOLD, reach=26)
ATTACKER = Highlight(style.DANGER, reach=22)
ATTACKED = Highlight(style.WARNING, reach=22)
GRANTED = Highlight(style.GOOD, reach=22)
ZONE_OF = {Area.MANA: Zone.MANA, Area.BATTLE: Zone.BATTLE}


@dataclass(frozen=True)
class InPlace:
    """What draws some of the board's cards instead of the board, such as a card on its way: each at the depth of the
    card it stands in for, so that what lies on top of it stays on top."""

    cards: Mapping[int, Callable[[], None]] = field(default_factory=dict)
    # under every card, such as the top of a graveyard that a card arriving there covers
    beneath: Sequence[Callable[[], None]] = ()
    # over the cards, but under what the screen puts over the board, such as the ribbon
    over_cards: Callable[[], None] | None = None


def pulse() -> float:
    """From 0 to 1 and back."""
    return 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / (style.PULSE * 1000) * 2 * math.pi)


class Board:
    """Shows one view of the match. Cards that lie on top of others come later in `cards`."""

    def __init__(self, view: MatchView):
        self.view = view
        cards = collection()
        self.cards: list[PlacedCard] = [
            *layout.place_side(view.opponent, False, cards),
            *layout.place_side(view.own, True, cards),
            *layout.place_hand(view.own.hand),
        ]

    def card_at(self, position: tuple[int, int], hovered: int | None = None) -> PlacedCard | None:
        """A card of the hand that the mouse has raised also counts where it has risen to."""
        found = layout.topmost(self.cards, position)
        if hovered is None or (found and found.zone is Zone.HAND):
            return found
        for placed in self.cards:
            if placed.view.uid == hovered and placed.zone is Zone.HAND and layout.raised(placed).contains(position):
                return placed
        return found

    def is_graveyard(self, position: tuple[int, int]) -> bool:
        return any(zones[Zone.GRAVEYARD].collidepoint(position) for zones in (OPPONENT_ZONES, OWN_ZONES))

    def draw(
        self,
        painter: Painter,
        controls: MatchControls,
        hovered: int | None,
        hidden: frozenset[int] = frozenset(),
        in_place: InPlace = InPlace(),
    ) -> None:
        """Hidden cards are left out, because something else draws them."""
        # none of what is drawn apart from the cards can be chosen
        shade = DIMMED if controls.choice else "white"
        backs = layout.opponent_hand(self.view.opponent.hand_count)
        moves = controls.moves
        if moves.over is Area.OPPONENT and Area.OPPONENT in moves.open_targets:
            # the arrow attacks the opponent there
            for rect, angle in backs:
                painter.halo(rect.center, rect.size, ATTACKER.color, ATTACKER.reach, angle)
            if not backs:
                rect = OPPONENT_HAND
                painter.halo(rect.center, rect.size, ATTACKER.color, ATTACKER.reach, strength=0.8, hollow=True)
        for rect, angle in backs:
            painter.card(None, layout.Face.COMPACT, rect.center, rect.size, angle, color=shade)
        _draw_zone_lights(painter, controls)
        for side, zones in ((self.view.opponent, OPPONENT_ZONES), (self.view.own, OWN_ZONES)):
            _draw_places(painter, zones)
            _draw_deck(painter, zones[Zone.DECK], side.deck_count, shade)

        shown = [placed for placed in self.cards if placed.view.uid not in hidden]
        # a card of the hand that the mouse raises comes over everything of the board, the counts too
        rising = [placed for placed in shown if placed.view.uid == hovered and placed.zone is Zone.HAND]
        for draw in in_place.beneath:
            draw()
        draw_cards(painter, [placed for placed in shown if placed not in rising], controls, hovered, in_place)
        for side, zones in ((self.view.opponent, OPPONENT_ZONES), (self.view.own, OWN_ZONES)):
            if side.graveyard:
                _draw_count(painter, zones[Zone.GRAVEYARD], len(side.graveyard), shade)
        draw_cards(painter, rising, controls, hovered)
        if in_place.over_cards:
            in_place.over_cards()


class GraveyardView:
    """All the cards of both graveyards, in a tray in front of the board."""

    def __init__(self, view: MatchView):
        self._view = view
        self.cards: list[PlacedCard] = [
            *layout.place_tray(view.opponent.graveyard, layout.OPPONENT_TRAY_TOP),
            *layout.place_tray(view.own.graveyard, layout.OWN_TRAY_TOP),
        ]

    def card_at(self, position: tuple[int, int], hovered: int | None = None) -> PlacedCard | None:
        return layout.topmost(self.cards, position)

    def draw(self, painter: Painter, controls: MatchControls, hovered: int | None) -> None:
        painter.shade(0.6)
        painter.panel(layout.TRAY, opacity=0.97)
        for side, title, top in (
            (self._view.opponent, "Your opponent's graveyard", layout.OPPONENT_TRAY_TOP),
            (self._view.own, "Your graveyard", layout.OWN_TRAY_TOP),
        ):
            position = layout.TRAY.left + 28, top - 30
            painter.text(f"{title} ({len(side.graveyard)})", position, style.HEADING, style.GOLD, Typeface.DISPLAY)
            if not side.graveyard:
                painter.text("No cards yet.", (position[0], top + 60), style.BODY, style.FAINT_TEXT)
        draw_cards(painter, self.cards, controls, hovered)


def _draw_places(painter: Painter, zones: Mapping[Zone, pygame.Rect]) -> None:
    for zone, icon in ((Zone.MANA, "icon_mana"), (Zone.GRAVEYARD, "icon_discard")):
        rect = zones[zone]
        painter.nine_slice("tooltip_9slice", rect, 14, opacity=0.3)
        mark = pygame.Rect(0, 0, 44, 44)
        mark.center = rect.center
        painter.image(f"icons/{icon}.png", mark, opacity=0.18)


def _draw_deck(painter: Painter, rect: pygame.Rect, count: int, shade: str) -> None:
    size = layout.card_size(layout.BACK_ROW_WIDTH)
    top_card = layout.deck_top(rect, count)
    for card in layout.deck_pile(rect, count):
        # the bottom of the pile is darker
        color = "white" if card == top_card else "#606a78"
        painter.card(None, layout.Face.COMPACT, card.center, size, color=_shaded(color, shade))
    _draw_count(painter, top_card, count, shade)


def _draw_count(painter: Painter, rect: pygame.Rect, count: int, shade: str) -> None:
    label = pygame.Rect(0, 0, 50, 30)
    label.midbottom = rect.centerx, rect.bottom - 4
    painter.nine_slice("tooltip_9slice", label, 10, color=shade)
    painter.number(str(count), label.center, style.BODY, _shaded(style.TEXT, shade), Typeface.DISPLAY)


def draw_cards(
    painter: Painter,
    cards: Sequence[PlacedCard],
    controls: MatchControls,
    hovered: int | None,
    in_place: InPlace = InPlace(),
) -> None:
    lit = highlights(controls)
    # the card under the mouse comes to the front, so that it can be seen among overlapping ones
    for placed in sorted(cards, key=lambda placed: placed.view.uid == hovered):
        if draw := in_place.cards.get(placed.view.uid):
            draw()
        else:
            _draw_card(painter, placed, controls, lit.get(placed.view.uid), placed.view.uid == hovered)


def glowing_zones(controls: MatchControls) -> set[Zone]:
    """The player's own zones that the held card can be let go on."""
    return {ZONE_OF[area] for area in controls.moves.open_areas}


def zone_lights(controls: MatchControls) -> dict[Zone, tuple[str, float]]:
    """The player's own zones that light up for a card of the hand, held or not, with color and strength. Nothing
    lights up for what is let go on cards, such as a Defender."""
    moves = controls.moves
    if moves.holding is None:
        return {Zone.MANA: (CLICKABLE.color, 0.2 + 0.35 * pulse())} if moves.invites_mana else {}
    if moves.aims_at_cards():
        return {}
    zones = glowing_zones(controls)
    under = ZONE_OF.get(moves.over)
    lights = {}
    for zone in zones | ({under} if under else set()):
        if zone not in zones:
            lights[zone] = style.DANGER, 0.8
        elif zone == under:
            lights[zone] = style.GOLD, 1.0
        else:
            lights[zone] = CLICKABLE.color, 0.6 + 0.4 * pulse()
    return lights


def _draw_zone_lights(painter: Painter, controls: MatchControls) -> None:
    held = controls.moves.holding is not None
    for zone, (color, strength) in zone_lights(controls).items():
        rect = OWN_ZONES[zone]
        # only a held card's zones reach as far as the light of a card
        reach = CLICKABLE.reach if held else 18
        painter.halo(rect.center, rect.size, color, reach, strength=strength, hollow=True)


def highlights(controls: MatchControls) -> Mapping[int, Highlight]:
    """By uid."""
    if controls.busy:
        return {}
    highlights = {}
    if controls.choice:
        in_graveyard = {card.uid for side in (controls.view.own, controls.view.opponent) for card in side.graveyard}
        # a card in a graveyard that asks, such as one that has just been destroyed, can't be chosen like the others
        # and dims like them; the card of the board that asks is where the arrow of the choice starts
        if controls.choice.source not in in_graveyard:
            highlights[controls.choice.source] = ATTACKER
    highlights |= {uid: CLICKABLE for uid in controls.clickable}
    moves = controls.moves
    if moves.holding is None:
        # a held card's targets light up instead
        highlights |= {uid: CLICKABLE for uid in moves.usable}
        paying = moves.selected
    else:
        # of the mana only what would pay, as a light on every one would hide it where cards are crowded
        paying = moves.paying or moves.selected
    if moves.aims_at_cards():
        # only what letting go would be on, as the arrow and the held card follow the mouse wherever it goes
        targets = moves.open_targets
        under = (moves.over,) if moves.over in targets and isinstance(moves.over, int) else ()
        highlights |= {uid: SELECTED for uid in (*moves.pinned, *under)}
        if moves.aiming:
            highlights[moves.holding] = ATTACKER
    decision = controls.view.decision
    if decision and decision.attack_target:
        highlights |= {uid: ATTACKED for uid in decision.attacked} | {decision.source: ATTACKER}
        if moves.would_block:
            # what letting go would save, and the two that would fight
            highlights |= {uid: GRANTED for uid in (moves.holding, decision.source, *decision.attacked)}
    return highlights | {uid: SELECTED for uid in (*controls.selected, *paying)}


def _draw_card(
    painter: Painter, placed: PlacedCard, controls: MatchControls, highlight: Highlight | None, hovered: bool
) -> None:
    is_raised = hovered and placed.zone is Zone.HAND
    if is_raised:
        placed = layout.raised(placed)
    card, center, size = placed.view, placed.rect.center, placed.size

    if highlight:
        strength = 0.6 + 0.4 * pulse() if highlight.pulses else 1.0
        painter.halo(center, size, highlight.color, highlight.reach, placed.angle, strength)
        # a tight bright edge inside the soft light
        painter.halo(center, size, highlight.color, 8, placed.angle, strength)
    elif hovered:
        painter.halo(center, size, style.TEXT, 10, placed.angle, 0.4)

    color = DIMMED if not is_raised and dims(controls, card.uid, highlight) else "white"
    is_revealed = controls.revealed_card is not None and card.uid == controls.choice.source
    shown = controls.revealed_card if is_revealed else card.card
    if shown is not None:
        printed = collection()[shown]
        painter.card(printed, placed.face, center, size, placed.angle, color=color)
        if placed.zone is Zone.BATTLE:
            _draw_marks(painter, placed, printed, color)
    elif card.safeguard_number:
        painter.safeguard(card.safeguard_number, center, size, color=color)
    else:
        painter.card(None, placed.face, center, size, placed.angle, color=color)

    if card.safeguard_number:
        # the number in the middle is covered where safeguards overlap, or turned face up
        if is_revealed or placed.crowded:
            # at the left, which still shows where they overlap. Face up, the cost is in the corner
            down = placed.rect.centery if shown is not None else placed.rect.top + 15
            badge = placed.rect.left + 15, down
            _draw_badge(painter, badge, str(card.safeguard_number), style.CYAN, 28, color)
    if controls.choice and controls.choice.ordered and card.uid in controls.selected:
        _draw_badge(painter, center, str(controls.selected.index(card.uid) + 1), style.GOLD, 58)


def dims(controls: MatchControls, uid: int, highlight: Highlight | None) -> bool:
    """While the player chooses, what can't be chosen steps back."""
    return bool(controls.choice) and not highlight and uid not in controls.clickable


@functools.cache
def _shaded(color: str, shade: str) -> pygame.Color:
    """The color as the shade dims it, as it does to the colors of images."""
    return pygame.Color([channel * by // 255 for channel, by in zip(pygame.Color(color), pygame.Color(shade))])


def _draw_badge(
    painter: Painter, center: tuple[int, int], text: str, color: str, side: int, shade: str = "white"
) -> None:
    rect = pygame.Rect(0, 0, side, side)
    rect.center = center
    painter.image("ui/icon_button.png", rect, color=shade)
    painter.text(text, center, round(side * 0.56), _shaded(color, shade), Typeface.DISPLAY, "center")


def _draw_marks(painter: Painter, placed: PlacedCard, printed: Card, shade: str) -> None:
    card, rect = placed.view, placed.rect
    for index, keyword in enumerate(keywords_of(printed)[:MOST_MARKS]):
        mark = pygame.Rect(0, 0, MARK_SIDE, MARK_SIDE)
        if card.engaged:
            mark.bottomleft = rect.left + 14 + index * (MARK_SIDE + 2), rect.bottom - 4
        else:
            mark.topright = rect.right - 4, rect.top + 46 + index * (MARK_SIDE + 2)
        painter.image("ui/icon_button.png", mark, color=shade)
        painter.image(f"icons/{keyword.icon}.png", mark.inflate(-10, -10), color=_shaded(style.KEYWORD, shade))
    if card.summoning_sick:
        sleep = pygame.Rect(0, 0, 54, 54)
        sleep.center = rect.center
        painter.image("ui/icon_button.png", sleep, opacity=0.85, color=shade)
        painter.image("icons/icon_summoning_sickness.png", sleep.inflate(-18, -18), color=_shaded("#c9b8ff", shade))
    if card.mana_on_destroy:
        grant = pygame.Rect(0, 0, 38, 38)
        grant.bottomright = rect.right - 2, rect.bottom - 34
        painter.image("ui/icon_button.png", grant, color=shade)
        painter.image("icons/icon_mana_on_destroy.png", grant.inflate(-12, -12), color=_shaded(style.GOOD, shade))
