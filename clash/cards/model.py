"""What a card is, and loading the card collection from cards.json."""

import json
import re
from collections.abc import Mapping
from dataclasses import KW_ONLY, dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Any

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
    """The keywords without an amount. Bloodthirst, Fortify and Guardbreaker are numbers of their own."""

    DEFENDER = "defender"
    CANNOT_ATTACK = "cannot_attack"
    # can only attack creatures
    WARDEN = "warden"
    UNBLOCKABLE = "unblockable"
    # can attack the turn it is summoned
    RUSH = "rush"
    # returns to its owner's hand after it attacks
    REBOUND = "rebound"
    # destroys both creatures when it battles
    BANE = "bane"
    # safeguards broken by this creature go to the graveyard
    CRUSH = "crush"
    # can be played for free when revealed from a broken safeguard
    SAFEGUARD_ACTIVE = "safeguard_active"
    DOUBLE_BREAKER = "double_breaker"
    # can also attack ready enemy creatures with lower power
    HUNTER = "hunter"
    # the card's effects and auras only work while its owner has another Circuit creature in the battle zone
    CIRCUIT = "circuit"
    # its owner can't end the turn while it can attack
    RECKLESS = "reckless"


class Trigger(StrEnum):
    # the card enters the battle zone: paid for, free through Safeguard Active, or put there by another card's effect
    PLAY = "play"
    # the creature attacks; resolves before the opponent can block
    ATTACK = "attack"
    # the creature is destroyed, also when it goes to the mana zone instead of the graveyard
    DESTROYED = "destroyed"
    # the creature survived a battle that destroyed the other creature
    WINS_BATTLE = "wins_battle"


class Action(StrEnum):
    DESTROY = "destroy"
    # moves cards to the destination zone of their owner; this is not destruction
    MOVE = "move"
    DRAW = "draw"
    # until it leaves the battle zone, the creature goes to its owner's mana zone when destroyed
    GRANT_MANA_ON_DESTROY = "grant_mana_on_destroy"
    # changes power by the amount until end of turn
    MODIFY_POWER = "modify_power"
    # the creatures can't block until end of turn
    PREVENT_BLOCKING = "prevent_blocking"
    ENGAGE = "engage"
    READY = "ready"
    # takes cards from its owner's deck, who has to if it holds any, reveals them, puts them into the hand and
    # shuffles the deck
    SEARCH = "search"
    # shows face-down safeguards that nobody has seen to both players, who keep knowing them
    LOOK = "look"


class State(StrEnum):
    ENGAGED = "engaged"
    READY = "ready"


class Condition(StrEnum):
    """What has to be true when the effect resolves, or nothing happens."""

    # the effect's owner has at least `minimum_mana` cards in the mana zone
    MANA = "mana"
    # the effect's owner has played a spell this turn
    SPELL_PLAYED = "spell_played"
    # one of the opponent's creatures is engaged
    ENEMY_ENGAGED = "enemy_engaged"


# actions whose effect lasts until the end of the turn
UNTIL_END_OF_TURN = frozenset({Action.MODIFY_POWER, Action.PREVENT_BLOCKING})


@dataclass(frozen=True)
class Effect:
    trigger: Trigger
    action: Action
    _: KW_ONLY
    # how many cards; None means every valid card
    count: int | None
    side: Side | None = None
    # from the deck, the top cards are taken, without a choice
    zone: Zone | None = None
    destination: Zone | None = None
    card_type: CardType | None = None
    # highest power, as it is now, that can be chosen
    max_power: int | None = None
    max_cost: int | None = None
    state: State | None = None
    # less power than the card that has the effect
    lower_power: bool = False
    # the card that has the effect is not affected by it
    others_only: bool = False
    # only the card that has the effect is affected, without a choice
    itself: bool = False
    # chosen by chance instead of by a player
    at_random: bool = False
    # a search for a creature and a spell
    one_of_each: bool = False
    # by how much power changes
    amount: int = 0
    condition: Condition | None = None
    minimum_mana: int = 0

    def __post_init__(self):
        if self.count is not None and self.count < 1:
            raise ValueError(f"an effect needs a count of at least 1, not {self.count}")

        if self.action is Action.DRAW:
            if self.count is None or self.side or self.zone:
                raise ValueError("a draw effect needs a number of cards and no target")
        elif self.itself:
            if self.side or self.zone or self.count != 1:
                raise ValueError("an effect on itself has no other target")
        elif not self.side or not self.zone:
            raise ValueError(f"a {self.action} effect needs a side and a zone")

        if (self.action is Action.MODIFY_POWER) != bool(self.amount):
            raise ValueError("a power effect needs an amount, and other effects cannot have one")

        if (self.action is Action.MOVE) != (self.destination is not None):
            raise ValueError("a move effect needs a destination, and other effects cannot have one")
        battle_only = (Action.DESTROY, Action.GRANT_MANA_ON_DESTROY, Action.ENGAGE, Action.READY, *UNTIL_END_OF_TURN)
        if self.action in battle_only and not self.itself and self.zone is not Zone.BATTLE:
            raise ValueError(f"a {self.action} effect only applies to the battle zone")
        if self.action is Action.SEARCH and (self.side is not Side.OWN or self.zone is not Zone.DECK):
            raise ValueError("a search effect looks through its owner's deck")
        if self.one_of_each and (self.action is not Action.SEARCH or self.card_type or self.count != len(CardType)):
            raise ValueError("only a search takes one of each type")
        if self.action is Action.LOOK and self.zone is not Zone.SAFEGUARDS:
            raise ValueError("a look effect looks at safeguards")
        if self.zone is Zone.DECK and self.action not in (Action.MOVE, Action.SEARCH):
            raise ValueError("cards in a deck can only be moved, from the top, or searched for")
        if self.at_random and (self.action is not Action.MOVE or self.zone is not Zone.HAND):
            raise ValueError("only cards in a hand are chosen at random")
        if (self.condition is Condition.MANA) != bool(self.minimum_mana):
            raise ValueError("a mana condition needs a number of mana, and other effects cannot have one")


@dataclass(frozen=True, kw_only=True)
class Aura:
    """Changes its card's owner's other cards, and the card itself, while the card is in the battle zone.

    Power and abilities apply to creatures in the battle zone; a cost applies to spells in the hand.
    """

    power: int = 0
    abilities: frozenset[Ability] = frozenset()
    bloodthirst: int = 0
    # added to the cost of spells, which never falls below 1
    cost: int = 0
    # which of the owner's cards
    element: Element | None = None
    circuit_only: bool = False
    others_only: bool = False

    def __post_init__(self):
        changes_creatures = bool(self.power or self.abilities or self.bloodthirst)
        if changes_creatures == bool(self.cost):
            raise ValueError("an aura changes either creatures or the cost of spells")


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
    bloodthirst: int = 0
    # power added while blocking
    fortify: int = 0
    # creatures with this power or less can't block it
    guardbreaker: int = 0
    effects: tuple[Effect, ...] = ()
    auras: tuple[Aura, ...] = ()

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
        if min(self.bloodthirst, self.fortify, self.guardbreaker) < 0:
            raise ValueError(f"{self.name}: keywords can't have a negative amount")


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
    values: dict[str, Any] = dict(entry)
    values.update(
        {
            "type": CardType(entry["type"]),
            "element": Element(entry["element"]),
            "abilities": frozenset(Ability(ability) for ability in entry.get("abilities", ())),
            "effects": tuple(_parse_effect(effect) for effect in entry.get("effects", ())),
            "auras": tuple(_parse_aura(aura) for aura in entry.get("auras", ())),
        }
    )
    return Card(**values)


def _parse_aura(entry: dict) -> Aura:
    values = dict(entry)
    if "abilities" in values:
        values["abilities"] = frozenset(Ability(ability) for ability in values["abilities"])
    if "element" in values:
        values["element"] = Element(values["element"])
    return Aura(**values)


def _parse_effect(entry: dict) -> Effect:
    enums = {
        "trigger": Trigger, "action": Action, "side": Side, "zone": Zone, "destination": Zone,
        "card_type": CardType, "state": State, "condition": Condition,
    }
    values: dict[str, Any] = {key: enums[key](value) if key in enums else value for key, value in entry.items()}
    if values["count"] == "all":
        values["count"] = None
    return Effect(**values)
