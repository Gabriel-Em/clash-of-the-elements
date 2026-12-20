import json
import random
from dataclasses import asdict

import pytest
from table import CARDS, ME, OPPONENT, Table, card, engaged
from test_random_matches import card_numbers

from clash.cards import Zone
from clash.client.animation import steps_for
from clash.client.match_events import describe_event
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
    assert (mine.opponent.hand, mine.opponent.hand_count, mine.own.hand_count) == ((), 2, 1)
    assert [card.card for card in theirs.own.hand] == [4, 24]
    assert (theirs.opponent.hand, theirs.opponent.hand_count, theirs.own.hand_count) == ((), 1, 2)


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

    expected = [(Zone.HAND, Zone.BATTLE, 26), (Zone.BATTLE, Zone.HAND, 1), (Zone.BATTLE, Zone.GRAVEYARD, 26)]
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


def test_numbers_of_cards_do_not_reveal_their_places_in_the_deck():
    deck = {card_id: 4 for card_id in range(1, 11)}
    match = Match((deck, deck), CARDS, random.Random(3))

    for zones in match.zones:
        uids = [card.uid for card in zones[Zone.DECK]]
        assert uids != sorted(uids)


def test_numbers_of_cards_differ_from_match_to_match():
    deck = {card_id: 4 for card_id in range(1, 11)}
    first, second = (
        {card.uid for zone in Match((deck, deck), CARDS, random.Random(seed)).zones[ME].values() for card in zone}
        for seed in (3, 4)
    )

    assert not first & second


def test_broken_safeguard_cannot_be_recognized_when_it_is_played_later():
    table = Table(Phase.ATTACK, {"battle": ["Orkallion"]}, {"safeguards": ["Flux"], "hand": []})
    safeguard = table.safeguards(1)[0]
    table.attack_safeguards("Orkallion", 1)

    [broken] = [e.seen_by(ME) for e in table.choose() if isinstance(e, CardMoved)]
    table.match.end_turn(ME)
    events = table.match.play_mana(OPPONENT, table.theirs("Flux", "hand"))
    [played] = [e.seen_by(ME) for e in events if isinstance(e, CardMoved)]

    assert (broken.uid, broken.new_uid) == (safeguard, None)
    assert (played.uid, played.card) == (None, 4)
    assert played.new_uid not in (None, safeguard)


def test_card_returned_to_hand_cannot_be_followed_into_it():
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Baraq"]})
    before = table.theirs("Baraq")

    [returned] = [e for e in table.play("Tsunami") if isinstance(e, CardMoved) and e.owner == OPPONENT]

    after = table.theirs("Baraq", "hand")
    assert after != before
    assert (returned.seen_by(ME).uid, returned.seen_by(ME).new_uid) == (before, None)
    assert (returned.seen_by(OPPONENT).uid, returned.seen_by(OPPONENT).new_uid) == (before, after)


def test_drawn_card_has_a_number_only_for_its_owner():
    table = Table(Phase.ATTACK, theirs={"deck": ["Baraq"]})
    in_deck = table.find(OPPONENT, "Baraq", "deck").uid

    [drawn] = [e for e in table.match.end_turn(ME) if isinstance(e, CardMoved)]

    in_hand = table.theirs("Baraq", "hand")
    assert in_hand != in_deck
    assert (drawn.seen_by(ME).uid, drawn.seen_by(ME).new_uid) == (None, None)
    assert (drawn.seen_by(OPPONENT).uid, drawn.seen_by(OPPONENT).new_uid) == (None, in_hand)


def test_card_keeps_its_number_between_public_zones():
    table = Table(mine={"hand": ["Black Plague"]}, theirs={"battle": ["Baraq"]})
    before = table.theirs("Baraq")
    table.play("Black Plague")

    [destroyed] = [e for e in table.choose(before) if isinstance(e, CardMoved) and e.owner == OPPONENT]

    for player in (ME, OPPONENT):
        assert (destroyed.seen_by(player).uid, destroyed.seen_by(player).new_uid) == (before, before)


def test_views_and_events_can_be_written_as_json():
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Volta"]})
    events = table.attack_safeguards("Baraq", 1)

    assert events
    for value in [view_for(table.match, ME), *events]:
        json.dumps(asdict(value))


# the card whose effect it is can have left for a hand by the time the effect acts

RETURNS = {
    "trigger": "play",
    "action": "move",
    "count": 1,
    "itself": True,
    "destination": "hand",
}
THEN_DESTROYS = {"trigger": "play", "action": "destroy", "count": 1, "side": "opponent", "zone": "battle"}


@pytest.mark.parametrize("victims", [["Flux", "Zrul"], ["Flux"]], ids=["a choice to make", "one to destroy"])
def test_number_of_a_card_that_went_to_a_hand_is_not_sent_to_the_opponent(victims):
    hermit = card("Hermit", effects=[RETURNS, THEN_DESTROYS])
    table = Table(mine={"hand": [hermit]}, theirs={"battle": victims})

    events = table.play("Hermit")
    known = {**CARDS, hermit.id: hermit}
    in_hand = table.mine("Hermit", "hand")
    events += table.choose(table.theirs("Flux"))

    assert table.names(OPPONENT, "graveyard") == ["Flux"]
    for event in events:
        seen = event.seen_by(OPPONENT)
        assert in_hand not in card_numbers(seen), seen
        before = view_for(table.match, OPPONENT)
        # what the opponent's game does with it
        describe_event(seen, before, known)
        steps_for(before, (seen,), known)
