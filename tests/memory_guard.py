"""Keeps test runs from filling the memory of the machine, which would take the editor, the terminal and a running game
down with them, also when several runs go on at once.

A run doesn't start without room for itself on top of a reserve, and stops at once when it grows past its most or when
free memory falls below the reserve, whoever uses it. Linux only, as it reads /proc; the tests are run on Linux.
"""

import os
import sys
import threading
import time
from pathlib import Path

GIB = 1024**3
# left free for everything else on the machine
RESERVE = 2 * GIB
# a whole run takes about 1.6 GB
MOST_FOR_A_RUN = 3 * GIB
NEEDED_TO_START = MOST_FOR_A_RUN
# in seconds
CHECK_EVERY = 0.25

MEMINFO = Path("/proc/meminfo")
STATM = Path("/proc/self/statm")


def available_in(meminfo: str) -> int:
    """In bytes: what can be used without swapping."""
    for line in meminfo.splitlines():
        name, _, value = line.partition(":")
        if name == "MemAvailable":
            amount, unit = value.split()
            if unit != "kB":
                raise ValueError(f"MemAvailable in {unit!r}, not in kB")
            return int(amount) * 1024
    raise ValueError("meminfo has no MemAvailable")


def resident_in(statm: str, page_size: int) -> int:
    """In bytes: what the process holds in memory."""
    return int(statm.split()[1]) * page_size


def at_start(available: int) -> str | None:
    """Why the run must not start, if it must not."""
    if available < RESERVE + NEEDED_TO_START:
        return (
            f"Not starting the tests: {_gib(available)} free, and a run needs {_gib(NEEDED_TO_START)} on top of the "
            f"{_gib(RESERVE)} kept for everything else. Wait for other runs to finish."
        )
    return None


def during(available: int, resident: int) -> str | None:
    """Why the run must stop now, if it must."""
    if resident > MOST_FOR_A_RUN:
        return f"Stopping the tests: this run holds {_gib(resident)}, more than the {_gib(MOST_FOR_A_RUN)} it may."
    if available < RESERVE:
        return (
            f"Stopping the tests: only {_gib(available)} free, less than the {_gib(RESERVE)} kept for everything else."
        )
    return None


def start() -> str | None:
    """Watches the memory from now on. Returns why the run must not start instead, if it must not."""
    if refusal := at_start(_available()):
        return refusal
    threading.Thread(target=_watch, name="memory guard", daemon=True).start()
    return None


def _watch() -> None:
    page_size = os.sysconf("SC_PAGE_SIZE")
    while True:
        reason = during(_available(), resident_in(STATM.read_text(), page_size))
        if reason:
            sys.stdout.flush()
            print(f"\n{reason}", file=sys.stderr, flush=True)
            # at once, from this thread: the memory is what has to be given back, not a report
            os._exit(3)
        time.sleep(CHECK_EVERY)


def _available() -> int:
    return available_in(MEMINFO.read_text())


def _gib(amount: int) -> str:
    return f"{amount / GIB:.1f} GB"
