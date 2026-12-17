"""What a card is, and loading the card collection from cards.json."""

import json
import re
from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

CARDS_FILE = Path(__file__).parent / "cards.json"


class CardType(StrEnum):
    CREATURE = "creature"
    SPELL = "spell"


class Element(StrEnum):
    AIR = "Air"
    EARTH = "Earth"
    ETHER = "Ether"
    FIRE = "Fire"
    WATER = "Water"


class Zone(StrEnum):
    DECK = "deck"
    HAND = "hand"
    MANA = "mana"
    BATTLE = "battle"
    SAFEGUARDS = "safeguards"
    GRAVEYARD = "graveyard"


class Side(StrEnum):
    """Whose cards an effect applies to, seen from the player whose card has the effect."""

    OWN = "own"
    OPPONENT = "opponent"
    BOTH = "both"


class Ability(StrEnum):
    DEFENDER = "defender"
    CANNOT_ATTACK = "cannot_attack"
    ONLY_ATTACKS_CREATURES = "only_attacks_creatures"
    UNBLOCKABLE = "unblockable"
    ATTACKS_WHEN_SUMMONED = "attacks_when_summoned"
    RETURNS_AFTER_ATTACK = "returns_after_attack"
    DESTROYS_BOTH_IN_BATTLE = "destroys_both_in_battle"
    # safeguards broken by this creature go to the graveyard
    CRUSHES_SAFEGUARDS = "crushes_safeguards"
    # can be played for free when revealed from a broken safeguard
    SAFEGUARD_ACTIVE = "safeguard_active"


class Trigger(StrEnum):
    # the card enters the battle zone: paid for, free through Safeguard Active, or put there by another card's effect
    PLAY = "play"
    # the creature attacks; resolves before the opponent can block
    ATTACK = "attack"


class Action(StrEnum):
    DESTROY = "destroy"
    # moves cards to the destination zone of their owner; this is not destruction
    MOVE = "move"
    DRAW = "draw"
    # until it leaves the battle zone, the creature goes to its owner's mana zone when destroyed
    GRANT_MANA_ON_DESTROY = "grant_mana_on_destroy"


@dataclass(frozen=True)
class Effect:
    trigger: Trigger
    action: Action
    _: KW_ONLY
    # how many cards; None means every valid card
    count: int | None
    side: Side | None = None
    zone: Zone | None = None
    destination: Zone | None = None
    creatures_only: bool = False
    # highest printed power that can be chosen
    max_power: int | None = None
    # the card that has the effect is not affected by it
    others_only: bool = False

    def __post_init__(self):
        if self.count is not None and self.count < 1:
            raise ValueError(f"an effect needs a count of at least 1, not {self.count}")

        if self.action is Action.DRAW:
            if self.count is None or self.side or self.zone:
                raise ValueError("a draw effect needs a number of cards and no target")
        elif not self.side or not self.zone:
            raise ValueError(f"a {self.action} effect needs a side and a zone")

        if (self.action is Action.MOVE) != (self.destination is not None):
            raise ValueError("a move effect needs a destination, and other effects cannot have one")
        if self.action in (Action.DESTROY, Action.GRANT_MANA_ON_DESTROY) and self.zone is not Zone.BATTLE:
            raise ValueError(f"a {self.action} effect only applies to the battle zone")


@dataclass(frozen=True, kw_only=True)
class Card:
    id: int
    # names the card in the card list and its artwork, and begins with the element
    slug: str
    name: str
    type: CardType
    element: Element
    cost: int
    text: str
    # None for spells
    power: int | None = None
    race: str | None = None
    abilities: frozenset[Ability] = frozenset()
    # power added while attacking
    attack_bonus: int = 0
    safeguards_broken: int = 1
    effects: tuple[Effect, ...] = ()

    def __post_init__(self):
        if not re.fullmatch(rf"{self.element.lower()}_[a-z0-9_]+", self.slug):
            raise ValueError(f"{self.name}: the slug must begin with the element, not be {self.slug!r}")
        if self.cost < 1:
            raise ValueError(f"{self.name}: the cost must be at least 1")
        if self.type is CardType.CREATURE:
            if not self.power or self.power < 0 or not self.race:
                raise ValueError(f"{self.name}: a creature needs power and a race")
        elif self.power is not None or self.race is not None:
            raise ValueError(f"{self.name}: a spell has no power and no race")


def load_cards(path: Path = CARDS_FILE) -> Mapping[int, Card]:
    """Returns the card collection as card id -> card, in the order of the file."""
    cards = {}
    names = set()
    slugs = set()

    for entry in json.loads(path.read_text(encoding="utf-8")):
        card = _parse_card(entry)
        if card.id in cards or card.name in names or card.slug in slugs:
            raise ValueError(f"card {card.id} ({card.name}) is in the collection twice")
        cards[card.id] = card
        names.add(card.name)
        slugs.add(card.slug)

    return MappingProxyType(cards)


def _parse_card(entry: dict) -> Card:
    return Card(
        **entry
        | {
            "type": CardType(entry["type"]),
            "element": Element(entry["element"]),
            "abilities": frozenset(Ability(ability) for ability in entry.get("abilities", ())),
            "effects": tuple(_parse_effect(effect) for effect in entry.get("effects", ())),
        }
    )


def _parse_effect(entry: dict) -> Effect:
    enums = {"trigger": Trigger, "action": Action, "side": Side, "zone": Zone, "destination": Zone}
    values = {key: enums[key](value) if key in enums else value for key, value in entry.items()}
    if values["count"] == "all":
        values["count"] = None
    return Effect(**values)
