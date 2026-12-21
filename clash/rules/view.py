"""The complete state of a match as one player may see it, used to show the board and to rejoin a match."""

from dataclasses import dataclass, replace

from clash.cards import Ability, Zone
from clash.rules.events import PUBLIC_ZONES, Decision, Phase, Result
from clash.rules.match import Actions, CardInstance, Match


@dataclass(frozen=True)
class CardView:
    uid: int
    # id in the card collection, None for a face-down card
    card: int | None
    engaged: bool
    # can't attack yet
    summoning_sick: bool
    mana_on_destroy: bool
    safeguard_number: int | None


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


@dataclass(frozen=True)
class FallenView:
    """A destroyed card that is still to be seen in the battle zone. It is also in the zone that it went to."""

    uid: int
    # its place in the row of the battle zone, the other such cards included
    index: int
    engaged: bool
    power: int


@dataclass(frozen=True)
class SideView:
    deck_count: int
    hand_count: int
    # empty for the opponent: numbered cards would show when each card that is played came into the hand
    hand: tuple[CardView, ...]
    mana: tuple[CardView, ...]
    battle: tuple[CardView, ...]
    safeguards: tuple[CardView, ...]
    graveyard: tuple[CardView, ...]
    # from left to right
    fallen: tuple[FallenView, ...] = ()


def battle_row(side: SideView) -> list[CardView]:
    """The cards that are seen in the battle zone, from left to right."""
    row = list(side.battle)
    if side.fallen:
        gone = {card.uid: card for card in (*side.graveyard, *side.mana)}
        for fallen in side.fallen:
            card = replace(gone[fallen.uid], engaged=fallen.engaged, mana_on_destroy=False)
            row.insert(fallen.index, card)
    return row


@dataclass(frozen=True)
class MatchView:
    # the player this view belongs to
    player: int
    turn: int
    active_player: int
    phase: Phase
    own: SideView
    opponent: SideView
    decision: Decision | None
    actions: Actions
    result: Result | None
    # of the creatures in both battle zones, and of the cards in the player's own hand
    states: tuple[CardState, ...] = ()


def view_for(match: Match, player: int) -> MatchView:
    return MatchView(
        player=player,
        turn=match.turn,
        active_player=match.active_player,
        phase=match.phase,
        own=_side(match, player, player),
        opponent=_side(match, 1 - player, player),
        decision=match.decision.seen_by(player) if match.decision else None,
        actions=match.actions(player),
        result=match.result,
        states=tuple(
            _state(match, instance)
            for instance in (
                *match.zones[player][Zone.HAND],
                *match.zones[player][Zone.BATTLE],
                *match.zones[1 - player][Zone.BATTLE],
            )
        ),
    )


def _state(match: Match, instance: CardInstance) -> CardState:
    creature = instance.is_creature
    return CardState(
        uid=instance.uid,
        power=match.power(instance) if creature else None,
        abilities=tuple(sorted(match.abilities(instance))),
        bloodthirst=match.bloodthirst(instance),
        bonuses=tuple(Bonus(*bonus) for bonus in match.bonuses(instance)),
        cannot_block=any(modifier.prevents_blocking for modifier in instance.modifiers),
        cost=match.cost(instance),
    )


def _side(match: Match, owner: int, viewer: int) -> SideView:
    own = owner == viewer
    visible = PUBLIC_ZONES | {Zone.HAND} if own else PUBLIC_ZONES
    zones = match.zones[owner]

    def show(zone: Zone) -> tuple[CardView, ...]:
        # a face-down safeguard is known to whoever looked at it
        return tuple(
            _card(match, instance, zone in visible or match.knows(viewer, instance.uid)) for instance in zones[zone]
        )

    return SideView(
        deck_count=len(zones[Zone.DECK]),
        hand_count=len(zones[Zone.HAND]),
        hand=show(Zone.HAND) if own else (),
        mana=show(Zone.MANA),
        battle=show(Zone.BATTLE),
        safeguards=show(Zone.SAFEGUARDS),
        graveyard=show(Zone.GRAVEYARD),
        fallen=tuple(
            FallenView(fallen.instance.uid, fallen.index, fallen.engaged, fallen.power)
            for fallen in match.fallen(owner)
        ),
    )


def _card(match: Match, instance: CardInstance, visible: bool) -> CardView:
    return CardView(
        uid=instance.uid,
        card=instance.card.id if visible else None,
        engaged=instance.engaged,
        summoning_sick=match.is_sick(instance),
        mana_on_destroy=instance.mana_on_destroy,
        safeguard_number=instance.safeguard_number,
    )
