"""The server's SQLite database."""

import sqlite3
from collections.abc import Mapping
from pathlib import Path

from clash.cards import Card

DEFAULT_DATABASE = Path("clash.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nickname TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    games_won INTEGER NOT NULL DEFAULT 0,
    games_lost INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE IF NOT EXISTS remembered_logins (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE
) STRICT;

CREATE INDEX IF NOT EXISTS remembered_logins_by_user ON remembered_logins (user_id);

CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    element TEXT NOT NULL,
    cost INTEGER NOT NULL,
    power INTEGER,
    race TEXT,
    text TEXT NOT NULL,
    attack_bonus INTEGER NOT NULL,
    safeguards_broken INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS card_abilities (
    card_id INTEGER NOT NULL REFERENCES cards (id) ON DELETE CASCADE,
    ability TEXT NOT NULL,
    PRIMARY KEY (card_id, ability)
) STRICT;

CREATE TABLE IF NOT EXISTS card_effects (
    card_id INTEGER NOT NULL REFERENCES cards (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    trigger_event TEXT NOT NULL,
    action TEXT NOT NULL,
    count INTEGER, -- NULL: every valid card
    side TEXT,
    zone TEXT,
    destination TEXT,
    creatures_only INTEGER NOT NULL,
    max_power INTEGER,
    others_only INTEGER NOT NULL,
    PRIMARY KEY (card_id, position)
) STRICT;

CREATE TABLE IF NOT EXISTS decks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name TEXT NOT NULL
) STRICT;

CREATE INDEX IF NOT EXISTS decks_by_user ON decks (user_id);

CREATE TABLE IF NOT EXISTS deck_cards (
    deck_id INTEGER NOT NULL REFERENCES decks (id) ON DELETE CASCADE,
    card_id INTEGER NOT NULL REFERENCES cards (id),
    copies INTEGER NOT NULL CHECK (copies BETWEEN 1 AND 4),
    PRIMARY KEY (deck_id, card_id)
) STRICT;
"""


def open_database(path: Path | str, cards: Mapping[int, Card]) -> sqlite3.Connection:
    """Opens the database, creating it if needed, and makes its card tables match the given collection."""
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA)
        with connection:
            _store_cards(connection, cards)
    except BaseException:
        connection.close()
        raise
    return connection


def _store_cards(connection: sqlite3.Connection, cards: Mapping[int, Card]) -> None:
    connection.execute("DELETE FROM card_abilities")
    connection.execute("DELETE FROM card_effects")

    stored_ids = [row["id"] for row in connection.execute("SELECT id FROM cards")]
    connection.executemany("DELETE FROM cards WHERE id = ?", [(id,) for id in stored_ids if id not in cards])

    # existing rows are updated in place because decks refer to them
    connection.executemany(
        """
        INSERT INTO cards (id, name, type, element, cost, power, race, text, attack_bonus, safeguards_broken)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (id) DO UPDATE SET
            name = excluded.name, type = excluded.type, element = excluded.element, cost = excluded.cost,
            power = excluded.power, race = excluded.race, text = excluded.text,
            attack_bonus = excluded.attack_bonus, safeguards_broken = excluded.safeguards_broken
        """,
        [
            (c.id, c.name, c.type, c.element, c.cost, c.power, c.race, c.text, c.attack_bonus, c.safeguards_broken)
            for c in cards.values()
        ],
    )
    connection.executemany(
        "INSERT INTO card_abilities (card_id, ability) VALUES (?, ?)",
        [(card.id, ability) for card in cards.values() for ability in card.abilities],
    )
    connection.executemany(
        """
        INSERT INTO card_effects (card_id, position, trigger_event, action, count, side, zone, destination,
                                  creatures_only, max_power, others_only)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                card.id, position, e.trigger, e.action, e.count, e.side, e.zone, e.destination,
                e.creatures_only, e.max_power, e.others_only,
            )
            for card in cards.values()
            for position, e in enumerate(card.effects)
        ],
    )
