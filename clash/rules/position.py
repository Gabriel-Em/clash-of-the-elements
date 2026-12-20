"""A position is a match in the middle of play: what each player has in every zone, whose turn it is and in which phase.

It is written in JSON by card name, for trying cards out without playing the turns that lead to a situation:

    {
      "description": "what the position is for",
      "active_player": 0, "turn": 5, "phase": "summon",
      "players": [
        {"hand": ["Flux"], "mana": ["Volta", {"card": "Zrul", "engaged": true}], "battle": ["Qroax"],
         "safeguards": ["Decadence of Life"], "graveyard": ["Rockoz"], "deck": ["June"]},
        {}
      ]
    }

Whatever isn't said is filled in: there are no cards in the hand, the mana, the battle zone and the graveyard, the
safeguards are as many as a match starts with, and the deck holds enough cards to draw from for a long time. Those two
are filler cards, a plain creature each. Saying `"safeguards": []` or `"deck": []` leaves them empty.

A creature of the battle zone can start with `"power_bonus": 1500` (or a negative number) and `"cannot_block": true`, as
an effect gives them until the end of the turn.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from clash.cards import Card, CardType, Zone
from clash.rules.events import STARTING_SAFEGUARDS, Phase

# the creature without abilities or effects
FILLER = "Qroax"
FILLER_DECK = 20

PLAYERS = "players"
KEYS = frozenset({"description", "active_player", "turn", "phase", PLAYERS})
ZONES = (Zone.HAND, Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS, Zone.GRAVEYARD, Zone.DECK)
# where each flag of a card can be set
FLAGS = {
    "engaged": (Zone.MANA, Zone.BATTLE),
    "summoning_sick": (Zone.BATTLE,),
    "mana_on_destroy": (Zone.BATTLE,),
    "power_bonus": (Zone.BATTLE,),
    "cannot_block": (Zone.BATTLE,),
}


class InvalidPosition(ValueError):
    """The message says where in the position the problem is."""


@dataclass(frozen=True)
class Placement:
    """A card of the position."""

    card: int
    engaged: bool = False
    summoning_sick: bool = False
    mana_on_destroy: bool = False
    # more or less power, and no blocking, as an effect gives them until the end of the turn
    power_bonus: int = 0
    cannot_block: bool = False


@dataclass(frozen=True)
class SidePosition:
    """In the order of each zone, the top of the deck first."""

    hand: tuple[Placement, ...]
    mana: tuple[Placement, ...]
    battle: tuple[Placement, ...]
    safeguards: tuple[Placement, ...]
    graveyard: tuple[Placement, ...]
    deck: tuple[Placement, ...]


@dataclass(frozen=True)
class Position:
    sides: tuple[SidePosition, SidePosition]
    active_player: int = 0
    turn: int = 1
    phase: Phase = Phase.MANA
    description: str = ""


def load_position(path: Path, cards: Mapping[int, Card]) -> Position:
    """Raises InvalidPosition, naming the file, for a file that can't be read or isn't a position."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return parse_position(data, cards)
    except (OSError, ValueError) as error:
        raise InvalidPosition(f"{path}: {error}") from error


def parse_position(data: Any, cards: Mapping[int, Card]) -> Position:
    if not isinstance(data, dict):
        raise InvalidPosition("a position is an object")
    if unknown := sorted(set(data) - KEYS):
        raise InvalidPosition(f"unknown key {unknown[0]!r}; the keys are {', '.join(sorted(KEYS))}")
    sides = data.get(PLAYERS)
    if sides is None:
        raise InvalidPosition(f"the position has no {PLAYERS!r}")
    if not isinstance(sides, list) or len(sides) != 2:
        raise InvalidPosition(f"{PLAYERS} must list two players")

    by_name = {card.name: card for card in cards.values()}
    active_player = _number(data, "active_player", 0, 1)
    try:
        phase = Phase(data.get("phase", Phase.MANA))
    except ValueError:
        raise InvalidPosition(f"phase must be one of {', '.join(Phase)}, not {data['phase']!r}") from None
    description = data.get("description", "")
    if not isinstance(description, str):
        raise InvalidPosition("description must be text")
    return Position(
        # their number has been checked
        cast(
            tuple[SidePosition, SidePosition],
            tuple(_parse_side(side, f"{PLAYERS}[{number}]", by_name) for number, side in enumerate(sides)),
        ),
        active_player,
        _number(data, "turn", 1, None, default=1),
        phase,
        description,
    )


def _number(data: Mapping[str, Any], key: str, lowest: int, highest: int | None, default: int = 0) -> int:
    value = data.get(key, default)
    if type(value) is not int or value < lowest or (highest is not None and value > highest):
        limit = f"{lowest} to {highest}" if highest is not None else f"{lowest} or more"
        raise InvalidPosition(f"{key} must be a whole number, {limit}")
    return value


def _parse_side(data: Any, where: str, by_name: Mapping[str, Card]) -> SidePosition:
    if not isinstance(data, dict):
        raise InvalidPosition(f"{where}: a player is an object")
    if unknown := sorted(set(data) - {zone.value for zone in ZONES}):
        raise InvalidPosition(f"{where}: unknown key {unknown[0]!r}; the zones are {', '.join(ZONES)}")
    filler = Placement(by_name[FILLER].id)
    defaults = {Zone.SAFEGUARDS: (filler,) * STARTING_SAFEGUARDS, Zone.DECK: (filler,) * FILLER_DECK}
    zones = {}
    for zone in ZONES:
        if zone.value not in data:
            zones[zone.value] = defaults.get(zone, ())
            continue
        entries = data[zone.value]
        if not isinstance(entries, list):
            raise InvalidPosition(f"{where}.{zone}: a list of cards was expected")
        zones[zone.value] = tuple(
            _parse_placement(entry, zone, f"{where}.{zone}[{index}]", by_name) for index, entry in enumerate(entries)
        )
    return SidePosition(**zones)


def _parse_placement(entry: Any, zone: Zone, where: str, by_name: Mapping[str, Card]) -> Placement:
    if isinstance(entry, str):
        entry = {"card": entry}
    if not isinstance(entry, dict):
        raise InvalidPosition(f"{where}: a card is its name, or an object with its name as `card`")
    if "card" not in entry:
        raise InvalidPosition(f"{where}: the card is missing")
    if unknown := sorted(set(entry) - {"card", *FLAGS}):
        raise InvalidPosition(f"{where}: unknown key {unknown[0]!r}; a card has `card` and {', '.join(FLAGS)}")
    name = entry["card"]
    if not isinstance(name, str) or name not in by_name:
        raise InvalidPosition(f"{where}: there is no card called {name!r}")
    card = by_name[name]
    if zone is Zone.BATTLE and card.type is not CardType.CREATURE:
        raise InvalidPosition(f"{where}: {name} is a spell and can't be in the battle zone")
    flags = {}
    for flag, zones in FLAGS.items():
        if flag not in entry:
            continue
        if type(entry[flag]) is not (int if flag == "power_bonus" else bool):
            raise InvalidPosition(
                f"{where}: {flag} must be {'a whole number' if flag == 'power_bonus' else 'true or false'}"
            )
        if zone not in zones:
            raise InvalidPosition(f"{where}: {flag} is only for cards of the {' and '.join(zones)} zone")
        flags[flag] = entry[flag]
    return Placement(card.id, **flags)
