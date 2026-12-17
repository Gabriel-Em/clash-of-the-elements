from collections import Counter

import pytest

from clash.cards import load_cards
from clash.cards.decks import (
    InvalidDeck,
    in_order,
    is_playable,
    load_premade_decks,
    load_testing_decks,
    validate_deck,
    validate_deck_name,
)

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
        {27: 1},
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


@pytest.mark.parametrize(("name", "elements"), [("Blitz", 3), ("Fire and Water", 2), ("Fortress", 3)])
def test_premade_decks_have_enough_mana_of_every_element_and_enough_cheap_cards(name, elements):
    deck = load_premade_decks(CARDS)[name]
    by_element = Counter()
    for card_id, copies in deck.items():
        by_element[CARDS[card_id].element] += copies

    assert len(by_element) == elements
    assert min(by_element.values()) >= 8
    assert sum(copies for card_id, copies in deck.items() if CARDS[card_id].cost <= 3) >= 12


def test_testing_decks_are_complete_and_together_hold_every_card():
    decks = load_testing_decks(CARDS)

    assert set(decks) == {"Deaths", "Graveyard", "Safeguards", "Blocking", "Mana"}
    for deck in decks.values():
        validate_deck(deck, CARDS)
        assert is_playable(deck)
    assert set().union(*decks.values()) == set(CARDS)


def test_deck_in_order_lists_each_card_by_its_copies_in_the_order_of_the_deck():
    assert in_order({5: 2, 3: 1, 9: 3}) == [5, 5, 3, 9, 9, 9]
    assert in_order({}) == []
