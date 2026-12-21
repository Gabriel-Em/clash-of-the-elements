"""How far the line that joins the working Circuit creatures of a side has grown to each of them."""

from collections.abc import Collection, Iterable

# in seconds, for the line to grow from one creature into the next
GROW_TIME = 0.25


class Rails:
    def __init__(self, own: Iterable[int] = (), opponent: Iterable[int] = ()):
        """With the creatures that are joined when the match is opened, whose line is there whole."""
        # by whether it is the player's own side, then by uid: for how long the creature has been on the line
        self._ages = {True: dict.fromkeys(own, GROW_TIME), False: dict.fromkeys(opponent, GROW_TIME)}

    def tick(self, seconds: float) -> None:
        for ages in self._ages.values():
            for uid in ages:
                ages[uid] += seconds

    def forget(self, own: bool, lit: Collection[int]) -> None:
        """Those whose Circuit no longer works grow their line again once it does."""
        self._ages[own] = {uid: age for uid, age in self._ages[own].items() if uid in lit}

    def grown(self, own: bool, uid: int) -> float:
        """From 0 to 1, how much of the line to the creature is there. It begins to grow when it is first asked for."""
        return min(1.0, self._ages[own].setdefault(uid, 0.0) / GROW_TIME)
