"""Plays what happens in a match, one step after the other.

A step leads from one view of the match to the next. Where cards lie follows from the views, so a step only has to show
the way between two boards.
"""

import math
import random
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import groupby

import pygame

from clash.cards import Card, Element, Zone
from clash.client import layout, style
from clash.client.board import (
    ATTACKED,
    ATTACKER,
    DECK_SHADOW,
    EMPTIED_SPELL,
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
from clash.client.painter import Painter, Point
from clash.client.style import Typeface
from clash.client.timeline import Part, Timeline, smooth
from clash.protocol.pacing import (
    ATTACK_TIME,
    BANNER_TIME,
    BATTLE_TIME,
    BREAK_TIME,
    CAST_TIME,
    DEAL_TIME,
    DECK_CONDENSE_TIME,
    FIRST_PLAYER_TIME,
    LOOK_HOLD_TIME,
    MANA_PLAY_TIME,
    MOVE_TIME,
    PAY_TIME,
    POWER_STAGGER,
    POWER_TIME,
    ROTATE_TIME,
    SHINE_TIME,
    SHOW_FLY_TIME,
    SHOW_HOLD_TIME,
    SHUFFLE_TIME,
    SWEEP_TIME,
    arrival_seconds,
    arrives,
    condenses_from_deck,
    departs,
    departure_seconds,
    is_cast,
    is_mana_play,
    is_shown,
    lead,
    lead_seconds,
    power_seconds,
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
    DecisionKind,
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
# the parts of the step of an arrow by which light has run along it to its tip, or it has grown to it, and by which
# the flash where it arrives is over: for one that the player drew, which is whole at once, and for one that grows
ARROW_CHARGED, ARROW_GROWN = (0.5, 0.8), (0.4, 0.7)
# how many pieces of the line light up behind the pulse
CHARGE_TAIL = 6
# for a card that the player let go of to go back where it lies; only shown to that player, so kept short, and shorter
# the nearer it was let go: it takes this long at most, at least `RETURN_LEAST`, and otherwise as many seconds as it
# flies pixels over `RETURN_SPEED`
RETURN_TIME, RETURN_LEAST, RETURN_SPEED = 0.3, 0.12, 2500
# in seconds, for a card that was refused to shake where it was let go before it flies back
REFUSED_SHAKE = 0.3
# between cards from a deck that are shown side by side in the middle of the board
SHOW_GAP = 24
# for a broken safeguard to grow from where it lies to where the player looks at it
REVEAL_TIME = 0.35
# the particles of each element that a creature gives off as it arrives
ELEMENT_PARTICLES = {
    Element.FIRE: "ember",
    Element.WATER: "droplet",
    Element.EARTH: "leaf",
    Element.AIR: "swirl",
    Element.ETHER: "wisp",
}
ARRIVAL_PARTICLES = 12
# a destroyed creature: the part of its shattering in which it cracks before it breaks, how many shards it breaks into,
# the images of the shards and the colour of its smoke
SHATTER_BREAK, SHATTER_SHARDS = 0.45, 16
SHARDS = ("shard", "shard_2", "shard_3", "shard_4")
SMOKE = "#9aa4b2"
# what a cracking card darkens to, and the hot middle of its cracks
CRACKED, CRACK_CORE = "#6a5a58", "#ffd2a0"
# the ghost of the card that a shattered creature leaves: its colour, how strongly it shows at first, and the part of
# its way to the graveyard by which it has become solid
GHOST, GHOST_OPACITY, GHOST_SOLID = "#3a4456", 0.45, 0.6
# a creature that lifts off the board as it leaves: how many of its element's particles whirl around it, or are drawn
# into it; how far it rises and how much larger it grows; the parts of its time by which it has lifted off and after
# which its shadow goes; and how much later the last of several begins than the first
RECALL_PARTICLES, DRAWN_PARTICLES = 8, 14
RECALL_RISE, RECALL_GROWTH = 12, 0.08
RECALL_LIFTED, RECALL_SHADOW_GOES = 0.3, 0.8
RECALL_STAGGER = 0.2
# power given or taken: in how many steps its number counts to the new one
POWER_COUNTS = 5
# a streak that sweeps across creatures that are engaged or readied: how far it reaches around them, the part of the
# time in which it crosses, and the part in which a creature turns once it has been reached
SWEEP_REACH, SWEEP_CROSSES, SWEEP_TURN = 160, 0.7, 0.3
# a battle: the parts of its time by which the creatures have met, have parted and are back where they lie; and how
# much of their height they overlap when they meet
CLASH_MEETS, CLASH_PARTS, CLASH_BACK = 0.2, 0.45, 0.65
CLASH_OVERLAP = 0.85
# a spell cast: how wide it is shown over the middle of the board; the parts of its time in which it rises there, is
# shown and releases its energy, the rest being its way into the battle zone; and how many particles stream to each
# card it affects, or burst all round
CAST_WIDTH = 250
CAST_RISES, CAST_SHOWN, CAST_RELEASED = 0.2, 0.38, 0.24
RELEASE_STREAM, RELEASE_BURST = 10, 10
# a creature risen from its graveyard: how far above it, how much larger, how many wisps, and its pale light
REVIVE_RISE, REVIVE_GROWTH, REVIVE_WISPS = 60, 1.5, 6
GHOSTLY = "#c9b8ff"
# a safeguard's shield: the parts of its time by which it has appeared and cracked, how many shards it breaks into, and
# the colour of its cracks and shards
BREAK_APPEARS, BREAK_CRACKS, BREAK_SHARDS = 0.3, 0.5, 14
SHIELD = "#bff4ff"
# the wave of Tsunami: the part of the time in which it crosses the zone, and the part in which a creature it reaches is
# swept up; how far it reaches around its front; how high and how tilted it carries a creature; how many drops it
# throws up at each; and its colours
WAVE_CROSSES, WAVE_HIT = 0.7, 0.3
WAVE_REACH = 220
WAVE_RISE, WAVE_TILT = 22, 8.0
WAVE_SPRAY = 10
WATER, FOAM = style.ELEMENTS[Element.WATER], "#d8f0ff"
# a ripple from the card that returns several creatures: the part of the time in which it reaches its farthest, how
# far beyond that creature it goes, and the part in which a creature it reaches is called back
RIPPLE_CROSSES, RIPPLE_BEYOND, RIPPLE_HIT = 0.55, 80, 0.45
# of its way, the part after which it fades, which is beyond the farthest creature
RIPPLE_FADES = 0.85
# a card played into mana: the part of its condensing before it begins to change, while the particles come; for the
# opponent's, the parts of the time in which it comes out of their hand and condenses, and how far in front of their
# mana it stops
CONDENSE_LEAD = 0.15
# of its way into its place, the part after which it lies at its depth among the other mana
MANA_SETTLES = 0.75
SHOWN_GAP = 12
# of the whole time of a card played into mana: the parts in which it comes to where it condenses, and condenses, for
# the player's own let go over the mana, for one clicked into mana, and for the opponent's; the rest is its way in
MANA_DROPPED, MANA_CLICKED, MANA_SHOWN = (0.0, 0.62), (0.22, 0.5), (0.3, 0.48)
# of the way of a card that changes its face as it lifts off, the part during which it does
LIFT_SHARE = 0.25
# of the way of a card that leaves a deck: the part in which it turns over, how much larger it grows as it lifts off,
# and how far its bow takes it off the straight line, as a share of the way and at most
DECK_TURN_SHARE, LIFT_GROWTH = 0.35, 0.1
BOW_SHARE, BOW_MOST = 0.12, 70
# of a shuffle: how many cards of the top of the pile move, the part of it in which they split into two halves, and
# the part by which they have all come back together
SHUFFLED_CARDS = 8
SHUFFLE_SPLIT, SHUFFLE_RIFFLE = 0.3, 0.85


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
        # arrows that the player has let go of and that a later step shows: they stay drawn whole until then
        self.committed: tuple[tuple[int, tuple[int, ...]], ...] = ()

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

    def __init__(
        self,
        after: MatchView,
        duration: float,
        text: str | None = None,
        moves: Sequence[CardMoved] = (),
        cards: Mapping[int, Card] | None = None,
    ):
        """Without the cards, none of them changes as it leaves or arrives."""
        cues = ("card_moved", "card_landed") if moves else ("cards_turned", None)
        super().__init__(after, duration, text, cue=cues[0], end_cue=cues[1])
        # not by uid, because cards that the player can't follow have none
        self._moves = tuple(moves)
        self._lifted: PlacedCard | None = None
        self._cards = cards or {}
        leading = lead_seconds(self._moves, self._cards) if cards else 0.0
        leaving = departure_seconds(self._moves, self._cards) if cards else 0.0
        arriving = arrival_seconds(self._moves, self._cards) if cards else 0.0
        if leading or leaving or arriving:
            self.timeline = Timeline(
                *([Part("lead", leading, "card_stirs")] if leading else []),
                *([Part("leave", leaving, "card_leaves")] if leaving else []),
                Part("play", duration, cues[0]),
                *([Part("arrive", arriving, "card_changes")] if arriving else []),
            )
        # by the index of the move, for a creature that leaves the battle zone: the card as it lay and as it goes,
        # how it turns, how late it begins and what share of the time is its own
        self._departures: dict[int, tuple[_Pose, _Pose, Departure, float, float]] = {}
        # by the index of the move: the card as it has arrived, and as it lies there
        self._arrivals: dict[int, tuple[_Pose, _Pose]] = {}
        # the way of their own, if any, in which the card that was played last returns creatures to a hand
        self.returned_by: Departure | None = None
        # the battle zone that a wave sweeps across
        self._swept: pygame.Rect | None = None
        # the uid of the card whose effect this is, where it lies, from which a ripple spreads to what it returns
        self.cause: int | None = None
        # the ripple's middle, how far it reaches, and its colour
        self._ripple: tuple[pygame.Vector2, float, str] | None = None
        # by the index of the move, for a card that takes its time before it sets off: how, and the card as it lies and
        # as it sets off
        self._leads: dict[int, tuple[str, _Pose, _Pose]] = {}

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
            if self._cards and lead(move, self._cards):
                lying, start = self._lead(move, start, own)
                self._leads[len(self._travels)] = _lead_kind(move), lying, start
            if self._cards and departs(move, self._cards) and start.card is not None:
                # it turns into what it becomes where it lies, and goes as that: a full card, or a mana card
                face = end.face if end.card is not None else Face.FULL
                going = replace(start, face=face, creature=None, dead=False, power=None)
                kind = self._departure(move, start)
                if kind is not Departure.SHATTER and not self.calm:
                    # it has been lifted off the board, and flies from up there; the wave carries it higher, tilted
                    rise = WAVE_RISE if kind is Departure.WAVE else RECALL_RISE
                    lifted = start.center + pygame.Vector2(0, -rise)
                    grown = round(start.size[0] * (1 + RECALL_GROWTH)), round(start.size[1] * (1 + RECALL_GROWTH))
                    tilt = start.angle + (WAVE_TILT if kind is Departure.WAVE else 0.0)
                    going = replace(going, center=lifted, size=grown, angle=tilt)
                self._departures[len(self._travels)] = start, going, kind, 0.0, 1.0
                start = going
            if self._cards and arrives(move, self._cards) and end.card is not None:
                # it flies as a full card, a back turning over into it, and changes once it is there
                landed = replace(end, face=Face.FULL, creature=None)
                self._arrivals[len(self._travels)] = landed, end
                end = landed
            self._travels.append((start, end))
            if move.new_uid in new:
                self._arriving.add(move.new_uid)

        # a wave reaches the creatures as it sweeps across their zone
        swept = [index for index, poses in self._departures.items() if poses[2] is Departure.WAVE]
        if swept:
            owner = self._moves[swept[0]].owner
            self._swept = (OWN_ZONES if owner == self.after.player else OPPONENT_ZONES)[Zone.BATTLE]
            for index in swept:
                lying, going, kind, _, _ = self._departures[index]
                # when the front of the wave is where it lies
                reach = (lying.center.x - self._swept.left + WAVE_REACH) / (self._swept.width + 2 * WAVE_REACH)
                self._departures[index] = lying, going, kind, WAVE_CROSSES * reach, WAVE_HIT
        # several called back at once are reached by a ripple from the card whose effect it is, the nearest first
        recalled = [index for index, poses in self._departures.items() if poses[2] is Departure.RECALL]
        cause = old.get(self.cause) if self.cause is not None else None
        if len(recalled) > 1 and cause is not None and cause.view.card is not None and not self.calm:
            middle = pygame.Vector2(cause.rect.center)
            reach = max(middle.distance_to(self._departures[index][0].center) for index in recalled) + RIPPLE_BEYOND
            color = style.ELEMENTS[collection()[cause.view.card].element]
            self._ripple = middle, reach, color
            for index in recalled:
                lying, going, kind, _, _ = self._departures[index]
                reached = RIPPLE_CROSSES * middle.distance_to(lying.center) / reach
                self._departures[index] = lying, going, kind, reached, min(RIPPLE_HIT, 1 - reached)
        # creatures that lift off together do so one after the other, from left to right
        lifted = sorted(
            (poses[0].center.x, index)
            for index, poses in self._departures.items()
            if poses[2] not in (Departure.SHATTER, Departure.WAVE) and self._ripple is None
        )
        # one alone has the whole time to itself
        stagger = RECALL_STAGGER if len(lifted) > 1 else 0.0
        for rank, (_, index) in enumerate(lifted):
            lying, going, kind, _, _ = self._departures[index]
            delay = stagger * rank / max(1, len(lifted) - 1)
            self._departures[index] = lying, going, kind, delay, 1 - stagger
        # the cards that leave a deck, by the index of their move
        self._from_deck = {index for index, move in enumerate(self._moves) if move.source is Zone.DECK}
        self._backs: list[tuple[_Pose, _Pose]] | None = None
        self._make_room_in_hand(before.view, after.view)
        self._arrange(before, old, new, states)

    def _lead(self, move: CardMoved, start: _Pose, own: bool) -> tuple[_Pose, _Pose]:
        """The card as it lies before it sets off, and as it sets off: a broken safeguard that is played, face up where
        it is seen (the player's own beside the banner, unless it was let go somewhere); a creature risen larger above
        its graveyard; and a safeguard that breaks as it lay."""
        if move.source is Zone.SAFEGUARDS and move.destination is Zone.BATTLE:
            lying = start
            if own and self._lifted is None:
                lying = _Pose(pygame.Vector2(layout.REVEALED.center), layout.REVEALED.size, 0.0, move.card, Face.FULL)
            return lying, replace(lying, card=move.card, face=Face.FULL, safeguard=None, seen=False)
        if move.source is Zone.GRAVEYARD:
            risen = start.center + pygame.Vector2(0, -REVIVE_RISE)
            size = round(start.size[0] * REVIVE_GROWTH), round(start.size[1] * REVIVE_GROWTH)
            return start, replace(start, center=risen, size=size)
        return start, start

    def _departure(self, move: CardMoved, lying: _Pose) -> Departure:
        if move.destination is Zone.HAND:
            return self.returned_by or Departure.RECALL
        if move.destination is Zone.MANA and not move.destroyed:
            return Departure.DRAWN
        return Departure.SHATTER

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
        part, done = self.timeline.at(progress * self.duration)
        if part == "lead":
            self._draw_moves(painter, 0.0, None, draw_board, leading=done)
        elif part == "leave":
            self._draw_moves(painter, 0.0, None, draw_board, leaving=done)
        elif part == "arrive":
            self._draw_moves(painter, 1.0, done, draw_board)
        else:
            self._draw_moves(painter, done, None, draw_board)

    def _draw_moves(
        self,
        painter: Painter,
        progress: float,
        arrival: float | None,
        draw_board: DrawBoard,
        leaving: float | None = None,
        shifted: float | None = None,
        condensing: float | None = None,
        settling: bool = False,
        leading: float | None = None,
    ) -> None:
        """The cards on their way, and then, once they are there, those that change as they arrive. With reduced motion,
        a card that changes its zone or its row fades out where it was and in where it goes, and the others still slide
        to make room, which is a small movement. The cards that make room can be further on their way than those that
        travel; cards played into mana can be shown condensing where they are; and cards that settle are nearly there,
        and already lie at their depth, under what covers them."""
        # how far the travelling cards are, and those that make room, one of which may change its row
        travelled, seen = _motion(progress, self.calm)
        flown, opacity = _motion(progress if shifted is None else shifted, self.calm)
        slid = smooth(progress if shifted is None else shifted)

        def shift(uid: int) -> Callable[[], None]:
            poses = self._shifts[uid]
            if uid in self._over:
                return lambda: _draw_between(painter, *poses, flown, opacity)
            return lambda: _draw_between(painter, *poses, slid)

        # a card that only makes room or turns keeps its depth, so that what lies on top of it stays on top
        in_place = {uid: shift(uid) for uid in self._shifts}
        moving = {
            uid: _rect_between(*poses, flown if uid in self._over else slid) for uid, poses in self._shifts.items()
        }
        moving |= dict.fromkeys(move.new_uid for move in self._moves if move.new_uid is not None)
        landed = arrival is not None
        # the board draws the cards that lie on it once they are there, so that they lie under what covers them
        travelling = {self._moves[index].new_uid for index in range(len(self._travels))}
        at_depth = travelling & self._arriving if landed else set()
        if landed:
            for index in self._arrivals:
                uid = self._moves[index].new_uid
                if uid in at_depth:
                    in_place[uid] = self._arrival_at(painter, index, arrival)
        else:
            # the cards that the step is about pass over everything until they are where they arrive
            in_place |= {uid: lambda: None for uid in (*self._arriving, *self._over)}
        if settling:
            for index, poses in enumerate(self._travels):
                uid = self._moves[index].new_uid
                if uid in self._arriving:
                    at_depth.add(uid)
                    in_place[uid] = lambda poses=poses: _draw_between(painter, *poses, travelled, seen)
        covered = [lambda poses=poses: _draw_between(painter, *poses, travelled, seen) for poses in self._covered]
        draw_board(self._after, InPlace(in_place, covered, moving=moving, backs=_backs_between(self._backs, slid)))
        if not landed:
            for uid in self._over:
                shift(uid)()
        flown, opacity = travelled, seen
        for index, poses in enumerate(self._travels):
            if settling and self._moves[index].new_uid in at_depth:
                continue
            if leading is not None:
                if index in self._leads:
                    _draw_lead(painter, *self._leads[index], leading, self.calm, index)
                else:
                    _draw_between(painter, *poses, 0.0)
                continue
            if condensing is not None:
                _draw_condensing(painter, poses, condensing, self.calm, index)
            elif leaving is not None and index in self._departures:
                lying, going, kind, delay, span = self._departures[index]
                _draw_departure(painter, lying, going, kind, (delay, span), leaving, self.calm, index)
            elif not landed and self._shattered(index) and not self.calm:
                # the ghost of a shattered creature becomes solid on its way
                solid = smooth(min(1.0, flown / GHOST_SOLID))
                ghost = pygame.Color(GHOST).lerp("white", solid)
                _draw_between(painter, *poses, flown, GHOST_OPACITY + (1 - GHOST_OPACITY) * solid, color=ghost)
            elif not landed:
                _draw_travel(painter, *poses, flown, opacity, index in self._from_deck, self.calm)
            elif self._moves[index].new_uid not in at_depth:
                if index in self._arrivals:
                    self._arrival_at(painter, index, arrival)()
                else:
                    _draw_between(painter, *poses, 1.0)
        if leaving is not None and self._swept is not None and not self.calm:
            _draw_wave(painter, self._swept, leaving)
        if leaving is not None and self._ripple is not None:
            _draw_ripple(painter, *self._ripple, leaving)
        if landed:
            # the light of an arrival lies over the cards around it
            for index, (landed_pose, end) in self._arrivals.items():
                _draw_arrival(painter, landed_pose, end, arrival, self.calm, index, light=True)

    def _shattered(self, index: int) -> bool:
        return index in self._departures and self._departures[index][2] is Departure.SHATTER

    def _arrival_at(self, painter: Painter, index: int, progress: float) -> Callable[[], None]:
        landed, end = self._arrivals[index]
        return lambda: _draw_arrival(painter, landed, end, progress, self.calm, index, light=False)


class ManaPlay(Glide):
    """A card played from a hand into mana condenses into its mana card, its element's particles spiralling into it,
    and then goes small into its place. The player's own condenses where it was let go; one that was clicked into mana
    first rises from the hand to the middle of the mana, as if it had been let go there. The opponent's comes out of
    their hand face up and stops in front of their mana, to be read. All take the same time, as both players see the
    same play."""

    def __init__(self, after: MatchView, text: str | None, moves: Sequence[CardMoved], cards: Mapping[int, Card]):
        super().__init__(after, MOVE_TIME, text, moves, cards)
        self.timeline = Timeline(Part("condense", MANA_PLAY_TIME, "mana_condenses"), Part("in", MOVE_TIME))

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        own = self._moves[0].owner == self.after.player
        dropped = own and self._lifted is not None
        # where it condenses, as the full card, and the same as its mana card
        condensing = []
        for start, end in self._travels:
            end = replace(end, face=Face.MANA)
            spot = start if dropped else _condensing_spot(end, own)
            full = replace(spot, card=end.card, face=Face.FULL, angle=spot.angle if dropped else 0.0)
            condensing.append((start, full, replace(full, face=Face.MANA), end))
        self._condensing = condensing
        total = MANA_PLAY_TIME + MOVE_TIME
        out, condense = MANA_DROPPED if dropped else MANA_CLICKED if own else MANA_SHOWN
        self.timeline = Timeline(
            *([Part("out", total * out, "card_moved")] if out else []),
            Part("condense", total * condense, "mana_condenses"),
            Part("in", total * (1 - out - condense)),
        )

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        part, done = self.timeline.at(progress * self.duration)
        if part == "out":
            # face up on its way out of the hand, whose other cards close up meanwhile
            self._travels = [(start, full) for start, full, _, _ in self._condensing]
            self._draw_moves(painter, done, None, draw_board, shifted=0.0)
        elif part == "condense":
            self._travels = [(full, mana) for _, full, mana, _ in self._condensing]
            self._draw_moves(painter, 0.0, None, draw_board, shifted=done, condensing=done)
        else:
            self._travels = [(mana, end) for _, _, mana, end in self._condensing]
            # it goes under the mana on its right while it still moves, so that it doesn't jump there once it is still
            settling = done >= MANA_SETTLES
            self._draw_moves(painter, done, None, draw_board, shifted=1.0, settling=settling)


def _condensing_spot(end: _Pose, own: bool) -> _Pose:
    """Where a card played into mana that wasn't let go somewhere condenses, as large as a card of a hand: over the
    middle of the player's own mana, or in front of the opponent's, where it is read."""
    width, height = layout.card_size(layout.HAND_WIDTH)
    mana = (OWN_ZONES if own else OPPONENT_ZONES)[Zone.MANA]
    center = mana.center if own else (mana.centerx, mana.bottom + SHOWN_GAP + height / 2)
    return replace(end, center=pygame.Vector2(center), size=(width, height))


def _draw_condensing(painter: Painter, poses: tuple[_Pose, _Pose], progress: float, calm: bool, seed: int) -> None:
    """A full card where it is turning into its mana card, its element's particles spiralling into it."""
    full, mana = poses
    assert full.card is not None
    printed = collection()[full.card]
    color = style.ELEMENTS[printed.element]
    center, size, made_for = tuple(full.center), full.size, full.size[0]
    turning = progress if calm else smooth(max(0.0, min(1.0, (progress - CONDENSE_LEAD) / (1 - CONDENSE_LEAD))))
    for pose, opacity in ((full, 1 - turning), (mana, turning)):
        painter.card(printed, pose.face, center, size, full.angle, opacity, made_for=made_for)
    if calm:
        return
    glow = math.sin(math.pi * turning)
    painter.halo(center, size, color, 30, full.angle, 0.7 * glow)
    image = ELEMENT_PARTICLES[printed.element]
    drawn = smooth(progress)
    for number in range(DRAWN_PARTICLES):
        turn = 2 * math.pi * number / DRAWN_PARTICLES + 2 * math.pi * drawn
        reach = 1.0 * (1 - drawn) + 0.1
        x = center[0] + math.cos(turn) * size[0] * reach
        y = center[1] + math.sin(turn) * size[1] * reach * 0.8
        side = 44 * (1 - 0.5 * drawn)
        painter.light(image, (x, y), (side, side), math.degrees(turn), min(1.0, 4 * (1 - drawn)), color)


def _lead_kind(move: CardMoved) -> str:
    if move.destination is Zone.BATTLE:
        return "sprung" if move.source is Zone.SAFEGUARDS else "risen"
    return "broken"


def _draw_lead(
    painter: Painter, kind: str, lying: _Pose, going: _Pose, progress: float, calm: bool, seed: int
) -> None:
    """A card taking its time before it sets off. One played from a broken safeguard is sprung: it turns face up if it
    was face down, and rays burst behind it while a ring of runes turns around it. A creature revived rises out of its
    graveyard in a pale light, with wisps. A safeguard whose shield breaks on its way to a graveyard stays where it lies
    while its shield breaks."""
    if kind == "broken":
        _draw_between(painter, lying, lying, 0.0)
        if not calm:
            _draw_shield_break(painter, lying.center, lying.size, progress, seed)
        return
    if calm:
        _draw_between(painter, lying, going, progress, 1 - progress if progress < 0.5 else progress)
        return
    card = going.card
    color = style.ELEMENTS[collection()[card].element] if card is not None else style.CYAN
    if kind == "sprung":
        burst = math.sin(math.pi * max(0.0, min(1.0, (progress - 0.2) / 0.8)))
        center, (width, _) = tuple(going.center), going.size
        painter.light("rays", center, (width * 2.8, width * 2.8), 40 * progress, burst, color)
        # face up, if it was face down
        _draw_between(painter, lying, going, min(1.0, progress / 0.35) if lying.card != going.card else 1.0)
        painter.halo(center, going.size, color, 30, going.angle, burst, hollow=True)
        painter.light("aura", center, (width * 1.9, width * 1.9), 90 * progress, 0.9 * burst, color)
        return
    # risen from its graveyard, pale at first
    rising = smooth(progress)
    pale = pygame.Color(GHOSTLY).lerp("white", smooth(max(0.0, (progress - 0.5) / 0.5)))
    _draw_between(painter, lying, going, rising, 0.4 + 0.6 * rising, color=pale)
    where = lying.center.lerp(going.center, rising)
    painter.halo(tuple(where), going.size, GHOSTLY, 24, 0.0, 0.7 * math.sin(math.pi * progress))
    rng = random.Random(seed)
    for _ in range(REVIVE_WISPS):
        x = lying.center.x + rng.uniform(-0.5, 0.5) * lying.size[0]
        up = rng.uniform(40, 110) * progress
        fade = math.sin(math.pi * max(0.0, min(1.0, progress * 1.4 - rng.uniform(0, 0.4))))
        painter.light("wisp", (x, lying.center.y - up), (44, 66), rng.uniform(-20, 20), fade, GHOSTLY)


def _draw_shield_break(painter: Painter, center: Point, size: Point, progress: float, seed: int) -> None:
    """A shield of light appears over a safeguard, cracks, and bursts apart into shards."""
    side = max(size) * 1.5
    appear = smooth(min(1.0, progress / BREAK_APPEARS))
    cracking = smooth(max(0.0, min(1.0, (progress - BREAK_APPEARS) / (BREAK_CRACKS - BREAK_APPEARS))))
    burst = max(0.0, (progress - BREAK_CRACKS) / (1 - BREAK_CRACKS))
    if burst <= 0:
        painter.light("glow", center, (side, side), 0, 0.8 * appear, style.CYAN)
        painter.halo(center, size, style.CYAN, 18, 0.0, appear)
        painter.light("cracks", center, (side, side), 0, cracking, SHIELD)
        return
    grown = side * (1 + 0.35 * burst)
    painter.light("shield_break", center, (grown, grown), 0, 1 - burst, "white")
    painter.light("impact", center, (side, side), 0, 0.6 * (1 - burst), style.CYAN)
    rng = random.Random(seed)
    for number in range(BREAK_SHARDS):
        angle = 2 * math.pi * (number + rng.uniform(-0.4, 0.4)) / BREAK_SHARDS
        distance = rng.uniform(50, 130) * smooth(burst)
        where = center[0] + math.cos(angle) * distance, center[1] + math.sin(angle) * distance
        spin = rng.uniform(-200, 200) * burst + rng.uniform(0, 360)
        painter.light(SHARDS[number % len(SHARDS)], where, (24, 24), spin, 1 - burst, SHIELD)


class Break(Step):
    """The shield of a broken safeguard breaks where it lies, before its owner is asked about it."""

    def __init__(self, after: MatchView, text: str | None, safeguard: int):
        super().__init__(after, BREAK_TIME, text, cue="shield_broken")
        self._safeguard = safeguard

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        self._slot = next((placed for placed in before.cards if placed.view.uid == self._safeguard), None)

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, InPlace())
        if self._slot is not None and not self.calm:
            _draw_shield_break(painter, self._slot.rect.center, self._slot.size, progress, self._safeguard)


class Cast(Glide):
    """A spell is cast: it rises large over the middle of the board, rays of its element burst behind it and its art
    glows, so that both players read it; then its energy streams from it to what it affects (or bursts all round, when
    that is chosen later), and the emptied card settles into the battle zone, from where it goes to the graveyard once
    it has resolved. Played from a broken safeguard, it is sprung first."""

    def __init__(
        self,
        after: MatchView,
        text: str | None,
        moves: Sequence[CardMoved],
        cards: Mapping[int, Card],
        aims: Sequence[int] = (),
    ):
        super().__init__(after, MOVE_TIME, text, moves, cards)
        self._aims = tuple(aims)
        total = MOVE_TIME + CAST_TIME
        sprung = lead_seconds(moves, cards)
        self.timeline = Timeline(
            *([Part("lead", sprung, "card_stirs")] if sprung else []),
            Part("rise", total * CAST_RISES, "card_moved"),
            Part("shown", total * CAST_SHOWN, "spell_cast"),
            Part("release", total * CAST_RELEASED, "spell_released"),
            Part("settle", total * (1 - CAST_RISES - CAST_SHOWN - CAST_RELEASED), "card_landed"),
        )

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        [(start, end)] = self._travels[:1] or [(None, None)]
        assert start is not None and end is not None
        card = self._moves[0].card
        size = layout.card_size(CAST_WIDTH)
        self._middle = _Pose(pygame.Vector2(layout.RIBBON.center), size, 0.0, card, Face.FULL)
        self._start, self._end = start, end
        placed = {placed.view.uid: placed for placed in before.cards}
        self._targets = [pygame.Vector2(placed[uid].rect.center) for uid in self._aims if uid in placed]
        self._color = style.ELEMENTS[collection()[card].element] if card is not None else style.CYAN

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        part, done = self.timeline.at(progress * self.duration)
        if part == "lead":
            self._draw_moves(painter, 0.0, None, draw_board, leading=done)
            return
        if part == "rise":
            self._travels = [(self._start, self._middle)]
            self._draw_moves(painter, done, None, draw_board, shifted=0.0)
            return
        if part == "settle":
            self._travels = []
            self._draw_moves(painter, done, None, draw_board)
            going = smooth(done) if not self.calm else (0.0 if done < 0.5 else 1.0)
            seen = 1.0 if not self.calm else abs(1 - 2 * done)
            _draw_travel(painter, replace(self._middle), self._end, going, seen)
            return
        self._travels = []
        self._draw_moves(painter, 0.0, None, draw_board)
        center, (width, _) = tuple(self._middle.center), self._middle.size
        shown = smooth(done) if part == "shown" else 1.0
        released = done if part == "release" else 0.0
        if not self.calm:
            spin = 30 * (progress * self.duration)
            painter.light("rays", center, (width * 3.0, width * 3.0), spin, shown * (1 - released), self._color)
        # it empties as its energy leaves it
        empty = pygame.Color("white").lerp(EMPTIED_SPELL, released)
        printed = collection()[self._middle.card] if self._middle.card is not None else None
        if printed is not None:
            painter.card(printed, Face.FULL, center, self._middle.size, 0.0, 1.0, empty, made_for=width)
        if self.calm:
            return
        # a light around it, and only a little over its art, which is read
        glow = 0.8 * math.sin(math.pi * shown) + 0.4
        painter.halo(center, self._middle.size, self._color, 30, 0.0, glow, hollow=True)
        painter.halo(center, self._middle.size, self._color, 12, 0.0, 0.15 * glow)
        if released:
            _draw_released(painter, self._middle.center, self._targets, released, self._color, self._middle.card)


def _draw_released(
    painter: Painter,
    middle: pygame.Vector2,
    targets: Sequence[pygame.Vector2],
    progress: float,
    color: str,
    card: int | None,
) -> None:
    """The energy of a spell as its element's particles: a stream to each card that it affects, or, when that is chosen
    later, a burst all round."""
    image = ELEMENT_PARTICLES[collection()[card].element] if card is not None else "glow"
    rng = random.Random(card)
    ends = list(targets) or [
        middle + pygame.Vector2(260, 0).rotate(360 * number / RELEASE_BURST) for number in range(RELEASE_BURST)
    ]
    for end in ends:
        for number in range(RELEASE_STREAM):
            # each particle sets off a little after the one before
            own = max(0.0, min(1.0, (progress - 0.5 * number / RELEASE_STREAM) / 0.5))
            if own <= 0.0 or own >= 1.0:
                continue
            side = (end - middle).rotate(90)
            bend = side.normalize() * rng.uniform(-30, 30) * math.sin(math.pi * own) if side.length() else side
            where = middle.lerp(end, smooth(own)) + bend
            painter.light(image, tuple(where), (42, 42), 360 * own, math.sin(math.pi * own), color)
        if targets and progress > 0.5:
            flash = math.sin(math.pi * (progress - 0.5) / 0.5)
            painter.light("glow", tuple(end), (160, 160), 0, 0.7 * flash, color)


def _draw_travel(
    painter: Painter,
    start: _Pose,
    end: _Pose,
    progress: float,
    opacity: float = 1.0,
    from_deck: bool = False,
    calm: bool = False,
) -> None:
    """A card on its way. One that leaves with another face of the same card than it arrives with, such as a destroyed
    creature on its way to the graveyard, turns into it as it lifts off. One from a deck lifts off it, turns over early
    and flies along a slight bow towards the middle of the board."""
    if from_deck and not calm:
        turned = min(1.0, progress / DECK_TURN_SHARE)
        toward = 1 if start.center.y < layout.RIBBON.centery else -1
        bow = toward * min(BOW_MOST, start.center.distance_to(end.center) * BOW_SHARE) * math.sin(math.pi * progress)
        lifted = 1 + LIFT_GROWTH * math.sin(math.pi * min(1.0, progress / (2 * DECK_TURN_SHARE)))
        _draw_between(painter, start, end, progress, opacity, turned, (0.0, bow), lifted)
        return
    if start.card is None or start.card != end.card or start.face is end.face:
        _draw_between(painter, start, end, progress, opacity)
        return
    lifted = min(1.0, progress / LIFT_SHARE)
    if lifted < 1.0:
        _draw_between(painter, start, replace(end, face=start.face), progress, opacity * (1 - lifted))
    _draw_between(painter, replace(start, face=end.face), end, progress, opacity * lifted)


class Return(Step):
    """A card that the player let go of goes back to where it lies on the board: a card of the hand that wasn't
    played, or a Defender, which blocks from there. It passes over everything on the way."""

    def __init__(self, after: MatchView, lifted: PlacedCard, refused: bool = False):
        """A card that was refused gives a short red shake where it was let go before it goes back."""
        super().__init__(after, RETURN_TIME, cue="card_returned")
        self._lifted, self._refused = lifted, refused

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        uid = self._lifted.view.uid
        place = next(placed for placed in after.cards if placed.view.uid == uid)
        power = _power_now(place, before.view, self.powers)
        states = _states(before.view, self.after)
        self._poses = _pose(self._lifted, power, states), _pose(place, power, states)
        distance = self._poses[0].center.distance_to(self._poses[1].center)
        seconds = min(RETURN_TIME, max(RETURN_LEAST, distance / RETURN_SPEED))
        self.timeline = Timeline(
            *([Part("shake", REFUSED_SHAKE, "card_refused")] if self._refused else []),
            Part("play", seconds, "card_returned"),
        )

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._after, InPlace({self._lifted.view.uid: lambda: None}))
        part, done = self.timeline.at(progress * self.duration)
        if part == "shake":
            start = self._poses[0]
            sway = 0.0 if self.calm else 9 * (1 - done) * math.sin(done * 5 * 2 * math.pi)
            shaken = replace(start, center=start.center + pygame.Vector2(sway, 0))
            painter.halo(tuple(shaken.center), shaken.size, style.DANGER, 22, shaken.angle, math.sin(math.pi * done))
            _draw_between(painter, shaken, shaken, 1.0)
            return
        _draw_between(painter, *self._poses, *_motion(done, self.calm))


class Show(Glide):
    """Cards from the top of a deck fly to the middle of the board together, turning face up, stay there to be read and
    then go on to where they lie."""

    def __init__(self, after: MatchView, text: str | None, moves: Sequence[CardMoved], cards: Mapping[int, Card]):
        super().__init__(after, 0.0, text, moves, cards)
        arriving = arrival_seconds(moves, cards)
        # cards for mana condense into their mana cards where they are shown, once they have been read
        self._condenses = any(condenses_from_deck(move) for move in moves)
        self.timeline = Timeline(
            Part("fly", SHOW_FLY_TIME, "cards_shown"),
            Part("hold", SHOW_HOLD_TIME),
            *([Part("condense", DECK_CONDENSE_TIME, "mana_condenses")] if self._condenses else []),
            Part("land", MOVE_TIME, "card_moved"),
            *([Part("arrive", arriving, "card_changes")] if arriving else []),
        )

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        middle = _in_the_middle([(end, move.card) for move, (_, end) in zip(self._moves, self._travels)])
        # shown full in the middle, they go on as full cards
        self._arrivals = {
            index: (replace(landed, face=Face.FULL), end) for index, (landed, end) in self._arrivals.items()
        }
        self._travels = [
            (start, self._arrivals[index][0] if index in self._arrivals else end)
            for index, (start, end) in enumerate(self._travels)
        ]
        # the hand makes room for what leaves it as that flies out, and for what comes to it as that lands
        self._backs_leaving = None
        if self._backs is not None:
            between = _backs(len(self._backs))
            self._backs_leaving = [(start, place) for (start, _), place in zip(self._backs, between)]
            self._backs = [(place, end) for (_, end), place in zip(self._backs, between)]
        self._to_middle = [(start, shown) for (start, _), shown in zip(self._travels, middle)]
        self._travels = [(shown, end) for shown, (_, end) in zip(middle, self._travels)]
        # as their mana cards where they were shown, and then on their way
        self._condensed = [(shown, replace(shown, face=end.face)) for shown, end in self._travels]
        # they leave the deck on the way to the middle, and go on from there
        self._to_middle_from_deck, self._from_deck = self._from_deck, set()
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
        if part == "condense":
            # the mana makes room meanwhile
            shown = self._travels
            self._travels = list(self._condensed)
            self._draw_moves(painter, 0.0, None, draw_board, shifted=done, condensing=done)
            self._travels = shown
            return
        if part == "land" and self._condenses:
            shown = self._travels
            self._travels = [(mana, end) for (_, mana), (_, end) in zip(self._condensed, shown)]
            self._draw_moves(painter, done, None, draw_board, shifted=1.0, settling=done >= MANA_SETTLES)
            self._travels = shown
            return
        if part == "land":
            self._draw_moves(painter, done, None, draw_board)
            return
        if part == "arrive":
            self._draw_moves(painter, 1.0, done, draw_board)
            return
        flown = _motion(done, self.calm) if part == "fly" else (1.0, 1.0)
        # what closes up only slides, also with reduced motion
        slid = smooth(done) if part == "fly" else 1.0
        closing = {
            uid: lambda poses=poses: _draw_between(painter, *poses, slid) for uid, poses in self._closing.items()
        }
        draw_board(self._taken, InPlace(closing, backs=_backs_between(self._backs_leaving, slid)))
        for index, poses in enumerate(self._to_middle):
            _draw_travel(painter, *poses, *flown, index in self._to_middle_from_deck, self.calm)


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


class Departure(StrEnum):
    """How a creature that leaves the battle zone turns into the card that it goes as."""

    # destroyed: it cracks and breaks into shards, leaving a ghost of the card that becomes solid on its way
    SHATTER = "shatter"
    # returned to a hand: it lifts off, its element's particles whirl around it, and it turns into the full card
    RECALL = "recall"
    # put into mana without being destroyed: it lifts off, and its element's particles are drawn into it as it
    # condenses into its mana card
    DRAWN = "drawn"
    # returned to a hand by Tsunami: a wave sweeps across, and each creature is swept up by it as its crest arrives,
    # turning into its full card in the spray
    WAVE = "wave"


# the slugs of cards with a way of their own for the creatures that they return to a hand
SIGNATURE_RETURNS = {"water_tsunami": Departure.WAVE}


class Shuffle(Step):
    """The top cards of a deck split into two halves, which riffle back together one card after the other and square
    up. With reduced motion, the deck only glows."""

    def __init__(self, after: MatchView, text: str | None, own: bool):
        super().__init__(after, SHUFFLE_TIME, text, cue="deck_shuffled")
        self._own = own

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        side = self.after.own if self._own else self.after.opponent
        rect = (OWN_ZONES if self._own else OPPONENT_ZONES)[Zone.DECK]
        pile = layout.deck_pile(rect, side.deck_count)
        draw_board(self._after, InPlace(decks={self._own: lambda: _draw_shuffle(painter, pile, progress, self.calm)}))


def _draw_shuffle(painter: Painter, pile: Sequence[pygame.Rect], progress: float, calm: bool) -> None:
    size = layout.card_size(layout.BACK_ROW_WIDTH)
    if not pile:
        return
    top = pile[-1]
    moving = [] if calm else pile[-SHUFFLED_CARDS:]
    for rect in pile[: len(pile) - len(moving)]:
        color = "white" if rect == top else DECK_SHADOW
        painter.card(None, Face.COMPACT, rect.center, size, color=color)
    if calm:
        painter.halo(top.center, size, style.CYAN, 16, 0.0, 0.6 * math.sin(math.pi * progress))
        return
    split = smooth(min(1.0, progress / SHUFFLE_SPLIT))
    count = len(moving)
    # the bottom card of the two halves comes back first, the top one last
    for number, rect in enumerate(moving):
        side = -1 if number % 2 else 1
        start = SHUFFLE_SPLIT + (SHUFFLE_RIFFLE - SHUFFLE_SPLIT) * number / count
        back = smooth(max(0.0, min(1.0, (progress - start) / ((SHUFFLE_RIFFLE - SHUFFLE_SPLIT) / count * 2))))
        apart = split * (1 - back)
        # the halves lie apart, each a little turned and lifted
        center = (top.centerx + side * size[0] * 0.6 * apart, top.centery - 6 * apart + (rect.centery - top.centery))
        # they square up at the end with a small drop
        settle = max(0.0, (progress - SHUFFLE_RIFFLE) / (1 - SHUFFLE_RIFFLE))
        center = center[0], center[1] - 3 * math.sin(math.pi * settle)
        color = "white" if number == count - 1 else DECK_SHADOW
        painter.card(None, Face.COMPACT, center, size, side * 7 * apart, color=color)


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
    # a graveyard shows its cards as they are printed
    face = Face.FULL if zone is Zone.GRAVEYARD else Face.COMPACT
    return _Pose(pygame.Vector2(center), layout.card_size(width), 0.0, shown, face)


def _motion(progress: float, calm: bool) -> tuple[float, float]:
    """How far a card is on its way and how strongly it shows. A calm card doesn't fly: it fades out where it was, and
    in where it goes."""
    if calm:
        return (0.0 if progress < 0.5 else 1.0), abs(1 - 2 * progress)
    return smooth(progress), 1.0


def _draw_between(
    painter: Painter,
    start: _Pose,
    end: _Pose,
    progress: float,
    opacity: float = 1.0,
    turned: float | None = None,
    offset: Point = (0.0, 0.0),
    scale: float = 1.0,
    color: pygame.typing.ColorLike = "white",
) -> None:
    """A card on its way. One that turns over does so over the whole way, or as far as `turned` says. The offset moves
    it off the straight line, the scale makes it larger, and the colour multiplies its face."""
    width, height = (a + (b - a) * progress for a, b in zip(start.size, end.size))
    shown = end if progress >= 0.5 else start
    if start.card != end.card:
        # turns over on the way
        turning = progress if turned is None else turned
        shown = end if turning >= 0.5 else start
        width *= abs(math.cos(math.pi * turning))
    middle = start.center.lerp(end.center, progress)
    center = middle.x + offset[0], middle.y + offset[1]
    size = max(1.0, width * scale), height * scale
    angle = start.angle + (end.angle - start.angle) * progress
    # one image for the whole way, or every size on it would be made and kept
    made_for = shown.size[0]
    if shown.card is not None:
        printed = collection()[shown.card]
        painter.card(
            printed, shown.face, center, size, angle, opacity, color, made_for=made_for, power=shown.power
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


def _draw_arrival(
    painter: Painter, landed: _Pose, end: _Pose, progress: float, calm: bool, seed: int, light: bool
) -> None:
    """A card that has arrived where it lies, as a full card, turning into what lies there: the card itself, which lies
    at its depth, or the light around it, over everything.

    A creature flashes: a flare of the element's colour hides the change at its peak, with a pillar, a ring and the
    element's particles, and it settles with one small bounce. A mana card sheds its full face like a shell, which
    grows and fades while the mana card shows through it."""
    assert end.card is not None
    printed = collection()[end.card]
    color = style.ELEMENTS[printed.element]
    center, (width, height) = tuple(end.center), end.size

    def card(pose: _Pose, scale: float = 1.0, opacity: float = 1.0) -> None:
        size = width * scale, height * scale
        painter.card(printed, pose.face, center, size, end.angle, opacity, made_for=width, power=pose.power)

    if calm:
        if not light:
            card(end, opacity=progress)
            card(landed, opacity=1 - progress)
        return
    if end.face is Face.COMPACT:
        # the light is brightest as the card changes under it
        peak = 0.35
        before = progress < peak
        flare = smooth(progress / peak) if before else 1 - smooth((progress - peak) / (1 - peak))
        after = 0.0 if before else (progress - peak) / (1 - peak)
        # it swells into the light, then dips below its size once and settles
        scale = 1 + 0.06 * flare if before else 1 + 0.06 * (1 - after) ** 2 * math.cos(1.5 * math.pi * after)
        if not light:
            card(landed if before else end, scale)
            return
        size = width * scale, height * scale
        # strong enough to hide the change, never a blank slab: the card stays seen through it
        painter.halo(center, size, "white", 18, end.angle, 0.45 * flare)
        painter.halo(center, size, color, 46, end.angle, 0.8 * flare)
        rising = max(0.0, min(1.0, (progress - 0.15) / 0.85))
        column = center[0], center[1] - height * 0.3
        painter.light("pillar", column, (width * 1.6, height * 1.9), 0, math.sin(math.pi * rising), color)
        if not before:
            ring = width * (0.9 + 1.8 * smooth(after))
            painter.light("shockwave", center, (ring, ring), 0, (1 - after) ** 1.5, color)
            _draw_arrival_particles(painter, printed.element, center, (width, height), after, seed)
        return
    # a mana card lies among others, so all of it lies at its depth
    if light:
        return
    card(end, opacity=smooth(min(1.0, progress / 0.55)))
    scale = 1 + 0.14 * smooth(progress)
    fading = 1 - smooth(min(1.0, progress / 0.7))
    card(landed, scale, fading)
    painter.halo(center, (width * scale, height * scale), color, 16, end.angle, 0.9 * fading, hollow=True)
    painter.halo(center, (width, height), color, 18, end.angle, 0.5 * math.sin(math.pi * progress))
    puff = width * (1.1 + 0.8 * progress)
    painter.light("dust", center, (puff, puff), 0, 0.6 * math.sin(math.pi * progress), color)


def _draw_departure(
    painter: Painter,
    lying: _Pose,
    going: _Pose,
    kind: Departure,
    timing: tuple[float, float],
    progress: float,
    calm: bool,
    seed: int,
) -> None:
    """A creature that leaves the battle zone turning, where it lies, into the card that it goes as, in the way of its
    kind. All but a shattered one lift off the board first, leaving their shadow there, change in the air as the shadow
    fades, and go from there. The timing is how late it begins, and the share of the time that is its own."""
    assert lying.card is not None
    printed = collection()[lying.card]
    color = style.ELEMENTS[printed.element]
    center, (width, height), angle = tuple(lying.center), lying.size, lying.angle

    def card(
        pose: _Pose,
        scale: float = 1.0,
        opacity: float = 1.0,
        shift: float = 0.0,
        shade: float = 0.0,
        rise: float = 0.0,
        color: pygame.typing.ColorLike = "white",
        narrow: float = 1.0,
    ) -> None:
        size = max(1.0, width * scale * narrow), height * scale
        where = center[0] + shift, center[1] - rise
        tint = pygame.Color(color).lerp(CRACKED, shade)
        # the same image as on its way, so that nothing in it moves as it sets off
        made_for = pose.size[0]
        painter.card(printed, pose.face, where, size, angle, opacity, tint, made_for=made_for, power=pose.power)

    if calm:
        card(lying, opacity=1 - progress)
        card(going, opacity=progress)
        return
    if kind is Departure.WAVE:
        _draw_swept(painter, lying, going, timing, progress, seed)
        return
    if kind is not Departure.SHATTER:
        # its own time, after those of the creatures to its left
        delay, span = timing
        own = max(0.0, min(1.0, (progress - delay) / span))
        lift = smooth(min(1.0, own / RECALL_LIFTED))
        turning = smooth(max(0.0, min(1.0, (own - RECALL_LIFTED) / (1 - RECALL_LIFTED))))
        leaving = smooth(max(0.0, (own - RECALL_SHADOW_GOES) / (1 - RECALL_SHADOW_GOES)))
        rise, scale = RECALL_RISE * lift, 1 + RECALL_GROWTH * lift
        # the shadow stays on the board, larger and softer the higher the card is, and is gone once it goes
        shadow = center[0] + 3 * lift, center[1] + 4 + 6 * lift
        spread = width * (1 + 0.04 * lift), height * (1 + 0.04 * lift)
        painter.shadow(shadow, spread, round(8 + 14 * lift), angle, 0.75 * lift * (1 - leaving))
        lifted, size = (center[0], center[1] - rise), (width * scale, height * scale)
        glow = math.sin(math.pi * turning)
        image = ELEMENT_PARTICLES[printed.element]
        if kind is Departure.DRAWN:
            card(lying, scale, 1 - turning, rise=rise)
            card(going, scale, turning, rise=rise)
            # its element's particles spiral into it as it condenses, lit from within
            painter.halo(lifted, size, color, 30, angle, 0.7 * glow)
            for number in range(DRAWN_PARTICLES):
                turn = 2 * math.pi * number / DRAWN_PARTICLES + 2 * math.pi * turning
                reach = 1.0 * (1 - turning) + 0.1
                x = lifted[0] + math.cos(turn) * width * reach
                y = lifted[1] + math.sin(turn) * height * reach * 0.8
                side = 44 * (1 - 0.5 * turning)
                # they show from the start, and go out as they reach it
                painter.light(image, (x, y), (side, side), math.degrees(turn), min(1.0, 4 * (1 - turning)), color)
            return
        # it turns over like a card, and is its full card when it comes round: edge on, neither face shows, and a glint
        # runs down the edge
        facing = abs(math.cos(math.pi * turning))
        card(lying if turning < 0.5 else going, scale, rise=rise, narrow=facing)
        edge = 1 - facing
        painter.light("glow", lifted, (30 + 50 * edge, size[1] * 1.2), angle, edge * edge, color)
        painter.light("glow", lifted, (10 + 14 * edge, size[1] * 1.05), angle, edge * edge, "white")
        for number in range(RECALL_PARTICLES):
            turn = 2 * math.pi * number / RECALL_PARTICLES + 3 * math.pi * turning
            x = lifted[0] + math.cos(turn) * width * 0.75
            y = lifted[1] + math.sin(turn) * height * 0.6
            painter.light(image, (x, y), (24, 24), math.degrees(turn), glow, color)
        return
    if progress < SHATTER_BREAK:
        cracking = smooth(progress / SHATTER_BREAK)
        tremble = 4 * cracking * math.sin(progress / SHATTER_BREAK * 6 * math.pi)
        # it darkens, so that the glowing cracks stand out from its art
        card(lying, shift=tremble, shade=cracking)
        if lying.dead:
            draw_skull(painter, (center[0] + tremble, center[1]), (width, height))
        cracks = width * 1.2, height * 1.2
        painter.light("cracks", (center[0] + tremble, center[1]), cracks, angle, cracking, style.DANGER)
        painter.light("cracks", (center[0] + tremble, center[1]), cracks, angle, 0.6 * cracking, CRACK_CORE)
        return
    broken = (progress - SHATTER_BREAK) / (1 - SHATTER_BREAK)
    # what is left of it is a faint dark ghost of the card, which becomes solid on its way
    card(going, opacity=GHOST_OPACITY * smooth(min(1.0, broken / 0.6)), color=GHOST)
    puff = width * (1.3 + 0.5 * broken)
    painter.light("smoke", center, (puff, puff), 0, 0.45 * (1 - broken) * min(1.0, broken * 5), SMOKE)
    rng = random.Random(seed)
    for number in range(SHATTER_SHARDS):
        image = SHARDS[number % len(SHARDS)]
        start = rng.uniform(-0.45, 0.45) * width, rng.uniform(-0.45, 0.45) * height
        direction = pygame.Vector2(start).normalize() if any(start) else pygame.Vector2(0, -1)
        distance = rng.uniform(60, 160) * smooth(broken)
        spin = rng.uniform(-240, 240) * broken + rng.uniform(0, 360)
        side = rng.uniform(26, 46)
        where = center[0] + start[0] + direction.x * distance, center[1] + start[1] + direction.y * distance
        painter.light(image, where, (side, side), spin, 1 - broken, color)


def _draw_swept(
    painter: Painter, lying: _Pose, going: _Pose, timing: tuple[float, float], progress: float, seed: int
) -> None:
    """A creature that the wave has reached: water splashes up under it, and it rises and tilts with the wave, turning
    into its full card in the spray, and rides there until it is carried off."""
    assert lying.card is not None
    printed = collection()[lying.card]
    reached, hit = timing
    own = max(0.0, min(1.0, (progress - reached) / hit))
    lift, turning = smooth(own), smooth(max(0.0, min(1.0, (own - 0.15) / 0.7)))
    center, (width, height) = lying.center, lying.size
    scale = 1 + RECALL_GROWTH * lift
    size = width * scale, height * scale
    where = center.x, center.y - WAVE_RISE * lift
    angle = lying.angle + WAVE_TILT * lift
    painter.shadow((center.x + 4 * lift, center.y + 6 + 8 * lift), (width, height), round(8 + 16 * lift), 0, 0.7 * lift)
    for pose, opacity in ((lying, 1 - turning), (going, turning)):
        painter.card(printed, pose.face, where, size, angle, opacity, made_for=going.size[0], power=pose.power)
    if 0.0 < own < 1.0:
        splash = width * (1.2 + 0.6 * own)
        below = center.x, center.y + height * 0.25 - 20 * own
        painter.light("splash", below, (splash, splash), 0, math.sin(math.pi * own), WATER)
        rng = random.Random(seed)
        for _ in range(WAVE_SPRAY):
            dx, up = rng.uniform(-0.6, 0.6) * width, rng.uniform(60, 140)
            x, y = center.x + dx + 40 * own, center.y + height * 0.3 - up * own
            painter.light("droplet", (x, y), (18, 18), 30, 1 - own, WATER)


def _draw_ripple(painter: Painter, middle: pygame.Vector2, reach: float, color: str, progress: float) -> None:
    """A ring of light that spreads from the card whose effect returns several creatures, reaching each in turn."""
    spread = min(1.0, progress / RIPPLE_CROSSES)
    if spread >= 1.0:
        return
    radius = reach * spread
    # as strong when it reaches the farthest creature as at the first, and only then fading
    strength = min(1.0, spread * 6) * (1 - smooth(max(0.0, (spread - RIPPLE_FADES) / (1 - RIPPLE_FADES))))
    for scale, shade, share in ((2.0, color, 1.0), (2.04, color, 0.7), (1.9, "white", 0.6)):
        painter.light("shockwave", middle, (scale * radius, scale * radius), 0, share * strength, shade)


def _draw_wave(painter: Painter, zone: pygame.Rect, progress: float) -> None:
    """The wave that sweeps across a battle zone from left to right: a curling crest with foam at its front."""
    crossing = min(1.0, progress / WAVE_CROSSES)
    front = zone.left - WAVE_REACH + (zone.width + 2 * WAVE_REACH) * crossing
    strength = min(1.0, progress / 0.1) * (1 - smooth(max(0.0, (progress - WAVE_CROSSES) / (1 - WAVE_CROSSES))))
    rows = 3
    for row in range(rows):
        y = zone.top + zone.height * (row + 0.5) / rows
        # the body behind the crest, and the foam at its front
        painter.light("wind", (front - WAVE_REACH * 0.55, y), (WAVE_REACH * 1.6, zone.height * 0.6), 0, strength, WATER)
        painter.light("trail", (front, y), (WAVE_REACH * 1.2, zone.height * 0.5), 0, 0.8 * strength, FOAM)


def _draw_arrival_particles(
    painter: Painter, element: Element, center: Point, size: Point, progress: float, seed: int
) -> None:
    """The element's particles, flying out from the card's edge and up, the same way every time it is drawn."""
    rng = random.Random(seed)
    image, color = ELEMENT_PARTICLES[element], style.ELEMENTS[element]
    for number in range(ARRIVAL_PARTICLES):
        angle = 2 * math.pi * (number + rng.uniform(-0.3, 0.3)) / ARRIVAL_PARTICLES
        speed, side, turn = rng.uniform(50, 110), rng.uniform(18, 30), rng.uniform(-90, 90)
        direction = math.cos(angle), math.sin(angle)
        travelled = smooth(progress) * speed
        start = size[0] * 0.45 * direction[0], size[1] * 0.45 * direction[1]
        x = center[0] + start[0] + direction[0] * travelled
        # they drift upwards as they go
        y = center[1] + start[1] + direction[1] * travelled - 40 * progress * progress
        # the droplet and the swirl point the way that they fly; the others tumble
        facing = math.degrees(math.atan2(direction[0], -direction[1]))
        spin = facing if element in (Element.WATER, Element.AIR) else turn * progress + math.degrees(angle)
        opacity = (1 - progress) * min(1.0, progress * 8)
        painter.light(image, (x, y), (side, side), spin, opacity, color)


class Arrow(Step):
    """An attack, a block, or an effect that acts on chosen cards."""

    def __init__(
        self,
        after: MatchView,
        text: str | None,
        source: int,
        targets: Sequence[int],
        own_attack: bool,
        kind: str = "attack",
    ):
        """The kind is an attack, a block or an effect, which colours the light that runs along it."""
        super().__init__(after, ATTACK_TIME, text, cue="arrow")
        self._source, self._targets, self._own_attack = source, targets, own_attack
        self._kind = kind
        # the player drew it, so it is whole from the first frame instead of growing
        self.whole = False

    @property
    def at_player(self) -> bool:
        """Whether it is an attack on a player, at their portrait."""
        return not self._targets

    def is_between(self, source: int, targets: Sequence[int]) -> bool:
        return self._source == source and tuple(self._targets) == tuple(targets)

    def shows(self, source: int, targets: Sequence[int]) -> bool:
        """Whether it is the arrow from the card to these, in any order."""
        return self._source == source and sorted(self._targets) == sorted(targets)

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
        printed = self._source_card.view.card
        if self._kind == "block":
            self._color = style.CYAN
        elif self._kind == "effect" and printed is not None:
            self._color = style.ELEMENTS[collection()[printed].element]
        else:
            self._color = ATTACKER.color

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        """An arrow that the player drew is whole at once, and light runs along it to what it points at; any other
        grows to it. Either way, where it arrives it flashes, so that what was done is seen to land."""
        charge = hit = None
        if self.calm:
            length = 1.0
        elif self.whole:
            length = 1.0
            charged, struck = ARROW_CHARGED
            charge = smooth(progress / charged) if progress < charged else None
            hit = (progress - charged) / (struck - charged) if charged <= progress < struck else None
        else:
            grown, struck = ARROW_GROWN
            length = min(1.0, progress / grown)
            hit = (progress - grown) / (struck - grown) if grown <= progress < struck else None

        def arrows() -> None:
            start = self._source_card.rect.center
            _draw_highlight(painter, self._source_card, ATTACKER)
            ends = [target.rect.center for target in self._target_cards]
            for target in self._target_cards:
                if length == 1.0:
                    _draw_highlight(painter, target, ATTACKED)
            if not self._target_cards:
                # directly at a player
                ends = [layout.portrait(not self._own_attack).center]
            for end in ends:
                draw_arrow(painter, start, end, length)
                if charge is not None:
                    draw_charge(painter, start, end, charge, self._color)
                if hit is not None:
                    _draw_hit(painter, end, hit, self._color)

        # under the ribbon, which says what happens, so that the arrow doesn't run through its text
        draw_board(self._before, InPlace(over_cards=arrows))


def _draw_highlight(painter: Painter, placed: PlacedCard, highlight: Highlight) -> None:
    # only the light, around the card that is already drawn
    painter.halo(placed.rect.center, placed.size, highlight.color, highlight.reach, placed.angle, 0.9)


def _bow(start: Sequence[float], end: Sequence[float]) -> list[pygame.Vector2]:
    """The points of the bow of an arrow, from its start to its tip; none for one too short to be drawn."""
    start, end = pygame.Vector2(start), pygame.Vector2(end)
    whole = end - start
    if whole.length() < 40:
        return []
    bend = start.lerp(end, 0.5) + whole.rotate(90) * 0.1
    count = max(12, round(whole.length() / 22))
    return [start.lerp(bend, at).lerp(bend.lerp(end, at), at) for at in (i / count for i in range(count + 1))]


def draw_charge(
    painter: Painter, start: Sequence[float], end: Sequence[float], at: float, color: str, strength: float = 1.0
) -> None:
    """A pulse of light this far along the arrow, from its start to its tip, lighting up the line behind it."""
    points = _bow(start, end)
    if not points:
        return
    place = at * (len(points) - 1)
    index = min(len(points) - 2, int(place))
    here = points[index].lerp(points[index + 1], place - index)
    for behind in range(max(0, index - CHARGE_TAIL), index + 1):
        first, second = points[behind], points[behind + 1]
        step = second - first
        lit = strength * (1 - (index - behind) / (CHARGE_TAIL + 1))
        angle = math.degrees(math.atan2(step.y, step.x))
        painter.light("glow", (first + second) / 2, (step.length() * 3.4, 40), angle, lit, color)
    step = points[index + 1] - points[index]
    painter.light("glow", here, (220, 100), math.degrees(math.atan2(step.y, step.x)), strength, color)
    painter.light("glow", here, (120, 120), 0, strength, "#fff4e0")


def _draw_hit(painter: Painter, end: Sequence[float], progress: float, color: str) -> None:
    """A flash where the pulse of an arrow arrives."""
    strength = math.sin(math.pi * progress)
    burst = 120 + 80 * progress
    painter.light("impact", end, (burst, burst), 0, 0.8 * strength, color)
    painter.light("spark", end, (110, 110), 40 * progress, strength, "#ffffff")


def draw_arrow(painter: Painter, start: Sequence[float], end: Sequence[float], length: float) -> None:
    """A bow of light, with light flowing towards its tip."""
    shown = _bow(start, end)
    if not shown:
        return
    count = len(shown) - 1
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
    """Two creatures clash: they lunge towards each other and meet between them with a slash and an impact, both
    powers flashing, and spring back, the stronger one's power in gold. With reduced motion they stay where they are."""

    def __init__(self, after: MatchView, event: BattleFought, text: str):
        super().__init__(after, BATTLE_TIME, text, cue="battle")
        self._event = event

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        placed = {placed.view.uid: placed for placed in before.cards}
        event = self._event
        states = _states(before.view, self.after)
        self._sides = [
            (placed[uid], _pose(placed[uid], power, states), power, power >= other)
            for uid, power, other in (
                (event.attacker, event.attacker_power, event.defender_power),
                (event.defender, event.defender_power, event.attacker_power),
            )
        ]
        attacker, defender = (pose.center for _, pose, _, _ in self._sides)
        self._meeting = attacker.lerp(defender, 0.5)
        # they go towards each other until they overlap a little
        apart = attacker.distance_to(defender)
        along = (self._sides[0][0].rect.height + self._sides[1][0].rect.height) / 2
        self._reach = max(0.0, (apart - along * CLASH_OVERLAP) / 2) / apart if apart else 0.0

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        if self.calm:
            lunge, hit = 0.0, 0.0
        elif progress < CLASH_MEETS:
            lunge, hit = (progress / CLASH_MEETS) ** 2, 0.0
        elif progress < CLASH_PARTS:
            lunge, hit = 1.0, (progress - CLASH_MEETS) / (CLASH_PARTS - CLASH_MEETS)
        else:
            lunge, hit = 1 - smooth(min(1.0, (progress - CLASH_PARTS) / (CLASH_BACK - CLASH_PARTS))), 1.0
        uids = {placed.view.uid for placed, _, _, _ in self._sides}
        # drawn over the board, the banner too, so that the clash in the middle is seen
        draw_board(self._before, InPlace(dict.fromkeys(uids, lambda: None)))
        centers = []
        for _, pose, _, _ in reversed(self._sides):
            moved = replace(pose, center=pose.center.lerp(self._meeting, self._reach * lunge))
            # a shudder while they are locked together
            shake = 3 * math.sin(hit * 8 * math.pi) * (1 - hit) if 0 < hit < 1 else 0.0
            moved = replace(moved, center=moved.center + pygame.Vector2(shake, 0))
            _draw_between(painter, moved, moved, 1.0)
            centers.append(moved.center)
        if 0 < hit < 1:
            flash = math.sin(math.pi * hit)
            meeting = tuple(self._meeting)
            painter.light("impact", meeting, (260 + 120 * hit, 260 + 120 * hit), 0, 0.9 * flash, style.GOLD)
            painter.light("slash", meeting, (320, 320), -35, flash, "white")
        # the numbers jump out as they meet, and then stay
        jump = 0.0 if self.calm else math.sin(math.pi * hit) if 0 < hit < 1 else 0.0
        size = round(40 + 24 * jump)
        for (_, _, power, is_stronger), center in zip(self._sides, reversed(centers)):
            color = style.GOLD if is_stronger else style.DANGER
            painter.light("glow", tuple(center), (size * 7, size * 4), opacity=0.6, color=color)
            label = pygame.Rect(0, 0, round(size * 3.5), round(size * 1.5))
            label.center = round(center.x), round(center.y)
            painter.nine_slice("tooltip_9slice", label, 14)
            painter.text(str(power), label.center, size, color, Typeface.DISPLAY_HEAVY, "center")


class Surge(Step):
    """Power given to creatures or taken from them: over each, two chevrons rise in green or fall in red, and its number
    counts to what it has now, one creature after the other from left to right."""

    def __init__(self, after: MatchView, text: str | None, event: PowerChanged):
        super().__init__(after, power_seconds(len(event.uids)), text, cue="power_changed")
        self._event = event

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        placed = {placed.view.uid: placed for placed in after.cards}
        had = {state.uid: state.power for state in before.view.states}
        event = self._event
        changed = [
            (placed[uid], had.get(uid, power - event.amount), power)
            for uid, power in zip(event.uids, event.powers)
            if uid in placed
        ]
        self._changed = sorted(changed, key=lambda change: change[0].rect.centerx)
        # what the other numbers are while this is shown
        self._given = dict(self.powers)

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        elapsed = progress * self.duration
        powers = dict(self._given)
        shown = []
        for order, (placed, had, has) in enumerate(self._changed):
            own = max(0.0, min(1.0, (elapsed - order * POWER_STAGGER) / POWER_TIME))
            # in a few steps, each a number that is made once
            counted = smooth(max(0.0, min(1.0, (own - 0.2) / 0.6)))
            if self.calm:
                counted = 1.0 if own >= 0.5 else 0.0
            powers[placed.view.uid] = round(had + (has - had) * round(counted * POWER_COUNTS) / POWER_COUNTS)
            shown.append((placed, own, has >= had))
        self.powers = powers
        draw_board(self._after, InPlace())
        for placed, own, gained in shown:
            if not 0.0 < own < 1.0:
                continue
            color = style.GOOD if gained else style.DANGER
            strength = math.sin(math.pi * own)
            painter.halo(placed.rect.center, placed.size, color, 20, placed.angle, 0.7 * strength, hollow=True)
            if self.calm:
                continue
            width = placed.size[0]
            travelled = 60 * smooth(own)
            y = placed.rect.centery - travelled if gained else placed.rect.centery + travelled - 30
            where = placed.rect.centerx, y
            painter.light("chevron", where, (width * 0.6, width * 0.6), 0 if gained else 180, strength, color)


class Sweep(Step):
    """Creatures that an effect engages or readies: a streak of the effect's element sweeps across them, and each turns
    as it passes it, with a puff as it is engaged or a rising glint as it is readied."""

    def __init__(self, after: MatchView, text: str | None, uids: Sequence[int], readying: bool, color: str):
        super().__init__(after, SWEEP_TIME, text, cue="cards_swept")
        self._uids, self._readying, self._color = tuple(uids), readying, color

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        old = {placed.view.uid: placed for placed in before.cards}
        new = {placed.view.uid: placed for placed in after.cards}
        states = _states(before.view, self.after)
        turning = [uid for uid in self._uids if uid in old and uid in new]
        self._turns = {}
        for uid in turning:
            power = _power_now(old[uid], before.view, self.powers)
            self._turns[uid] = _pose(old[uid], power, states), _pose(new[uid], power, states)
        rects = [new[uid].rect for uid in turning] or [layout.RIBBON]
        self._left = min(rect.left for rect in rects) - SWEEP_REACH
        self._right = max(rect.right for rect in rects) + SWEEP_REACH
        self._rows = sorted({rect.centery for rect in rects})
        self._height = max(rect.height for rect in rects)

    def _turned(self, pose: _Pose, progress: float) -> float:
        """How far the card has turned: from when the streak reaches it."""
        if self.calm:
            return smooth(progress)
        front = self._left + (self._right - self._left) * progress / SWEEP_CROSSES
        reached = (pose.center.x - self._left) / (self._right - self._left) * SWEEP_CROSSES
        return smooth(max(0.0, min(1.0, (progress - reached) / SWEEP_TURN))) if front >= pose.center.x else 0.0

    def draw(self, painter: Painter, progress: float, draw_board: DrawBoard) -> None:
        in_place = {
            uid: (lambda poses=poses: _draw_between(painter, *poses, self._turned(poses[0], progress)))
            for uid, poses in self._turns.items()
        }
        draw_board(self._after, InPlace(in_place))
        if self.calm:
            return
        crossing = min(1.0, progress / SWEEP_CROSSES)
        front = self._left + (self._right - self._left) * crossing
        strength = min(1.0, progress / 0.1) * (1 - smooth(max(0.0, (progress - SWEEP_CROSSES) / (1 - SWEEP_CROSSES))))
        for row in self._rows:
            painter.light("wind", (front - SWEEP_REACH * 0.4, row), (SWEEP_REACH * 1.6, self._height), 0, strength,
                          self._color)  # fmt: skip
        for start, _ in self._turns.values():
            turned = self._turned(start, progress)
            if not 0.0 < turned < 1.0:
                continue
            flash = math.sin(math.pi * turned)
            center, width = tuple(start.center), start.size[0]
            if self._readying:
                glint = center[0], center[1] - 60 * turned
                painter.light("glow", glint, (width * 0.4, width * 1.2), 0, flash, "white")
            else:
                painter.light("dust", center, (width * 1.4, width * 1.4), 0, 0.7 * flash, self._color)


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
    events = list(events)
    # of the creatures that are fighting, with Bloodthirst or Fortify and whatever else holds during the attack
    fighting: dict[int, int] = {}
    # how many of the events have been shown, to look ahead from
    shown = 0
    # the card that was played last, and its uid where it lies, whose effects may be shown in a way of their own
    played: int | None = None
    played_uid: int | None = None
    # the card whose effect acts now, as far as can be told: the one played last, or the attacker
    acting: int | None = None
    for _, group in groupby(events, key=together):
        group = list(group)
        shown += len(group)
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
        aims = _aims(group, events[shown:], cards)
        step = _step_for(group, view, after, _join(texts), cards, played, played_uid, aims, acting)
        step.powers = dict(fighting)
        step.attack = attack
        steps.append(step)
        view = after
        for event in group:
            if isinstance(event, CardMoved) and event.destination is Zone.BATTLE and event.card is not None:
                played, played_uid = event.card, event.new_uid
                acting = event.card
            if isinstance(event, AttackDeclared):
                acting = next((card.card for card in _battle_cards(view) if card.uid == event.attacker), acting)
            if isinstance(event, CardMoved) and not event.lingers:
                fighting.pop(event.uid, None)
            elif isinstance(event, CardDeparted):
                fighting.pop(event.uid, None)
    return steps


def _battle_cards(view: MatchView) -> list[CardView]:
    return [*view.own.battle, *view.opponent.battle]


def _aims(group: Sequence[Event], later: Sequence[Event], cards: Mapping[int, Card]) -> list[int]:
    """For a spell that is cast, the cards on the board that it affects, as far as what follows already says: until it
    has resolved, or until something is to be chosen."""
    spell = next((event for event in group if isinstance(event, CardMoved) and is_cast(event, cards)), None)
    if spell is None:
        return []
    aims: list[int] = []
    for event in later:
        match event:
            case DecisionNeeded():
                break
            case CardMoved(uid=uid) if uid == spell.new_uid:
                break
            case CardMoved(uid=uid, source=source) if uid is not None and source is not Zone.DECK:
                aims.append(uid)
            case EffectTargeted(uids=uids) | EngagedByEffect(uids=uids) | ReadiedByEffect(uids=uids):
                aims += uids
            case PowerChanged(uids=uids):
                aims += uids
    return list(dict.fromkeys(aims))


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


def _step_for(
    group: Sequence[Event],
    before: MatchView,
    after: MatchView,
    text: str | None,
    cards: Mapping[int, Card],
    played: int | None = None,
    played_uid: int | None = None,
    aims: Sequence[int] = (),
    acting: int | None = None,
) -> Step:
    own_turn = after.active_player == after.player
    match group[0]:
        case CardMoved():
            # a destroyed card that stays where it was goes nowhere yet
            moves = [move for move in group if not move.lingers]
            if moves and is_shown(moves[0]):
                return Show(after, text, moves, cards)
            if moves and all(is_mana_play(move) for move in moves):
                return ManaPlay(after, text, moves, cards)
            if moves and all(is_cast(move, cards) for move in moves):
                return Cast(after, text, moves, cards, aims)
            glide = Glide(after, MOVE_TIME if moves else 0.0, text, moves, cards)
            if played is not None and played in cards:
                glide.returned_by = SIGNATURE_RETURNS.get(cards[played].slug)
                glide.cause = played_uid
            return glide
        case CardDeparted(uid=uid, owner=owner):
            return Glide(after, MOVE_TIME, text, [_departure(uid, owner, before)], cards)
        case EngagedByEffect(uids=uids) | ReadiedByEffect(uids=uids) if uids:
            color = style.ELEMENTS[cards[acting].element] if acting in cards else style.CYAN
            return Sweep(after, text, uids, isinstance(group[0], ReadiedByEffect), color)
        case (
            CardsEngaged(uids=uids) | CardsReadied(uids=uids) | EngagedByEffect(uids=uids) | ReadiedByEffect(uids=uids)
        ):
            return Glide(after, ROTATE_TIME if uids else 0.0)
        case PowerChanged() as event if event.uids:
            return Surge(after, text, event)
        case AttackDeclared(attacker=attacker, target=target, uids=uids):
            return Arrow(after, text, attacker, () if target is AttackTarget.PLAYER else uids, own_turn)
        case Blocked(attacker=attacker, blocker=blocker):
            return Arrow(after, text, blocker, (attacker,), own_turn, "block")
        case EffectTargeted(source=source, uids=uids):
            if source is None or not uids:
                # with nowhere to start an arrow from, it is only said
                return Step(after, ATTACK_TIME if uids else 0.0, text)
            return Arrow(after, text, source, uids, own_turn, "effect")
        case BattleFought() as event:
            return Battle(after, event, f"{event.attacker_power} against {event.defender_power} power.")
        case ManaOnDestroyGranted(uids=uids):
            return Shine(after, uids)
        case LookedAt(uids=uids, cards=cards):
            return Look(after, text, uids, cards)
        case DecisionNeeded(decision=decision) if decision.kind is DecisionKind.REVEAL_SAFEGUARD and decision.source:
            return Break(after, text, decision.source)
        case Shuffled(player=player):
            return Shuffle(after, text, player == after.player)
        case TurnStarted():
            return Banner(after, "Your turn" if own_turn else "Opponent's turn", style.GOLD if own_turn else style.TEXT)
        case (
            PhaseChanged()
            | BlockingPrevented()
            | TurnEffectsEnded()
            | Revealed()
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
