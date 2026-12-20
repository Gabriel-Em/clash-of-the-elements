"""Positions: matches that start in the middle of play, described by card names."""

import random

import pytest

from clash.cards import Zone, load_cards
from clash.rules import Match, Phase, view_for
from clash.rules.position import InvalidPosition, parse_position

CARDS = load_cards()
FILLER = "Qroax"


def names(match, player, zone):
    return [instance.card.name for instance in match.zones[player][zone]]


def build(data, seed=1):
    return Match.from_position(parse_position(data, CARDS), CARDS, random.Random(seed))


# reading


def test_everything_that_is_not_said_is_filled_in():
    position = parse_position({"players": [{}, {}]}, CARDS)

    assert (position.active_player, position.turn, position.phase) == (0, 1, Phase.MANA)
    for side in position.sides:
        assert [len(zone) for zone in (side.hand, side.mana, side.battle, side.graveyard)] == [0, 0, 0, 0]
        # as many as a match starts with, and enough to draw from for a long time
        assert [CARDS[placement.card].name for placement in side.safeguards] == [FILLER] * 5
        assert [CARDS[placement.card].name for placement in side.deck] == [FILLER] * 20


def test_an_empty_deck_and_no_safeguards_can_be_asked_for():
    position = parse_position({"players": [{"deck": [], "safeguards": []}, {}]}, CARDS)

    assert position.sides[0].deck == () and position.sides[0].safeguards == ()
    assert len(position.sides[1].deck) == 20


def test_cards_are_read_by_name_in_the_order_given_with_their_flags():
    position = parse_position(
        {
            "description": "a test",
            "active_player": 1,
            "turn": 7,
            "phase": "attack",
            "players": [
                {},
                {
                    "hand": ["Flux", "June"],
                    "mana": ["Volta", {"card": "Zrul", "engaged": True}],
                    "battle": [{"card": "Qroax", "summoning_sick": True}, {"card": "Hulor", "mana_on_destroy": True}],
                    "deck": ["Baraq", "Flux"],
                },
            ],
        },
        CARDS,
    )

    assert (position.description, position.active_player, position.turn, position.phase) == (
        "a test",
        1,
        7,
        Phase.ATTACK,
    )
    side = position.sides[1]
    assert [CARDS[p.card].name for p in side.hand] == ["Flux", "June"]
    assert [(CARDS[p.card].name, p.engaged) for p in side.mana] == [("Volta", False), ("Zrul", True)]
    assert [(CARDS[p.card].name, p.summoning_sick, p.mana_on_destroy) for p in side.battle] == [
        ("Qroax", True, False),
        ("Hulor", False, True),
    ]
    assert [CARDS[p.card].name for p in side.deck] == ["Baraq", "Flux"]


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ([], "an object"),
        ({}, "players"),
        ({"players": [{}]}, "two players"),
        ({"players": [{}, {}, {}]}, "two players"),
        ({"players": [{}, {}], "colour": 1}, "colour"),
        ({"players": [{}, {}], "phase": "dinner"}, "phase"),
        ({"players": [{}, {}], "active_player": 2}, "active_player"),
        ({"players": [{}, {}], "turn": 0}, "turn"),
        ({"players": [{}, {}], "turn": "1"}, "turn"),
        ({"players": [{"hand": ["Flx"]}, {}]}, "players[0].hand[0]: there is no card called 'Flx'"),
        ({"players": [{}, {"mana": ["Volta", 7]}]}, "players[1].mana[1]"),
        ({"players": [{"table": []}, {}]}, "table"),
        ({"players": [{"hand": "Flux"}, {}]}, "players[0].hand"),
        ({"players": [{"hand": [{"card": "Flux", "engaged": True}]}, {}]}, "engaged"),
        ({"players": [{"mana": [{"card": "Flux", "summoning_sick": True}]}, {}]}, "summoning_sick"),
        ({"players": [{"battle": [{"card": "Flux", "colour": 1}]}, {}]}, "colour"),
        ({"players": [{"battle": [{"card": "Flux", "engaged": "yes"}]}, {}]}, "engaged"),
        ({"players": [{"battle": [{"engaged": True}]}, {}]}, "card"),
        ({"players": [{"battle": ["Cataclysm"]}, {}]}, "players[0].battle[0]: Cataclysm is a spell"),
    ],
)
def test_a_position_that_cannot_be_played_says_where_and_why(data, problem):
    with pytest.raises(InvalidPosition) as error:
        parse_position(data, CARDS)

    assert problem in str(error.value)


def test_a_creature_can_start_with_more_or_less_power_and_unable_to_block():
    match = build(
        {
            "players": [
                {"battle": [{"card": "Zrul", "power_bonus": 1500}, {"card": "Flux", "power_bonus": -2000}, "Hulor"]},
                {"battle": [{"card": "Hulor", "cannot_block": True}]},
            ]
        }
    )

    mine = match.zones[0][Zone.BATTLE]
    assert [match.power(creature) for creature in mine] == [4500, 2000, 3000]
    assert [creature.modifiers[0].power if creature.modifiers else 0 for creature in mine] == [1500, -2000, 0]
    assert view_for(match, 0).states[-1].cannot_block and view_for(match, 1).states[0].cannot_block
    assert not view_for(match, 0).states[0].cannot_block


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        ({"card": "Flux", "power_bonus": 1.5}, "power_bonus"),
        ({"card": "Flux", "power_bonus": True}, "power_bonus"),
        ({"card": "Flux", "cannot_block": 1}, "cannot_block"),
    ],
)
def test_power_and_blocking_must_be_given_as_numbers_and_as_true_or_false(entry, problem):
    with pytest.raises(InvalidPosition) as error:
        parse_position({"players": [{"battle": [entry]}, {}]}, CARDS)

    assert problem in str(error.value)


def test_power_and_blocking_only_belong_to_creatures_of_the_battle_zone():
    for entry in ({"card": "Flux", "power_bonus": 500}, {"card": "Flux", "cannot_block": True}):
        with pytest.raises(InvalidPosition, match="only for cards of the battle zone"):
            parse_position({"players": [{"hand": [entry]}, {}]}, CARDS)


# building a match


def test_the_match_starts_as_described():
    match = build(
        {
            "active_player": 1,
            "turn": 4,
            "phase": "summon",
            "players": [
                {"safeguards": ["Flux", "June"], "graveyard": ["Zrul"], "deck": ["Volta"]},
                {
                    "hand": ["Baraq"],
                    "mana": [{"card": "Volta", "engaged": True}, "Volta"],
                    "battle": [{"card": "Qroax", "summoning_sick": True}],
                },
            ],
        }
    )

    assert (match.active_player, match.turn, match.phase) == (1, 4, Phase.SUMMON)
    assert names(match, 0, Zone.SAFEGUARDS) == ["Flux", "June"]
    assert [instance.safeguard_number for instance in match.zones[0][Zone.SAFEGUARDS]] == [1, 2]
    assert names(match, 0, Zone.GRAVEYARD) == ["Zrul"] and names(match, 0, Zone.DECK) == ["Volta"]
    assert names(match, 1, Zone.HAND) == ["Baraq"] and names(match, 1, Zone.MANA) == ["Volta", "Volta"]
    assert [instance.engaged for instance in match.zones[1][Zone.MANA]] == [True, False]
    [creature] = match.zones[1][Zone.BATTLE]
    assert (creature.summoning_sick, creature.owner, creature.zone) == (True, 1, Zone.BATTLE)


def test_every_card_has_a_number_of_its_own_and_both_players_can_see_the_match():
    match = build({"players": [{"hand": ["Flux"] * 3, "mana": ["Volta"] * 3}, {"hand": ["Flux"] * 3}]})

    uids = [instance.uid for side in match.zones for zone in side.values() for instance in zone]

    assert len(uids) == len(set(uids)) == 2 * (5 + 20) + 3 + 3 + 3
    assert [view_for(match, player).player for player in (0, 1)] == [0, 1]
    assert view_for(match, 0).own.hand_count == 3 and view_for(match, 1).opponent.hand_count == 3


def test_the_match_can_be_played_on_from_the_position():
    match = build(
        {
            "phase": "summon",
            "players": [{"hand": ["Flux"], "mana": ["Volta", "Volta"], "deck": ["Zrul"]}, {"safeguards": ["June"]}],
        }
    )
    [flux] = match.zones[0][Zone.HAND]
    mana = [instance.uid for instance in match.zones[0][Zone.MANA]]

    match.play_card(0, flux.uid, mana)
    match.next_phase(0)
    match.end_turn(0)

    assert names(match, 0, Zone.BATTLE) == ["Flux"]
    # the other player drew the top of a filler deck, and it is their turn
    assert match.active_player == 1 and len(match.zones[1][Zone.HAND]) == 1
    assert names(match, 1, Zone.HAND) == [FILLER]


def test_the_same_seed_makes_the_same_match():
    data = {"players": [{"hand": ["Flux", "June"]}, {}]}

    first, second = build(data, seed=5), build(data, seed=5)

    assert view_for(first, 0) == view_for(second, 0)
    assert view_for(first, 0) != view_for(build(data, seed=6), 0)
