"""Decks in the database. A user can only reach their own decks: any other deck id raises InvalidDeck."""

import sqlite3
from collections.abc import Mapping

from clash.cards import Card
from clash.cards.decks import DECK_SIZE, MAX_DECKS, InvalidDeck, is_playable, validate_deck, validate_deck_name
from clash.protocol.messages import DeckInfo


def load_decks(db: sqlite3.Connection, user_id: int) -> tuple[DeckInfo, ...]:
    decks = {
        row["id"]: DeckInfo(row["id"], row["name"], {})
        for row in db.execute("SELECT id, name FROM decks WHERE user_id = ? ORDER BY id", (user_id,))
    }
    rows = db.execute(
        "SELECT deck_id, card_id, copies FROM deck_cards JOIN decks ON decks.id = deck_id WHERE user_id = ?"
        " ORDER BY card_id",
        (user_id,),
    )
    for row in rows:
        decks[row["deck_id"]].cards[row["card_id"]] = row["copies"]
    return tuple(decks.values())


def has_playable_deck(db: sqlite3.Connection, user_id: int) -> bool:
    return any(is_playable(deck.cards) for deck in load_decks(db, user_id))


def load_playable_deck(db: sqlite3.Connection, user_id: int, deck_id: int) -> dict[int, int]:
    for deck in load_decks(db, user_id):
        if deck.id == deck_id:
            if not is_playable(deck.cards):
                raise InvalidDeck(f"A deck needs {DECK_SIZE} cards to be played.")
            return deck.cards
    raise InvalidDeck("This deck does not exist.")


def create_deck(db: sqlite3.Connection, user_id: int, name: str) -> int:
    validate_deck_name(name)
    with db:
        if db.execute("SELECT count(*) FROM decks WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_DECKS:
            raise InvalidDeck(f"You can't have more than {MAX_DECKS} decks. Delete one first.")
        return db.execute("INSERT INTO decks (user_id, name) VALUES (?, ?)", (user_id, name)).lastrowid


def save_deck(
    db: sqlite3.Connection, user_id: int, deck_id: int, deck: Mapping[int, int], cards: Mapping[int, Card]
) -> None:
    """Replaces the contents of the deck."""
    validate_deck(deck, cards)
    with db:
        if not db.execute("SELECT 1 FROM decks WHERE id = ? AND user_id = ?", (deck_id, user_id)).fetchone():
            raise InvalidDeck("This deck does not exist.")
        db.execute("DELETE FROM deck_cards WHERE deck_id = ?", (deck_id,))
        db.executemany(
            "INSERT INTO deck_cards (deck_id, card_id, copies) VALUES (?, ?, ?)",
            [(deck_id, card_id, copies) for card_id, copies in deck.items()],
        )


def delete_deck(db: sqlite3.Connection, user_id: int, deck_id: int) -> None:
    with db:
        if not db.execute("DELETE FROM decks WHERE id = ? AND user_id = ?", (deck_id, user_id)).rowcount:
            raise InvalidDeck("This deck does not exist.")
