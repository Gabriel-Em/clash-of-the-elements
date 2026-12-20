"""The guard that keeps test runs from filling the memory of the machine."""

import memory_guard
from memory_guard import GIB, MOST_FOR_A_RUN, NEEDED_TO_START, RESERVE, at_start, during

MEMINFO = """MemTotal:       20482820 kB
MemFree:         9000000 kB
MemAvailable:   15598340 kB
Buffers:          123456 kB
"""


def test_free_memory_is_read_from_meminfo_in_bytes():
    assert memory_guard.available_in(MEMINFO) == 15598340 * 1024


def test_size_of_the_run_is_read_from_statm_in_bytes():
    # the second number is the resident size, in pages
    assert memory_guard.resident_in("1000 300 50 1 0 200 0\n", page_size=4096) == 300 * 4096


def test_the_reserve_keeps_room_for_the_editor_and_a_game():
    assert RESERVE >= 2 * GIB
    # a whole run takes about 1.6 GB
    assert 2 * GIB <= MOST_FOR_A_RUN <= 4 * GIB
    assert NEEDED_TO_START >= MOST_FOR_A_RUN


def test_run_starts_when_it_and_the_reserve_fit():
    assert at_start(available=RESERVE + NEEDED_TO_START) is None
    assert at_start(available=16 * GIB) is None


def test_run_does_not_start_when_it_would_eat_into_the_reserve():
    refusal = at_start(available=RESERVE + NEEDED_TO_START - 1)

    assert refusal.startswith("Not starting the tests")
    assert "free" in refusal


def test_run_goes_on_while_both_it_and_the_machine_have_room():
    assert during(available=RESERVE, resident=MOST_FOR_A_RUN) is None
    assert during(available=10 * GIB, resident=GIB) is None


def test_run_stops_when_the_machine_runs_low_whoever_uses_the_memory():
    reason = during(available=RESERVE - 1, resident=GIB)

    assert reason.startswith("Stopping the tests")
    assert "free" in reason


def test_run_stops_when_it_grows_past_its_most():
    reason = during(available=10 * GIB, resident=MOST_FOR_A_RUN + 1)

    assert reason.startswith("Stopping the tests")
    assert "this run" in reason
