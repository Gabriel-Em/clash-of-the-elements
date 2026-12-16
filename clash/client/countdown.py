import math
import time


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
