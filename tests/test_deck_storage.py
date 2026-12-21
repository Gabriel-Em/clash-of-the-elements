import pytest
from table import ANY_DECK, CARDS

from clash.cards.decks import InvalidDeck
from clash.protocol.messages import DeckInfo
from clash.server import accounts, deck_storage
from clash.server.database import open_database


@pytest.fixture
def db():
    connection = open_database(":memory:", CARDS)
    for name in ("owner", "other"):
        accounts.create_user(connection, name, name, f"{name}@example.com", "hash")
    yield connection
    connection.close()


OWNER, OTHER = 1, 2


def test_new_deck_is_empty(db):
    deck_id = deck_storage.create_deck(db, OWNER, "Deck 1")

    assert deck_storage.load_decks(db, OWNER) == (DeckInfo(deck_id, "Deck 1", {}),)
    assert deck_storage.load_decks(db, OTHER) == ()


def test_invalid_name_is_rejected(db):
    with pytest.raises(InvalidDeck):
        deck_storage.create_deck(db, OWNER, "")

    assert deck_storage.load_decks(db, OWNER) == ()


def test_account_can_have_50_decks(db):
    decks = [deck_storage.create_deck(db, OWNER, f"Deck {number}") for number in range(50)]

    with pytest.raises(InvalidDeck, match="50 decks"):
        deck_storage.create_deck(db, OWNER, "One more")

    assert len(deck_storage.load_decks(db, OWNER)) == 50
    deck_storage.create_deck(db, OTHER, "Unaffected")
    deck_storage.delete_deck(db, OWNER, decks[0])
    deck_storage.create_deck(db, OWNER, "In its place")


def test_saving_replaces_the_cards_of_one_deck(db):
    first, second = (deck_storage.create_deck(db, OWNER, name) for name in ("First", "Second"))
    deck_storage.save_deck(db, OWNER, second, {1: 1}, CARDS)

    deck_storage.save_deck(db, OWNER, first, {3: 4, 4: 2}, CARDS)
    deck_storage.save_deck(db, OWNER, first, {4: 1, 5: 3}, CARDS)

    assert [deck.cards for deck in deck_storage.load_decks(db, OWNER)] == [{4: 1, 5: 3}, {1: 1}]


def test_deck_can_be_emptied(db):
    deck_id = deck_storage.create_deck(db, OWNER, "Deck")
    deck_storage.save_deck(db, OWNER, deck_id, {1: 1}, CARDS)

    deck_storage.save_deck(db, OWNER, deck_id, {}, CARDS)

    assert deck_storage.load_decks(db, OWNER)[0].cards == {}


def test_invalid_deck_is_not_saved(db):
    deck_id = deck_storage.create_deck(db, OWNER, "Deck")
    deck_storage.save_deck(db, OWNER, deck_id, {1: 1}, CARDS)

    for cards in ({1: 5}, {101: 1}, ANY_DECK | {11: 1}):
        with pytest.raises(InvalidDeck):
            deck_storage.save_deck(db, OWNER, deck_id, cards, CARDS)

    assert deck_storage.load_decks(db, OWNER)[0].cards == {1: 1}


def test_only_the_owner_can_change_load_or_delete_a_deck(db):
    deck_id = deck_storage.create_deck(db, OWNER, "Deck")
    deck_storage.save_deck(db, OWNER, deck_id, ANY_DECK, CARDS)

    for user_id, wrong_deck in ((OTHER, deck_id), (OWNER, deck_id + 1)):
        with pytest.raises(InvalidDeck):
            deck_storage.save_deck(db, user_id, wrong_deck, {1: 1}, CARDS)
        with pytest.raises(InvalidDeck):
            deck_storage.delete_deck(db, user_id, wrong_deck)
        with pytest.raises(InvalidDeck):
            deck_storage.load_playable_deck(db, user_id, wrong_deck)

    assert deck_storage.load_decks(db, OWNER)[0].cards == ANY_DECK


def test_deleting_a_deck_keeps_the_others(db):
    first, second = (deck_storage.create_deck(db, OWNER, name) for name in ("First", "Second"))

    deck_storage.delete_deck(db, OWNER, first)

    assert [deck.id for deck in deck_storage.load_decks(db, OWNER)] == [second]


def test_empty_and_unfinished_decks_do_not_hide_a_playable_one(db):
    empty, unfinished, full = (deck_storage.create_deck(db, OWNER, name) for name in ("Empty", "Started", "Full"))
    deck_storage.save_deck(db, OWNER, unfinished, {1: 4}, CARDS)
    assert not deck_storage.has_playable_deck(db, OWNER)

    deck_storage.save_deck(db, OWNER, full, ANY_DECK, CARDS)

    assert deck_storage.has_playable_deck(db, OWNER)
    assert not deck_storage.has_playable_deck(db, OTHER)
    assert deck_storage.load_playable_deck(db, OWNER, full) == ANY_DECK
    for deck_id in (empty, unfinished):
        with pytest.raises(InvalidDeck):
            deck_storage.load_playable_deck(db, OWNER, deck_id)
