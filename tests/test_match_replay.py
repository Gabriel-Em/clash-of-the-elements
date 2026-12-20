"""Matches played again from their seed and commands, and commands that fail inside the engine."""

import random

import pytest
from table import CARDS, ME, OPPONENT, PLENTY_OF_MANA
from test_random_matches import random_command, random_deck

from clash.rules import IllegalMove, view_for
from clash.rules.position import parse_position
from clash.rules.replay import Command, CommandFailed, RecordedMatch, replay


def play_recorded(seed, commands=10_000):
    rng = random.Random(seed)
    recorded = RecordedMatch((random_deck(rng), random_deck(rng)), CARDS, seed=rng.getrandbits(64))
    while not recorded.match.result and len(recorded.commands) < commands:
        command, arguments = random_command(recorded.match, rng, attack_rate=0.9)
        recorded.run(command.__name__, *arguments)
    return recorded


def views(match):
    return view_for(match, ME), view_for(match, OPPONENT)


@pytest.mark.parametrize("seed", range(10))
def test_match_played_again_from_its_seed_and_commands_ends_the_same(seed):
    recorded = play_recorded(seed)

    again = replay(recorded.decks, CARDS, recorded.seed, recorded.first_player, recorded.commands)

    assert views(again) == views(recorded.match)
    assert again.result == recorded.match.result


def test_match_can_be_rebuilt_at_any_point():
    recorded = play_recorded(3, commands=40)

    halfway = replay(recorded.decks, CARDS, recorded.seed, None, recorded.commands[:20])

    assert views(halfway) == views(play_recorded(3, commands=20).match)
    assert views(halfway) != views(recorded.match)


def test_refused_command_is_not_recorded():
    recorded = play_recorded(1, commands=5)
    waiting = 1 - recorded.match.active_player

    with pytest.raises(IllegalMove):
        recorded.run("next_phase", waiting)

    assert len(recorded.commands) == 5


def test_only_commands_of_a_match_can_be_run():
    recorded = play_recorded(1, commands=0)

    with pytest.raises(ValueError):
        recorded.run("_finish", ME, None, "attack")


JOLLISH_DECKS = ({1: 4, 23: 36}, {1: 4, 23: 36})


def jollish_in_hand(recorded):
    return [card.uid for card in recorded.match.zones[ME]["hand"] if card.card.name == "Jollish"]


def test_command_that_fails_inside_the_engine_leaves_the_match_as_it_was():
    recorded = RecordedMatch(JOLLISH_DECKS, CARDS, seed=7, first_player=ME)
    # playing mana goes on to the summon phase
    recorded.run("play_mana", ME, jollish_in_hand(recorded)[0])
    recorded.run("next_phase", ME)
    before = views(recorded.match)

    def broken(player):
        raise RuntimeError("a bug in the engine")

    # strikes when the next turn begins, after the end of this one has already changed the match
    recorded.match._draw = broken
    with pytest.raises(CommandFailed) as failed:
        recorded.run("end_turn", ME)

    assert isinstance(failed.value.__cause__, RuntimeError)
    assert [command.name for command in recorded.commands] == ["play_mana", "next_phase"]
    assert views(recorded.match) == before
    recorded.run("end_turn", ME)
    assert recorded.match.active_player == OPPONENT


def test_recorded_commands_cant_be_changed_afterwards():
    recorded = RecordedMatch(JOLLISH_DECKS, CARDS, seed=7, first_player=ME)
    first, second = jollish_in_hand(recorded)[:2]
    recorded.run("play_mana", ME, first)
    payment = [first]

    recorded.run("play_card", ME, second, payment)
    payment.append(12345)

    assert recorded.commands[-1] == Command("play_card", ME, (second, (first,)))


def test_match_with_decks_in_a_fixed_order_is_played_again_the_same():
    order = [card.id for card in CARDS.values()] + [23] * 14
    recorded = RecordedMatch((order, order), CARDS, seed=11, first_player=OPPONENT)
    recorded.run("next_phase", OPPONENT)

    again = replay(recorded.decks, CARDS, 11, OPPONENT, recorded.commands)

    assert views(again) == views(recorded.match)
    assert [card.card.id for card in again.zones[ME]["safeguards"]] == order[:5]


def test_command_that_advanced_is_played_again_the_same():
    recorded = RecordedMatch(JOLLISH_DECKS, CARDS, seed=7, first_player=ME)
    first, second = jollish_in_hand(recorded)[:2]
    recorded.run("play_mana", ME, first)
    for player in (ME, OPPONENT):
        recorded.run("next_phase", player)
        if recorded.match.phase.value == "summon":
            recorded.run("next_phase", player)
        recorded.run("end_turn", player)
    assert recorded.match.phase.value == "mana"

    recorded.run("play_card", ME, second, [first], True)

    again = replay(recorded.decks, CARDS, recorded.seed, recorded.first_player, recorded.commands)
    assert again.phase.value == "summon"
    assert views(again) == views(recorded.match)


# matches that start from a position

POSITION = {
    "phase": "summon",
    "players": [
        {"hand": ["Flux", "Zrul"], "mana": PLENTY_OF_MANA, "deck": ["June"]},
        {"safeguards": ["Hulor", "Baraq"]},
    ],
}


def position_match(seed=4):
    return RecordedMatch.from_position(parse_position(POSITION, CARDS), CARDS, seed)


def test_match_from_a_position_is_played_again_the_same():
    recorded = position_match()
    flux, zrul = [card.uid for card in recorded.match.zones[ME]["hand"]]
    mana = [card.uid for card in recorded.match.zones[ME]["mana"]]
    recorded.run("play_card", ME, flux, mana[:2])
    recorded.run("play_card", ME, zrul, mana[6:9])
    recorded.run("next_phase", ME)
    recorded.run("end_turn", ME)

    again = replay((), CARDS, recorded.seed, None, recorded.commands, recorded.position)

    assert views(again) == views(recorded.match)
    assert [card.card.name for card in again.zones[ME]["battle"]] == ["Flux", "Zrul"]


def test_command_that_fails_inside_a_match_from_a_position_leaves_it_as_it_was():
    recorded = position_match()
    flux = recorded.match.zones[ME]["hand"][0].uid
    recorded.run("play_card", ME, flux, [card.uid for card in recorded.match.zones[ME]["mana"][:2]])
    recorded.run("next_phase", ME)
    before = views(recorded.match)

    def broken(player):
        raise RuntimeError("a bug in the engine")

    recorded.match._draw = broken
    with pytest.raises(CommandFailed):
        recorded.run("end_turn", ME)

    # rebuilt from the position and the commands, not from decks
    assert views(recorded.match) == before
    assert [card.card.name for card in recorded.match.zones[ME]["battle"]] == ["Flux"]
