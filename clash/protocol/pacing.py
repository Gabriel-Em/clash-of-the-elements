"""How long the client takes to show what happens, which the server needs because animations don't use up time."""

from collections.abc import Iterable, Mapping
from itertools import groupby

from clash.cards import Card, CardType, Zone
from clash.rules import (
    AttackDeclared,
    BattleFought,
    Blocked,
    BlockingPrevented,
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    DecisionNeeded,
    EffectTargeted,
    EngagedByEffect,
    Event,
    GameOver,
    LookedAt,
    ManaOnDestroyGranted,
    PhaseChanged,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    Shuffled,
    StatesChanged,
    TurnEffectsEnded,
    TurnStarted,
)
from clash.rules.events import PUBLIC_ZONES
from clash.rules.match import STARTING_HAND, STARTING_SAFEGUARDS

# in seconds
MOVE_TIME = 0.5
ROTATE_TIME = 0.25
# for each card, one after the other
PAY_TIME = 0.16
ATTACK_TIME = 1.0
BATTLE_TIME = 1.2
SHINE_TIME = 0.8
BANNER_TIME = 1.1
# who goes first is said once, so there is time to read it
FIRST_PLAYER_TIME = 2.2
DEAL_TIME = 0.14
# for cards from the top of a deck to get to the middle of the board, and then to be read there before they go on
SHOW_FLY_TIME = 0.4
SHOW_HOLD_TIME = 1.0
# to read the safeguards that are looked at, which may be two
LOOK_HOLD_TIME = 2.0
# for a deck to be shuffled
SHUFFLE_TIME = 0.7
# for a card that has arrived in the battle or mana zone as a full card to become what lies there
ARRIVAL_TIMES = {Zone.BATTLE: 0.42, Zone.MANA: 0.22}


# for a card played from a hand into mana to condense into its mana card, besides its way there, and for one from the
# top of a deck, once it has been shown
MANA_PLAY_TIME, DECK_CONDENSE_TIME = 0.95, 0.65


def is_mana_play(move: CardMoved) -> bool:
    """A card put from a hand into mana, as a player does once a turn, which condenses into its mana card on its way."""
    return move.source is Zone.HAND and move.destination is Zone.MANA and not is_shown(move)


def condenses_from_deck(move: CardMoved) -> bool:
    """A card from the top of a deck into mana, which is shown and then condenses into its mana card."""
    return move.source is Zone.DECK and move.destination is Zone.MANA


def arrives(move: CardMoved, cards: Mapping[int, Card]) -> bool:
    """Whether the card comes into the battle or mana zone from outside them, and changes there into what lies in it: a
    creature that is summoned, or any card put into mana. A spell only passes through the battle zone."""
    if move.source in ARRIVAL_TIMES or is_mana_play(move) or condenses_from_deck(move):
        return False
    if move.destination is Zone.BATTLE:
        return move.card is not None and cards[move.card].type is CardType.CREATURE
    return move.destination is Zone.MANA


# for a creature that leaves the battle zone to turn into the card that it becomes before it goes: one that is destroyed
# shatters, one that returns to a hand is called back, and one put into mana without being destroyed is drawn into it
SHATTER_TIME, RECALL_TIME, INTO_MANA_TIME = 0.45, 0.9, 0.9


def departs(move: CardMoved, cards: Mapping[int, Card]) -> bool:
    """Whether the card is a creature that leaves the battle zone for a graveyard, a mana zone or a hand, and turns into
    what it becomes there before it goes. A spell only passes through the battle zone, and a card that is shown in the
    middle of the board goes there first. A card that the player can't see any more can only be a creature."""
    if move.source is not Zone.BATTLE or move.destination not in (Zone.GRAVEYARD, Zone.MANA, Zone.HAND):
        return False
    if move.lingers or is_shown(move):
        return False
    return move.card is None or cards[move.card].type is CardType.CREATURE


def departure_seconds(moves: Iterable[CardMoved], cards: Mapping[int, Card]) -> float:
    """Of cards that move together, which turn at once."""
    return max((_departure_time(move) for move in moves if departs(move, cards)), default=0.0)


def _departure_time(move: CardMoved) -> float:
    if move.destination is Zone.HAND:
        return RECALL_TIME
    if move.destination is Zone.MANA and not move.destroyed:
        return INTO_MANA_TIME
    return SHATTER_TIME


def arrival_seconds(moves: Iterable[CardMoved], cards: Mapping[int, Card]) -> float:
    """Of cards that move together, which arrive at once."""
    return max((ARRIVAL_TIMES[move.destination] for move in moves if arrives(move, cards)), default=0.0)


def is_shown(move: CardMoved) -> bool:
    """Whether the card is shown to both players in the middle of the board on its way: when the match says so, and when
    it comes unseen from a deck to where it lies face up."""
    return move.shown or (move.source is Zone.DECK and move.destination in PUBLIC_ZONES)


def together(event: Event) -> object:
    """Cards that make the same way one after the other, such as all the creatures that Tsunami returns, move at
    once."""
    return (event.source, event.destination, event.shown) if isinstance(event, CardMoved) else id(event)


def animation_seconds(events: Iterable[Event], cards: Mapping[int, Card]) -> float:
    total = 0.0
    for _, group in groupby(events, key=together):
        shown = list(group)
        moves = [event for event in shown if isinstance(event, CardMoved) and not event.lingers]
        total += _seconds(_longest(shown)) + departure_seconds(moves, cards) + arrival_seconds(moves, cards)
        total += MANA_PLAY_TIME if any(is_mana_play(move) for move in moves) else 0.0
        total += DECK_CONDENSE_TIME if any(condenses_from_deck(move) for move in moves) else 0.0
    return total


def _longest(events: Iterable[Event]) -> Event:
    """Of events that are shown together, the one that takes the time: a destroyed card that stays where it was takes
    none."""
    events = list(events)
    return next((event for event in events if not (isinstance(event, CardMoved) and event.lingers)), events[0])


def deal_seconds() -> float:
    return (STARTING_SAFEGUARDS + STARTING_HAND) * DEAL_TIME + FIRST_PLAYER_TIME


def _seconds(event: Event) -> float:
    match event:
        case CardMoved(lingers=True):
            return 0.0
        case CardMoved() if is_shown(event):
            return SHOW_FLY_TIME + SHOW_HOLD_TIME + MOVE_TIME
        case CardMoved():
            return MOVE_TIME
        case CardDeparted():
            # a destroyed creature that stayed where it was, which shatters now
            return SHATTER_TIME + MOVE_TIME
        case CardsEngaged(uids=uids) if len(uids) > 1:
            return len(uids) * PAY_TIME
        case (
            CardsEngaged(uids=uids) | CardsReadied(uids=uids) | EngagedByEffect(uids=uids) | ReadiedByEffect(uids=uids)
        ):
            return ROTATE_TIME if uids else 0.0
        case AttackDeclared() | Blocked():
            return ATTACK_TIME
        case EffectTargeted(zone=zone):
            # of a deck, nobody can follow any card
            return 0.0 if zone is Zone.DECK else ATTACK_TIME
        case BattleFought():
            return BATTLE_TIME
        case ManaOnDestroyGranted():
            return SHINE_TIME
        case LookedAt():
            # there, to be read, back again, and turned over
            return SHOW_FLY_TIME + LOOK_HOLD_TIME + SHOW_FLY_TIME + ROTATE_TIME
        case TurnStarted():
            return BANNER_TIME
        case Shuffled():
            return SHUFFLE_TIME
        case (
            PhaseChanged()
            | PowerChanged()
            | BlockingPrevented()
            | TurnEffectsEnded()
            | Revealed()
            | StatesChanged()
            | DecisionNeeded()
            | GameOver()
        ):
            return 0.0
        case _:
            raise TypeError(f"no time is known for {event!r}")
