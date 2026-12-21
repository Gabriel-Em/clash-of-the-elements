"""Follows a match event by event, to show every step between two states, and puts the events into words."""

from collections.abc import Callable, Mapping
from dataclasses import replace

from clash.cards import Card, Zone
from clash.client.match_texts import list_safeguards
from clash.rules import (
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    BlockingPrevented,
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    CardView,
    DecisionNeeded,
    EffectTargeted,
    EngagedByEffect,
    Event,
    FallenView,
    GameOver,
    LookedAt,
    ManaOnDestroyGranted,
    MatchView,
    PhaseChanged,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    Shuffled,
    SideView,
    StatesChanged,
    TurnEffectsEnded,
    TurnStarted,
    battle_row,
)
from clash.rules.events import PUBLIC_ZONES

SHOWN_ZONES = (Zone.HAND, Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS, Zone.GRAVEYARD)


def apply_event(view: MatchView, event: Event) -> MatchView:
    """The view after the event. The actions, the decision and the result stay as they were."""
    match event:
        case TurnStarted(player=player, turn=turn):
            return replace(view, active_player=player, turn=turn)
        case PhaseChanged(phase=phase):
            return replace(view, phase=phase)
        case CardMoved():
            side = "own" if event.owner == view.player else "opponent"
            before = getattr(view, side)
            after = _move_card(before, event, is_own=side == "own")
            return replace(view, **{side: replace(after, fallen=_fallen_after(before, event))})
        case StatesChanged(states=states):
            new = {state.uid: state for state in states}
            kept = tuple(state for state in view.states if state.uid not in new)
            view = replace(view, states=(*kept, *states))
            for sick in (True, False):
                uids = [state.uid for state in states if state.sick is sick]
                view = _change_cards(view, uids, summoning_sick=sick)
            return view
        case CardDeparted(uid=uid, owner=owner):
            side = "own" if owner == view.player else "opponent"
            before = getattr(view, side)
            return replace(view, **{side: replace(_arrive(before, uid), fallen=_without(before, uid))})
        case CardsEngaged(uids=uids):
            return _change_cards(view, uids, engaged=True)
        case ManaOnDestroyGranted(uids=uids):
            return _change_cards(view, uids, mana_on_destroy=True)
        case CardsReadied(uids=uids):
            view = _change_cards(view, uids, engaged=False)
            side = view.own if view.active_player == view.player else view.opponent
            return _change_cards(view, [card.uid for card in side.battle], summoning_sick=False)
        case ReadiedByEffect(uids=uids):
            return _change_cards(view, uids, engaged=False)
        case EngagedByEffect(uids=uids):
            return _change_cards(view, uids, engaged=True)
        case LookedAt(uids=uids, cards=cards):
            # without the cards, which only the one who looked gets, nothing is learned
            known = dict(zip(uids, cards))
            return (
                replace(view, own=_reveal(view.own, known), opponent=_reveal(view.opponent, known)) if cards else view
            )
        case (
            PowerChanged()
            | BlockingPrevented()
            | TurnEffectsEnded()
            | Revealed()
            | Shuffled()
            | AttackDeclared()
            | Blocked()
            | BattleFought()
            | EffectTargeted()
            | DecisionNeeded()
            | GameOver()
        ):
            # nothing that the next view doesn't bring
            return view
        case _:
            raise TypeError(f"no change is known for {event!r}")


def _move_card(side: SideView, event: CardMoved, is_own: bool) -> SideView:
    if event.source is Zone.DECK:
        side = replace(side, deck_count=side.deck_count - 1)
    else:
        remaining = tuple(other for other in getattr(side, event.source) if other.uid != event.uid)
        side = replace(side, **{event.source: remaining})
        if event.source is Zone.HAND:
            side = replace(side, hand_count=side.hand_count - 1)
    if event.destination is Zone.HAND:
        side = replace(side, hand_count=side.hand_count + 1)
        if not is_own:
            return side

    is_visible = event.destination in PUBLIC_ZONES or event.destination is Zone.HAND
    card = CardView(
        uid=event.new_uid,
        card=event.card if is_visible else None,
        engaged=False,
        summoning_sick=event.summoning_sick,
        mana_on_destroy=False,
        safeguard_number=event.safeguard_number,
    )
    return replace(side, **{event.destination: (*getattr(side, event.destination), card)})


def _fallen_after(side: SideView, event: CardMoved) -> tuple[FallenView, ...]:
    """The destroyed cards that are still seen in the battle zone once the card has moved."""
    if event.lingers:
        row = [card.uid for card in battle_row(side)]
        card = next(card for card in side.battle if card.uid == event.uid)
        kept = FallenView(event.new_uid, row.index(event.uid), card.engaged, event.fallen_power)
        return tuple(sorted((*side.fallen, kept), key=lambda fallen: fallen.index))
    if event.source is Zone.BATTLE or any(fallen.uid == event.uid for fallen in side.fallen):
        return _without(side, event.uid)
    return side.fallen


def _arrive(side: SideView, uid: int) -> SideView:
    """A destroyed card arrives where it went only now, on top of what went there meanwhile."""

    def last(cards: tuple[CardView, ...]) -> tuple[CardView, ...]:
        return tuple(sorted(cards, key=lambda card: card.uid == uid))

    return replace(side, graveyard=last(side.graveyard), mana=last(side.mana))


def _without(side: SideView, uid: int) -> tuple[FallenView, ...]:
    """Those to the right of the card close up, the destroyed ones among them too."""
    row = [card.uid for card in battle_row(side) if card.uid != uid]
    return tuple(replace(fallen, index=row.index(fallen.uid)) for fallen in side.fallen if fallen.uid != uid)


def _reveal(side: SideView, known: Mapping[int, int]) -> SideView:
    shown = tuple(replace(card, card=known.get(card.uid, card.card)) for card in side.safeguards)
    return replace(side, safeguards=shown)


def _change_cards(view: MatchView, uids, **changes) -> MatchView:
    uids = set(uids)

    def change(side: SideView) -> SideView:
        return replace(
            side,
            **{
                zone: tuple(replace(card, **changes) if card.uid in uids else card for card in getattr(side, zone))
                for zone in (Zone.MANA, Zone.BATTLE)
            },
        )

    return replace(view, own=change(view.own), opponent=change(view.opponent))


def describe_event(event: Event, view: MatchView, cards: Mapping[int, Card]) -> str | None:
    """One sentence about the event, for the player that the view belongs to. The view is the one before the event."""
    visible = {
        card.uid: card for side in (view.own, view.opponent) for zone in SHOWN_ZONES for card in getattr(side, zone)
    }

    def name(uid: int) -> str:
        return cards[visible[uid].card].name

    match event:
        case TurnStarted(player=player):
            return "Your turn begins." if player == view.player else "Your opponent's turn begins."
        case CardMoved():
            return _describe_move(event, event.owner == view.player, cards)
        case AttackDeclared(attacker=attacker, target=target, uids=uids):
            own = view.active_player == view.player
            whose = "your opponent's" if own else "your"
            if target is AttackTarget.PLAYER:
                what = "your opponent directly" if own else "you directly"
            elif target is AttackTarget.CREATURE:
                what = f"{whose} {name(uids[0])}"
            else:
                what = f"{whose} {list_safeguards([visible[uid].safeguard_number for uid in uids])}"
            return f"{'You attack' if own else 'Your opponent attacks'} {what} with {name(attacker)}."
        case Blocked(attacker=attacker, blocker=blocker):
            return f"{name(blocker)} blocks {name(attacker)}."
        case EffectTargeted(source=source, uids=uids) if uids:
            # of a card that can't be followed any more, the name isn't known
            what = "An effect" if source is None else name(source)
            return f"{what} targets {_list_targets([visible[uid] for uid in uids], cards)}."
        case Revealed(owner=owner, card=card):
            return f"{'You reveal' if owner == view.player else 'Your opponent reveals'} {cards[card].name}."
        case Shuffled(player=player):
            return "You shuffle your deck." if player == view.player else "Your opponent shuffles their deck."
        case LookedAt(player=player, uids=uids):
            numbers = {
                card.uid: card.safeguard_number for side in (view.own, view.opponent) for card in side.safeguards
            }
            own_side = {card.uid for card in view.own.safeguards}
            looker = player == view.player
            groups = []
            for mine in (True, False):
                looked = [numbers[uid] for uid in uids if (uid in own_side) == mine]
                if looked:
                    whose = "your" if mine else ("your opponent's" if looker else "their")
                    groups.append(f"{whose} {list_safeguards(looked)}")
            return f"{'You look' if looker else 'Your opponent looks'} at {' and '.join(groups)}."
        case PowerChanged(uids=uids, amount=amount):
            subject = name(uids[0]) + " gets" if len(uids) == 1 else f"{len(uids)} creatures get"
            return f"{subject} {amount:+} power until the end of the turn."
        case BlockingPrevented(uids=uids):
            subject = name(uids[0]) if len(uids) == 1 else f"{len(uids)} creatures"
            return f"{subject} can't block until the end of the turn."
        case (
            PhaseChanged()
            | CardDeparted()
            | CardsEngaged()
            | CardsReadied()
            | StatesChanged()
            | EngagedByEffect()
            | ReadiedByEffect()
            | EffectTargeted()
            | BattleFought()
            | ManaOnDestroyGranted()
            | TurnEffectsEnded()
            | DecisionNeeded()
            | GameOver()
        ):
            # these are only shown
            return None
        case _:
            raise TypeError(f"no words are known for {event!r}")


def _list_targets(targets: list[CardView], cards: Mapping[int, Card]) -> str:
    """For example "June", "safeguard 2" or "3 cards": whatever the player can tell about them."""
    if len(targets) > 2:
        return f"{len(targets)} cards"
    names = [
        cards[card.card].name
        if card.card
        else f"safeguard {card.safeguard_number}"
        if card.safeguard_number
        else "a card"
        for card in targets
    ]
    return " and ".join(names)


def _describe_move(event: CardMoved, own: bool, cards: Mapping[int, Card]) -> str | None:
    who, has, whose = ("You", "", "your") if own else ("Your opponent", "s", "their")
    card = cards[event.card].name if event.card else "a card"
    subject = cards[event.card].name if event.card else "The card"
    descriptions: Mapping[tuple[Zone, Zone], Callable[[], str]] = {
        (Zone.DECK, Zone.HAND): lambda: f"{who} draw{has} a card.",
        (Zone.DECK, Zone.SAFEGUARDS): lambda: f"{who} add{has} a card to {whose} safeguards.",
        (Zone.HAND, Zone.MANA): lambda: f"{who} play{has} {card} as mana.",
        (Zone.HAND, Zone.BATTLE): lambda: f"{who} play{has} {card}.",
        (Zone.SAFEGUARDS, Zone.HAND): lambda: f"{who} take{has} the broken safeguard to {whose} hand.",
        (Zone.SAFEGUARDS, Zone.BATTLE): lambda: f"{who} play{has} {card} from a broken safeguard.",
        (Zone.SAFEGUARDS, Zone.GRAVEYARD): lambda: (
            f"{subject} is crushed." if event.crushed else f"{subject} goes from {whose} safeguards to the graveyard."
        ),
        (Zone.BATTLE, Zone.GRAVEYARD): lambda: f"{subject} goes to the graveyard.",
        (Zone.HAND, Zone.GRAVEYARD): lambda: f"{who} discard{has} {card}.",
        (Zone.DECK, Zone.GRAVEYARD): lambda: f"{subject} goes to {whose} graveyard.",
    }
    if event.shown and event.destination is Zone.HAND:
        # it has just been said that it is revealed
        return None
    if event.lingers:
        return f"{subject} is destroyed."
    if describe := descriptions.get((event.source, event.destination)):
        return describe()
    owner = "your" if own else "your opponent's"
    return f"{subject} goes to {owner} {'hand' if event.destination is Zone.HAND else event.destination + ' zone'}."
