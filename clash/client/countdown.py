import math
import time


class Countdown:
    def __init__(self, seconds: int):
        self._end = time.monotonic() + seconds

    def __str__(self) -> str:
        seconds = max(0, math.ceil(self._end - time.monotonic()))
        return f"{seconds // 60}:{seconds % 60:02}"
