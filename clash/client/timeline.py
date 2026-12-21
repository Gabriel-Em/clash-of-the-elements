"""How an animation runs through time: the parts that follow each other, and the cues that they give as they begin,
which are what a sound is played on."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Part:
    name: str
    seconds: float
    # named for what happens as the part begins
    cue: str | None = None


class Timeline:
    def __init__(self, *parts: Part):
        self.parts = parts
        self.duration = sum(part.seconds for part in parts)

    def at(self, elapsed: float) -> tuple[str, float]:
        """The part that runs after the elapsed time, and how far it is, from 0 to 1."""
        start = 0.0
        for part in self.parts[:-1]:
            if elapsed < start + part.seconds:
                break
            start += part.seconds
        else:
            part = self.parts[-1]
        return part.name, min(1.0, (elapsed - start) / part.seconds) if part.seconds else 1.0

    def cues(self, after: float, upto: float) -> list[str]:
        """The cues of the parts that begin later than `after` and not later than `upto`."""
        given, start = [], 0.0
        for part in self.parts:
            if part.cue and after < start <= upto:
                given.append(part.cue)
            start += part.seconds
        return given


def smooth(progress: float) -> float:
    """From 0 to 1, starting and arriving gently."""
    return progress * progress * (3 - 2 * progress)
