import json
import re
from pathlib import Path

import pytest

from clash.cards import (
    Ability,
    Action,
    Aura,
    CardType,
    Condition,
    Effect,
    Element,
    Side,
    State,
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
    (9, "Siorvys, Forest Aegis", "creature", "Earth", 7, 6000, "Ancient Dragon"),
    (10, "Terrane", "creature", "Earth", 5, 3000, "Elemental"),
    (11, "Araneidae", "creature", "Ether", 3, 1000, "Spider"),
    (12, "Black Plague", "spell", "Ether", 5, None, None),
    (13, "Ejzif", "creature", "Ether", 3, 500, "Wizard"),
    (14, "Lydia Von Stein", "creature", "Ether", 4, 2000, "Witch"),
    (15, "Rockoz", "creature", "Ether", 7, 6000, "Gargoyle"),
    (16, "Elemental Burn", "spell", "Fire", 4, None, None),
    (17, "Eliondrox", "creature", "Fire", 9, 8000, "Dragon"),
    (18, "Gulgurd", "creature", "Fire", 6, 4000, "Hell Guard"),
    (19, "Hulor", "creature", "Fire", 2, 3000, "Giant"),
    (20, "Qroax", "creature", "Fire", 2, 2000, "Lizard"),
    (21, "Zrul", "creature", "Fire", 3, 3000, "Lizard"),
    (22, "Glynrid", "creature", "Water", 4, 3000, "Alien"),
    (23, "Jollish", "creature", "Water", 1, 1000, "Alien"),
    (24, "June", "creature", "Water", 5, 3000, "Elemental"),
    (25, "Orkallion", "creature", "Water", 4, 3000, "Fish"),
    (26, "Tsunami", "spell", "Water", 6, None, None),
    (27, "Spark Skitterer", "creature", "Fire", 1, 1500, "Lizard"),
    (28, "Flare Trap", "spell", "Fire", 3, None, None),
    (29, "Meltdown Barrage", "spell", "Fire", 5, None, None),
    (30, "Breach Ignition", "spell", "Fire", 6, None, None),
    (31, "Overclock Drake", "creature", "Fire", 6, 5000, "Dragon"),
    (32, "Magma Stalker", "creature", "Fire", 5, 4500, "Dragon"),
    (33, "Aegis Drifter", "creature", "Water", 2, 1500, "Alien"),
    (34, "Deep Scan", "spell", "Water", 3, None, None),
    (35, "Spiral Surge", "spell", "Water", 4, None, None),
    (36, "Leviathan Nexus", "creature", "Water", 8, 6000, "Fish"),
    (37, "Bastion Cub", "creature", "Earth", 1, 1500, "Royal Beast"),
    (38, "Aegis-Plate Rhino", "creature", "Earth", 3, 2500, "Royal Beast"),
    (39, "Goliath Breaker", "creature", "Earth", 6, 6000, "Giant"),
    (40, "Galewing Drake", "creature", "Air", 4, 3500, "Dragon"),
    (41, "Updraft Snatch", "spell", "Air", 3, None, None),
    (42, "Trade-Wind Toll", "spell", "Air", 5, None, None),
    (43, "Bone-Weaver Matron", "creature", "Ether", 5, 3500, "Witch"),
    (44, "Grave Snare", "spell", "Ether", 4, None, None),
    (45, "Soul Reclamation", "spell", "Ether", 6, None, None),
    (46, "Overdrive Pulse", "spell", "Fire", 2, None, None),
    (47, "Cryo-Veil", "spell", "Water", 2, None, None),
    (48, "Current Weaver", "creature", "Water", 3, 2500, "Wizard"),
    (49, "Ironbark Crusher", "creature", "Earth", 4, 4000, "Giant"),
    (50, "Thistledown Swarm", "creature", "Air", 1, 1500, "Plant"),
    (51, "Crosswind Snare", "spell", "Air", 2, None, None),
    (52, "Belfry Squall", "spell", "Air", 4, None, None),
    (53, "Spindle-Wind Duelist", "creature", "Air", 5, 4500, "Wizard"),
    (54, "Twin-Gale Binder", "creature", "Air", 5, 2500, "Wizard"),
    (55, "Iron-Vane Weathercock", "creature", "Air", 6, 5000, "Gargoyle"),
    (56, "Cinder Charger", "creature", "Fire", 2, 3000, "Lizard"),
    (57, "Forge-Breaker Titan", "creature", "Fire", 5, 5500, "Giant"),
    (58, "Pyre-Blade Duelist", "creature", "Fire", 4, 3500, "Hell Guard"),
    (59, "Abyssal Sentinel", "creature", "Water", 6, 5000, "Fish"),
    (60, "Runestone Ram", "creature", "Earth", 2, 2500, "Royal Beast"),
    (61, "Leyline Surge", "spell", "Earth", 2, None, None),
    (62, "Runestone Conduit", "creature", "Earth", 3, 2000, "Elemental"),
    (63, "Terra Reclamation", "spell", "Earth", 4, None, None),
    (64, "Clothesline Phantom", "creature", "Air", 2, 2000, "Spirit"),
    (65, "Diving-Bell Ray", "creature", "Air", 4, 3500, "Beast"),
    (66, "Crypt Gnat", "creature", "Ether", 1, 1000, "Insect"),
    (67, "Grave Hound", "creature", "Ether", 2, 2500, "Beast"),
    (68, "Grave Dredge", "spell", "Ether", 2, None, None),
    (69, "Ash-Cowl Stalker", "creature", "Ether", 3, 2500, "Spirit"),
    (70, "Reliquary Gargoyle", "creature", "Ether", 6, 5000, "Gargoyle"),
    (71, "Sonar Seeker", "creature", "Water", 2, 1500, "Fish"),
    (72, "Tidegrid Archivist", "creature", "Water", 3, 1500, "Wizard"),
    (73, "Archive Uplink", "spell", "Water", 5, None, None),
    (74, "Pelagic Arbiter", "creature", "Water", 7, 5500, "Elemental"),
    (75, "Overgrowth Call", "spell", "Earth", 3, None, None),
    (76, "Canopy Bastion", "creature", "Earth", 4, 3000, "Giant"),
    (77, "Tectonic Verdict", "spell", "Earth", 6, None, None),
    (78, "Hollow Whisper", "spell", "Ether", 3, None, None),
    (79, "Blight-Fang Stalker", "creature", "Ether", 4, 2500, "Beast"),
    (80, "Dread-Wing Drake", "creature", "Ether", 5, 4500, "Dragon"),
    (81, "Ember Node", "creature", "Fire", 1, 1000, "Elemental"),
    (82, "Slag-Coil Runner", "creature", "Fire", 3, 2500, "Hell Guard"),
    (83, "Arc-Furnace Relay", "creature", "Fire", 4, 3000, "Elemental"),
    (84, "Ignis Core Sovereign", "creature", "Fire", 7, 6500, "Dragon"),
    (85, "Pulse Skimmer", "creature", "Water", 1, 1000, "Fish"),
    (86, "Cryo-Lens Node", "creature", "Water", 3, 2000, "Alien"),
    (87, "Hydro-Glyph Savant", "creature", "Water", 4, 2500, "Wizard"),
    (88, "Synapse Relay", "creature", "Water", 5, 3000, "Elemental"),
    (89, "Moss-Core Drone", "creature", "Earth", 1, 1000, "Elemental"),
    (90, "Tectonic Node", "creature", "Earth", 3, 2500, "Giant"),
    (91, "Monolith Relay", "creature", "Earth", 4, 2000, "Elemental"),
    (92, "Apex Vault Titan", "creature", "Earth", 8, 7500, "Giant"),
    (93, "Thimble-Gale Moth", "creature", "Air", 1, 1000, "Insect"),
    (94, "Brass-Chime Starling", "creature", "Air", 3, 2000, "Bird"),
    (95, "Gale-Spur Artificer", "creature", "Air", 4, 2500, "Wizard"),
    (96, "Stormwake Albatross", "creature", "Air", 8, 6500, "Bird"),
    (97, "Ossuary Wisp", "creature", "Ether", 1, 1000, "Spirit"),
    (98, "Flesh-Weaver Acolyte", "creature", "Ether", 2, 1500, "Wizard"),
    (99, "Coven Hex-Relay", "creature", "Ether", 4, 2500, "Witch"),
    (100, "Abyssal Necrolord", "creature", "Ether", 8, 6500, "Wizard"),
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

    assert len(set(slugs.values())) == 100
    assert slugs["Zrul"] == "fire_zrul"
    assert slugs["Murriephan, The Puny"] == "earth_murriephan_the_puny"
    assert slugs["Siorvys, Forest Aegis"] == "earth_siorvys_forest_aegis"


def test_abilities():
    expected = {
        "Flux": {Ability.REBOUND},
        "Decadence of Life": {Ability.SAFEGUARD_ACTIVE},
        "Jugguro, The Protector": {Ability.DEFENDER, Ability.WARDEN},
        "Siorvys, Forest Aegis": {Ability.DEFENDER, Ability.DOUBLE_BREAKER},
        "Araneidae": {Ability.BANE},
        "Rockoz": {Ability.DOUBLE_BREAKER},
        "Eliondrox": {Ability.CRUSH, Ability.DOUBLE_BREAKER},
        "Hulor": {Ability.DEFENDER, Ability.CANNOT_ATTACK},
        "Zrul": {Ability.RUSH},
        "Glynrid": {Ability.DEFENDER},
        "Orkallion": {Ability.UNBLOCKABLE},
        "Flare Trap": {Ability.SAFEGUARD_ACTIVE},
        "Overclock Drake": {Ability.RUSH, Ability.CRUSH},
        "Magma Stalker": {Ability.HUNTER},
        "Aegis Drifter": {Ability.DEFENDER},
        "Spiral Surge": {Ability.SAFEGUARD_ACTIVE},
        "Leviathan Nexus": {Ability.DOUBLE_BREAKER, Ability.UNBLOCKABLE},
        "Bastion Cub": {Ability.DEFENDER, Ability.CANNOT_ATTACK},
        "Aegis-Plate Rhino": {Ability.DEFENDER},
        "Goliath Breaker": {Ability.DOUBLE_BREAKER},
        "Galewing Drake": {Ability.HUNTER},
        "Grave Snare": {Ability.SAFEGUARD_ACTIVE},
        "Overdrive Pulse": {Ability.SAFEGUARD_ACTIVE},
        "Crosswind Snare": {Ability.SAFEGUARD_ACTIVE},
        "Belfry Squall": {Ability.SAFEGUARD_ACTIVE},
        "Spindle-Wind Duelist": {Ability.REBOUND},
        "Twin-Gale Binder": {Ability.SAFEGUARD_ACTIVE},
        "Cinder Charger": {Ability.RECKLESS},
        "Forge-Breaker Titan": {Ability.RECKLESS},
        "Abyssal Sentinel": {Ability.DEFENDER},
        "Leyline Surge": {Ability.SAFEGUARD_ACTIVE},
        "Clothesline Phantom": {Ability.DEFENDER},
        "Diving-Bell Ray": {Ability.DEFENDER},
        "Ash-Cowl Stalker": {Ability.RECKLESS},
        "Reliquary Gargoyle": {Ability.DEFENDER},
        "Sonar Seeker": {Ability.SAFEGUARD_ACTIVE},
        "Pelagic Arbiter": {Ability.DOUBLE_BREAKER},
        "Hollow Whisper": {Ability.SAFEGUARD_ACTIVE},
        "Blight-Fang Stalker": {Ability.HUNTER},
        "Ember Node": {Ability.CIRCUIT},
        "Slag-Coil Runner": {Ability.CIRCUIT},
        "Arc-Furnace Relay": {Ability.CIRCUIT},
        "Pulse Skimmer": {Ability.CIRCUIT},
        "Cryo-Lens Node": {Ability.CIRCUIT},
        "Synapse Relay": {Ability.CIRCUIT},
        "Moss-Core Drone": {Ability.CIRCUIT},
        "Tectonic Node": {Ability.CIRCUIT},
        "Monolith Relay": {Ability.CIRCUIT},
        "Thimble-Gale Moth": {Ability.CIRCUIT},
        "Brass-Chime Starling": {Ability.CIRCUIT},
        "Gale-Spur Artificer": {Ability.CIRCUIT},
        "Ossuary Wisp": {Ability.CIRCUIT},
        "Flesh-Weaver Acolyte": {Ability.CIRCUIT},
        "Coven Hex-Relay": {Ability.CIRCUIT},
        "Ignis Core Sovereign": {Ability.DOUBLE_BREAKER},
        "Apex Vault Titan": {Ability.DOUBLE_BREAKER},
        "Stormwake Albatross": {Ability.DOUBLE_BREAKER},
        "Abyssal Necrolord": {Ability.DOUBLE_BREAKER},
    }

    assert {card.name: set(card.abilities) for card in CARDS.values() if card.abilities} == expected


def test_bloodthirst():
    expected = {"Qroax": 1000, "Spark Skitterer": 500}

    assert {card.name: card.bloodthirst for card in CARDS.values() if card.bloodthirst} == expected


def test_fortify_and_guardbreaker():
    fortify = {"Siorvys, Forest Aegis": 1500, "Aegis Drifter": 1500, "Bastion Cub": 500, "Aegis-Plate Rhino": 1500}
    fortify["Abyssal Sentinel"] = 1000

    assert {card.name: card.fortify for card in CARDS.values() if card.fortify} == fortify
    guardbreaker = {"Goliath Breaker": 3000, "Ironbark Crusher": 2000, "Iron-Vane Weathercock": 3000}
    guardbreaker["Forge-Breaker Titan"] = 3000
    guardbreaker["Apex Vault Titan"] = 4000
    assert {card.name: card.guardbreaker for card in CARDS.values() if card.guardbreaker} == guardbreaker


def relay(**given):
    return [Aura(circuit_only=True, **given)]


def lord(element):
    return [Aura(power=1000, element=element, others_only=True)]


AURAS = {
    "Arc-Furnace Relay": relay(bloodthirst=1500),
    "Ignis Core Sovereign": lord(Element.FIRE),
    "Hydro-Glyph Savant": [Aura(cost=-1)],
    "Synapse Relay": relay(abilities=frozenset({Ability.UNBLOCKABLE})),
    "Monolith Relay": relay(abilities=frozenset({Ability.DEFENDER}), power=1000),
    "Apex Vault Titan": lord(Element.EARTH),
    "Gale-Spur Artificer": relay(abilities=frozenset({Ability.RUSH})),
    "Stormwake Albatross": lord(Element.AIR),
    "Coven Hex-Relay": relay(abilities=frozenset({Ability.BANE})),
    "Abyssal Necrolord": lord(Element.ETHER),
}


def test_auras():
    assert {card.name: list(card.auras) for card in CARDS.values() if card.auras} == AURAS


def destroy(trigger, side, count, max_power=None, others_only=False):
    return Effect(
        trigger, Action.DESTROY, count=count, side=side, zone=Zone.BATTLE,
        card_type=CardType.CREATURE, max_power=max_power, others_only=others_only,
    )


def move(side, zone, destination, count, creatures_only, trigger=Trigger.PLAY, **selection):
    return Effect(
        trigger, Action.MOVE, count=count, side=side, zone=zone,
        destination=destination, card_type=CardType.CREATURE if creatures_only else None, **selection,
    )


def engage(count):
    return Effect(
        Trigger.PLAY, Action.ENGAGE, count=count, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE
    )


def from_deck(destination, count, trigger=Trigger.PLAY):
    return Effect(trigger, Action.MOVE, count=count, side=Side.OWN, zone=Zone.DECK, destination=destination)


def search(count, card_type=None, one_of_each=False):
    return Effect(
        Trigger.PLAY, Action.SEARCH, count=count, side=Side.OWN, zone=Zone.DECK, card_type=card_type,
        one_of_each=one_of_each,
    )


def discard(trigger=Trigger.PLAY):
    return Effect(
        trigger, Action.MOVE, count=1, side=Side.OPPONENT, zone=Zone.HAND, destination=Zone.GRAVEYARD, at_random=True
    )


LOOK_TWO = Effect(Trigger.PLAY, Action.LOOK, count=2, side=Side.BOTH, zone=Zone.SAFEGUARDS)
DRAW_ONE = Effect(Trigger.PLAY, Action.DRAW, count=1)
DRAW_TWO = Effect(Trigger.PLAY, Action.DRAW, count=2)

EFFECTS = {
    "Baraq": [
        destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=3000),
        destroy(Trigger.ATTACK, Side.OPPONENT, 1, max_power=3000),
    ],
    "Cataclysm": [
        move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True),
        move(Side.OPPONENT, Zone.MANA, Zone.HAND, 1, creatures_only=False),
        destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=3000),
    ],
    "Cyclonius": [move(Side.OPPONENT, Zone.MANA, Zone.HAND, 1, creatures_only=False)],
    "Volta": [
        Effect(
            Trigger.ATTACK,
            Action.ENGAGE,
            count=None,
            side=Side.OPPONENT,
            zone=Zone.BATTLE,
            card_type=CardType.CREATURE,
            max_power=2500,
        )
    ],
    "Decadence of Life": [move(Side.OPPONENT, Zone.BATTLE, Zone.MANA, 1, creatures_only=True)],
    "Murriephan, The Puny": [move(Side.OWN, Zone.MANA, Zone.HAND, 1, creatures_only=False)],
    "Terrane": [
        Effect(
            Trigger.PLAY,
            Action.GRANT_MANA_ON_DESTROY,
            count=None,
            side=Side.OWN,
            zone=Zone.BATTLE,
            card_type=CardType.CREATURE,
        )
    ],
    "Black Plague": [destroy(Trigger.PLAY, Side.OPPONENT, 1)],
    "Ejzif": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True, max_cost=3)],
    "Lydia Von Stein": [move(Side.OWN, Zone.GRAVEYARD, Zone.HAND, 2, creatures_only=True)],
    "Rockoz": [
        move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True, trigger=Trigger.DESTROYED, max_cost=5)
    ],
    "Elemental Burn": [destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=5000)],
    "Gulgurd": [destroy(Trigger.PLAY, Side.BOTH, None, max_power=3000, others_only=True)],
    "Glynrid": [move(Side.OWN, Zone.BATTLE, Zone.HAND, 1, creatures_only=True), DRAW_ONE],
    "Jollish": [DRAW_ONE],
    "June": [move(Side.BOTH, Zone.BATTLE, Zone.HAND, None, creatures_only=True, max_power=3000, others_only=True)],
    "Tsunami": [move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, None, creatures_only=True)],
    "Flare Trap": [destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=3000)],
    "Meltdown Barrage": [destroy(Trigger.PLAY, Side.OPPONENT, 2, max_power=3000)],
    "Breach Ignition": [
        destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=4000),
        move(Side.OPPONENT, Zone.SAFEGUARDS, Zone.GRAVEYARD, 1, creatures_only=False),
    ],
    "Deep Scan": [DRAW_TWO],
    "Spiral Surge": [move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True)],
    "Leviathan Nexus": [DRAW_TWO],
    "Updraft Snatch": [move(Side.OPPONENT, Zone.MANA, Zone.HAND, 1, creatures_only=False), DRAW_ONE],
    "Trade-Wind Toll": [move(Side.OPPONENT, Zone.MANA, Zone.HAND, 2, creatures_only=False)],
    "Bone-Weaver Matron": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True, max_cost=4)],
    "Grave Snare": [destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=4000)],
    "Soul Reclamation": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True)],
    "Overdrive Pulse": [
        Effect(
            Trigger.PLAY, Action.MODIFY_POWER, count=None, side=Side.OWN, zone=Zone.BATTLE,
            card_type=CardType.CREATURE, amount=1500,
        )
    ],
    "Cryo-Veil": [
        Effect(
            Trigger.PLAY, Action.PREVENT_BLOCKING, count=1, side=Side.OPPONENT, zone=Zone.BATTLE,
            card_type=CardType.CREATURE,
        ),
        DRAW_ONE,
    ],
    "Current Weaver": [Effect(Trigger.ATTACK, Action.DRAW, count=1, condition=Condition.SPELL_PLAYED)],
    "Ironbark Crusher": [
        Effect(
            Trigger.ATTACK, Action.MODIFY_POWER, count=1, itself=True, amount=2000,
            condition=Condition.MANA, minimum_mana=6,
        )
    ],
    "Thistledown Swarm": [
        Effect(
            Trigger.ATTACK, Action.MODIFY_POWER, count=1, itself=True, amount=1500,
            condition=Condition.ENEMY_ENGAGED,
        )
    ],
    "Crosswind Snare": [engage(2)],
    "Belfry Squall": [
        Effect(
            Trigger.PLAY, Action.ENGAGE, count=None, side=Side.OPPONENT, zone=Zone.BATTLE,
            card_type=CardType.CREATURE, max_power=4000,
        ),
        Effect(
            Trigger.PLAY, Action.READY, count=None, side=Side.OWN, zone=Zone.BATTLE, card_type=CardType.CREATURE
        ),
    ],
    "Spindle-Wind Duelist": [engage(1)],
    "Twin-Gale Binder": [engage(2)],
    "Iron-Vane Weathercock": [
        Effect(
            Trigger.ATTACK, Action.READY, count=1, side=Side.OWN, zone=Zone.BATTLE,
            card_type=CardType.CREATURE, lower_power=True,
        )
    ],
    "Pyre-Blade Duelist": [Effect(Trigger.WINS_BATTLE, Action.READY, count=1, itself=True)],
    "Abyssal Sentinel": [Effect(Trigger.WINS_BATTLE, Action.DRAW, count=1)],
    "Runestone Ram": [from_deck(Zone.MANA, 1, Trigger.WINS_BATTLE)],
    "Leyline Surge": [from_deck(Zone.MANA, 1)],
    "Runestone Conduit": [from_deck(Zone.MANA, 1)],
    "Terra Reclamation": [
        move(Side.OWN, Zone.MANA, Zone.HAND, 2, creatures_only=False),
        from_deck(Zone.MANA, 2),
    ],
    "Clothesline Phantom": [
        move(
            Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True, trigger=Trigger.DESTROYED,
            state=State.ENGAGED,
        )
    ],
    "Diving-Bell Ray": [
        move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True, trigger=Trigger.WINS_BATTLE)
    ],
    "Crypt Gnat": [from_deck(Zone.GRAVEYARD, 2, Trigger.DESTROYED)],
    "Grave Hound": [from_deck(Zone.GRAVEYARD, 2)],
    "Grave Dredge": [
        from_deck(Zone.GRAVEYARD, 3),
        move(Side.OWN, Zone.GRAVEYARD, Zone.HAND, 1, creatures_only=True),
    ],
    "Ash-Cowl Stalker": [
        Effect(
            Trigger.DESTROYED, Action.DESTROY, count=1, side=Side.OPPONENT, zone=Zone.BATTLE,
            card_type=CardType.CREATURE, max_power=3000, state=State.ENGAGED,
        )
    ],
    "Reliquary Gargoyle": [destroy(Trigger.DESTROYED, Side.OPPONENT, 1)],
    "Sonar Seeker": [LOOK_TWO],
    "Tidegrid Archivist": [search(1, CardType.SPELL)],
    "Archive Uplink": [search(2, one_of_each=True)],
    "Pelagic Arbiter": [LOOK_TWO, move(Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True)],
    "Overgrowth Call": [search(1, CardType.CREATURE)],
    "Canopy Bastion": [from_deck(Zone.SAFEGUARDS, 1)],
    "Tectonic Verdict": [
        move(Side.OPPONENT, Zone.BATTLE, Zone.MANA, 1, creatures_only=True),
        from_deck(Zone.MANA, 1),
        from_deck(Zone.SAFEGUARDS, 1),
    ],
    "Hollow Whisper": [discard(), from_deck(Zone.GRAVEYARD, 2)],
    "Blight-Fang Stalker": [discard(Trigger.WINS_BATTLE)],
    "Dread-Wing Drake": [discard(Trigger.ATTACK)],
    "Ember Node": [Effect(Trigger.ATTACK, Action.MODIFY_POWER, count=1, itself=True, amount=1500)],
    "Slag-Coil Runner": [destroy(Trigger.PLAY, Side.OPPONENT, 1, max_power=2000)],
    "Pulse Skimmer": [Effect(Trigger.ATTACK, Action.LOOK, count=1, side=Side.BOTH, zone=Zone.SAFEGUARDS)],
    "Cryo-Lens Node": [DRAW_ONE],
    "Moss-Core Drone": [from_deck(Zone.MANA, 1)],
    "Tectonic Node": [from_deck(Zone.SAFEGUARDS, 1, Trigger.DESTROYED)],
    "Thimble-Gale Moth": [
        Effect(Trigger.PLAY, Action.ENGAGE, count=1, side=Side.OPPONENT, zone=Zone.BATTLE,
            card_type=CardType.CREATURE, max_power=3000)
    ],
    "Brass-Chime Starling": [
        move(
            Side.OPPONENT, Zone.BATTLE, Zone.HAND, 1, creatures_only=True, trigger=Trigger.ATTACK,
            state=State.ENGAGED,
        )
    ],
    "Stormwake Albatross": [engage(None)],
    "Ossuary Wisp": [discard(Trigger.DESTROYED)],
    "Flesh-Weaver Acolyte": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True, max_cost=1)],
    "Abyssal Necrolord": [move(Side.OWN, Zone.GRAVEYARD, Zone.BATTLE, 1, creatures_only=True, max_cost=5)],
}


def test_effects():
    assert {card.name: list(card.effects) for card in CARDS.values() if card.effects} == EFFECTS


def test_cards_cannot_be_changed():
    with pytest.raises(AttributeError):
        BY_NAME["Baraq"].power = 9000
    with pytest.raises(TypeError):
        CARDS[1] = BY_NAME["Volta"]


CREATURE = {
    "id": 1,
    "slug": "earth_golem",
    "name": "Golem",
    "type": "creature",
    "element": "Earth",
    "cost": 1,
    "power": 1000,
    "race": "Giant",
    "text": "",
}
SPELL = {"id": 2, "slug": "fire_spark", "name": "Spark", "type": "spell", "element": "Fire", "cost": 1, "text": ""}
MOVE = {"trigger": "play", "action": "move", "count": 1, "side": "own", "zone": "mana", "destination": "hand"}
POWER = {"trigger": "attack", "action": "modify_power", "count": 1, "itself": True, "amount": 1500}


def load_from(tmp_path, *entries):
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(entries))
    return load_cards(path)


def test_optional_fields_have_defaults(tmp_path):
    cards = load_from(tmp_path, CREATURE, SPELL)

    assert cards[1].type is CardType.CREATURE
    assert cards[1].element is Element.EARTH
    assert (cards[1].abilities, cards[1].effects) == (frozenset(), ())
    assert (cards[1].bloodthirst, cards[1].fortify, cards[1].guardbreaker, cards[1].auras) == (0, 0, 0, ())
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
        [CREATURE | {"bloodthirst": -500}],
        [CREATURE | {"effects": [POWER | {"amount": 0}]}],
        [CREATURE | {"effects": [MOVE | {"amount": 1000}]}],
        [CREATURE | {"effects": [POWER | {"side": "own", "zone": "battle"}]}],
        [CREATURE | {"effects": [POWER | {"count": 2}]}],
        [CREATURE | {"auras": [{}]}],
        [CREATURE | {"auras": [{"power": 1000, "cost": -1}]}],
        [CREATURE | {"auras": [{"abilities": ["flying"]}]}],
        [CREATURE | {"auras": [{"power": 1000, "element": "Wood"}]}],
    ],
)
def test_malformed_card_data_is_rejected(tmp_path, entries):
    with pytest.raises((ValueError, TypeError)):
        load_from(tmp_path, *entries)


def test_well_formed_effect_is_accepted(tmp_path):
    cards = load_from(tmp_path, CREATURE | {"effects": [MOVE]})

    assert cards[1].effects == (move(Side.OWN, Zone.MANA, Zone.HAND, 1, creatures_only=False),)


def test_auras_and_keywords_with_amounts_are_read(tmp_path):
    aura = {"power": 1000, "abilities": ["defender"], "element": "Fire", "circuit_only": True}
    cards = load_from(tmp_path, CREATURE | {"fortify": 1500, "guardbreaker": 3000, "auras": [aura, {"cost": -1}]})

    assert (cards[1].fortify, cards[1].guardbreaker) == (1500, 3000)
    assert cards[1].auras == (
        Aura(power=1000, abilities=frozenset({Ability.DEFENDER}), element=Element.FIRE, circuit_only=True),
        Aura(cost=-1),
    )


def test_effect_on_the_card_itself_is_read(tmp_path):
    cards = load_from(tmp_path, CREATURE | {"effects": [POWER]})

    assert cards[1].effects == (Effect(Trigger.ATTACK, Action.MODIFY_POWER, count=1, itself=True, amount=1500),)


CARD_LIST = re.findall(
    r"^\| `(\w+)` \| ([^|]+) \| (\w+) \| ([^|]+) \| (\d+) / ([^|]+) \| (.+) \|$",
    (Path(__file__).parent.parent / "docs" / "cards.md").read_text(encoding="utf-8"),
    re.MULTILINE,
)


@pytest.mark.parametrize("card", CARDS.values(), ids=lambda card: card.slug)
def test_card_is_printed_as_in_the_card_list(card):
    [row] = [row for row in CARD_LIST if row[0] == card.slug]
    slug, name, element, kind, cost, power, text = (part.strip() for part in row)

    race = f" ({card.race})" if card.race else ""
    printed = card.name, card.element, f"{card.type.title()}{race}", str(card.cost), str(card.power or "—"), card.text
    assert printed == (name, element, kind, cost, power, text)
