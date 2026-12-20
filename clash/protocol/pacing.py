"""How long the client takes to show what happens, which the server needs because animations don't use up time."""

from collections.abc import Iterable
from itertools import groupby

from clash.cards import Zone
from clash.rules import (
    AttackDeclared,
    BattleFought,
    Blocked,
    BlockingPrevented,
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
    TurnEffectsEnded,
    TurnStarted,
)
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


def together(event: Event) -> object:
    """Cards that make the same way one after the other, such as all the creatures that Tsunami returns, move at
    once."""
    return (event.source, event.destination) if isinstance(event, CardMoved) else id(event)


def animation_seconds(events: Iterable[Event]) -> float:
    return sum(_seconds(next(group)) for _, group in groupby(events, key=together))


def deal_seconds() -> float:
    return (STARTING_SAFEGUARDS + STARTING_HAND) * DEAL_TIME + FIRST_PLAYER_TIME


def _seconds(event: Event) -> float:
    match event:
        case CardMoved():
            return MOVE_TIME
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
        case TurnStarted():
            return BANNER_TIME
        case (
            PhaseChanged()
            | PowerChanged()
            | BlockingPrevented()
            | TurnEffectsEnded()
            | Revealed()
            | Shuffled()
            | LookedAt()
            | DecisionNeeded()
            | GameOver()
        ):
            return 0.0
        case _:
            raise TypeError(f"no time is known for {event!r}")
