"""Plays what happens in a match, one step after the other.

A step leads from one view of the match to the next. Where cards lie follows from the views, so a step only has to show the
way between two boards.
"""

import math
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from itertools import groupby

import pygame

from clash.cards import Card, Zone
from clash.client.board import (
    ATTACKED,
    ATTACKER,
    LEFT,
    OPPONENT_ZONES,
    OWN_ZONES,
    SMALL_CARD,
    WIDTH,
    Board,
    Highlight,
    PlacedCard,
)
from clash.client.drawing import card_image, draw_glow, draw_text
from clash.client.look import GOLD, LOGICAL_SIZE, RED, TEXT
from clash.client.match_events import apply_event, describe_event
from clash.rules import (
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    Event,
    ManaOnDestroyGranted,
    MatchView,
    Phase,
    TurnStarted,
)

# in seconds
MOVE_TIME = 0.5
ROTATE_TIME = 0.25
# for each card, one after the other
PAY_TIME = 0.16
ATTACK_TIME = 1.0
BATTLE_TIME = 1.2
SHINE_TIME = 0.8
BANNER_TIME = 1.1
DEAL_TIME = 0.14
# when more than this is waiting, everything is played faster
MAX_WAITING_TIME = 6.0

GRANTED = Highlight("#4fd67a", frame=4, reach=26)

# draws a board, without the cards with these uids
DrawBoard = Callable[[Board, frozenset[int]], None]


class Step:
    """Shows the next view, at once or after a while."""

    def __init__(
        self,
        after: MatchView,
        duration: float = 0.0,
        text: str | None = None,
        done: Callable[[], None] | None = None,
    ):
        self.after = after
        self.duration = duration
        self.text = text
        self.done = done

    def start(self, before: Board, after: Board) -> None:
        self._before, self._after = before, after

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        """The progress goes from 0 to 1."""
        draw_board(self._before, frozenset())


@dataclass(frozen=True)
class _Pose:
    """How a card lies. Without a card id, it shows its back."""

    center: pygame.Vector2
    size: tuple[int, int]
    angle: float
    card: int | None


class Glide(Step):
    """Moves and turns cards to where they lie on the next board."""

    def __init__(self, after: MatchView, duration: float, text: str | None = None, moves: Sequence[CardMoved] = ()):
        super().__init__(after, duration, text)
        # not by uid, because cards that the player can't follow have none
        self._moves = tuple(moves)

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        old = {placed.view.uid: placed for placed in before.cards}
        new = {placed.view.uid: placed for placed in after.cards}
        player = self.after.player

        self._travels: list[tuple[_Pose, _Pose]] = []
        for move in self._moves:
            own = move.owner == player
            start = _pose(old[move.uid]) if move.uid in old else _spot(move.source, own, move.card)
            end = _pose(new[move.new_uid]) if move.new_uid in new else _spot(move.destination, own, move.card)
            self._travels.append((start, end))

        travelling = {uid for move in self._moves for uid in (move.uid, move.new_uid)}
        self._shifts: dict[int, tuple[_Pose, _Pose]] = {}
        for uid in old.keys() - travelling:
            start = _pose(old[uid])
            if uid not in new:
                # covered by the card that arrives, for example in a graveyard
                self._shifts[uid] = start, start
            elif start != (end := _pose(new[uid])):
                self._shifts[uid] = start, end
        self._hidden = frozenset(self._shifts.keys() | (new.keys() & travelling))

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._after, self._hidden)
        progress = progress * progress * (3 - 2 * progress)
        # the cards that the step is about pass over the ones that only make room
        for start, end in (*self._shifts.values(), *self._travels):
            _draw_between(surface, start, end, progress)


def _pose(placed: PlacedCard) -> _Pose:
    return _Pose(
        pygame.Vector2(placed.rect.center), placed.size, -90.0 if placed.view.engaged else 0.0, placed.view.card
    )


def _spot(zone: Zone, own: bool, card: int | None) -> _Pose:
    """Where cards come from and go to that are not on the board: decks, covered graveyard cards, the opponent's hand."""
    zones = OWN_ZONES if own else OPPONENT_ZONES
    center = zones[zone].center if zone in zones else (LEFT + WIDTH // 2, -SMALL_CARD[1])
    return _Pose(pygame.Vector2(center), SMALL_CARD, 0.0, card if zone is Zone.GRAVEYARD else None)


def _draw_between(surface: pygame.Surface, start: _Pose, end: _Pose, progress: float) -> None:
    width, height = (a + (b - a) * progress for a, b in zip(start.size, end.size))
    card = end.card if progress >= 0.5 else start.card
    if start.card != end.card:
        # turns over on the way
        width *= abs(math.cos(math.pi * progress))
    image = pygame.transform.smoothscale(card_image(card, (181, 250)), (max(1, round(width)), round(height)))
    angle = start.angle + (end.angle - start.angle) * progress
    if angle:
        image = pygame.transform.rotozoom(image, angle, 1.0)
    surface.blit(image, image.get_rect(center=start.center.lerp(end.center, progress)))


class Arrow(Step):
    """An attack or a block."""

    def __init__(self, after: MatchView, text: str | None, source: int, targets: Sequence[int], own_attack: bool):
        super().__init__(after, ATTACK_TIME, text)
        self._source, self._targets, self._own_attack = source, targets, own_attack

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        rects = {placed.view.uid: placed.rect for placed in before.cards}
        self._source_rect = rects[self._source]
        self._target_rects = [rects[uid] for uid in self._targets]

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, frozenset())
        _draw_highlight(surface, self._source_rect, ATTACKER)
        length = min(1.0, progress * 2.5)
        for rect in self._target_rects:
            if length == 1.0:
                _draw_highlight(surface, rect, ATTACKED)
            _draw_arrow(surface, self._source_rect.center, rect.center, length)
        if not self._target_rects:
            # directly at a player, who is beyond the edge of the board
            edge = 10 if self._own_attack else LOGICAL_SIZE[1] - 30
            _draw_arrow(surface, self._source_rect.center, (LEFT + WIDTH // 2, edge), length)


def _draw_highlight(surface: pygame.Surface, rect: pygame.Rect, highlight: Highlight) -> None:
    # only the frame and the light, around the card that is already drawn
    draw_glow(surface, rect, highlight.color, highlight.reach, highlight.frame)


def _draw_arrow(surface: pygame.Surface, start: Sequence[int], end: Sequence[int], length: float) -> None:
    start = pygame.Vector2(start)
    tip = start.lerp(pygame.Vector2(end), length)
    if start.distance_to(tip) < 40:
        return
    direction = (tip - start).normalize()
    side = direction.rotate(90)
    neck = tip - direction * 34
    for grow, color in ((4, "#3a0a08"), (0, ATTACKER.color)):
        pygame.draw.line(surface, color, start, neck, width=10 + 2 * grow)
        head = [tip + direction * grow, neck + side * (20 + grow), neck - side * (20 + grow)]
        pygame.draw.polygon(surface, color, head)


class Battle(Step):
    """Shows the power of both creatures."""

    def __init__(self, after: MatchView, event: BattleFought, text: str):
        super().__init__(after, BATTLE_TIME, text)
        self._event = event

    def start(self, before: Board, after: Board) -> None:
        super().start(before, after)
        rects = {placed.view.uid: placed.rect for placed in before.cards}
        event = self._event
        self._sides = [
            (rects[event.attacker], event.attacker_power, event.attacker_power >= event.defender_power),
            (rects[event.defender], event.defender_power, event.defender_power >= event.attacker_power),
        ]

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, frozenset())
        # the numbers jump out and then stay
        size = round(34 + 22 * max(0.0, 1 - progress * 4))
        for rect, power, is_stronger in self._sides:
            color = GOLD if is_stronger else RED
            label = pygame.Rect(0, 0, size * 3.2, size * 1.4)
            label.center = rect.center
            pygame.draw.rect(surface, "#0c1220", label, border_radius=12)
            pygame.draw.rect(surface, color, label, width=3, border_radius=12)
            draw_text(surface, str(power), label.center, size, color, bold=True, anchor="center")


class Shine(Step):
    """Lights up cards that got an ability."""

    def __init__(self, after: MatchView, uids: Sequence[int]):
        super().__init__(after, SHINE_TIME, "Destroyed creatures now go to the mana zone.")
        self._uids = set(uids)

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._after, frozenset())
        strength = math.sin(math.pi * progress)
        for placed in self._after.cards:
            if placed.view.uid in self._uids:
                draw_glow(surface, placed.rect, GRANTED.color, GRANTED.reach, GRANTED.frame, strength)


class Banner(Step):
    """A line of text across the board."""

    def __init__(self, after: MatchView, text: str, color: str):
        super().__init__(after, BANNER_TIME, text + ".")
        self._title, self._color = text, color

    def draw(self, surface: pygame.Surface, progress: float, draw_board: DrawBoard) -> None:
        draw_board(self._before, frozenset())
        strength = min(1.0, 5 * progress, 5 * (1 - progress))
        band = pygame.Surface((WIDTH, 110), pygame.SRCALPHA)
        band.fill("#05070de6")
        for top in (0, 107):
            pygame.draw.rect(band, self._color, (0, top, WIDTH, 3))
        draw_text(band, self._title, (WIDTH // 2, 54), 52, self._color, bold=True, anchor="center")
        band.set_alpha(round(255 * strength))
        surface.blit(band, (LEFT, 311))


# turning events into steps


def steps_for(view: MatchView, events: Iterable[Event], cards: Mapping[int, Card]) -> list[Step]:
    """The steps for everything that happened after the view."""
    steps = []
    for _, group in groupby(events, key=_together):
        group = list(group)
        if isinstance(group[0], CardsEngaged) and len(group[0].uids) > 1:
            payment = _payment_steps(view, group[0].uids)
            steps += payment
            view = payment[-1].after
            continue
        texts = []
        after = view
        for event in group:
            texts.append(describe_event(event, after, cards))
            after = apply_event(after, event)
        steps.append(_step_for(group, view, after, _join(texts)))
        view = after
    return steps


def _payment_steps(view: MatchView, uids: Sequence[int]) -> list[Step]:
    """Engages the mana one card after the other, from left to right."""
    steps = []
    for card in view.own.mana + view.opponent.mana:
        if card.uid in uids:
            view = apply_event(view, CardsEngaged((card.uid,)))
            steps.append(Glide(view, PAY_TIME))
    return steps


def _together(event: Event) -> object:
    """Cards that make the same way one after the other, such as all the creatures that Tsunami returns, move at once."""
    return (event.source, event.destination) if isinstance(event, CardMoved) else id(event)


def _join(texts: Sequence[str | None]) -> str | None:
    texts = [text for text in texts if text]
    if len(texts) > 4:
        return f"{' '.join(texts[:3])} So do {len(texts) - 3} more cards."
    return " ".join(texts) or None


def _step_for(group: Sequence[Event], before: MatchView, after: MatchView, text: str | None) -> Step:
    own_turn = after.active_player == after.player
    match group[0]:
        case CardMoved():
            return Glide(after, MOVE_TIME, text, group)
        case CardsEngaged(uids=uids) | CardsReadied(uids=uids):
            return Glide(after, ROTATE_TIME if uids else 0.0)
        case AttackDeclared(attacker=attacker, target=target, uids=uids):
            return Arrow(after, text, attacker, () if target is AttackTarget.PLAYER else uids, own_turn)
        case Blocked(attacker=attacker, blocker=blocker):
            return Arrow(after, text, blocker, (attacker,), own_turn)
        case BattleFought() as event:
            return Battle(after, event, f"{event.attacker_power} against {event.defender_power} power.")
        case ManaOnDestroyGranted(uids=uids):
            return Shine(after, uids)
        case TurnStarted():
            return Banner(after, "Your turn" if own_turn else "Opponent's turn", GOLD if own_turn else TEXT)
        case _:
            return Step(after)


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
    steps.append(Banner(view, "You go first" if starts else "Your opponent goes first", GOLD if starts else TEXT))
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

    @property
    def is_busy(self) -> bool:
        return bool(self._steps)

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
        step.start(self.board, Board(step.after))
        self._elapsed = 0.0
        self.text = step.text or self.text

    def advance(self, seconds: float) -> None:
        waiting = sum(step.duration for step in self._steps) - self._elapsed
        self._elapsed += seconds * max(1.0, waiting / MAX_WAITING_TIME)
        while self._steps and self._elapsed >= self._steps[0].duration:
            step = self._steps.popleft()
            left_over = self._elapsed - step.duration
            self.view, self.board = step.after, Board(step.after)
            if self._steps:
                self._start_next()
                self._elapsed = left_over
            else:
                self.text = None
            if step.done:
                step.done()

    def draw(self, surface: pygame.Surface, draw_board: DrawBoard) -> None:
        if self._steps:
            step = self._steps[0]
            step.draw(surface, min(1.0, self._elapsed / step.duration) if step.duration else 1.0, draw_board)
        else:
            draw_board(self.board, frozenset())
