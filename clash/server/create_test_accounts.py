"""Creates two accounts with complete decks for playing against yourself, or adds the decks that they are missing.

Their password is public: never run this for a public server.
"""

import argparse
import contextlib
import sqlite3
from collections.abc import Mapping
from pathlib import Path

from clash.cards import Card, load_cards
from clash.cards.decks import load_premade_decks
from clash.server import accounts, deck_storage
from clash.server.database import DEFAULT_DATABASE, open_database

PASSWORD = "password"
ACCOUNTS = [("player_one", "PlayerOne"), ("player_two", "PlayerTwo")]


def create_test_accounts(db: sqlite3.Connection, cards: Mapping[int, Card]) -> dict[str, list[str]]:
    """Returns username -> names of the decks that were added. Decks that are already there stay as they are."""
    added = {}
    for username, nickname in ACCOUNTS:
        found = accounts.find_user(db, username)
        if found:
            user, _ = found
        else:
            password_hash = accounts.hash_password(PASSWORD)
            user = accounts.create_user(db, username, nickname, f"{username}@example.com", password_hash)

        existing = {deck.name for deck in deck_storage.load_decks(db, user.id)}
        missing = {name: deck for name, deck in load_premade_decks(cards).items() if name not in existing}
        for name, deck in missing.items():
            deck_storage.save_deck(db, user.id, deck_storage.create_deck(db, user.id, name), deck, cards)
        added[username] = list(missing)
    return added


def main():
    parser = argparse.ArgumentParser(prog="python -m clash.server.create_test_accounts", description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE, help="default: %(default)s")
    arguments = parser.parse_args()

    cards = load_cards()
    with contextlib.closing(open_database(arguments.database, cards)) as db:
        added = create_test_accounts(db, cards)
    for username, decks in added.items():
        print(f"{username} (password: {PASSWORD}): {'added ' + ', '.join(decks) if decks else 'nothing to add'}")


if __name__ == "__main__":
    main()
