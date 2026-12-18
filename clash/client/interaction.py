"""What the mouse is doing with the cards: picking up, dragging, aiming and choosing. Knows neither pygame nor the game.

A card is named by its uid and a target by whatever the caller uses for it, such as the uid of a card or a zone. Every
drag also works as a click on the card and a click on its target.
"""

import math
from collections.abc import Collection, Hashable, Mapping
from dataclasses import dataclass
from enum import StrEnum

type Point = tuple[float, float]

# a press that moves this far is a drag
DRAG_START = 8
# a drop is only meant from this far away from the press: closer it is a click, or the second one of a double click,
# and either must not drop a card on what happens to lie under it
MEANT = 40


class State(StrEnum):
    IDLE = "idle"
    # the button is down on a card, which hasn't moved yet
    PRESSED = "pressed"
    DRAGGING = "dragging"
    AIMING = "aiming"
    CHOOSING = "choosing"
    # nothing can be done until `resume`
    WAITING = "waiting"


class Grip(StrEnum):
    # the card itself follows the mouse
    CARRY = "carry"
    # an arrow does
    AIM = "aim"


@dataclass(frozen=True)
class Targets:
    """Targets of one kind, and how many of them one gesture takes."""

    options: frozenset[Hashable]
    count: int = 1

    def __post_init__(self):
        if self.count < 1:
            raise ValueError(f"a gesture takes at least one target, not {self.count}")


@dataclass(frozen=True)
class Gesture:
    """What can be done with a card, starting from it."""

    grip: Grip
    targets: tuple[Targets, ...]


@dataclass(frozen=True)
class Choosing:
    options: tuple[int, ...]
    minimum: int
    maximum: int


@dataclass(frozen=True)
class Clicked:
    """A card that takes clicks was clicked."""

    card: int


@dataclass(frozen=True)
class Dropped:
    """The gesture is complete. With several targets, they are in the order they were aimed at."""

    card: int
    on: tuple[Hashable, ...]


@dataclass(frozen=True)
class Missed:
    """Let go over what isn't one of the targets."""

    card: int
    on: Hashable


@dataclass(frozen=True)
class Chosen:
    cards: tuple[int, ...]


type Outcome = Clicked | Dropped | Missed | Chosen


class Interaction:
    """The card and the spot that the calls get are what lies under the mouse: the card that a press would pick up, and
    the target that a drop there would hit. Either can be None."""

    def __init__(self):
        self._gestures: Mapping[int, Gesture] = {}
        self._clickable: Collection[int] = ()
        self._choosing: Choosing | None = None
        self.picked: tuple[int, ...] = ()
        self.state = State.IDLE
        self._let_go()

    def offer(
        self,
        gestures: Mapping[int, Gesture] | None = None,
        clickable: Collection[int] = (),
        choosing: Choosing | None = None,
    ) -> None:
        """What can be done now. A held card whose gesture is another now, or gone, is let go."""
        gestures = gestures or {}
        changed = self.source is not None and gestures.get(self.source) != self._gestures[self.source]
        self._gestures, self._clickable = gestures, clickable
        if choosing != self._choosing:
            self._choosing = choosing
            self.picked = ()
            changed = True
        if changed:
            self.cancel()

    def can_pick_up(self, card: int) -> bool:
        return self.state is not State.WAITING and card in self._gestures

    @property
    def grip(self) -> Grip | None:
        """How the held card is held."""
        return None if self.source is None else self._gestures[self.source].grip

    @property
    def open_targets(self) -> set[Hashable]:
        """What the held card could still be let go on."""
        if self.source is None:
            return set()
        return {option for group in self._open_groups() for option in group.options} - set(self.pinned)

    # the mouse

    def press(self, card: int | None, spot: Hashable | None, position: Point) -> Outcome | None:
        match self.state:
            case State.WAITING | State.PRESSED:
                return None
            case State.CHOOSING:
                return self._pick(card)
            case State.IDLE:
                if card in self._gestures:
                    self._pick_up(card, position)
                elif card in self._clickable:
                    return Clicked(card)
                return None
        if not self.held_by_click:
            return None

        self.move(position)
        is_target = self._meant and self._group_of(spot) is not None
        if not is_target and card in self._clickable:
            return Clicked(card)
        # on a card that could be held, the click puts the held one back instead of taking that one
        if not is_target and not self.pinned and (card in self._gestures or not self._meant):
            self.cancel()
            return None
        return self._drop(spot)

    def move(self, position: Point) -> None:
        if self.source is None:
            return
        self._travel = max(self._travel, math.dist(self._origin, position))
        if self.state is State.PRESSED and self._travel >= DRAG_START:
            self._hold()

    def release(self, spot: Hashable | None, position: Point) -> Outcome | None:
        if self.source is None or self.held_by_click:
            return None
        self.move(position)
        if not self._meant:
            # a click, which picks the card up
            self.held_by_click = True
            self._hold()
            return None
        return self._drop(spot)

    # taking back

    def back(self) -> None:
        """Takes back the target that was pinned last, or lets go."""
        if self.pinned:
            self.pinned = self.pinned[:-1]
        else:
            self.cancel()

    def cancel(self) -> None:
        self._let_go()
        if self.state is not State.WAITING:
            self.state = State.CHOOSING if self._choosing else State.IDLE

    def confirm(self) -> Chosen | None:
        choosing = self._choosing
        if self.state is State.CHOOSING and choosing.minimum <= len(self.picked) <= choosing.maximum:
            return Chosen(self.picked)
        return None

    # waiting

    def wait(self) -> None:
        self._let_go()
        self.state = State.WAITING

    def resume(self) -> None:
        if self.state is State.WAITING:
            self.state = State.CHOOSING if self._choosing else State.IDLE

    # inside

    @property
    def _meant(self) -> bool:
        return self._travel >= MEANT

    def _let_go(self) -> None:
        self.source: int | None = None
        self.pinned: tuple[Hashable, ...] = ()
        # it follows the mouse without the button held down
        self.held_by_click = False
        self._origin: Point = (0.0, 0.0)
        self._travel = 0.0

    def _pick_up(self, card: int, position: Point) -> None:
        self._let_go()
        self.state, self.source, self._origin = State.PRESSED, card, position

    def _hold(self) -> None:
        self.state = State.DRAGGING if self._gestures[self.source].grip is Grip.CARRY else State.AIMING

    def _open_groups(self) -> list[Targets]:
        return [group for group in self._gestures[self.source].targets if set(self.pinned) <= group.options]

    def _group_of(self, spot: Hashable | None) -> Targets | None:
        if spot is None or spot in self.pinned:
            return None
        return next((group for group in self._open_groups() if spot in group.options), None)

    def _drop(self, spot: Hashable | None) -> Outcome | None:
        card, group = self.source, self._group_of(spot)
        if group is None:
            # a miss keeps what is already pinned
            if not self.pinned:
                self.cancel()
            return None if spot is None else Missed(card, spot)
        on = (*self.pinned, spot)
        if len(on) < group.count:
            self.pinned, self.held_by_click = on, True
            return None
        self.cancel()
        return Dropped(card, on)

    def _pick(self, card: int | None) -> Chosen | None:
        choosing = self._choosing
        if card not in choosing.options:
            return None
        if choosing.minimum == choosing.maximum == 1:
            return Chosen((card,))
        if card in self.picked:
            self.picked = tuple(other for other in self.picked if other != card)
        elif len(self.picked) < choosing.maximum:
            self.picked += (card,)
        return None
