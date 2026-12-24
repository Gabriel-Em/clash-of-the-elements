"""The board of a match: the cards of one view, where the layout puts them, and how they are drawn."""

import functools
import math
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace

import pygame

from clash.cards import Card, CardType, Zone, load_cards
from clash.client import layout, style
from clash.client.keywords import Shown, keywords_now, keywords_of
from clash.client.layout import OPPONENT_ZONES, OWN_ZONES, PlacedCard
from clash.client.match_controls import MatchControls
from clash.client.match_moves import Area
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.rules import CardState, CardView, MatchView

# a card that can't be chosen steps back
DIMMED = "#56606e"
# the icons of a card in the battle zone, on a card of the full width: their side and the room between them, where the
# first begins below the upper edge and how far they lie from the side edges, and how many an edge holds
MARK_SIDE, MARK_GAP, MARK_TOP, MARK_INSET = 28, 2, 46, 4
MARKS_PER_EDGE = 4
# what a mark of a Circuit that doesn't work is dimmed to
UNLIT = "#666a72"
CIRCUIT_ICON = "icon_circuit"
# between the cards of a row and the line that joins its Circuit creatures
RAIL_ROOM = 11
# of the card's width, the mark of a destroyed card
SKULL_WIDTH = 0.46
EYE_WIDTH = 0.52


@functools.cache
def collection() -> Mapping[int, Card]:
    return load_cards()


@dataclass(frozen=True)
class Highlight:
    color: str
    reach: int
    pulses: bool = False
    # a second light, closer to the card, that makes the first one stronger
    inner: int = 0
    strength: float = 1.0
    # a tight bright edge inside the soft light
    edge: bool = True


CLICKABLE = Highlight(style.CYAN, reach=24, pulses=True)
SELECTED = Highlight(style.GOLD, reach=26)
# what an arrow can be let go on: faint, so that the light of what it is over stands out
TARGET = Highlight(style.CYAN, reach=14, strength=0.55, edge=False)
ATTACKER = Highlight(style.DANGER, reach=22)
ATTACKED = Highlight(style.WARNING, reach=22)
GRANTED = Highlight(style.GOOD, reach=22)
# what a Defender held over its guard would save, as strong as the light around that Defender
DEFENDED = Highlight(style.GOLD, reach=34, inner=18)
ZONE_OF = {Area.MANA: Zone.MANA, Area.BATTLE: Zone.BATTLE}
# where a broken safeguard can be let go
REVEAL_ZONE_OF = {Area.BATTLE: Zone.BATTLE, Area.HAND: Zone.HAND}


@dataclass(frozen=True)
class InPlace:
    """What draws some of the board's cards instead of the board, such as a card on its way: each at the depth of the
    card it stands in for, so that what lies on top of it stays on top."""

    cards: Mapping[int, Callable[[], None]] = field(default_factory=dict)
    # under every card, such as the top of a graveyard that a card arriving there covers
    beneath: Sequence[Callable[[], None]] = ()
    # over the cards, but under what the screen puts over the board, such as the ribbon
    over_cards: Callable[[], None] | None = None
    # by uid, the power to show instead of the one of the board's state
    powers: Mapping[int, int] = field(default_factory=dict)
    # by uid, what auras and effects make of a card by now, while the match is shown going on
    states: Mapping[int, CardState] = field(default_factory=dict)
    # by uid, where a card that is on its way is at the moment; None until it has arrived
    moving: Mapping[int, pygame.Rect | None] = field(default_factory=dict)
    # the backs of the opponent's hand, as center, size and angle, while cards leave it or come to it
    backs: Sequence[tuple[tuple[float, float], tuple[float, float], float]] | None = None
    # by whether it is the player's own: what draws the pile of a deck instead of the board, such as a shuffle
    decks: Mapping[bool, Callable[[], None]] = field(default_factory=dict)


# of the cards under the top one of a deck's pile
DECK_SHADOW = "#606a78"
# a spell that has been cast, which lies in the battle zone until it has resolved
EMPTIED_SPELL = "#8d929c"

def pulse() -> float:
    """From 0 to 1 and back."""
    return 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / (style.PULSE * 1000) * 2 * math.pi)


class Board:
    """Shows one view of the match. Cards that lie on top of others come later in `cards`."""

    def __init__(self, view: MatchView):
        self.view = view
        # whether the cards of the hand are out of view, because the portrait has come to meet a direct attack
        self.hand_away = False
        cards = collection()
        self.cards: list[PlacedCard] = [
            *layout.place_side(view.opponent, False, cards),
            *layout.place_side(view.own, True, cards),
            *layout.place_hand(view.own.hand),
        ]

    def card_at(self, position: tuple[int, int], hovered: int | None = None) -> PlacedCard | None:
        """A card of the hand that the mouse has raised also counts where it has risen to."""
        # while the hand has slid away, none of its cards is there to be picked
        cards = [placed for placed in self.cards if placed.zone is not Zone.HAND] if self.hand_away else self.cards
        found = layout.topmost(cards, position)
        if hovered is None or self.hand_away or (found and found.zone is Zone.HAND):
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
        hand_drop: int = 0,
        hand_lift: int = 0,
    ) -> None:
        """Hidden cards are left out, because something else draws them. The cards of the own hand lie `hand_drop`
        lower, and the backs of the opponent's `hand_lift` higher."""
        # none of what is drawn apart from the cards can be chosen
        shade = DIMMED if focused(controls) else "white"
        backs = in_place.backs
        if backs is None:
            hand = layout.opponent_hand(self.view.opponent.hand_count)
            backs = [(rect.center, rect.size, angle) for rect, angle in hand]
        for (x, y), size, angle in backs:
            painter.card(None, layout.Face.COMPACT, (x, y - hand_lift), size, angle, color=shade)
        _draw_zone_lights(painter, controls)
        for own, side, zones in ((False, self.view.opponent, OPPONENT_ZONES), (True, self.view.own, OWN_ZONES)):
            _draw_places(painter, zones)
            _draw_deck(painter, zones[Zone.DECK], side.deck_count, shade, in_place.decks.get(own))

        shown = [placed for placed in self.cards if placed.view.uid not in hidden]
        # a card of the hand that the mouse raises comes over everything of the board, the counts too
        # unless something else draws it, such as the card flying back into the hand under the mouse
        rising = [
            placed
            for placed in shown
            if placed.view.uid == hovered and placed.zone is Zone.HAND and placed.view.uid not in in_place.cards
        ]
        for draw in in_place.beneath:
            draw()
        draw_cards(
            painter, [placed for placed in shown if placed not in rising], controls, hovered, in_place, hand_drop
        )
        self._draw_rails(painter, shown, controls, in_place)
        for side, zones in ((self.view.opponent, OPPONENT_ZONES), (self.view.own, OWN_ZONES)):
            # a card that is on its way there is counted once it has arrived
            if pile := [card for card in layout.pile_of(side) if in_place.moving.get(card.uid, True) is not None]:
                _draw_count(painter, zones[Zone.GRAVEYARD], len(pile), shade)
        draw_cards(painter, rising, controls, hovered)
        if in_place.over_cards:
            in_place.over_cards()


    def _draw_rails(
        self, painter: Painter, shown: Sequence[PlacedCard], controls: MatchControls, in_place: InPlace
    ) -> None:
        """Joins the creatures of a side whose Circuit works, along the outer edge of their row, from where each is at
        the moment."""
        for side, own in ((self.view.opponent, False), (self.view.own, True)):
            lit = set()
            for card in side.battle:
                state = in_place.states.get(card.uid) or controls.state(card.uid)
                if state and state.circuit:
                    lit.add(card.uid)
            controls.rails.forget(own, lit)
            joined = [
                (placed.view.uid, rect)
                for placed in shown
                if placed.view.uid in lit and (rect := in_place.moving.get(placed.view.uid, placed.rect))
            ]
            if len(joined) > 1:
                rails = controls.rails
                cards = [(rect, rails.grown(own, uid)) for uid, rect in joined]
                level = _draw_rail(painter, cards, own)
                for uid, rect in joined:
                    edge = rect.centerx, rect.bottom if own else rect.top
                    rails.remember(own, uid, (edge, (rect.centerx, level)))
                    if flash := rails.flash(own, uid):
                        # its mark flashes as the line reaches it
                        placed = next(placed for placed in shown if placed.view.uid == uid)
                        moved = replace(placed, rect=rect)
                        mark = _mark_place(moved, 0).center
                        painter.light("glow", mark, (70, 70), 0, flash, style.CYAN)
                        painter.light("spark", mark, (56, 56), 45 * flash, flash, "white")
            for path, out in controls.rails.fading(own):
                # on and off as it goes out
                if int(out * 14) % 3:
                    for start, end in zip(path, path[1:]):
                        _draw_wire(painter, start, end, 1 - out)


def _draw_rail(painter: Painter, cards: Sequence[tuple[pygame.Rect, float]], own: bool) -> int:
    """Each card with how far the line to it has grown: from a card that is on it, down, across and up into it.
    Returns the height of the line along the row."""
    level = (
        max(rect.bottom for rect, _ in cards) + RAIL_ROOM if own else min(rect.top for rect, _ in cards) - RAIL_ROOM
    )

    def edge(rect: pygame.Rect) -> tuple[int, int]:
        return rect.centerx, rect.bottom if own else rect.top

    full = [rect for rect, grown in cards if grown >= 1.0]
    there = full if len(full) > 1 else []
    if there:
        across = [rect.centerx for rect in there]
        _draw_wire(painter, (min(across), level), (max(across), level))
        for rect in there:
            _draw_wire(painter, edge(rect), (rect.centerx, level))
    # with no line yet, it starts from the one that was on it before, or else from the leftmost
    root = full[0] if full else min((rect for rect, _ in cards), key=lambda rect: rect.centerx)
    for rect, grown in cards:
        if rect in there or (not there and rect == root):
            continue
        start = min(there or [root], key=lambda other: abs(other.centerx - rect.centerx))
        path = [(start.centerx, level), (rect.centerx, level), edge(rect)]
        _draw_path(painter, path if there else [edge(start), *path], grown)
    return level


def _draw_path(painter: Painter, points: Sequence[tuple[int, int]], share: float) -> None:
    """This much of the way along the points, with sparks at its end while it grows."""
    legs = [(pygame.Vector2(start), pygame.Vector2(end)) for start, end in zip(points, points[1:])]
    left = share * sum(start.distance_to(end) for start, end in legs)
    tip = None
    for start, end in legs:
        length = start.distance_to(end)
        if left <= 0 or not length:
            continue
        reached = start.lerp(end, min(1.0, left / length))
        _draw_wire(painter, (round(start.x), round(start.y)), (round(reached.x), round(reached.y)))
        tip = reached
        left -= length
    if tip is not None and 0.0 < share < 1.0:
        turn = pygame.time.get_ticks() / 4
        painter.light("spark", tuple(tip), (46, 46), turn, 1.0, "white")
        painter.light("glow", tuple(tip), (60, 60), 0, 0.9, style.CYAN)


def _draw_wire(painter: Painter, start: tuple[int, int], end: tuple[int, int], strength: float = 1.0) -> None:
    """A straight line of light, made of short pieces: one image stretched over its length would fade at the ends."""
    begin, step = pygame.Vector2(start), pygame.Vector2(end) - start
    if not step.length():
        return
    angle = math.degrees(math.atan2(step.y, step.x))
    count = max(1, round(step.length() / 30))
    for index in range(count):
        middle = begin + step * ((index + 0.5) / count)
        painter.light("glow", middle, (step.length() / count * 3.2, 20), angle, 0.8 * strength, style.CYAN)
        painter.light("glow", middle, (step.length() / count * 2.6, 7), angle, strength, "#dffaff")


class GraveyardView:
    """All the cards of both graveyards, in a tray in front of the board."""

    def __init__(self, view: MatchView, first: Collection[int] = ()):
        """The cards that can be chosen come first, each side in the order that it has otherwise."""
        self._view = view
        self.cards: list[PlacedCard] = [
            *layout.place_tray(_first(view.opponent.graveyard, first), layout.OPPONENT_TRAY_TOP),
            *layout.place_tray(_first(view.own.graveyard, first), layout.OWN_TRAY_TOP),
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


class DeckView:
    """All the cards of the player's own deck while it is searched, in a tray in front of the board."""

    def __init__(self, cards: Sequence[CardView]):
        """In the order in which they are shown."""
        self.cards: list[PlacedCard] = layout.place_tray(cards, layout.OPPONENT_TRAY_TOP)

    def card_at(self, position: tuple[int, int], hovered: int | None = None) -> PlacedCard | None:
        return layout.topmost(self.cards, position)

    def draw(self, painter: Painter, controls: MatchControls, hovered: int | None) -> None:
        painter.shade(0.6)
        painter.panel(layout.TRAY, opacity=0.97)
        position = layout.TRAY.left + 28, layout.OPPONENT_TRAY_TOP - 30
        painter.text(f"Your deck ({len(self.cards)})", position, style.HEADING, style.GOLD, Typeface.DISPLAY)
        draw_cards(painter, self.cards, controls, hovered)


def _first(cards: Sequence[CardView], first: Collection[int]) -> list[CardView]:
    return sorted(cards, key=lambda card: card.uid not in first)


def _draw_places(painter: Painter, zones: Mapping[Zone, pygame.Rect]) -> None:
    for zone, icon in ((Zone.MANA, "icon_mana"), (Zone.GRAVEYARD, "icon_discard")):
        rect = zones[zone]
        painter.nine_slice("tooltip_9slice", rect, 14, opacity=0.3)
        mark = pygame.Rect(0, 0, 44, 44)
        mark.center = rect.center
        painter.image(f"icons/{icon}.png", mark, opacity=0.18)


def _draw_deck(
    painter: Painter, rect: pygame.Rect, count: int, shade: str, pile: Callable[[], None] | None = None
) -> None:
    """The pile is drawn by something else if given, and the count lies over it."""
    size = layout.card_size(layout.BACK_ROW_WIDTH)
    top_card = layout.deck_top(rect, count)
    if pile:
        pile()
    for card in () if pile else layout.deck_pile(rect, count):
        # the bottom of the pile is darker
        color = "white" if card == top_card else DECK_SHADOW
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
    hand_drop: int = 0,
) -> None:
    lit = highlights(controls, hovered)
    # the card under the mouse comes to the front, so that it can be seen among overlapping ones
    for placed in sorted(cards, key=lambda placed: placed.view.uid == hovered):
        if hand_drop and placed.zone is Zone.HAND:
            placed = replace(placed, rect=placed.rect.move(0, hand_drop))
        if draw := in_place.cards.get(placed.view.uid):
            draw()
        else:
            uid = placed.view.uid
            power = in_place.powers.get(uid)
            state = in_place.states.get(uid) or controls.state(uid)
            _draw_card(painter, placed, controls, lit.get(uid), uid == hovered, power, state)


def glowing_zones(controls: MatchControls) -> set[Zone]:
    """The player's own zones that the held card can be let go on."""
    return {ZONE_OF[area] for area in controls.moves.open_areas}


def zone_lights(controls: MatchControls) -> dict[Zone, tuple[str, float]]:
    """The player's own zones that light up for a card of the hand, held or not, with color and strength. Nothing
    lights up for what is let go on cards, such as a Defender."""
    moves = controls.moves
    if areas := moves.reveal_areas:
        # where a broken safeguard can go, whether it is held or not
        held_over = REVEAL_ZONE_OF.get(moves.over) if moves.holding is not None else None
        return {
            zone: (style.GOLD, 1.0) if zone is held_over else (CLICKABLE.color, 0.6 + 0.4 * pulse())
            for zone in (REVEAL_ZONE_OF[area] for area in areas)
        }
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


def highlights(controls: MatchControls, hovered: int | None = None) -> Mapping[int, Highlight]:
    """By uid. The mouse is over the hovered card."""
    if controls.busy:
        return {}
    moves = controls.moves
    if moves.aiming:
        # only the attacker and what it can reach, the one under the arrow above the others
        lit = {uid: TARGET for uid in moves.open_targets if isinstance(uid, int)}
        under = (moves.over,) if moves.over in lit else ()
        return lit | {uid: SELECTED for uid in (*moves.pinned, *under)} | {moves.holding: ATTACKER}
    highlights = {}
    if controls.choice:
        in_graveyard = {card.uid for side in (controls.view.own, controls.view.opponent) for card in side.graveyard}
        # a card in a graveyard that asks, such as one that has just been destroyed, can't be chosen like the others
        # and dims like them; the card of the board that asks is where the arrow of the choice starts
        if controls.choice.source not in in_graveyard:
            highlights[controls.choice.source] = ATTACKER
    # an arrow is aimed at what is on the board, which is lit faintly until it is pointed at
    aimed = controls.choice and controls.choice.aimed and not controls.choice.in_tray
    highlights |= {uid: TARGET if aimed else CLICKABLE for uid in controls.clickable}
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
    decision = controls.view.decision
    if decision and decision.attack_target:
        highlights |= {uid: ATTACKED for uid in decision.attacked} | {decision.source: ATTACKER}
        if moves.would_block:
            # the two that would fight, and what letting go would save
            highlights |= {uid: GRANTED for uid in (moves.holding, decision.source)}
            highlights |= {uid: DEFENDED for uid in decision.attacked}
    if highlights.get(hovered) is TARGET:
        # an effect's arrow is over it, as it follows the mouse
        highlights[hovered] = SELECTED
    return highlights | {uid: SELECTED for uid in (*controls.selected, *paying)}


def _draw_card(
    painter: Painter,
    placed: PlacedCard,
    controls: MatchControls,
    highlight: Highlight | None,
    hovered: bool,
    power: int | None = None,
    state: CardState | None = None,
) -> None:
    is_raised = hovered and placed.zone is Zone.HAND
    if placed.fallen_power is not None and controls.choice:
        # it is dead: only the card that asks stands out
        highlight = ATTACKER if placed.view.uid == controls.choice.source else None
    if is_raised:
        placed = layout.raised(placed)
    restless = placed.view.uid in controls.must_attack
    if restless:
        placed = replace(placed, angle=placed.angle + controls.shake)
    card, center, size = placed.view, placed.rect.center, placed.size
    if restless and controls.shake_glow:
        painter.halo(center, size, style.DANGER, 22, placed.angle, 0.8 * controls.shake_glow)

    if highlight:
        strength = highlight.strength * (0.6 + 0.4 * pulse() if highlight.pulses else 1.0)
        painter.halo(center, size, highlight.color, highlight.reach, placed.angle, strength)
        if highlight.inner:
            painter.halo(center, size, highlight.color, highlight.inner, placed.angle, strength)
        if highlight.edge:
            painter.halo(center, size, highlight.color, 8, placed.angle, strength)
    elif hovered:
        painter.halo(center, size, style.TEXT, 10, placed.angle, 0.4)

    dimmed = dims(controls, card.uid, highlight) or (placed.fallen_power is not None and focused(controls))
    color = DIMMED if not is_raised and dimmed and not highlight else "white"
    is_revealed = controls.revealed_card is not None and card.uid == controls.choice.source
    shown = controls.revealed_card if is_revealed else card.card
    # a safeguard lies on its back also when the players know it, which an eye on it says
    face_down = card.safeguard_number is not None and not is_revealed
    if shown is not None and not face_down:
        printed = collection()[shown]
        if placed.zone is Zone.BATTLE and printed.type is CardType.SPELL and color == "white":
            # a spell that has been cast lies there emptied until it has resolved
            color = EMPTIED_SPELL
        cost = state.cost if state and placed.zone is Zone.HAND else None
        # only a creature of the battle zone has a state to show on it
        state = state if placed.zone is Zone.BATTLE else None
        shown_power = power or (state and state.power) or placed.fallen_power
        painter.card(printed, placed.face, center, size, placed.angle, color=color, power=shown_power, cost=cost)
        if placed.zone is Zone.BATTLE:
            _draw_marks(painter, placed, printed, color, state)
    elif card.safeguard_number:
        painter.safeguard(card.safeguard_number, center, size, color=color)
        if shown is not None:
            draw_eye(painter, center, size)
    else:
        painter.card(None, placed.face, center, size, placed.angle, color=color)

    if placed.fallen_power is not None:
        draw_skull(painter, center, size)
    if card.safeguard_number:
        # the number in the middle is covered where safeguards overlap, or turned face up
        if is_revealed or placed.crowded:
            # at the left, which still shows where they overlap. Face up, the cost is in the corner
            down = placed.rect.centery if is_revealed else placed.rect.top + 15
            badge = placed.rect.left + 15, down
            _draw_badge(painter, badge, str(card.safeguard_number), style.CYAN, 28, color)
    if controls.choice and controls.choice.ordered and card.uid in controls.selected:
        _draw_badge(painter, center, str(controls.selected.index(card.uid) + 1), style.GOLD, 58)


def draw_skull(painter: Painter, center: tuple[float, float], size: tuple[float, float]) -> None:
    """Marks a destroyed card that is still seen in the battle zone."""
    mark = pygame.Rect(0, 0, round(size[0] * SKULL_WIDTH), round(size[0] * SKULL_WIDTH))
    mark.center = round(center[0]), round(center[1])
    painter.image("ui/icon_button.png", mark)
    painter.image("icons/icon_discard.png", mark.inflate(-mark.width // 3, -mark.height // 3))


def draw_eye(painter: Painter, center: tuple[float, float], size: tuple[float, float]) -> None:
    """Marks a face-down safeguard that the players know."""
    mark = pygame.Rect(0, 0, round(size[0] * EYE_WIDTH), round(size[0] * EYE_WIDTH))
    mark.center = round(center[0]), round(center[1] + size[1] * 0.27)
    painter.image("ui/icon_button.png", mark)
    painter.image("icons/icon_looked_at.png", mark.inflate(-mark.width // 3, -mark.height // 3))


def dims(controls: MatchControls, uid: int, highlight: Highlight | None) -> bool:
    """While the player chooses, or aims an attack, what can't be chosen or reached steps back."""
    return focused(controls) and not highlight and uid not in controls.clickable


def focused(controls: MatchControls) -> bool:
    """Whether only some of the cards can be acted on."""
    return bool(controls.choice) or controls.moves.aiming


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


def _draw_marks(painter: Painter, placed: PlacedCard, printed: Card, shade: str, state: CardState | None) -> None:
    card, rect = placed.view, placed.rect
    # the abilities that it has now: green for a granted one, and a Defender that can't block shows as the shield
    # crossed
    marks = []
    for shown in (
        keywords_now(printed, state.abilities, state.cannot_block, state.bloodthirst)
        if state
        else [Shown(k) for k in keywords_of(printed)]
    ):
        if shown.cancelled and shown.keyword.name == "Defender":
            marks.append(("icon_cannot_block", style.DANGER))
        elif not shown.cancelled:
            marks.append((shown.keyword.icon, style.GOOD if shown.granted else style.KEYWORD))
    if card.mana_on_destroy:
        marks.append(("icon_mana_on_destroy", style.GOOD))
    # Circuit first, so that it is found in the same place on every card
    marks.sort(key=lambda mark: mark[0] != CIRCUIT_ICON)
    for index, (icon, color) in enumerate(marks):
        mark = _mark_place(placed, index)
        if icon == CIRCUIT_ICON and state and state.circuit:
            painter.disc(mark.center, mark.width // 2 + 1, style.CYAN, fill=1.0, ring=1.0, light=1.0, reach=16)
            painter.image(f"icons/{icon}.png", mark.inflate(-mark.width // 5, -mark.width // 5))
            continue
        unlit = icon == CIRCUIT_ICON
        painter.image("ui/icon_button.png", mark, color=_shaded(UNLIT, shade) if unlit else shade)
        tint = _shaded(UNLIT if unlit else color, shade)
        painter.image(f"icons/{icon}.png", mark.inflate(-mark.width // 3, -mark.width // 3), color=tint)
    if card.summoning_sick:
        sleep = pygame.Rect(0, 0, 54, 54)
        sleep.center = rect.center
        painter.image("ui/icon_button.png", sleep, opacity=0.85, color=shade)
        painter.image("icons/icon_summoning_sickness.png", sleep.inflate(-18, -18), color=_shaded("#c9b8ff", shade))


def draw_moving_marks(
    painter: Painter,
    card: CardView,
    center: tuple[float, float],
    size: tuple[float, float],
    angle: float,
    state: CardState | None,
) -> None:
    """The marks of a creature of the battle zone while it slides, turns or is held, which go with it."""
    rect = pygame.Rect((0, 0), (round(size[0]), round(size[1])))
    rect.center = round(center[0]), round(center[1])
    placed = PlacedCard(card, Zone.BATTLE, rect, rect.size, layout.Face.COMPACT, angle)
    _draw_marks(painter, placed, collection()[card.card], "white", state)


def _mark_place(placed: PlacedCard, index: int) -> pygame.Rect:
    """Down the right edge and then down the left, smaller on a smaller card. The places turn with the card."""
    width, height = placed.size
    scale = min(1.0, width / layout.BATTLE_WIDTH)
    side, inset = round(MARK_SIDE * scale), round(MARK_INSET * scale)
    edge, row = divmod(index, MARKS_PER_EDGE)
    x = width - inset - side / 2 if edge == 0 else inset + side / 2
    y = round(MARK_TOP * scale) + row * (side + MARK_GAP) + side / 2
    # from the middle of the card, which is what it turns about
    offset = pygame.Vector2(x - width / 2, y - height / 2).rotate(placed.angle)
    mark = pygame.Rect(0, 0, side, side)
    mark.center = round(placed.rect.centerx + offset.x), round(placed.rect.centery + offset.y)
    return mark
