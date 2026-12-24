"""How far the line that joins the working Circuit creatures of a side has grown to each of them."""

from collections.abc import Collection, Iterable, Sequence

# in seconds, for the line to grow from one creature into the next, for a creature's mark to flash once the line has
# reached it, and for the line to a creature whose Circuit no longer works to flicker out
GROW_TIME = 0.25
FLASH_TIME = 0.35
FADE_TIME = 0.45

type Point = tuple[int, int]


class Rails:
    def __init__(self, own: Iterable[int] = (), opponent: Iterable[int] = ()):
        """With the creatures that are joined when the match is opened, whose line is there whole."""
        # by whether it is the player's own side, then by uid: for how long the creature has been on the line
        self._ages = {
            True: dict.fromkeys(own, GROW_TIME + FLASH_TIME),
            False: dict.fromkeys(opponent, GROW_TIME + FLASH_TIME),
        }
        # by side and uid, where the line into each creature was drawn last
        self._paths: dict[bool, dict[int, Sequence[Point]]] = {True: {}, False: {}}
        # by side, the lines into creatures that have left, and for how long they have been flickering out
        self._fading: dict[bool, list[tuple[Sequence[Point], float]]] = {True: [], False: []}

    def tick(self, seconds: float) -> None:
        for ages in self._ages.values():
            for uid in ages:
                ages[uid] += seconds
        for own, fading in self._fading.items():
            self._fading[own] = [(path, age + seconds) for path, age in fading if age + seconds < FADE_TIME]

    def forget(self, own: bool, lit: Collection[int]) -> None:
        """Those whose Circuit no longer works grow their line again once it does; the line that was there flickers
        out."""
        for uid in self._ages[own].keys() - set(lit):
            if self.grown(own, uid) >= 1.0 and uid in self._paths[own]:
                self._fading[own].append((self._paths[own][uid], 0.0))
            self._paths[own].pop(uid, None)
        self._ages[own] = {uid: age for uid, age in self._ages[own].items() if uid in lit}

    def remember(self, own: bool, uid: int, path: Sequence[Point]) -> None:
        """Where the line into the creature was drawn, to flicker out from there."""
        self._paths[own][uid] = path

    def flash(self, own: bool, uid: int) -> float:
        """From 1 to 0, how strongly the creature's mark flashes as the line has just reached it."""
        since = self._ages[own].get(uid, 0.0) - GROW_TIME
        return 1 - since / FLASH_TIME if 0.0 <= since < FLASH_TIME else 0.0

    def fading(self, own: bool) -> list[tuple[Sequence[Point], float]]:
        """The lines flickering out, each with how far it has gone out, from 0 to 1."""
        return [(path, age / FADE_TIME) for path, age in self._fading[own]]

    def grown(self, own: bool, uid: int) -> float:
        """From 0 to 1, how much of the line to the creature is there. It begins to grow when it is first asked for."""
        return min(1.0, self._ages[own].setdefault(uid, 0.0) / GROW_TIME)
