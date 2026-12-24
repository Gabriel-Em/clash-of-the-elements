"""What happens in a match, reported to the players.

Players are numbered 0 and 1. Cards in a match are identified by their uid; `card` is the id in the card collection.
"""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Self

from clash.cards import Ability, Effect, Zone

# zones whose cards lie face up
PUBLIC_ZONES = frozenset({Zone.MANA, Zone.BATTLE, Zone.GRAVEYARD})
# that each player is dealt
STARTING_SAFEGUARDS = 5


def can_follow(zone: Zone, owner: int, player: int) -> bool:
    """Whether the player can tell the cards in this zone apart, which doesn't mean knowing what they are."""
    return zone is not Zone.DECK and (zone is not Zone.HAND or player == owner)


class Phase(StrEnum):
    MANA = "mana"
    SUMMON = "summon"
    ATTACK = "attack"


class AttackTarget(StrEnum):
    CREATURE = "creature"
    SAFEGUARDS = "safeguards"
    PLAYER = "player"


class EndReason(StrEnum):
    ATTACK = "attack"
    SURRENDER = "surrender"
    # both decks were empty and too many turns passed without a battle or a safeguard leaving
    DRAW = "draw"


class DecisionKind(StrEnum):
    # choose cards for an effect of `source`
    CHOOSE_CARDS = "choose_cards"
    # choose a creature to block `source` with, or none
    BLOCK = "block"
    # put all the options in the order in which they are revealed
    ORDER_SAFEGUARDS = "order_safeguards"
    # look at the broken safeguard `source`: choose it to play it for free, or nothing to take it to hand
    REVEAL_SAFEGUARD = "reveal_safeguard"
    # choose cards of your own deck for an effect of `source`, or none; the deck is shuffled afterwards
    SEARCH = "search"
    # choose face-down safeguards to look at for an effect of `source`
    LOOK = "look"


@dataclass(frozen=True)
class Forecast:
    """What a battle would do, before any triggered effect: against an attacked creature, or with a blocker."""

    # the attacked creature, or the blocker
    creature: int
    attacker_power: int
    defender_power: int
    attacker_destroyed: bool
    defender_destroyed: bool


@dataclass(frozen=True)
class Bonus:
    """Power that a creature has beyond what is printed."""

    # the uid of the card that gives it
    source: int
    amount: int
    # from an effect; otherwise from an aura, for as long as its card stays
    until_end_of_turn: bool


@dataclass(frozen=True)
class CardState:
    """What auras and effects make of a card now. The client follows the board with events, but never works this out:
    it comes with every view."""

    uid: int
    # None for spells
    power: int | None
    abilities: tuple[Ability, ...]
    bloodthirst: int
    bonuses: tuple[Bonus, ...]
    cannot_block: bool
    cost: int
    # has Circuit, and another creature with it beside it
    circuit: bool = False
    # a creature of the battle zone that summoning sickness keeps from attacking, which granted Rush changes
    sick: bool = False


@dataclass(frozen=True)
class Refusal:
    """Why a card can't be used now, or can't be the target."""

    uid: int
    reason: str


@dataclass(frozen=True)
class Decision:
    """A choice that a player has to make before the match can go on."""

    player: int
    kind: DecisionKind
    options: tuple[int, ...]
    minimum: int
    maximum: int
    source: int | None = None
    effect: Effect | None = None
    revealed_card: int | None = None
    # what `source` attacks, while blocking is decided: the kind of target, and the attacked creature or safeguards
    attack_target: AttackTarget | None = None
    attacked: tuple[int, ...] = ()
    # what the options are, when they lie face down: the cards found by a search
    cards: tuple[int, ...] = ()
    # the cards of a searched deck that can't be chosen, so that its owner sees all of it
    others: tuple[int, ...] = ()
    # the options fall into these groups, and one of each has to be chosen
    groups: tuple[tuple[int, ...], ...] = ()
    # for blocking, what each blocker's battle would do
    forecasts: tuple[Forecast, ...] = ()
    # for blocking, why each of the player's other creatures can't
    reasons: tuple[Refusal, ...] = ()
    # counts the decisions of the match, so that an answer can't be taken for the answer to another one
    number: int = 0
    # the player who can't follow `source` any more, and is not told its uid
    source_hidden_from: int | None = None

    def seen_by(self, player: int) -> Self:
        if player == self.source_hidden_from:
            return replace(
                self,
                source=None,
                options=(),
                minimum=0,
                maximum=0,
                revealed_card=None,
                cards=(),
                others=(),
                groups=(),
                reasons=(),
            )
        if player == self.player:
            return self
        # the number of options would tell whether a revealed safeguard can be played, or what a deck holds
        return replace(
            self, options=(), minimum=0, maximum=0, revealed_card=None, cards=(), others=(), groups=(), reasons=()
        )


@dataclass(frozen=True)
class Result:
    # None for a draw
    winner: int | None
    reason: EndReason


@dataclass(frozen=True)
class Event:
    def seen_by(self, player: int) -> Self:
        """The event without anything that the player must not know."""
        return self


@dataclass(frozen=True)
class TurnStarted(Event):
    player: int
    turn: int


@dataclass(frozen=True)
class PhaseChanged(Event):
    phase: Phase


@dataclass(frozen=True)
class CardMoved(Event):
    """The card is now the last one in its new zone, ready and without granted abilities.

    Each uid is None when the player can't follow the card in that zone, so that the two can't be linked.
    """

    # before the move
    uid: int | None
    # after the move
    new_uid: int | None
    owner: int
    source: Zone
    destination: Zone
    # None when the player cannot see which card it is
    card: int | None
    summoning_sick: bool = False
    # its place, if it has become a safeguard
    safeguard_number: int | None = None
    # a safeguard that goes to the graveyard because the creature that broke it has Crush
    crushed: bool = False
    # for a destroyed card that is still seen in the battle zone until CardDeparted, the power that it is seen with
    fallen_power: int | None = None
    # shown to both players on its way, wherever it comes from and goes
    shown: bool = False
    # it left because it was destroyed
    destroyed: bool = False

    @property
    def lingers(self) -> bool:
        return self.fallen_power is not None

    def seen_by(self, player: int) -> Self:
        zones = {self.source, self.destination}
        sees_card = self.shown or zones & PUBLIC_ZONES or (player == self.owner and Zone.HAND in zones)
        return replace(
            self,
            uid=self.uid if can_follow(self.source, self.owner, player) else None,
            new_uid=self.new_uid if can_follow(self.destination, self.owner, player) else None,
            card=self.card if sees_card else None,
        )


@dataclass(frozen=True)
class CardDeparted(Event):
    """A destroyed card that stayed in the battle zone is now seen where it went."""

    uid: int
    owner: int


@dataclass(frozen=True)
class CardsEngaged(Event):
    uids: tuple[int, ...]


@dataclass(frozen=True)
class CardsReadied(Event):
    """At the start of a turn. The player's creatures also lose summoning sickness."""

    uids: tuple[int, ...]


@dataclass(frozen=True)
class EngagedByEffect(Event):
    """All at once, unlike mana that pays for a card."""

    uids: tuple[int, ...]


@dataclass(frozen=True)
class ReadiedByEffect(Event):
    uids: tuple[int, ...]


@dataclass(frozen=True)
class PowerChanged(Event):
    """Until the end of the turn, or until the creatures leave the battle zone."""

    uids: tuple[int, ...]
    amount: int
    # what each of them has now, at the same places
    powers: tuple[int, ...]


@dataclass(frozen=True)
class BlockingPrevented(Event):
    """Until the end of the turn, or until the creatures leave the battle zone."""

    uids: tuple[int, ...]


@dataclass(frozen=True)
class TurnEffectsEnded(Event):
    """What effects changed until the end of the turn is over for these creatures."""

    uids: tuple[int, ...]


@dataclass(frozen=True)
class Revealed(Event):
    """A card found in a deck, shown to both players before it goes to its owner's hand."""

    owner: int
    card: int


@dataclass(frozen=True)
class Shuffled(Event):
    """Every card in the deck has a new uid afterwards."""

    player: int


@dataclass(frozen=True)
class LookedAt(Event):
    """Safeguards that a player chose to look at, which both players see and keep knowing."""

    player: int
    uids: tuple[int, ...]
    # by uid
    cards: tuple[int, ...]


@dataclass(frozen=True)
class AttackDeclared(Event):
    attacker: int
    target: AttackTarget
    # the attacked creature or safeguards
    uids: tuple[int, ...]
    # as it attacks, Bloodthirst included, which the client shows while the attack is played
    attacker_power: int


@dataclass(frozen=True)
class StatesChanged(Event):
    """What auras and effects make of these creatures of the battle zones has changed."""

    states: tuple[CardState, ...]


@dataclass(frozen=True)
class EffectTargeted(Event):
    """The cards that an effect of `source` is about to act on, which are chosen for it or picked from a zone. Each
    owner is the owner of the uid at the same place."""

    # None for a player who can't follow the card whose effect it is any more
    source: int | None
    zone: Zone
    uids: tuple[int, ...]
    owners: tuple[int, ...]
    source_hidden_from: int | None = None

    def seen_by(self, player: int) -> Self:
        followed = [(uid, owner) for uid, owner in zip(self.uids, self.owners) if can_follow(self.zone, owner, player)]
        source = None if player == self.source_hidden_from else self.source
        uids, owners = tuple(uid for uid, _ in followed), tuple(owner for _, owner in followed)
        return replace(self, source=source, uids=uids, owners=owners)


@dataclass(frozen=True)
class Blocked(Event):
    attacker: int
    blocker: int
    # as it blocks, Fortify included, which the client shows while the battle is played
    blocker_power: int


@dataclass(frozen=True)
class BattleFought(Event):
    attacker: int
    defender: int
    attacker_power: int
    defender_power: int


@dataclass(frozen=True)
class ManaOnDestroyGranted(Event):
    uids: tuple[int, ...]


@dataclass(frozen=True)
class DecisionNeeded(Event):
    decision: Decision

    def seen_by(self, player: int) -> Self:
        return replace(self, decision=self.decision.seen_by(player))


@dataclass(frozen=True)
class GameOver(Event):
    result: Result
