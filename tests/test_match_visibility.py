import json
import random
from dataclasses import asdict

import pytest
from table import CARDS, ME, OPPONENT, Table, engaged

from clash.cards import Zone
from clash.rules import CardMoved, DecisionKind, DecisionNeeded, Match, Phase, view_for


def moves(events, player):
    return [
        (e.source, e.destination, e.card)
        for e in (event.seen_by(player) for event in events)
        if isinstance(e, CardMoved)
    ]


def test_player_sees_their_own_hand_but_not_the_opponents():
    table = Table(mine={"hand": ["Baraq"]}, theirs={"hand": ["Flux", "June"]})

    mine, theirs = view_for(table.match, ME), view_for(table.match, OPPONENT)

    assert [card.card for card in mine.own.hand] == [1]
    assert [card.card for card in mine.opponent.hand] == [None, None]
    assert [card.card for card in theirs.own.hand] == [4, 24]
    assert [card.card for card in theirs.opponent.hand] == [None]


def test_nobody_sees_safeguards_and_decks():
    table = Table()

    for player in (ME, OPPONENT):
        view = view_for(table.match, player)
        for side in (view.own, view.opponent):
            assert [(card.card, card.safeguard_number) for card in side.safeguards] == [(None, n) for n in range(1, 6)]
            assert side.deck_count == 5


def test_both_players_see_public_zones_and_card_states():
    table = Table(
        mine={"battle": [engaged("Flux")], "mana": ["June"], "graveyard": ["Volta"]}, theirs={"battle": ["Baraq"]}
    )
    for player, side in ((ME, "own"), (OPPONENT, "opponent")):
        zones = getattr(view_for(table.match, player), side)
        assert [(card.card, card.engaged) for card in zones.battle] == [(4, True)]
        assert [card.card for card in zones.mana] == [24]
        assert [card.card for card in zones.graveyard] == [5]


def test_view_shows_turn_and_result_from_each_side():
    table = Table(Phase.ATTACK)
    mine, theirs = view_for(table.match, ME), view_for(table.match, OPPONENT)
    assert (mine.active_player, mine.player, mine.phase) == (ME, ME, Phase.ATTACK)
    assert (theirs.active_player, theirs.player) == (ME, OPPONENT)
    assert mine.actions.end_turn and not theirs.actions.end_turn

    table.match.surrender(ME)

    assert view_for(table.match, ME).result.winner == OPPONENT


def test_only_the_owner_sees_a_drawn_card():
    table = Table(Phase.ATTACK, theirs={"deck": ["Baraq"]})

    events = table.match.end_turn(ME)

    assert moves(events, OPPONENT) == [(Zone.DECK, Zone.HAND, 1)]
    assert moves(events, ME) == [(Zone.DECK, Zone.HAND, None)]


def test_both_players_see_a_card_returning_from_a_public_zone():
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Baraq"]})

    events = table.play("Tsunami")

    expected = [(Zone.HAND, Zone.BATTLE, 26), (Zone.BATTLE, Zone.HAND, 1)]
    assert moves(events, ME) == moves(events, OPPONENT) == expected


@pytest.mark.parametrize("card", ["Decadence of Life", "Flux"])
def test_attacker_cannot_tell_what_a_safeguard_was_when_it_goes_to_hand(card):
    table = Table(Phase.ATTACK, {"battle": ["Orkallion"]}, {"safeguards": [card]})

    asked = table.attack_safeguards("Orkallion", 1)
    seen = [event.seen_by(ME) for event in asked if isinstance(event, DecisionNeeded)]
    answered = table.choose()

    assert len(seen) == 1
    decision = seen[0].decision
    assert (decision.kind, decision.player) == (DecisionKind.REVEAL_SAFEGUARD, OPPONENT)
    assert (decision.options, decision.maximum, decision.revealed_card) == ((), 0, None)
    assert moves(answered, ME) == [(Zone.SAFEGUARDS, Zone.HAND, None)]


def test_attacker_sees_a_safeguard_that_is_played():
    table = Table(Phase.ATTACK, {"battle": ["Orkallion"]}, {"safeguards": ["Decadence of Life"]})
    table.attack_safeguards("Orkallion", 1)

    events = table.choose(*table.match.decision.options)

    assert moves(events, ME) == [(Zone.SAFEGUARDS, Zone.BATTLE, 6)]


def test_view_contains_the_pending_choice_so_that_a_player_can_rejoin():
    table = Table(mine={"hand": ["Black Plague"]}, theirs={"battle": ["Flux"]})
    table.play("Black Plague")

    mine, theirs = view_for(table.match, ME), view_for(table.match, OPPONENT)

    assert mine.decision == table.match.decision
    assert (mine.decision.options, mine.decision.minimum, mine.decision.maximum) == ((table.theirs("Flux"),), 1, 1)
    assert (theirs.decision.player, theirs.decision.options) == (ME, ())


def test_numbers_of_cards_do_not_reveal_the_shuffled_deck():
    deck = {card_id: 4 for card_id in range(1, 11)}
    match = Match((deck, deck), CARDS, random.Random(3))
    by_uid = sorted((c.uid, c.card.id) for zone in match.zones[ME].values() for c in zone)

    card_ids = [card_id for _, card_id in by_uid]
    assert card_ids != sorted(card_ids)


def test_views_and_events_can_be_written_as_json():
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Volta"]})
    events = table.attack_safeguards("Baraq", 1)

    assert events
    for value in [view_for(table.match, ME), *events]:
        json.dumps(asdict(value))
