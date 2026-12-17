"""The complete state of a match as one player may see it, used to show the board and to rejoin a match."""

from dataclasses import dataclass

from clash.cards import Zone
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
class SideView:
    deck_count: int
    hand_count: int
    # empty for the opponent: numbered cards would show when each card that is played came into the hand
    hand: tuple[CardView, ...]
    mana: tuple[CardView, ...]
    battle: tuple[CardView, ...]
    safeguards: tuple[CardView, ...]
    graveyard: tuple[CardView, ...]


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
