from collections import Counter

import pytest

from clash.cards import Ability, load_cards
from clash.cards.decks import (
    DEALT_AS_SAFEGUARDS,
    DECK_SIZE,
    InvalidDeck,
    in_order,
    is_playable,
    load_premade_decks,
    load_testing_decks,
    validate_deck,
    validate_deck_name,
)
from clash.rules.match import STARTING_SAFEGUARDS

CARDS = load_cards()
FULL_DECK = {card_id: 4 for card_id in range(1, 11)}


@pytest.mark.parametrize(
    "deck", [{}, {1: 1}, {26: 4}, FULL_DECK], ids=["empty", "one card", "four copies", "forty cards"]
)
def test_deck_within_the_limits_is_valid(deck):
    validate_deck(deck, CARDS)


@pytest.mark.parametrize(
    "deck",
    [
        {1: 5},
        {1: 0},
        {1: -1},
        {1: 1.0},
        {1: True},
        {1: "2"},
        {0: 1},
        {101: 1},
        {"1": 1},
        {True: 1},
        FULL_DECK | {11: 1},
    ],
)
def test_deck_outside_the_limits_is_rejected(deck):
    with pytest.raises(InvalidDeck):
        validate_deck(deck, CARDS)


def test_only_a_deck_of_exactly_forty_cards_is_playable():
    assert is_playable(FULL_DECK)
    assert not is_playable(FULL_DECK | {10: 3})
    assert not is_playable({})


@pytest.mark.parametrize("name", ["a", "Deck 1", "fifteen letters", "ends in space "])
def test_deck_name_is_accepted(name):
    validate_deck_name(name)


@pytest.mark.parametrize("name", ["", " ", " Deck", "sixteen letters!", "sixteen letterss", "a_b", "é", "a\n", None, 5])
def test_deck_name_is_rejected(name):
    with pytest.raises(InvalidDeck):
        validate_deck_name(name)


def test_premade_decks_are_playable():
    decks = load_premade_decks(CARDS)

    assert list(decks) == ["Blitz", "Fire and Water", "Fortress"]
    for name, deck in decks.items():
        validate_deck_name(name)
        validate_deck(deck, CARDS)
        assert is_playable(deck), name


@pytest.mark.parametrize(("name", "elements"), [("Blitz", 2), ("Fire and Water", 2), ("Fortress", 3)])
def test_premade_decks_have_enough_mana_of_every_element_and_enough_cheap_cards(name, elements):
    deck = load_premade_decks(CARDS)[name]
    by_element = Counter()
    for card_id, copies in deck.items():
        by_element[CARDS[card_id].element] += copies

    assert len(by_element) == elements
    assert min(by_element.values()) >= 8
    assert sum(copies for card_id, copies in deck.items() if CARDS[card_id].cost <= 3) >= 12


@pytest.mark.parametrize("name", ["Blitz", "Fire and Water", "Fortress"])
def test_premade_decks_are_not_too_dear_to_play(name):
    deck = load_premade_decks(CARDS)[name]

    average = sum(CARDS[card_id].cost * copies for card_id, copies in deck.items()) / DECK_SIZE

    # one card a turn can become mana, so a deck of cards that cost 5 on average can't play much before turn 5
    assert average <= 4.3
    # nothing that most matches never get to pay for
    assert max(CARDS[card_id].cost for card_id in deck) <= 7


def test_testing_decks_are_complete_and_together_hold_every_card():
    decks = load_testing_decks(CARDS)

    assert set(decks) == {
        "Deaths", "Graveyard", "Safeguards", "Blocking", "Mana",
        "Combat", "Removal", "Tempo", "Engage", "Turn power",
        "Reckless", "Victors", "Harvest", "Searching", "Watching", "Discarding", "Circuit on", "Circuit off", "Lords",
    }
    for deck in decks.values():
        validate_deck(deck, CARDS)
        assert is_playable(deck)
    assert set().union(*decks.values()) == set(CARDS)


def test_deck_in_order_puts_the_dearest_cards_into_the_safeguards_then_two_copies_at_a_time_the_cheapest_first():
    # Baraq costs 7, Jollish 1, Flux and Murriephan 2; of the same cost, the deck's order counts
    deck = {1: 4, 23: 3, 4: 4, 8: 1}

    assert in_order(deck, CARDS) == [1, 1, 1, 1, 4, 23, 23, 4, 4, 8, 23, 4]
    assert in_order({}, CARDS) == []


def test_every_copy_of_a_card_with_safeguard_active_is_dealt_into_the_safeguards():
    # Decadence of Life has Safeguard Active and costs 5, Eliondrox costs 9 and Jollish 1
    deck = {23: 2, 17: 4, 6: 4}

    assert in_order(deck, CARDS) == [6, 6, 6, 6, 17, 23, 23, 17, 17, 17]


def test_a_match_deals_as_many_safeguards_as_in_order_fills():
    assert DEALT_AS_SAFEGUARDS == STARTING_SAFEGUARDS


TESTING_DECKS = [
    "Deaths", "Graveyard", "Safeguards", "Blocking", "Mana", "Combat", "Removal", "Tempo", "Engage", "Turn power",
    "Reckless", "Victors", "Harvest", "Searching", "Watching", "Discarding", "Circuit on", "Circuit off", "Lords",
]


@pytest.mark.parametrize("name", TESTING_DECKS)
def test_testing_deck_in_order_shows_its_safeguards_and_never_three_in_a_row_after_them(name):
    deck = load_testing_decks(CARDS)[name]

    order = in_order(deck, CARDS)
    safeguards, rest = order[:DEALT_AS_SAFEGUARDS], order[DEALT_AS_SAFEGUARDS:]

    assert Counter(order) == deck
    active = [card_id for card_id in order if Ability.SAFEGUARD_ACTIVE in CARDS[card_id].abilities]
    assert Counter(active) <= Counter(safeguards)
    others = [card_id for card_id in safeguards if card_id not in active]
    assert min((CARDS[card_id].cost for card_id in others), default=99) >= max(CARDS[card_id].cost for card_id in rest)
    assert all(len({*rest[index : index + 3]}) > 1 for index in range(len(rest) - 2))
