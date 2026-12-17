"""Deck building rules, shared by the client and the server. A deck maps card ids to numbers of copies."""

import json
import re
from collections.abc import Mapping
from pathlib import Path

from clash.cards.model import Card

DECK_SIZE = 40
MAX_COPIES = 4
MAX_NAME_LENGTH = 15

PREMADE_DECKS_FILE = Path(__file__).parent / "premade_decks.json"
# decks that put effects next to what triggers, stops or changes them, for testing; they don't have to be good
TESTING_DECKS_FILE = Path(__file__).parent / "testing_decks.json"


class InvalidDeck(ValueError):
    """The message can be shown to the player."""


def validate_deck(deck: Mapping[int, int], cards: Mapping[int, Card]) -> None:
    """Raises InvalidDeck unless the deck can be saved. An unfinished deck can be saved but not played."""
    for card_id, copies in deck.items():
        # decks arrive from the network, where 1, 1.0 and true are different values that Python treats as equal
        if type(card_id) is not int or card_id not in cards:
            raise InvalidDeck(f"There is no card with number {card_id!r}.")
        if type(copies) is not int or not 1 <= copies <= MAX_COPIES:
            raise InvalidDeck(f"A deck can have 1 to {MAX_COPIES} copies of {cards[card_id].name}.")

    if sum(deck.values()) > DECK_SIZE:
        raise InvalidDeck(f"A deck cannot have more than {DECK_SIZE} cards.")


def is_playable(deck: Mapping[int, int]) -> bool:
    """Whether a valid deck is complete."""
    return sum(deck.values()) == DECK_SIZE


def validate_deck_name(name: str) -> None:
    if not isinstance(name, str) or not 1 <= len(name) <= MAX_NAME_LENGTH:
        raise InvalidDeck(f"The name must be between 1 and {MAX_NAME_LENGTH} characters long.")
    if name[0] == " ":
        raise InvalidDeck("The name cannot begin with a space.")
    if not re.fullmatch(r"[A-Za-z0-9 ]+", name):
        raise InvalidDeck("The name can only contain letters, digits and spaces.")


def load_premade_decks(cards: Mapping[int, Card]) -> dict[str, dict[int, int]]:
    """Returns deck name -> deck. The file lists cards by name."""
    return _load(PREMADE_DECKS_FILE, cards)


def load_testing_decks(cards: Mapping[int, Card]) -> dict[str, dict[int, int]]:
    """Returns deck name -> deck, each in the order of the file, which is the order it is dealt in by `in_order`."""
    return _load(TESTING_DECKS_FILE, cards)


def in_order(deck: Mapping[int, int]) -> list[int]:
    """Every copy of every card, in the order of the deck: a deck that is dealt as it is, the first card on top."""
    return [card_id for card_id, copies in deck.items() for _ in range(copies)]


def _load(path: Path, cards: Mapping[int, Card]) -> dict[str, dict[int, int]]:
    ids = {card.name: card.id for card in cards.values()}
    decks = json.loads(path.read_text(encoding="utf-8"))
    return {name: {ids[card]: copies for card, copies in deck.items()} for name, deck in decks.items()}
