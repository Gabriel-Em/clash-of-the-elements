import contextlib
import sqlite3
from dataclasses import replace
from datetime import date

import pytest

from clash.cards import load_cards
from clash.server import accounts, database
from clash.server.backup import back_up
from clash.server.database import DatabaseTooNew, open_database

CARDS = load_cards()

# the first schema, from before databases had a version
UNVERSIONED_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nickname TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    games_won INTEGER NOT NULL DEFAULT 0,
    games_lost INTEGER NOT NULL DEFAULT 0
) STRICT;

CREATE TABLE remembered_logins (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE
) STRICT;

CREATE INDEX remembered_logins_by_user ON remembered_logins (user_id);

CREATE TABLE cards (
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

CREATE TABLE card_abilities (
    card_id INTEGER NOT NULL REFERENCES cards (id) ON DELETE CASCADE,
    ability TEXT NOT NULL,
    PRIMARY KEY (card_id, ability)
) STRICT;

CREATE TABLE card_effects (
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

CREATE TABLE decks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    name TEXT NOT NULL
) STRICT;

CREATE INDEX decks_by_user ON decks (user_id);

CREATE TABLE deck_cards (
    deck_id INTEGER NOT NULL REFERENCES decks (id) ON DELETE CASCADE,
    card_id INTEGER NOT NULL REFERENCES cards (id),
    copies INTEGER NOT NULL CHECK (copies BETWEEN 1 AND 4),
    PRIMARY KEY (deck_id, card_id)
) STRICT;
"""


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
    assert count(db, "cards") == 100

    stored = [tuple(row) for row in db.execute("SELECT * FROM cards WHERE id IN (1, 26) ORDER BY id")]
    assert stored == [(1, "Baraq"), (26, "Tsunami")]


def test_cards_are_saved_to_the_file(tmp_path):
    path = tmp_path / "game.sqlite3"
    open_database(path, CARDS).close()

    reader = sqlite3.connect(path)
    assert count(reader, "cards") == 100
    reader.close()


def test_reopening_keeps_users_and_decks(tmp_path):
    path = tmp_path / "game.sqlite3"
    db = open_database(path, CARDS)
    with db:
        add_deck_card(db, add_deck(db, add_user(db)), 1, 4)
    db.close()

    db = open_database(path, CARDS)

    assert [count(db, t) for t in ("users", "decks", "deck_cards", "cards")] == [1, 1, 1, 100]
    db.close()


def test_renamed_card_is_updated_when_reopening(tmp_path):
    path = tmp_path / "game.sqlite3"
    db = open_database(path, CARDS)
    with db:
        add_deck_card(db, add_deck(db, add_user(db)), 1, 4)
    db.close()

    db = open_database(path, {**CARDS, 1: replace(CARDS[1], name="Baraq, the Storm")})

    assert db.execute("SELECT name FROM cards WHERE id = 1").fetchone()[0] == "Baraq, the Storm"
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
    assert (count(db, "cards"), count(db, "deck_cards")) == (100, 1)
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


@pytest.mark.parametrize(("card_id", "copies"), [(1, 0), (1, 5), (1, -1), (101, 1)])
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
    assert count(db, "cards") == 100


# migrations


def schema_of(db):
    """Tables with their columns, their references and their indexes."""
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {
        name: [
            sorted(str(tuple(row)) for row in db.execute(f"PRAGMA {part}({name})"))
            for part in ("table_info", "foreign_key_list", "index_list")
        ]
        for name in names
    }


def version_of(db):
    return db.execute("PRAGMA user_version").fetchone()[0]


@pytest.fixture
def unversioned(tmp_path):
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(UNVERSIONED_SCHEMA)
    old.executescript(
        """
        INSERT INTO users VALUES (7, 'old_user', 'OldNick', 'old@example.com', 'salt$hash', 12, 5);
        INSERT INTO remembered_logins VALUES (3, 7, 'token-hash');
        INSERT INTO cards VALUES (9, 'Old name', 'creature', 'Earth', 7, 5500, 'Ancient Dragon', 'text', 0, 2);
        INSERT INTO card_abilities VALUES (9, 'defender');
        INSERT INTO card_effects VALUES (9, 0, 'play', 'draw', 1, NULL, NULL, NULL, 0, NULL, 0);
        INSERT INTO decks VALUES (4, 7, 'My deck');
        INSERT INTO deck_cards VALUES (4, 9, 3);
        """
    )
    old.close()
    return path


def test_unversioned_database_keeps_accounts_logins_and_decks(unversioned):
    db = open_database(unversioned, CARDS)

    def rows(table):
        return [tuple(row) for row in db.execute(f"SELECT * FROM {table}")]

    assert rows("users") == [(7, "old_user", "OldNick", "old@example.com", "salt$hash", 12, 5)]
    assert rows("remembered_logins") == [(3, 7, "token-hash")]
    assert rows("decks") == [(4, 7, "My deck")]
    assert rows("deck_cards") == [(4, 9, 3)]
    # the names follow the card data
    assert (9, "Siorvys, Forest Aegis") in rows("cards")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()


def test_migrated_database_has_the_schema_of_a_new_one(unversioned, db):
    migrated = open_database(unversioned, CARDS)

    assert schema_of(migrated) == schema_of(db)
    assert set(schema_of(db)) == {"users", "remembered_logins", "cards", "decks", "deck_cards"}
    assert version_of(migrated) == version_of(db) == len(database.MIGRATIONS)
    migrated.close()


def test_empty_file_becomes_a_new_database(tmp_path, db):
    path = tmp_path / "empty.sqlite3"
    path.touch()

    created = open_database(path, CARDS)

    assert schema_of(created) == schema_of(db)
    created.close()


def test_migrations_run_only_once(tmp_path, monkeypatch):
    path = tmp_path / "game.sqlite3"
    open_database(path, CARDS).close()
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, ("CREATE TABLE extra (id INTEGER)",)))

    open_database(path, CARDS).close()
    db = open_database(path, CARDS)

    assert count(db, "extra") == 0
    assert version_of(db) == len(database.MIGRATIONS)
    db.close()


def test_new_column_reaches_an_existing_database(unversioned, monkeypatch):
    open_database(unversioned, CARDS).close()
    column = "ALTER TABLE users ADD COLUMN rating INTEGER NOT NULL DEFAULT 1000"
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, (column,)))

    db = open_database(unversioned, CARDS)

    assert db.execute("SELECT rating FROM users").fetchone()[0] == 1000
    db.close()


def test_failed_migration_changes_nothing(unversioned, monkeypatch):
    before = sqlite3.connect(unversioned)
    schema, version = schema_of(before), version_of(before)
    before.close()
    monkeypatch.setattr(database, "MIGRATIONS", (*database.MIGRATIONS, ("CREATE TABLE half (id INTEGER)", "NOT SQL")))

    with pytest.raises(sqlite3.OperationalError):
        open_database(unversioned, CARDS)

    after = sqlite3.connect(unversioned)
    assert (schema_of(after), version_of(after)) == (schema, version)
    assert count(after, "card_effects") == 1
    after.close()


def test_database_of_a_newer_game_is_refused_and_left_alone(tmp_path):
    path = tmp_path / "game.sqlite3"
    open_database(path, CARDS).close()
    newer = sqlite3.connect(path)
    newer.execute(f"PRAGMA user_version = {len(database.MIGRATIONS) + 1}")
    newer.close()
    content = path.read_bytes()

    with pytest.raises(DatabaseTooNew, match="newer version of the game"):
        open_database(path, CARDS)

    assert path.read_bytes() == content


# backups


def users_in(path):
    with contextlib.closing(sqlite3.connect(path)) as connection:
        return [name for (name,) in connection.execute("SELECT username FROM users ORDER BY id")]


def register(path, name):
    with contextlib.closing(open_database(path, CARDS)) as connection:
        accounts.create_user(connection, name, name, f"{name}@example.com", "hash")


def test_backup_is_a_database_with_what_there_was(tmp_path):
    path, folder = tmp_path / "clash.sqlite3", tmp_path / "backups"
    register(path, "first_user")

    back_up(path, folder, date(2026, 3, 5))

    assert [copy.name for copy in folder.iterdir()] == ["clash-2026-03-05.sqlite3"]
    assert users_in(folder / "clash-2026-03-05.sqlite3") == ["first_user"]


def test_backup_of_a_database_that_is_in_use_is_complete(tmp_path):
    path, folder = tmp_path / "clash.sqlite3", tmp_path / "backups"
    with contextlib.closing(open_database(path, CARDS)) as connection:
        accounts.create_user(connection, "playing", "playing", "p@example.com", "hash")

        back_up(path, folder, date(2026, 3, 5))

    assert users_in(folder / "clash-2026-03-05.sqlite3") == ["playing"]


def test_first_backup_of_a_day_is_not_replaced(tmp_path):
    path, folder = tmp_path / "clash.sqlite3", tmp_path / "backups"
    register(path, "first_user")
    back_up(path, folder, date(2026, 3, 5))
    register(path, "later_user")

    back_up(path, folder, date(2026, 3, 5))
    back_up(path, folder, date(2026, 3, 6))

    assert users_in(folder / "clash-2026-03-05.sqlite3") == ["first_user"]
    assert users_in(folder / "clash-2026-03-06.sqlite3") == ["first_user", "later_user"]


def test_only_the_newest_14_backups_of_this_database_are_kept(tmp_path):
    path, folder = tmp_path / "clash.sqlite3", tmp_path / "backups"
    register(path, "first_user")
    folder.mkdir()
    others = {"other-2020-01-01.sqlite3", "clash-before-the-update.sqlite3", "clash-2020-01-01.sqlite3.old"}
    for name in others:
        (folder / name).write_text("not ours to delete")

    for day in range(1, 17):
        back_up(path, folder, date(2026, 3, day))

    kept = {f"clash-2026-03-{day:02}.sqlite3" for day in range(3, 17)}
    assert {copy.name for copy in folder.iterdir()} == kept | others


def test_backup_that_fails_leaves_nothing_that_counts_as_one(tmp_path):
    path, folder = tmp_path / "clash.sqlite3", tmp_path / "backups"
    path.write_text("this is not a database, but it is long enough to be read as one" * 100)

    with pytest.raises(sqlite3.DatabaseError):
        back_up(path, folder, date(2026, 3, 5))

    assert list(folder.iterdir()) == []


def test_database_that_is_not_there_is_not_created_by_backing_it_up(tmp_path):
    path = tmp_path / "missing.sqlite3"

    with pytest.raises(sqlite3.OperationalError):
        back_up(path, tmp_path / "backups", date(2026, 3, 5))

    assert not path.exists()
