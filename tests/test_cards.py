import json

import pytest

from clash.cards import (
    Ability,
    Action,
    CardType,
    Effect,
    Element,
    Side,
    Trigger,
    Zone,
    load_cards,
)

CARDS = load_cards()
BY_NAME = {card.name: card for card in CARDS.values()}

# read from the printed card images; spells have no power and no race
PRINTED = [
    (1, "Baraq", "creature", "Air", 7, 3500, "Elemental"),
    (2, "Cataclysm", "spell", "Air", 6, None, None),
    (3, "Cyclonius", "creature", "Air", 3, 2500, "Elemental"),
    (4, "Flux", "creature", "Air", 2, 4000, "Alien"),
    (5, "Volta", "creature", "Air", 3, 1000, "Elemental"),
    (6, "Decadence of Life", "spell", "Earth", 5, None, None),
    (7, "Jugguro, The Protector", "creature", "Earth", 5, 7000, "Royal Beast"),
    (8, "Murriephan, The Puny", "creature", "Earth", 2, 3000, "Royal Beast"),
    (9, "Siorvys, Protector of the Forest", "creature", "Earth", 7, 5500, "Ancient Dragon"),
    (10, "Terrane", "creature", "Earth", 5, 3000, "Elemental"),
    (11, "Araneidae", "creature", "Ether", 3, 1000, "Spider"),
    (12, "Black Plague", "spell", "Ether", 5, None, None),
    (13, "Ejzif", "creature", "Ether", 3, 500, "Wizard"),
    (14, "Lydia Von Stein", "creature", "Ether", 4, 2000, "Witch"),
    (15, "Rockoz", "creature", "Ether", 7, 6000, "Gargoyle"),
    (16, "Elemental Burn", "spell", "Fire", 5, None, None),
    (17, "Eliondrox", "creature", "Fire", 9, 8000, "Dragon"),
    (18, "Gulgurd", "creature", "Fire", 6, 4000, "Hell Guard"),
    (19, "Hulor", "creature", "Fire", 2, 3000, "Giant"),
    (20, "Qroax", "creature", "Fire", 2, 2000, "Lizard"),
    (21, "Zrul", "creature", "Fire", 3, 3000, "Lizard"),
    (22, "Glynrid", "creature", "Water", 4, 3000, "Alien"),
    (23, "Jollish", "creature", "Water", 1, 1000, "Alien"),
    (24, "June", "creature", "Water", 5, 3000, "Elemental"),
    (25, "Orkallion", "creature", "Water", 4, 3000, "Fish"),
    (26, "Tsunami", "spell", "Water", 5, None, None),
]


def test_collection_has_exactly_the_printed_cards():
    actual = [(c.id, c.name, c.type, c.element, c.cost, c.power, c.race) for c in CARDS.values()]

    assert actual == PRINTED


def test_cards_are_found_by_their_id():
    assert all(card_id == card.id for card_id, card in CARDS.items())


@pytest.mark.parametrize("card", CARDS.values(), ids=lambda card: card.name)
def test_card_has_text(card):
    assert card.text


def test_cards_name_their_entries_in_the_card_list():
    slugs = {card.name: card.slug for card in CARDS.values()}

    assert len(set(slugs.values())) == 26
    assert slugs["Zrul"] == "fire_zrul"
    assert slugs["Murriephan, The Puny"] == "earth_murriephan_the_puny"
    assert slugs["Siorvys, Protector of the Forest"] == "earth_siorvys_forest_aegis"


def test_abilities():
    expected = {
        "Flux": {Ability.RETURNS_AFTER_ATTACK},
        "Decadence of Life": {Ability.SAFEGUARD_ACTIVE},
        "Jugguro, The Protector": {Ability.DEFENDER, Ability.ONLY_ATTACKS_CREATURES},
        "Siorvys, Protector of the Forest": {Ability.DEFENDER},
        "Araneidae": {Ability.DESTROYS_BOTH_IN_BATTLE},
        "Rockoz": {Ability.DEFENDER},
        "Eliondrox": {Ability.CRUSHES_SAFEGUARDS},
        "Hulor": {Ability.DEFENDER, Ability.CANNOT_ATTACK},
        "Zrul": {Ability.ATTACKS_WHEN_SUMMONED},
        "Glynrid": {Ability.DEFENDER},
        "Orkallion": {Ability.UNBLOCKABLE},
    }

    assert {card.name: set(card.abilities) for card in CARDS.values() if card.abilities} == expected


def test_only_qroax_has_an_attack_bonus():
    assert {card.name: card.attack_bonus for card in CARDS.values() if card.attack_bonus} == {"Qroax": 1000}


def test_number_of_safeguards_broken_by_one_attack():
    breakers = {"Siorvys, Protector of the Forest", "Rockoz", "Eliondrox"}

    for card in CARDS.values():
        assert card.safeguards_broken == (2 if card.name in breakers else 1), card.name


def destroy(trigger, side, count, max_power=None, others_only=False):
    return Effect(
        trigger, Action.DESTROY, count=count, side=side, zone=Zone.BATTLE,
        creatures_only=True, max_power=max_power, others_only=others_only,
    )


def move(side, zone, destination, count, creatures_only):
    return Effect(
        Trigger.PLAY, Action.MOVE, count=count, side=side, zone=zone,
        destination=destination, creatures_only=creatures_only,
    )


DRAW_ONE = Effect(Trigger.PLAY, Action.DRAW, count=1)

EFFECTS = {
    "Baraq": [
        destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=3000),
        destroy(Trigger.ATTACK, Side.OPPONENT, 1, max_power=3000),
    ],
    "Cataclysm": [
        move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True),
        move(Side.OPPONENT, Zone.MANA, Zone.HAND, 1, creatures_only=True),
        destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=3000),
    ],
    "Cyclonius": [move(Side.OPPONENT, Zone.MANA, Zone.HAND, 1, creatures_only=False)],
    "Volta": [destroy(Trigger.ATTACK, Side.BOTH, None, max_power=2000, others_only=True)],
    "Decadence of Life": [move(Side.OPPONENT, Zone.BATTLE, Zone.MANA, 1, creatures_only=True)],
    "Murriephan, The Puny": [move(Side.OWN, Zone.MANA, Zone.HAND, 1, creatures_only=False)],
    "Terrane": [
        Effect(
            Trigger.PLAY, Action.GRANT_MANA_ON_DESTROY, count=None,
            side=Side.BOTH, zone=Zone.BATTLE, creatures_only=True,
        )
    ],
    "Black Plague": [destroy(Trigger.PLAY, Side.OPPONENT, 1)],
    "Ejzif": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True)],
    "Lydia Von Stein": [move(Side.OWN, Zone.GRAVEYARD, Zone.HAND, 2, creatures_only=True)],
    "Elemental Burn": [destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=6000)],
    "Gulgurd": [destroy(Trigger.PLAY, Side.BOTH, None, max_power=3000, others_only=True)],
    "Glynrid": [move(Side.OWN, Zone.BATTLE, Zone.HAND, 1, creatures_only=True), DRAW_ONE],
    "Jollish": [DRAW_ONE],
    "June": [destroy(Trigger.PLAY, Side.BOTH, None, max_power=3000, others_only=True)],
    "Tsunami": [move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, None, creatures_only=True)],
}


def test_effects():
    assert {card.name: list(card.effects) for card in CARDS.values() if card.effects} == EFFECTS


def test_cards_cannot_be_changed():
    with pytest.raises(AttributeError):
        BY_NAME["Baraq"].power = 9000
    with pytest.raises(TypeError):
        CARDS[1] = BY_NAME["Volta"]


CREATURE = {
    "id": 1, "slug": "earth_golem", "name": "Golem", "type": "creature", "element": "Earth",
    "cost": 1, "power": 1000, "race": "Giant", "text": "",
}
SPELL = {"id": 2, "slug": "fire_spark", "name": "Spark", "type": "spell", "element": "Fire", "cost": 1, "text": ""}
MOVE = {"trigger": "play", "action": "move", "count": 1, "side": "own", "zone": "mana", "destination": "hand"}


def load_from(tmp_path, *entries):
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(entries))
    return load_cards(path)


def test_optional_fields_have_defaults(tmp_path):
    cards = load_from(tmp_path, CREATURE, SPELL)

    assert cards[1].type is CardType.CREATURE
    assert cards[1].element is Element.EARTH
    assert (cards[1].abilities, cards[1].effects) == (frozenset(), ())
    assert (cards[1].attack_bonus, cards[1].safeguards_broken) == (0, 1)
    assert (cards[2].power, cards[2].race) == (None, None)


@pytest.mark.parametrize(
    "entries",
    [
        [CREATURE, SPELL | {"id": 1}],
        [CREATURE, SPELL | {"name": "Golem"}],
        [CREATURE | {"power": None}],
        [CREATURE | {"power": 0}],
        [CREATURE | {"race": None}],
        [SPELL | {"power": 1000}],
        [CREATURE | {"cost": 0}],
        [CREATURE | {"slug": "fire_golem"}],
        [CREATURE | {"slug": "earth_../golem"}],
        [CREATURE | {"slug": ""}],
        [CREATURE, SPELL | {"element": "Earth", "slug": "earth_golem"}],
        [CREATURE | {"element": "Wood"}],
        [CREATURE | {"type": "trap"}],
        [CREATURE | {"abilities": ["flying"]}],
        [CREATURE | {"colour": "green"}],
        [CREATURE | {"effects": [MOVE | {"count": 0}]}],
        [CREATURE | {"effects": [MOVE | {"destination": None}]}],
        [CREATURE | {"effects": [MOVE | {"side": None}]}],
        [CREATURE | {"effects": [MOVE | {"action": "destroy"}]}],
        [CREATURE | {"effects": [{"trigger": "play", "action": "draw", "count": "all"}]}],
    ],
)
def test_malformed_card_data_is_rejected(tmp_path, entries):
    with pytest.raises((ValueError, TypeError)):
        load_from(tmp_path, *entries)


def test_well_formed_effect_is_accepted(tmp_path):
    cards = load_from(tmp_path, CREATURE | {"effects": [MOVE]})

    assert cards[1].effects == (move(Side.OWN, Zone.MANA, Zone.HAND, 1, creatures_only=False),)
