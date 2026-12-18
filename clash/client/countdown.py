import math
import time

# in seconds; a match that lasts for longer has no time limit, such as one played to try cards out
NO_LIMIT = 24 * 3600


class Countdown:
    def __init__(self, seconds: float, starts_in: float = 0.0, running: bool = True):
        self._seconds = seconds
        self._starts = time.monotonic() + starts_in
        self._running = running

    @property
    def seconds_left(self) -> int:
        passed = max(0.0, time.monotonic() - self._starts) if self._running else 0.0
        return max(0, math.ceil(self._seconds - passed))

    def __str__(self) -> str:
        seconds = self.seconds_left
        return f"{seconds // 60}:{seconds % 60:02}"
