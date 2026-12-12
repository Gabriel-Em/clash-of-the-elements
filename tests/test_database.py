import sqlite3
from dataclasses import replace

import pytest

from clash.cards import load_cards
from clash.server.database import open_database

CARDS = load_cards()


@pytest.fixture
def db():
    connection = open_database(":memory:", CARDS)
    yield connection
    connection.close()


def add_user(db, username="first_user", nickname="first_nick", email="first@example.com"):
    return db.execute(
        "INSERT INTO users (username, nickname, email, password_hash) VALUES (?, ?, ?, 'hash')",
        (username, nickname, email),
    ).lastrowid


def add_deck(db, user_id, name="Deck"):
    return db.execute("INSERT INTO decks (user_id, name) VALUES (?, ?)", (user_id, name)).lastrowid


def add_deck_card(db, deck_id, card_id, copies):
    db.execute("INSERT INTO deck_cards (deck_id, card_id, copies) VALUES (?, ?, ?)", (deck_id, card_id, copies))


def count(db, table):
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_every_card_is_stored(db):
    assert count(db, "cards") == 26

    creature = db.execute("SELECT * FROM cards WHERE name = 'Baraq'").fetchone()
    assert (creature["id"], creature["type"], creature["element"]) == (1, "creature", "Air")
    assert (creature["cost"], creature["power"], creature["race"]) == (7, 3500, "Elemental")

    spell = db.execute("SELECT * FROM cards WHERE name = 'Tsunami'").fetchone()
    assert (spell["type"], spell["power"], spell["race"]) == ("spell", None, None)


def test_cards_are_saved_to_the_file(tmp_path):
    path = tmp_path / "game.sqlite3"
    open_database(path, CARDS).close()

    reader = sqlite3.connect(path)
    assert count(reader, "cards") == 26
    reader.close()


def test_abilities_and_effects_are_stored_with_the_card(db):
    abilities = db.execute(
        "SELECT ability FROM card_abilities WHERE card_id = 19 ORDER BY ability"
    ).fetchall()
    assert [row["ability"] for row in abilities] == ["cannot_attack", "defender"]

    effects = db.execute("SELECT * FROM card_effects WHERE card_id = 2 ORDER BY position").fetchall()
    assert [(e["action"], e["zone"], e["destination"], e["max_power"]) for e in effects] == [
        ("move", "battle", "hand", None),
        ("move", "mana", "hand", None),
        ("destroy", "battle", None, 3000),
    ]


def test_reopening_keeps_users_and_decks(tmp_path):
    path = tmp_path / "game.sqlite3"
    db = open_database(path, CARDS)
    with db:
        add_deck_card(db, add_deck(db, add_user(db)), 1, 4)
    db.close()

    db = open_database(path, CARDS)

    assert [count(db, t) for t in ("users", "decks", "deck_cards", "cards")] == [1, 1, 1, 26]
    db.close()


def test_changed_card_data_is_updated_when_reopening(tmp_path):
    path = tmp_path / "game.sqlite3"
    db = open_database(path, CARDS)
    with db:
        add_deck_card(db, add_deck(db, add_user(db)), 1, 4)
    db.close()

    db = open_database(path, {**CARDS, 1: replace(CARDS[1], power=4000, effects=())})

    assert db.execute("SELECT power FROM cards WHERE id = 1").fetchone()[0] == 4000
    assert db.execute("SELECT count(*) FROM card_effects WHERE card_id = 1").fetchone()[0] == 0
    assert count(db, "deck_cards") == 1
    db.close()


def test_removing_a_card_that_a_deck_uses_fails_and_changes_nothing(tmp_path):
    path = tmp_path / "game.sqlite3"
    db = open_database(path, CARDS)
    with db:
        add_deck_card(db, add_deck(db, add_user(db)), 1, 4)
    db.close()

    with pytest.raises(sqlite3.IntegrityError):
        open_database(path, {card_id: card for card_id, card in CARDS.items() if card_id != 1})

    db = open_database(path, CARDS)
    assert (count(db, "cards"), count(db, "deck_cards")) == (26, 1)
    db.close()


def test_new_user_has_no_games(db):
    add_user(db)

    user = db.execute("SELECT games_won, games_lost FROM users").fetchone()
    assert tuple(user) == (0, 0)


@pytest.mark.parametrize(
    "duplicate",
    [{"username": "FIRST_user"}, {"nickname": "First_Nick"}, {"email": "First@Example.com"}],
)
def test_username_nickname_and_email_are_unique_whatever_their_case(db, duplicate):
    add_user(db)
    other = {"username": "second_user", "nickname": "second_nick", "email": "second@example.com"}

    with pytest.raises(sqlite3.IntegrityError):
        add_user(db, **(other | duplicate))


def test_deck_needs_an_existing_owner(db):
    with pytest.raises(sqlite3.IntegrityError):
        add_deck(db, user_id=99)


@pytest.mark.parametrize(("card_id", "copies"), [(1, 0), (1, 5), (1, -1), (27, 1)])
def test_invalid_deck_card_is_rejected(db, card_id, copies):
    deck_id = add_deck(db, add_user(db))

    with pytest.raises(sqlite3.IntegrityError):
        add_deck_card(db, deck_id, card_id, copies)


def test_deleting_a_deck_removes_only_its_own_cards(db):
    user_id = add_user(db)
    deleted, kept = add_deck(db, user_id), add_deck(db, user_id)
    add_deck_card(db, deleted, 1, 4)
    add_deck_card(db, kept, 2, 3)

    db.execute("DELETE FROM decks WHERE id = ?", (deleted,))

    assert [tuple(row) for row in db.execute("SELECT deck_id, card_id, copies FROM deck_cards")] == [(kept, 2, 3)]
    assert count(db, "cards") == 26
