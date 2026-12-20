"""How often clients may ask for things, so that one of them can't bury the others in messages."""

import sys
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimits:
    # for each connection, in any second; more are refused
    requests: int = 20
    # for each connection, in any second, refused ones included; more end the connection
    flood: int = 100
    # for each account, in any `chat_seconds`; more are refused
    chat: int = 5
    chat_seconds: float = 5
    # successful ones for each account, in any `login_seconds`; more are refused
    logins: int = 10
    login_seconds: float = 60
    # passwords that are hashed or checked at the same time, each taking memory and a processor; others wait
    password_checks: int = 4

    @classmethod
    def unlimited(cls) -> RateLimits:
        return cls(
            requests=sys.maxsize, flood=sys.maxsize, chat=sys.maxsize, logins=sys.maxsize, password_checks=sys.maxsize
        )


class SlidingWindow:
    """Counts what happened in the time up to now."""

    def __init__(self):
        self._times: deque[float] = deque()

    def admit(self, now: float, count: int, seconds: float) -> bool:
        """Whether fewer than `count` were admitted in the last `seconds`. If so, this one is counted too."""
        while self._times and self._times[0] <= now - seconds:
            self._times.popleft()
        if len(self._times) >= count:
            return False
        self._times.append(now)
        return True
