"""The positions in `tools/positions`, which are for trying cards out."""

import random
from pathlib import Path

import pytest
from table import CARDS
from test_random_matches import random_command

from clash.rules import IllegalMove, Match, view_for
from clash.rules.position import load_position

FOLDER = Path(__file__).parent.parent / "tools" / "positions"
FILES = sorted(FOLDER.glob("*.json"))
COMMANDS = 400


def test_there_are_positions():
    assert FILES


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
def test_position_can_be_read_and_says_what_it_is_for(path):
    assert load_position(path, CARDS).description


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.stem)
@pytest.mark.parametrize("seed", range(3))
def test_position_can_be_played_by_random_commands_without_breaking_a_rule(path, seed):
    rng = random.Random(seed)
    match = Match.from_position(load_position(path, CARDS), CARDS, rng)
    cards = sum(len(zone) for side in match.zones for zone in side.values())

    for _ in range(COMMANDS):
        if match.result:
            break
        command, arguments = random_command(match, rng, attack_rate=0.9)
        try:
            command(*arguments)
        except IllegalMove as refused:
            raise AssertionError(f"{command.__name__}{arguments} was offered and refused: {refused}") from refused
        uids = [card.uid for side in match.zones for zone in side.values() for card in zone]
        assert len(uids) == len(set(uids)) == cards
        for player in (0, 1):
            view_for(match, player)
            assert all(card.zone is zone for zone, cards_ in match.zones[player].items() for card in cards_)


def test_positions_are_not_part_of_what_the_players_get():
    package = Path(__file__).parent.parent / "clash"

    assert package not in FOLDER.parents
    assert not list(package.rglob("positions"))
