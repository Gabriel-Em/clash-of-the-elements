"""Plays what happens in a match, one step after the other.

A step leads from one view of the match to the next. Where cards lie follows from the views, so a step only has to show
the way between two boards.
"""

import math
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import groupby

import pygame

from clash.cards import Card, Zone
from clash.client import layout, style
from clash.client.board import (
    ATTACKED,
    ATTACKER,
    GRANTED,
    Board,
    Highlight,
    InPlace,
    collection,
    draw_eye,
    draw_moving_marks,
    draw_skull,
)
from clash.client.card_faces import Face
from clash.client.layout import OPPONENT_ZONES, OWN_ZONES, PlacedCard
from clash.client.match_events import apply_event, describe_event
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.client.timeline import Part, Timeline, smooth
from clash.protocol.pacing import (
    ATTACK_TIME,
    BANNER_TIME,
    BATTLE_TIME,
    DEAL_TIME,
    FIRST_PLAYER_TIME,
    LOOK_HOLD_TIME,
    MOVE_TIME,
    PAY_TIME,
    ROTATE_TIME,
    SHINE_TIME,
    SHOW_FLY_TIME,
    SHOW_HOLD_TIME,
    is_shown,
    together,
)
from clash.rules import (
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    BlockingPrevented,
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    CardState,
    CardView,
    DecisionNeeded,
    EffectTargeted,
    EngagedByEffect,
    Event,
    GameOver,
    LookedAt,
    ManaOnDestroyGranted,
    MatchView,
    Phase,
    PhaseChanged,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    Shuffled,
    StatesChanged,
    TurnEffectsEnded,
    TurnStarted,
)

# in seconds; when more than this is waiting, everything is played faster
MAX_WAITING_TIME = 6.0
# of a banner, the least width, and the room between its title and each of its ends, which are ornaments
BANNER_WIDTH, BANNER_MARGIN = 900, 110
# the largest letters of a title, small enough to leave the gems of the banner room
BANNER_TITLE = 46
# the trail at the tip of an arrow, and how far its brightest point lies ahead of its middle, in widths
TRAIL_SIZE, TRAIL_HEAD = (170, 86), 0.256
# for a card that the player let go of to go back where it lies; only shown to that player, so kept short, and shorter
# the nearer it was let go: it takes this long at most, at least `RETURN_LEAST`, and otherwise as many seconds as it
# flies pixels over `RETURN_SPEED`
RETURN_TIME, RETURN_LEAST, RETURN_SPEED = 0.3, 0.12, 2500
# between cards from a deck that are shown side by side in the middle of the board
SHOW_GAP = 24
# for a broken safeguard to grow from where it lies to where the player looks at it
REVEAL_TIME = 0.35

# the attacker, what it attacks (none for a player), and whether it is the player's own attack
type AttackLine = tuple[int, tuple[int, ...], bool]
# draws a board, with some of its cards drawn by something else in their place
DrawBoard = Callable[[Board, InPlace], None]


class Step:
    """Shows the next view, at once or after a while."""

    def __init__(
        self,
        after: MatchView,
        duration: float = 0.0,
        text: str | None = None,
        done: Callable[[], None] | None = None,
        cue: str | None = None,
        end_cue: str | None = None,
    ):
        self.after = after
        self.timeline = Timeline(Part("play", duration, cue))
        # named for what happens when it is over
        self.end_cue = end_cue
        # with reduced motion, nothing flies, slides or grows
        self.calm = False
        # the line of an attack that stays on the board while the step is shown
        self.attack: AttackLine | None = None
        self.text = text
        self.done = done
        # by uid, powers that the views don't have, such as that of a creature while it blocks
        self.powers: Mapping[int, int] = {}

    @property
    def duration(self) -> float:
        return self.timeline.duration

    def start(self, before: Board, after: Board) -> None:
        self._before, self._after = before, after

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        """The progress goes from 0 to 1."""
        draw_board(self._before, InPlace())


@dataclass(frozen=True)
class _Pose:
    """How a card lies. Without a card id, it shows its back."""

    center: pygame.Vector2
    size: tuple[int, int]
    angle: float
    card: int | None
    face: Face
    safeguard: int | None = None
    power: int | None = None
    # a destroyed card that is still seen in the battle zone
    dead: bool = False
    # a face-down safeguard that the players know
    seen: bool = False
    # of a creature of the battle zone, for its marks: the card as it lies and what auras and effects make of it
    creature: CardView | None = field(default=None, compare=False)
    state: CardState | None = field(default=None, compare=False)


class Glide(Step):
    """Moves and turns cards to where they lie on the next board."""

    def __init__(self, after: MatchView, duration: float, text: str | None = None, moves: Sequence[CardMoved] = ()):
        cues = ("card_moved", "card_landed") if moves else ("cards_turned", None)
        super().__init__(after, duration, text, cue=cues[0], end_cue=cues[1])
        # not by uid, because cards that the player can't follow have none
        self._moves = tuple(moves)
        self._lifted: PlacedCard | None = None

    def start_from(self, lifted: PlacedCard) -> bool:
        """The card doesn't travel from where it lay but from where the player let go of it. Says whether this step
        moves the card."""
        if any(move.uid == lifted.view.uid for move in self._moves):
            self._lifted = lifted
            return True
        return False

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        old = {placed.view.uid: placed for placed in before.cards}
        if self._lifted:
            old[self._lifted.view.uid] = self._lifted
        new = {placed.view.uid: placed for placed in after.cards}
        player = self.after.player
        states = _states(before.view, self.after)

        self._travels: list[tuple[_Pose, _Pose]] = []
        # by the uid of the card on the board after the step: the cards that only make room or turn
        self._in_place: dict[int, tuple[_Pose, _Pose]] = {}
        # the uids that the travelling cards have where they arrive on the board
        self._arriving: set[int] = set()
        for move in self._moves:
            own = move.owner == player
            if move.uid in old:
                start = _pose(old[move.uid], _power_now(old[move.uid], before.view, self.powers), states)
            else:
                start = _spot(move.source, own, move.card, before.view)
            end = (
                _pose(new[move.new_uid], states=states)
                if move.new_uid in new
                else _spot(move.destination, own, move.card, after.view)
            )
            if self._lifted and move.uid == self._lifted.view.uid:
                # still the card that was let go when it gets there, and only then what lies in that zone
                end = replace(end, face=start.face)
            self._travels.append((start, end))
            if move.new_uid in new:
                self._arriving.add(move.new_uid)

        self._backs: list[tuple[_Pose, _Pose]] | None = None
        self._make_room_in_hand(before.view, after.view)
        self._arrange(before, old, new, states)

    def _make_room_in_hand(self, view: MatchView, after: MatchView) -> None:
        """The opponent's hand is only backs: those that leave it go from their places, those that come to it go to
        theirs, and the others move to where they lie afterwards."""
        player = self.after.player
        leaving = [i for i, move in enumerate(self._moves) if move.owner != player and move.source is Zone.HAND]
        arriving = [i for i, move in enumerate(self._moves) if move.owner != player and move.destination is Zone.HAND]
        if not leaving and not arriving:
            return
        old, new = _backs(view.opponent.hand_count), _backs(after.opponent.hand_count)
        staying = view.opponent.hand_count - len(leaving)
        for place, index in enumerate(leaving, start=staying):
            self._travels[index] = old[place], self._travels[index][1]
        for place, index in enumerate(arriving, start=staying):
            self._travels[index] = self._travels[index][0], new[place]
        self._backs = list(zip(old[:staying], new))

    def _arrange(
        self,
        before: Board,
        old: Mapping[int, PlacedCard],
        new: Mapping[int, PlacedCard],
        states: Mapping[int, CardState],
    ) -> None:
        """What the cards that don't travel do meanwhile."""
        travelling = {uid for move in self._moves for uid in (move.uid, move.new_uid)}
        self._shifts: dict[int, tuple[_Pose, _Pose]] = {}
        # covered by the card that arrives, for example in a graveyard
        self._covered: list[tuple[_Pose, _Pose]] = []
        for uid in old.keys() - travelling:
            power = _power_now(old[uid], before.view, self.powers)
            start = _pose(old[uid], power, states)
            if uid not in new:
                self._covered.append((start, start))
            elif start != (end := _pose(new[uid], power, states)):
                self._shifts[uid] = start, end
        # mana that changes its row passes over the others, and lies under what covers it only once it is there
        self._over = [
            uid
            for uid in new
            if uid in self._shifts
            and new[uid].zone is Zone.MANA
            and abs(new[uid].rect.centery - old[uid].rect.centery) > old[uid].size[1] / 4
        ]

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        progress, opacity = _motion(progress, self.calm)

        def between(poses: tuple[_Pose, _Pose]) -> Callable[[], None]:
            return lambda: _draw_between(painter, *poses, progress, opacity)

        # a card that only makes room or turns keeps its depth, so that what lies on top of it stays on top
        in_place = {uid: between(poses) for uid, poses in self._shifts.items()}
        moving = {uid: _rect_between(*poses, progress) for uid, poses in self._shifts.items()}
        moving |= dict.fromkeys(move.new_uid for move in self._moves if move.new_uid is not None)
        # the cards that the step is about pass over everything until they are where they arrive
        in_place |= {uid: lambda: None for uid in (*self._arriving, *self._over)}
        covered = [between(poses) for poses in self._covered]
        draw_board(self._after, InPlace(in_place, covered, moving=moving, backs=_backs_between(self._backs, progress)))
        for uid in self._over:
            between(self._shifts[uid])()
        for poses in self._travels:
            _draw_between(painter, *poses, progress, opacity)


class Return(Step):
    """A card that the player let go of goes back to where it lies on the board: a card of the hand that wasn't
    played, or a Defender, which blocks from there. It passes over everything on the way."""

    def __init__(self, after: MatchView, lifted: PlacedCard):
        super().__init__(after, RETURN_TIME, cue="card_returned")
        self._lifted = lifted

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        uid = self._lifted.view.uid
        place = next(placed for placed in after.cards if placed.view.uid == uid)
        power = _power_now(place, before.view, self.powers)
        states = _states(before.view, self.after)
        self._poses = _pose(self._lifted, power, states), _pose(place, power, states)
        distance = self._poses[0].center.distance_to(self._poses[1].center)
        seconds = min(RETURN_TIME, max(RETURN_LEAST, distance / RETURN_SPEED))
        self.timeline = Timeline(Part("play", seconds, "card_returned"))

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._after, InPlace({self._lifted.view.uid: lambda: None}))
        _draw_between(painter, *self._poses, *_motion(progress, self.calm))


class Show(Glide):
    """Cards from the top of a deck fly to the middle of the board together, turning face up, stay there to be read and
    then go on to where they lie."""

    def __init__(self, after: MatchView, text: str | None, moves: Sequence[CardMoved]):
        super().__init__(after, 0.0, text, moves)
        self.timeline = Timeline(
            Part("fly", SHOW_FLY_TIME, "cards_shown"),
            Part("hold", SHOW_HOLD_TIME),
            Part("land", MOVE_TIME, "card_moved"),
        )

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        middle = _in_the_middle([(end, move.card) for move, (_, end) in zip(self._moves, self._travels)])
        # the hand makes room for what leaves it as that flies out, and for what comes to it as that lands
        self._backs_leaving = None
        if self._backs is not None:
            between = _backs(len(self._backs))
            self._backs_leaving = [(start, place) for (start, _), place in zip(self._backs, between)]
            self._backs = [(place, end) for (_, end), place in zip(self._backs, between)]
        self._to_middle = [(start, shown) for (start, _), shown in zip(self._travels, middle)]
        self._travels = [(shown, end) for shown, (_, end) in zip(middle, self._travels)]
        # the board as it was, without the cards that have left it
        view = before.view
        for move in self._moves:
            view = _without_card(view, move)
        self._taken = Board(view)
        states = _states(before.view, self.after)
        old = {placed.view.uid: placed for placed in before.cards}
        taken = {placed.view.uid: placed for placed in self._taken.cards}
        # what closes up as the cards leave, and then what makes room as they land
        self._closing = {
            uid: (_pose(old[uid], states=states), _pose(taken[uid], states=states))
            for uid in old.keys() & taken.keys()
            if _pose(old[uid], states=states) != _pose(taken[uid], states=states)
        }
        self._arrange(self._taken, taken, {placed.view.uid: placed for placed in after.cards}, states)

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        part, done = self.timeline.at(progress * self.duration)
        if part == "land":
            super().draw(painter, done, draw_board)
            return
        flown = _motion(done, self.calm) if part == "fly" else (1.0, 1.0)
        closing = {
            uid: lambda poses=poses: _draw_between(painter, *poses, *flown) for uid, poses in self._closing.items()
        }
        draw_board(self._taken, InPlace(closing, backs=_backs_between(self._backs_leaving, flown[0])))
        for poses in self._to_middle:
            _draw_between(painter, *poses, *flown)


def _backs(count: int) -> list[_Pose]:
    """The backs of a hand of this many, where the opponent's hangs."""
    return [
        _Pose(pygame.Vector2(rect.center), rect.size, angle, None, Face.COMPACT)
        for rect, angle in layout.opponent_hand(count)
    ]


def _backs_between(
    backs: Sequence[tuple[_Pose, _Pose]] | None, progress: float
) -> list[tuple[tuple[float, float], tuple[float, float], float]] | None:
    """Those that stay in the hand, on their way to where they will lie."""
    if backs is None:
        return None
    return [
        (tuple(start.center.lerp(end.center, progress)), start.size, start.angle + (end.angle - start.angle) * progress)
        for start, end in backs
    ]


def _in_the_middle(cards: Sequence[tuple[_Pose, int | None]]) -> list[_Pose]:
    """Large and face up, side by side, from left to right."""
    width, height = layout.card_size(layout.RAISED_WIDTH)
    first = layout.RIBBON.centerx - (len(cards) - 1) * (width + SHOW_GAP) / 2
    return [
        _Pose(
            pygame.Vector2(first + index * (width + SHOW_GAP), layout.RIBBON.centery), (width, height), 0.0, card,
            Face.FULL,
        )
        for index, (_, card) in enumerate(cards)
    ]  # fmt: skip


def _without_card(view: MatchView, move: CardMoved) -> MatchView:
    """The view with the card gone from the deck or hand that it leaves, and not yet anywhere else."""
    side = "own" if move.owner == view.player else "opponent"
    cards = getattr(view, side)
    if move.source is Zone.DECK:
        cards = replace(cards, deck_count=cards.deck_count - 1)
    else:
        hand = tuple(card for card in cards.hand if card.uid != move.uid)
        cards = replace(cards, hand=hand, hand_count=cards.hand_count - 1)
    return replace(view, **{side: cards})


class Look(Step):
    """Safeguards that are looked at turn face up on their way to the middle of the board, stay there to be read, fly
    back and turn face down again."""

    def __init__(self, after: MatchView, text: str | None, uids: Sequence[int], cards: Sequence[int]):
        super().__init__(after, 0.0, text)
        self.timeline = Timeline(
            Part("there", SHOW_FLY_TIME, "safeguards_looked"),
            Part("hold", LOOK_HOLD_TIME),
            Part("back", SHOW_FLY_TIME, "card_moved"),
            Part("over", ROTATE_TIME, "safeguard_closed"),
        )
        self._uids, self._cards = tuple(uids), tuple(cards)

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        placed = {card.view.uid: card for card in before.cards}
        lying = [_pose(placed[uid]) for uid in self._uids]
        middle = _in_the_middle(list(zip(lying, self._cards)))
        self._there = list(zip(lying, middle))
        self._back = [
            (shown, replace(slot, card=shown.card, safeguard=None, seen=False)) for slot, shown in zip(lying, middle)
        ]
        self._over = [
            (face_up, replace(slot, seen=True)) for (_, face_up), slot in zip(self._back, lying)
        ]

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, InPlace({uid: lambda: None for uid in self._uids}))
        part, done = self.timeline.at(progress * self.duration)
        if part == "hold":
            part, done = "there", 1.0
        poses = {"there": self._there, "back": self._back, "over": self._over}[part]
        for start, end in poses:
            _draw_between(painter, start, end, *_motion(done, self.calm))


def _rect_between(start: _Pose, end: _Pose, progress: float) -> pygame.Rect:
    """Where a card that moves or turns lies at the moment."""
    rect = pygame.Rect((0, 0), tuple(round(a + (b - a) * progress) for a, b in zip(start.size, end.size)))
    if abs(start.angle + (end.angle - start.angle) * progress) > 45:
        rect.size = rect.height, rect.width
    rect.center = tuple(round(value) for value in start.center.lerp(end.center, progress))
    return rect


def _states(before: MatchView, after: MatchView) -> Mapping[int, CardState]:
    """By uid, of the creatures on the board before or after a step."""
    return {state.uid: state for view in (before, after) for state in view.states}


def _pose(placed: PlacedCard, power: int | None = None, states: Mapping[int, CardState] | None = None) -> _Pose:
    view = placed.view
    center = pygame.Vector2(placed.rect.center)
    dead = placed.fallen_power is not None
    # a safeguard in its place lies on its back, whether it is known or not
    face_down = placed.zone is Zone.SAFEGUARDS and placed.face is Face.COMPACT
    card, seen = (None, view.card is not None) if face_down else (view.card, False)
    creature = view if placed.zone is Zone.BATTLE else None
    state = (states or {}).get(view.uid)
    return _Pose(
        center, placed.size, placed.angle, card, placed.face, view.safeguard_number, power, dead, seen, creature, state
    )


def _power_now(placed: PlacedCard, view: MatchView, powers: Mapping[int, int]) -> int | None:
    """What a creature of the battle zone has now, which the card has to keep showing while it moves or turns. None for
    any other card."""
    if placed.zone is not Zone.BATTLE:
        return None
    uid = placed.view.uid
    return (
        powers.get(uid) or next((state.power for state in view.states if state.uid == uid), None) or placed.fallen_power
    )


def _spot(zone: Zone, own: bool, card: int | None, view: MatchView) -> _Pose:
    """Where cards come from and go to that are not on the board: decks, covered graveyard cards, the opponent's hand.
    The view tells how high a deck's pile is."""
    zones = OWN_ZONES if own else OPPONENT_ZONES
    if zone is Zone.DECK:
        count = (view.own if own else view.opponent).deck_count
        center, width = layout.deck_top(zones[zone], count).center, layout.BACK_ROW_WIDTH
    elif zone in zones:
        center, width = zones[zone].center, layout.BACK_ROW_WIDTH
    else:
        center, width = (OPPONENT_ZONES[Zone.BATTLE].centerx, 0), layout.OPPONENT_HAND_WIDTH
    shown = card if zone is Zone.GRAVEYARD else None
    return _Pose(pygame.Vector2(center), layout.card_size(width), 0.0, shown, Face.COMPACT)


def _motion(progress: float, calm: bool) -> tuple[float, float]:
    """How far a card is on its way and how strongly it shows. A calm card doesn't fly: it fades out where it was, and
    in where it goes."""
    if calm:
        return (0.0 if progress < 0.5 else 1.0), abs(1 - 2 * progress)
    return smooth(progress), 1.0


def _draw_between(
    painter: Painter, start: _Pose, end: _Pose, progress: float, opacity: float = 1.0
) -> None:
    width, height = (a + (b - a) * progress for a, b in zip(start.size, end.size))
    shown = end if progress >= 0.5 else start
    if start.card != end.card:
        # turns over on the way
        width *= abs(math.cos(math.pi * progress))
    center, size = tuple(start.center.lerp(end.center, progress)), (max(1.0, width), height)
    angle = start.angle + (end.angle - start.angle) * progress
    # one image for the whole way, or every size on it would be made and kept
    made_for = shown.size[0]
    if shown.card is not None:
        printed = collection()[shown.card]
        painter.card(
            printed, shown.face, center, size, angle, opacity, made_for=made_for, power=shown.power
        )
    elif shown.safeguard:
        painter.safeguard(shown.safeguard, center, size, angle, made_for=made_for, opacity=opacity)
    else:
        painter.card(None, shown.face, center, size, angle, opacity, made_for=made_for)
    # what lies on a card would stand out from one that has nearly faded
    if opacity < 0.5:
        return
    # only while it stays a creature of the battle zone: on the way there or from there it has none
    if start.creature and end.creature and not shown.dead:
        assert shown.creature is not None
        draw_moving_marks(painter, shown.creature, center, size, angle, shown.state)
    if shown.dead:
        draw_skull(painter, center, size)
    if shown.seen:
        draw_eye(painter, center, size)


class Arrow(Step):
    """An attack, a block, or an effect that acts on chosen cards."""

    def __init__(self, after: MatchView, text: str | None, source: int, targets: Sequence[int], own_attack: bool):
        super().__init__(after, ATTACK_TIME, text, cue="arrow")
        self._source, self._targets, self._own_attack = source, targets, own_attack

    @property
    def at_player(self) -> bool:
        """Whether it is an attack on a player, at their portrait."""
        return not self._targets

    def is_between(self, source: int, targets: Sequence[int]) -> bool:
        return self._source == source and tuple(self._targets) == tuple(targets)

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        cards = {placed.view.uid: placed for placed in before.cards}
        # a card in a graveyard lies under the one on top, where the arrow points
        piles = {
            card.uid: pile[-1].uid
            for pile in map(layout.pile_of, (before.view.own, before.view.opponent))
            for card in pile
        }
        self._source_card = cards[piles.get(self._source, self._source)]
        self._target_cards = [cards[piles.get(uid, uid)] for uid in self._targets]

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        def arrows() -> None:
            start = self._source_card.rect.center
            _draw_highlight(painter, self._source_card, ATTACKER)
            length = 1.0 if self.calm else min(1.0, progress * 2.5)
            for target in self._target_cards:
                if length == 1.0:
                    _draw_highlight(painter, target, ATTACKED)
                draw_arrow(painter, start, target.rect.center, length)
            if not self._target_cards:
                # directly at a player
                draw_arrow(painter, start, layout.portrait(not self._own_attack).center, length)

        # under the ribbon, which says what happens, so that the arrow doesn't run through its text
        draw_board(self._before, InPlace(over_cards=arrows))


def _draw_highlight(painter: Painter, placed: PlacedCard, highlight: Highlight) -> None:
    # only the light, around the card that is already drawn
    painter.halo(placed.rect.center, placed.size, highlight.color, highlight.reach, placed.angle, 0.9)


def draw_arrow(painter: Painter, start: Sequence[float], end: Sequence[float], length: float) -> None:
    """A bow of light, with light flowing towards its tip."""
    start, end = pygame.Vector2(start), pygame.Vector2(end)
    whole = end - start
    if whole.length() < 40:
        return
    bend = start.lerp(end, 0.5) + whole.rotate(90) * 0.1
    count = max(12, round(whole.length() / 22))
    shown = [start.lerp(bend, at).lerp(bend.lerp(end, at), at) for at in (i / count for i in range(count + 1))]
    shown = shown[: max(2, round(count * length) + 1)]
    flow = pygame.time.get_ticks() / 90
    for index, (here, there) in enumerate(zip(shown, shown[1:])):
        step = there - here
        middle, angle = (here + there) / 2, math.degrees(math.atan2(step.y, step.x))
        strength = 0.6 + 0.4 * math.sin(index * 0.6 - flow)
        painter.light("glow", middle, (step.length() * 3.4, 54), angle, strength, ATTACKER.color)
        painter.light("glow", middle, (step.length() * 2.6, 18), angle, 1.0, "#ffe0c0")
    step = shown[-1] - shown[-2]
    # the head of the trail's image is a quarter of its width ahead of the image's middle
    head = shown[-1] - step.normalize() * (TRAIL_SIZE[0] * TRAIL_HEAD)
    painter.light("trail", head, TRAIL_SIZE, math.degrees(math.atan2(step.y, step.x)), 1.0, "#ff8a5c")


class Battle(Step):
    """Shows the power of both creatures."""

    def __init__(self, after: MatchView, event: BattleFought, text: str):
        super().__init__(after, BATTLE_TIME, text, cue="battle")
        self._event = event

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        rects = {placed.view.uid: placed.rect for placed in before.cards}
        event = self._event
        self._sides = [
            (rects[event.attacker], event.attacker_power, event.attacker_power >= event.defender_power),
            (rects[event.defender], event.defender_power, event.defender_power >= event.attacker_power),
        ]

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, InPlace())
        # the numbers jump out and then stay
        jump = 0.0 if self.calm else max(0.0, 1 - progress * 4)
        size = round(40 + 24 * jump)
        for rect, power, is_stronger in self._sides:
            color = style.GOLD if is_stronger else style.DANGER
            painter.light("glow", rect.center, (size * 7, size * 4), opacity=0.6, color=color)
            label = pygame.Rect(0, 0, round(size * 3.5), round(size * 1.5))
            label.center = rect.center
            painter.nine_slice("tooltip_9slice", label, 14)
            painter.text(str(power), label.center, size, color, Typeface.DISPLAY_HEAVY, "center")


class Shine(Step):
    """Lights up cards that got an ability."""

    def __init__(self, after: MatchView, uids: Sequence[int]):
        super().__init__(after, SHINE_TIME, "Destroyed creatures now go to the mana zone.", cue="shine")
        self._uids = set(uids)

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._after, InPlace())
        strength = math.sin(math.pi * progress)
        for placed in self._after.cards:
            if placed.view.uid in self._uids:
                painter.halo(placed.rect.center, placed.size, GRANTED.color, GRANTED.reach, placed.angle, strength)


class Banner(Step):
    """A line of text across the board."""

    def __init__(self, after: MatchView, text: str, color: str, duration: float = BANNER_TIME):
        super().__init__(after, duration, text + ".", cue="banner")
        self._title, self._color = text, color

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, InPlace())
        # it fades in and out in the same time whatever its length
        fading = BANNER_TIME / self.duration
        strength = min(1.0, 5 * progress / fading, 5 * (1 - progress) / fading)
        title = self._title.upper()
        width, size = banner_layout(title)
        band = pygame.Rect(0, 0, width, 124)
        band.center = layout.RIBBON.center
        painter.light("glow", band.center, (width + 400, 300), opacity=0.5 * strength, color=self._color)
        painter.nine_slice("banner_3slice", band, 54, opacity=strength)
        painter.text(title, band.center, size, self._color, Typeface.DISPLAY_HEAVY, "center", opacity=strength)


def banner_layout(title: str) -> tuple[int, int]:
    """How wide a banner is and how large its title, so that the whole title fits inside its ends and the banner stays
    on the board: as wide as the title needs, at least as wide as for a short one, and only then smaller letters."""
    size = BANNER_TITLE
    while size > style.HEADING and _title_width(title, size) + 2 * BANNER_MARGIN > layout.BOARD_WIDTH:
        size -= 1
    return max(BANNER_WIDTH, min(layout.BOARD_WIDTH, _title_width(title, size) + 2 * BANNER_MARGIN)), size


def _title_width(title: str, size: int) -> int:
    return style.font(Typeface.DISPLAY_HEAVY, size).size(title)[0]


# turning events into steps


def steps_for(
    view: MatchView, events: Iterable[Event], cards: Mapping[int, Card], attack: AttackLine | None = None
) -> list[Step]:
    """The steps for everything that happened after the view. The line of an attack stays from its declaration until
    what it leads to is shown, through the effects that its attacker has on the way and the choices they ask for; one
    that is already on the board is given."""
    steps = []
    # of the creatures that are fighting, with Bloodthirst or Fortify and whatever else holds during the attack
    fighting: dict[int, int] = {}
    for _, group in groupby(events, key=together):
        group = list(group)
        for event in group:
            if isinstance(event, AttackDeclared):
                targets = () if event.target is AttackTarget.PLAYER else event.uids
                attack = event.attacker, targets, view.active_player == view.player
            elif attack and _ends_the_attack(event, attack[0]):
                attack = None
            match event:
                case AttackDeclared(attacker=attacker, attacker_power=power):
                    fighting[attacker] = power
                case Blocked(blocker=blocker, blocker_power=power):
                    fighting[blocker] = power
                case BattleFought():
                    # what an effect of the attack has changed since
                    fighting[event.attacker], fighting[event.defender] = event.attacker_power, event.defender_power
                case PowerChanged(uids=uids, powers=powers):
                    # the view only has it once everything has been shown
                    fighting.update(zip(uids, powers))
                case TurnEffectsEnded():
                    fighting.clear()
                case StatesChanged(states=states):
                    # an aura can change what a creature that is fighting has
                    fighting.update({state.uid: state.power for state in states if state.uid in fighting})
        if isinstance(group[0], CardsEngaged) and len(group[0].uids) > 1:
            payment = _payment_steps(view, group[0].uids, cards)
            for step in payment:
                step.attack = attack
            steps += payment
            view = payment[-1].after
            continue
        texts = []
        after = view
        for event in group:
            texts.append(describe_event(event, after, cards))
            after = apply_event(after, event)
        step = _step_for(group, view, after, _join(texts))
        step.powers = dict(fighting)
        step.attack = attack
        steps.append(step)
        view = after
        for event in group:
            if isinstance(event, CardMoved) and not event.lingers:
                fighting.pop(event.uid, None)
            elif isinstance(event, CardDeparted):
                fighting.pop(event.uid, None)
    return steps


def _payment_steps(view: MatchView, uids: Sequence[int], cards: Mapping[int, Card]) -> list[Step]:
    """Engages the mana one card after the other, from left to right."""
    steps = []
    for card in layout.mana_order(view.own.mana, cards) + layout.mana_order(view.opponent.mana, cards):
        if card.uid in uids:
            view = apply_event(view, CardsEngaged((card.uid,)))
            steps.append(Glide(view, PAY_TIME))
    return steps


def _join(texts: Sequence[str | None]) -> str | None:
    texts = [text for text in texts if text]
    if len(texts) > 4:
        return f"{' '.join(texts[:3])} So do {len(texts) - 3} more cards."
    return " ".join(texts) or None


def _step_for(group: Sequence[Event], before: MatchView, after: MatchView, text: str | None) -> Step:
    own_turn = after.active_player == after.player
    match group[0]:
        case CardMoved():
            # a destroyed card that stays where it was goes nowhere yet
            moves = [move for move in group if not move.lingers]
            if moves and is_shown(moves[0]):
                return Show(after, text, moves)
            return Glide(after, MOVE_TIME if moves else 0.0, text, moves)
        case CardDeparted(uid=uid, owner=owner):
            return Glide(after, MOVE_TIME, text, [_departure(uid, owner, before)])
        case (
            CardsEngaged(uids=uids) | CardsReadied(uids=uids) | EngagedByEffect(uids=uids) | ReadiedByEffect(uids=uids)
        ):
            return Glide(after, ROTATE_TIME if uids else 0.0)
        case AttackDeclared(attacker=attacker, target=target, uids=uids):
            return Arrow(after, text, attacker, () if target is AttackTarget.PLAYER else uids, own_turn)
        case Blocked(attacker=attacker, blocker=blocker):
            return Arrow(after, text, blocker, (attacker,), own_turn)
        case EffectTargeted(source=source, uids=uids):
            if source is None or not uids:
                # with nowhere to start an arrow from, it is only said
                return Step(after, ATTACK_TIME if uids else 0.0, text)
            return Arrow(after, text, source, uids, own_turn)
        case BattleFought() as event:
            return Battle(after, event, f"{event.attacker_power} against {event.defender_power} power.")
        case ManaOnDestroyGranted(uids=uids):
            return Shine(after, uids)
        case LookedAt(uids=uids, cards=cards):
            return Look(after, text, uids, cards)
        case TurnStarted():
            return Banner(after, "Your turn" if own_turn else "Opponent's turn", style.GOLD if own_turn else style.TEXT)
        case (
            PhaseChanged()
            | PowerChanged()
            | BlockingPrevented()
            | TurnEffectsEnded()
            | Revealed()
            | Shuffled()
            | StatesChanged()
            | DecisionNeeded()
            | GameOver()
        ):
            return Step(after)
        case _:
            raise TypeError(f"nothing shows {group[0]!r}")


def _ends_the_attack(event: Event, attacker: int) -> bool:
    """Whether the event is what the attack leads to: a block, a battle or a safeguard that breaks. An attack that wins
    the match keeps its line."""
    if isinstance(event, CardMoved):
        return event.uid == attacker or event.source is Zone.SAFEGUARDS
    return isinstance(event, Blocked | BattleFought | TurnStarted)


def _departure(uid: int, owner: int, view: MatchView) -> CardMoved:
    """The way that a destroyed card takes from where it stayed to where it went."""
    side = view.own if owner == view.player else view.opponent
    for zone, cards in ((Zone.GRAVEYARD, side.graveyard), (Zone.MANA, side.mana)):
        for card in cards:
            if card.uid == uid:
                return CardMoved(uid, uid, owner, Zone.BATTLE, zone, card.card)
    raise LookupError(f"no destroyed card {uid}")


def is_untouched(view: MatchView) -> bool:
    """Whether nothing has happened since the cards were dealt."""
    return (view.turn, view.phase) == (1, Phase.MANA) and not any(
        side.mana or side.battle or side.graveyard for side in (view.own, view.opponent)
    )


def deal_steps(view: MatchView) -> tuple[MatchView, list[Step]]:
    """The view before the cards were dealt, and the steps that lead to this one."""
    sides = {"own": view.own, "opponent": view.opponent}

    def dealt(safeguards: int, hand: int) -> MatchView:
        return replace(
            view,
            **{
                name: replace(
                    side,
                    deck_count=side.deck_count + len(side.safeguards[safeguards:]) + max(0, side.hand_count - hand),
                    safeguards=side.safeguards[:safeguards],
                    hand_count=min(side.hand_count, hand),
                    hand=side.hand[:hand],
                )
                for name, side in sides.items()
            },
        )

    def deal(zone: Zone, index: int, after: MatchView) -> Step:
        moves = []
        for name, side in sides.items():
            owner = view.player if name == "own" else 1 - view.player
            if index < (side.hand_count if zone is Zone.HAND else len(side.safeguards)):
                # the opponent's hand has only a count
                card = next(iter(getattr(side, zone)[index : index + 1]), None)
                uid, card_id = (card.uid, card.card) if card else (None, None)
                moves.append(CardMoved(None, uid, owner, Zone.DECK, zone, card_id))
        return Glide(after, DEAL_TIME, "The cards are dealt.", moves)

    safeguards = max(len(side.safeguards) for side in sides.values())
    hand = max(side.hand_count for side in sides.values())
    steps = [deal(Zone.SAFEGUARDS, index, dealt(index + 1, 0)) for index in range(safeguards)]
    steps += [deal(Zone.HAND, index, dealt(safeguards, index + 1)) for index in range(hand)]
    starts = view.active_player == view.player
    title = "You go first" if starts else "Your opponent goes first"
    steps.append(Banner(view, title, style.GOLD if starts else style.TEXT, FIRST_PLAYER_TIME))
    return dealt(0, 0), steps


class Stage:
    """The board, and the steps that are waiting to be shown on it."""

    def __init__(self, view: MatchView):
        self.view = view
        self.board = Board(view)
        # what the running step is about
        self.text: str | None = None
        self._steps: deque[Step] = deque()
        self._elapsed = 0.0
        # the preferences of the player: how fast everything is shown, and whether with reduced motion
        self.speed, self.calm = 1.0, False
        # the latest ones, which nothing else keeps
        self._cues: deque[str] = deque(maxlen=64)

    def take_cues(self) -> list[str]:
        """Those given since the last call."""
        given = list(self._cues)
        self._cues.clear()
        return given

    @property
    def is_busy(self) -> bool:
        return bool(self._steps)

    @property
    def powers(self) -> Mapping[int, int]:
        """By uid, the numbers that the cards are drawn with while the running step is shown."""
        return self._steps[0].powers if self._steps else {}

    @property
    def current(self) -> Step | None:
        """The step that is shown now."""
        return self._steps[0] if self._steps else None

    @property
    def final_view(self) -> MatchView:
        """The view after all the waiting steps."""
        return self._steps[-1].after if self._steps else self.view

    def add(self, steps: Iterable[Step]) -> None:
        was_idle = not self._steps
        self._steps.extend(steps)
        if was_idle and self._steps:
            self._start_next()

    def _start_next(self) -> None:
        step = self._steps[0]
        step.calm = self.calm
        step.start(self.board, Board(step.after))
        self._cues.extend(step.timeline.cues(-1.0, 0.0))
        self._elapsed = 0.0
        self.text = step.text or self.text

    def advance(self, seconds: float) -> None:
        waiting = sum(step.duration for step in self._steps) - self._elapsed
        before = self._elapsed
        self._elapsed += seconds * self.speed * max(1.0, waiting / MAX_WAITING_TIME)
        if self._steps:
            self._cues.extend(self._steps[0].timeline.cues(before, self._elapsed))
        while self._steps and self._elapsed >= self._steps[0].duration:
            step = self._steps.popleft()
            if step.end_cue:
                self._cues.append(step.end_cue)
            left_over = self._elapsed - step.duration
            self.view, self.board = step.after, Board(step.after)
            if self._steps:
                self._start_next()
                self._elapsed = left_over
                self._cues.extend(self._steps[0].timeline.cues(0.0, left_over))
            else:
                self.text = None
            if step.done:
                step.done()

    @property
    def shows_banner(self) -> bool:
        return bool(self._steps) and isinstance(self._steps[0], Banner)

    def draw(self, painter: Painter, draw_board: DrawBoard) -> None:
        if self._steps:
            step = self._steps[0]

            states = {state.uid: state for state in step.after.states}

            def with_powers(board: Board, in_place: InPlace) -> None:
                draw_board(board, replace(in_place, powers=step.powers, states=states))

            step.draw(painter, min(1.0, self._elapsed / step.duration) if step.duration else 1.0, with_powers)
        else:
            draw_board(self.board, InPlace())
