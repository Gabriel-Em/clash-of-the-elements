"""Whose time is running out in a match, as arithmetic on times that are passed in."""

import math
from dataclasses import dataclass

# less time than this is none, because adding up times isn't exact
EPSILON = 1e-6
# in seconds, about a hundred days
UNLIMITED = 10_000_000


@dataclass(frozen=True)
class TimeLimits:
    """In seconds."""

    turn: float = 90
    # for a choice in the other player's turn
    decision: float = 20
    # for a player who is gone and has no pause left
    absent_turn: float = 10
    absent_decision: float = 3
    # how long each player's absence can pause a match, all absences together
    pause: float = 60

    @classmethod
    def unlimited(cls) -> TimeLimits:
        """For matches that nobody plays for real: more than anyone waits, and no player can be absent for long
        enough."""
        return cls(UNLIMITED, UNLIMITED, UNLIMITED, UNLIMITED, UNLIMITED)

    def __post_init__(self):
        for seconds in (self.turn, self.decision, self.absent_turn, self.absent_decision):
            if not 0 < seconds < math.inf:
                raise ValueError(f"a time limit must be more than nothing and less than forever, not {seconds}")
        if not 0 <= self.pause < math.inf:
            raise ValueError(f"a pause can't last {self.pause} seconds")


@dataclass
class _Allowance:
    limit: float
    absent_limit: float
    used: float = 0.0
    # the part that was used during the player's current absence
    used_absent: float = 0.0

    def left(self, short: bool) -> float:
        """When it is short, no more than the limit of an absence, but never more than there is."""
        left = self.limit - self.used
        if short:
            left = min(left, self.absent_limit - self.used_absent)
        return max(0.0, left)

    def use(self, seconds: float, absent: bool) -> None:
        self.used += seconds
        if absent:
            self.used_absent += seconds


class MatchClock:
    """The clock of the active player runs, except while the other player decides: then only the decider's does.

    Nothing runs during animations, or while a player who is gone has pause left. `advance` has to be called before
    anything is changed, so that the time until then counts by the old state.
    """

    def __init__(self, limits: TimeLimits, now: float, active: int, held: float = 0.0):
        self._limits = limits
        self._now = now
        self._held_until = now + held
        self._present = [True, True]
        self._pause = [float(limits.pause), float(limits.pause)]
        self.start_turn(active)

    def advance(self, now: float) -> None:
        if now < self._now:
            raise ValueError("time can't run backwards")
        passed = now - self._now
        running_from = max(self._now + self._pause_remaining(), self._held_until)
        for player, present in enumerate(self._present):
            if not present:
                self._pause[player] = max(0.0, self._pause[player] - passed)
        if now > running_from:
            self._allowance().use(now - running_from, absent=not self._present[self.acting])
        self._now = now

    # what happens in the match

    def start_turn(self, active: int) -> None:
        self._active = active
        self._turn = _Allowance(self._limits.turn, self._limits.absent_turn)
        self.ask(None)

    def ask(self, decider: int | None) -> None:
        """Somebody has to make a choice, or nobody any more. The active player's choices use the time of the turn."""
        self._decider = None if decider == self._active else decider
        self._decision = _Allowance(self._limits.decision, self._limits.absent_decision)

    def hold(self, seconds: float) -> None:
        """Time doesn't run while animations do."""
        self._held_until = max(self._held_until, self._now) + seconds

    def set_present(self, player: int, present: bool) -> None:
        if self._present[player] and not present:
            # every absence has the short time of its own, within what is left of the normal time
            if player == self._active:
                self._turn.used_absent = 0.0
            if player == self._decider:
                self._decision.used_absent = 0.0
        self._present[player] = present

    # the state

    @property
    def acting(self) -> int:
        return self._active if self._decider is None else self._decider

    @property
    def time_left(self) -> float:
        """Of a player who is gone, the normal time until their pause is used up, and the short time from then on."""
        player = self.acting
        return self._allowance().left(short=not self._present[player] and self._pause[player] <= EPSILON)

    @property
    def starts_in(self) -> float:
        return max(0.0, self._held_until - self._now)

    @property
    def is_paused(self) -> bool:
        return self._pause_remaining() > EPSILON

    @property
    def is_out_of_time(self) -> bool:
        return not self.is_paused and self.time_left <= EPSILON

    @property
    def everyone_is_gone(self) -> bool:
        """For good: neither player is there, and neither has pause left."""
        return not any(self._present) and not self.is_paused

    @property
    def next_change(self) -> float:
        """When the pause or the time will be over, if nothing happens before."""
        if self.is_paused:
            return self._now + self._pause_remaining()
        return self._now + self.starts_in + self.time_left

    def pause_left(self, player: int) -> float:
        return self._pause[player]

    def _pause_remaining(self) -> float:
        return max((left for left, present in zip(self._pause, self._present) if not present), default=0.0)

    def _allowance(self) -> _Allowance:
        return self._turn if self._decider is None else self._decision
