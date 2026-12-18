"""A match that keeps what it takes to play it again: its seed, its decks and its commands in order.

A match is decided by its random numbers and the commands of its players, so these are enough to rebuild it at any
point, for a bug report, a dispute or balancing.
"""

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from clash.cards import Card
from clash.rules.events import Event
from clash.rules.match import IllegalMove, Match
from clash.rules.position import Position

COMMANDS = frozenset(
    {
        "play_mana", "next_phase", "end_turn", "play_card", "attack_creature", "attack_safeguards", "attack_player",
        "answer", "surrender", "time_out",
    }
)


@dataclass(frozen=True)
class Command:
    name: str
    player: int
    arguments: tuple[Any, ...] = ()


class CommandFailed(Exception):
    """The engine failed during a command. The match was put back as it was before it."""


class RecordedMatch:
    def __init__(
        self,
        decks: Sequence[Mapping[int, int] | Sequence[int]],
        cards: Mapping[int, Card],
        seed: int,
        first_player: int | None = None,
        position: Position | None = None,
    ):
        """With a position, the match starts there and the decks are not used."""
        self.decks, self.cards, self.seed, self.first_player = tuple(decks), cards, seed, first_player
        self.position = position
        self.commands: list[Command] = []
        self.match = replay(self.decks, cards, seed, first_player, (), position)

    @classmethod
    def from_position(cls, position: Position, cards: Mapping[int, Card], seed: int) -> RecordedMatch:
        return cls((), cards, seed, position=position)

    def run(self, name: str, player: int, *arguments: Any) -> list[Event]:
        """A refused command changes nothing, as always. Any other error leaves the match as it was before."""
        if name not in COMMANDS:
            raise ValueError(f"{name!r} is not a command")
        # lists of uids are kept as tuples, so that a command can't change afterwards
        frozen = tuple(tuple(argument) if isinstance(argument, list) else argument for argument in arguments)
        command = Command(name, player, frozen)
        try:
            events = getattr(self.match, name)(player, *command.arguments)
        except IllegalMove:
            raise
        except Exception as error:
            self.match = replay(self.decks, self.cards, self.seed, self.first_player, self.commands, self.position)
            raise CommandFailed(f"{command} failed after {len(self.commands)} commands") from error
        self.commands.append(command)
        return events


def replay(
    decks: Sequence[Mapping[int, int] | Sequence[int]],
    cards: Mapping[int, Card],
    seed: int,
    first_player: int | None,
    commands: Sequence[Command],
    position: Position | None = None,
) -> Match:
    if position:
        match = Match.from_position(position, cards, random.Random(seed))
    else:
        match = Match(decks, cards, random.Random(seed), first_player)
    for command in commands:
        getattr(match, command.name)(command.player, *command.arguments)
    return match
