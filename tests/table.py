"""Sets up a match in the middle of play, with cards given by name, and plays it by card name."""

import itertools
import random

from clash.cards import Card, Zone, load_cards
from clash.cards.model import _parse_card
from clash.rules import CardInstance, Match, Phase

CARDS = load_cards()
BY_NAME = {card.name: card for card in CARDS.values()}
ANY_DECK = {card_id: 4 for card_id in range(1, 11)}

# two ready mana of every element: enough for any card
PLENTY_OF_MANA = ["Volta", "Volta", "Terrane", "Terrane", "Ejzif", "Ejzif", "Zrul", "Zrul", "June", "June"]

ME, OPPONENT = 0, 1


_test_card_ids = itertools.count(1000)


def card(name, element="Fire", cost=1, power=1000, **entry):
    """A card that isn't in the collection, written as in cards.json. Without a power it is a spell."""
    kind = {"type": "creature", "power": power, "race": "Giant"} if power else {"type": "spell"}
    slug = f"{element.lower()}_{name.lower().replace(' ', '_').replace('-', '_')}"
    return _parse_card(
        {"id": next(_test_card_ids), "slug": slug, "name": name, "element": element, "cost": cost, "text": ""}
        | kind
        | entry
    )


def engaged(entry):
    return entry, {"engaged": True}


def sick(entry):
    return entry, {"summoning_sick": True}


class Table:
    """It is the turn of player ME. Creatures are ready and free of summoning sickness unless marked otherwise."""

    def __init__(self, phase=Phase.SUMMON, mine=None, theirs=None):
        self.match = Match((ANY_DECK, ANY_DECK), CARDS, random.Random(1), first_player=ME)
        self.match.phase = phase
        self._next_uid = 1000
        self._fill(ME, {"mana": PLENTY_OF_MANA} | (mine or {}))
        self._fill(OPPONENT, theirs or {})
        self.match.forget_events()

    def _fill(self, player, zones):
        zones = {"deck": ["Hulor"] * 5, "safeguards": ["Hulor"] * 5} | zones
        for zone in Zone:
            self.match.zones[player][zone] = [
                self._instance(player, zone, entry, number)
                for number, entry in enumerate(zones.get(zone, ()), start=1)
            ]

    def _instance(self, player, zone, entry, number):
        """An entry is a card or its name, alone or with flags of the instance."""
        printed, flags = entry if isinstance(entry, tuple) else (entry, {})
        printed = printed if isinstance(printed, Card) else BY_NAME[printed]
        self._next_uid += 1
        number = number if zone is Zone.SAFEGUARDS else None
        return CardInstance(self._next_uid, printed, player, zone, safeguard_number=number, **flags)

    def names(self, player, zone):
        return [instance.card.name for instance in self.match.zones[player][zone]]

    def find(self, player, name, zone=None):
        zones = [Zone(zone)] if zone else [Zone.BATTLE, Zone.HAND, Zone.MANA, Zone.GRAVEYARD]
        for candidate in zones:
            for instance in self.match.zones[player][candidate]:
                if instance.card.name == name:
                    return instance
        raise LookupError(f"player {player} has no {name}")

    def mine(self, name, zone=None):
        return self.find(ME, name, zone).uid

    def theirs(self, name, zone=None):
        return self.find(OPPONENT, name, zone).uid

    def payment(self, name):
        instance = self.find(ME, name, "hand")
        ready = [mana for mana in self.match.zones[ME][Zone.MANA] if not mana.engaged]
        ready.sort(key=lambda mana: mana.card.element != instance.card.element)
        return [mana.uid for mana in ready[: self.match.cost(instance)]]

    def play(self, name):
        return self.match.play_card(ME, self.mine(name, "hand"), self.payment(name))

    def safeguards(self, *numbers, player=OPPONENT):
        return [i.uid for i in self.match.zones[player][Zone.SAFEGUARDS] if i.safeguard_number in numbers]

    def attack_creature(self, attacker, target):
        return self.match.attack_creature(ME, self.mine(attacker, "battle"), self.theirs(target, "battle"))

    def attack_safeguards(self, attacker, *numbers):
        return self.match.attack_safeguards(ME, self.mine(attacker, "battle"), self.safeguards(*numbers))

    def attack_player(self, attacker):
        return self.match.attack_player(ME, self.mine(attacker, "battle"))

    def option_names(self):
        uids = self.match.decision.options
        return sorted(i.card.name for side in self.match.zones for zone in side.values() for i in zone if i.uid in uids)

    def choose(self, *uids):
        return self.match.answer(self.match.decision.player, list(uids))
