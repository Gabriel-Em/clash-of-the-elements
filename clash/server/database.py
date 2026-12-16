"""The server's SQLite database."""

import sqlite3
from collections.abc import Mapping
from pathlib import Path

from clash.cards import Card

DEFAULT_DATABASE = Path("clash.sqlite3")

# The version of a database is the number of these that it has had. Databases exist that had each of them, so one is
# never edited: changes are appended. The first one also accepts databases from before there were versions.
MIGRATIONS: tuple[tuple[str, ...], ...] = (
    (
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            nickname TEXT NOT NULL UNIQUE COLLATE NOCASE,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            games_won INTEGER NOT NULL DEFAULT 0,
            games_lost INTEGER NOT NULL DEFAULT 0
        ) STRICT
        """,
        """
        CREATE TABLE IF NOT EXISTS remembered_logins (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE
        ) STRICT
        """,
        "CREATE INDEX IF NOT EXISTS remembered_logins_by_user ON remembered_logins (user_id)",
        """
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
        ) STRICT
        """,
        """
        CREATE TABLE IF NOT EXISTS decks (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            name TEXT NOT NULL
        ) STRICT
        """,
        "CREATE INDEX IF NOT EXISTS decks_by_user ON decks (user_id)",
        """
        CREATE TABLE IF NOT EXISTS deck_cards (
            deck_id INTEGER NOT NULL REFERENCES decks (id) ON DELETE CASCADE,
            card_id INTEGER NOT NULL REFERENCES cards (id),
            copies INTEGER NOT NULL CHECK (copies BETWEEN 1 AND 4),
            PRIMARY KEY (deck_id, card_id)
        ) STRICT
        """,
    ),
    # only cards.json says what a card does; the table is there for the decks to refer to
    (
        "DROP TABLE IF EXISTS card_abilities",
        "DROP TABLE IF EXISTS card_effects",
        "ALTER TABLE cards DROP COLUMN type",
        "ALTER TABLE cards DROP COLUMN element",
        "ALTER TABLE cards DROP COLUMN cost",
        "ALTER TABLE cards DROP COLUMN power",
        "ALTER TABLE cards DROP COLUMN race",
        "ALTER TABLE cards DROP COLUMN text",
        "ALTER TABLE cards DROP COLUMN attack_bonus",
        "ALTER TABLE cards DROP COLUMN safeguards_broken",
    ),
)


class DatabaseTooNew(Exception):
    """The message can be shown to whoever runs the server."""


def open_database(path: Path | str, cards: Mapping[int, Card]) -> sqlite3.Connection:
    """Opens the database, creating or updating it if needed, and makes its cards match the given collection."""
    connection = sqlite3.connect(path)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        _migrate(connection)
        with connection:
            _store_cards(connection, cards)
    except BaseException:
        connection.close()
        raise
    return connection


def _migrate(connection: sqlite3.Connection) -> None:
    """All or nothing."""
    with connection:
        # taken before the version is read, so that two programs can't both migrate
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise DatabaseTooNew("The database is from a newer version of the game. Update the server to use it.")
        for statements in MIGRATIONS[version:]:
            for statement in statements:
                connection.execute(statement)
        if version < len(MIGRATIONS):
            connection.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")


def _store_cards(connection: sqlite3.Connection, cards: Mapping[int, Card]) -> None:
    stored_ids = [row["id"] for row in connection.execute("SELECT id FROM cards")]
    connection.executemany("DELETE FROM cards WHERE id = ?", [(id,) for id in stored_ids if id not in cards])

    # existing rows are updated in place because decks refer to them
    connection.executemany(
        "INSERT INTO cards (id, name) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET name = excluded.name",
        [(card.id, card.name) for card in cards.values()],
    )
