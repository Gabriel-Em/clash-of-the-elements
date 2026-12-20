"""The clock of a match, as plain arithmetic on times that the tests choose."""

import math
import random

import pytest

from clash.server.clock import MatchClock, TimeLimits

ALICE, BOBBY = 0, 1


def new_clock(held=0.0, **limits):
    return MatchClock(TimeLimits(**limits), now=1000.0, active=ALICE, held=held)


def after(clock, seconds):
    clock.advance(1000.0 + seconds)
    return clock


def test_the_agreed_times():
    limits = TimeLimits()

    assert (limits.turn, limits.decision, limits.pause) == (90, 20, 60)
    assert (limits.absent_turn, limits.absent_decision) == (10, 3)


@pytest.mark.parametrize(
    ("seconds", "left", "is_over"), [(0, 90, False), (89.99, 0.01, False), (90, 0, True), (500, 0, True)]
)
def test_turn_lasts_90_seconds(seconds, left, is_over):
    clock = after(new_clock(), seconds)

    assert clock.time_left == pytest.approx(left)
    assert (clock.acting, clock.is_out_of_time) == (ALICE, is_over)


def test_new_turn_has_all_of_its_time():
    clock = after(new_clock(), 70)

    clock.start_turn(BOBBY)

    assert (clock.acting, clock.time_left) == (BOBBY, 90)


def test_decision_of_the_other_player_stops_the_turn():
    clock = after(new_clock(), 30)

    clock.ask(BOBBY)
    after(clock, 45)

    assert (clock.acting, clock.time_left) == (BOBBY, pytest.approx(5))
    clock.ask(None)
    assert (clock.acting, clock.time_left) == (ALICE, pytest.approx(60))


def test_each_decision_of_the_other_player_has_20_seconds():
    clock = new_clock()
    clock.ask(BOBBY)
    after(clock, 15)

    clock.ask(BOBBY)

    assert clock.time_left == 20


def test_own_decision_uses_the_time_of_the_turn():
    clock = after(new_clock(), 30)

    clock.ask(ALICE)
    after(clock, 40)

    assert (clock.acting, clock.time_left) == (ALICE, pytest.approx(50))


def test_animations_use_no_time():
    clock = after(new_clock(held=4), 4)
    assert (clock.time_left, clock.starts_in) == (90, 0)

    clock.hold(2)
    clock.hold(1.5)
    after(clock, 6)

    assert (clock.time_left, clock.starts_in) == (90, pytest.approx(1.5))
    assert after(clock, 10).time_left == pytest.approx(87.5)


def test_disconnecting_pauses_for_the_60_seconds_of_that_player():
    clock = after(new_clock(), 10)
    clock.set_present(BOBBY, False)

    after(clock, 69.9)
    assert clock.is_paused
    assert (clock.pause_left(BOBBY), clock.time_left) == (pytest.approx(0.1), pytest.approx(80))

    after(clock, 75)
    assert not clock.is_paused
    assert (clock.pause_left(BOBBY), clock.time_left) == (0, pytest.approx(75))


def test_pause_is_one_pool_for_the_whole_match():
    clock = new_clock()
    for start in (0, 25):
        clock.set_present(ALICE, False)
        after(clock, start + 20)
        clock.set_present(ALICE, True)
        after(clock, start + 25)
        clock.start_turn(BOBBY)

    assert clock.pause_left(ALICE) == pytest.approx(20)
    assert clock.pause_left(BOBBY) == 60


def test_absent_players_turn_lasts_10_seconds():
    clock = new_clock(pause=0)
    clock.set_present(ALICE, False)

    assert (clock.is_paused, clock.time_left) == (False, 10)
    assert not after(clock, 9.9).is_out_of_time
    assert after(clock, 10).is_out_of_time


def test_absence_cuts_a_turn_that_is_under_way_to_10_seconds():
    clock = after(new_clock(pause=0), 30)

    clock.set_present(ALICE, False)

    assert clock.time_left == 10


def test_absence_never_gives_more_time():
    clock = after(new_clock(pause=0), 85)

    clock.set_present(ALICE, False)

    assert clock.time_left == pytest.approx(5)


def test_returning_player_has_what_is_left_of_the_turn():
    clock = new_clock(pause=0)
    clock.set_present(ALICE, False)
    after(clock, 8)

    clock.set_present(ALICE, True)

    assert clock.time_left == pytest.approx(82)


@pytest.mark.parametrize(("away", "left"), [(8, 10), (9.99, 10)])
def test_every_absence_has_the_10_seconds_of_its_own(away, left):
    clock = new_clock(pause=0)
    clock.set_present(ALICE, False)
    after(clock, away)
    clock.set_present(ALICE, True)

    clock.set_present(ALICE, False)

    assert clock.time_left == pytest.approx(left)


def test_leaving_again_and_again_never_gives_more_than_the_turn():
    clock = new_clock(pause=0)
    for seconds in range(9, 82, 9):
        clock.set_present(ALICE, False)
        after(clock, seconds)
        clock.set_present(ALICE, True)

    clock.set_present(ALICE, False)

    # 81 of the 90 seconds are used
    assert clock.time_left == pytest.approx(9)


def test_every_absence_has_the_3_seconds_of_a_decision_of_its_own():
    clock = new_clock(pause=0)
    clock.ask(BOBBY)
    clock.set_present(BOBBY, False)
    after(clock, 2.5)
    clock.set_present(BOBBY, True)

    clock.set_present(BOBBY, False)

    assert clock.time_left == pytest.approx(3)


def test_hearing_again_that_a_player_is_gone_changes_nothing():
    clock = new_clock(pause=0)
    clock.set_present(ALICE, False)
    after(clock, 4)

    clock.set_present(ALICE, False)

    assert clock.time_left == pytest.approx(6)


@pytest.mark.parametrize(
    ("used", "before", "afterwards"), [(0, 90, 10), (10, 80, 10), (80, 10, 10), (84, 6, 6), (89.5, 0.5, 0.5)]
)
def test_time_drops_to_10_seconds_only_when_the_pause_is_used_up(used, before, afterwards):
    clock = after(new_clock(), used)

    clock.set_present(ALICE, False)

    assert clock.time_left == pytest.approx(before)
    assert after(clock, used + 59.9).time_left == pytest.approx(before)
    assert after(clock, used + 60).time_left == pytest.approx(afterwards)
    assert not clock.is_out_of_time


def test_decision_drops_to_3_seconds_only_when_the_pause_is_used_up():
    clock = new_clock()
    clock.ask(BOBBY)
    after(clock, 5)

    clock.set_present(BOBBY, False)

    assert clock.time_left == pytest.approx(15)
    assert after(clock, 65).time_left == pytest.approx(3)


def test_absent_players_decision_lasts_3_seconds():
    clock = new_clock(pause=0)
    clock.set_present(BOBBY, False)
    assert clock.time_left == 90

    clock.ask(BOBBY)

    assert clock.time_left == 3
    assert after(clock, 3).is_out_of_time


def test_nothing_runs_out_during_a_pause():
    clock = after(new_clock(), 90)

    clock.set_present(BOBBY, False)

    assert not clock.is_out_of_time


def test_both_gone_is_over_when_both_pools_are_empty():
    clock = new_clock()
    clock.set_present(ALICE, False)
    after(clock, 30)
    clock.set_present(BOBBY, False)

    assert not after(clock, 89.9).everyone_is_gone
    assert after(clock, 90).everyone_is_gone


def test_one_player_gone_never_is_everyone():
    clock = new_clock(pause=0)
    clock.set_present(ALICE, False)

    assert not after(clock, 1000).everyone_is_gone


def test_next_change_is_the_end_of_the_time_or_of_the_pause():
    clock = after(new_clock(held=3), 1)
    assert clock.next_change == pytest.approx(1000 + 3 + 90)

    clock.set_present(BOBBY, False)

    assert clock.next_change == pytest.approx(1000 + 1 + 60)


def test_time_does_not_run_backwards():
    clock = after(new_clock(), 10)

    with pytest.raises(ValueError):
        after(clock, 9)


@pytest.mark.parametrize(
    "limits",
    [
        {"turn": 0},
        {"decision": -1},
        {"pause": -1},
        {"absent_turn": 0},
        {"absent_decision": math.nan},
        {"turn": math.inf},
    ],
)
def test_impossible_limits_are_refused(limits):
    with pytest.raises(ValueError):
        TimeLimits(**limits)


class Ticking:
    """The same rules in the most obvious way: one second after the other."""

    def __init__(self, held):
        self.now, self.held_until = 0, held
        self.present, self.pool = [True, True], [12, 12]
        self.active, self.decider = ALICE, None
        self.turn, self.decision = [0, 0], [0, 0]

    def tick(self):
        absent = [player for player in (ALICE, BOBBY) if not self.present[player]]
        if any(self.pool[player] for player in absent):
            for player in absent:
                self.pool[player] = max(0, self.pool[player] - 1)
        elif self.now >= self.held_until:
            used = self.turn if self.decider is None else self.decision
            used[0] += 1
            used[1] += not self.present[self.active if self.decider is None else self.decider]
        self.now += 1

    def left(self):
        if self.decider is None:
            (used, used_absent), limit, short, who = self.turn, 30, 7, self.active
        else:
            (used, used_absent), limit, short, who = self.decision, 11, 3, self.decider
        is_short = not self.present[who] and not self.pool[who]
        return max(0, min(limit - used, short - used_absent) if is_short else limit - used)


def test_clock_agrees_with_counting_every_second():
    limits = TimeLimits(turn=30, decision=11, absent_turn=7, absent_decision=3, pause=12)
    for seed in range(3000):
        rng = random.Random(seed)
        held = rng.randint(0, 4)
        simple, clock = Ticking(held), MatchClock(limits, now=0.0, active=ALICE, held=held)
        for _ in range(25):
            for _ in range(rng.randint(0, 15)):
                simple.tick()
            clock.advance(float(simple.now))

            match rng.randrange(6):
                case 0 | 1:
                    player, present = rng.randrange(2), rng.random() < 0.5
                    if simple.present[player] and not present:
                        # a new absence
                        if player == simple.active:
                            simple.turn[1] = 0
                        if player == simple.decider:
                            simple.decision[1] = 0
                    simple.present[player] = present
                    clock.set_present(player, present)
                case 2:
                    simple.active, simple.decider, simple.turn = 1 - simple.active, None, [0, 0]
                    clock.start_turn(simple.active)
                case 3:
                    decider = rng.choice([ALICE, BOBBY, None])
                    simple.decider = None if decider == simple.active else decider
                    simple.decision = [0, 0]
                    clock.ask(decider)
                case 4:
                    seconds = rng.randint(0, 4)
                    simple.held_until = max(simple.held_until, simple.now) + seconds
                    clock.hold(seconds)

            assert clock.time_left == simple.left(), seed
            assert [clock.pause_left(player) for player in (ALICE, BOBBY)] == simple.pool, seed
