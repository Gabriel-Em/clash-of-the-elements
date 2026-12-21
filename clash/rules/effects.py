"""What the effects of cards do to a match. Part of the engine: it works through the match's own basic changes."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from clash.cards import Ability, Action, CardType, Condition, Effect, Side, State, Trigger, Zone
from clash.rules.events import (
    BlockingPrevented,
    Decision,
    DecisionKind,
    EffectTargeted,
    EngagedByEffect,
    LookedAt,
    ManaOnDestroyGranted,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    can_follow,
)

if TYPE_CHECKING:
    from clash.rules.match import CardInstance, Flow, Match


@dataclass(frozen=True)
class Modifier:
    """What an effect changed about a creature until the end of the turn."""

    # the uid of the card whose effect it is
    source: int
    power: int = 0
    prevents_blocking: bool = False


def uids_of(instances: Iterable[CardInstance]) -> tuple[int, ...]:
    return tuple(instance.uid for instance in instances)


def resolve(match: Match, effect: Effect, source: CardInstance, object_number: int) -> Flow:
    """The object number is the one that the source had when the effect triggered."""
    if not holds(match, effect, source):
        return
    if effect.action is Action.DRAW:
        assert effect.count is not None, "a draw says how many cards"
        for _ in range(effect.count):
            match._draw(source.owner)
        return
    if effect.action is Action.SEARCH:
        yield from _search(match, effect, source)
        return

    if effect.itself:
        stayed = source.zone is Zone.BATTLE and source.object_number == object_number
        targets = [source] if stayed else []
    else:
        targets = _valid_targets(match, effect, source)
    if targets and effect.zone in (Zone.DECK, Zone.HAND) and effect.count is not None and not effect.itself:
        # nothing to choose from: the top of a deck, or at random from a hand
        amount = min(effect.count, len(targets))
        targets = match._rng.sample(targets, amount) if effect.at_random else targets[:amount]
    elif targets and effect.count is not None and not effect.itself:
        amount = min(effect.count, len(targets))
        kind = DecisionKind.LOOK if effect.action is Action.LOOK else DecisionKind.CHOOSE_CARDS
        targets = yield Decision(
            source.owner, kind, uids_of(targets), amount, amount, source.uid, effect, source_hidden_from=_blind(source)
        )
    if not targets:
        return
    # what is taken by chance is shown on its way instead of being pointed at
    if effect.count is not None and not effect.itself and not effect.at_random:
        assert effect.zone is not None, "an effect on other cards says where they are"
        owners = tuple(target.owner for target in targets)
        match._events.append(EffectTargeted(source.uid, effect.zone, uids_of(targets), owners, _blind(source)))

    match effect.action:
        case Action.DESTROY:
            match._destroy(targets)
        case Action.MOVE:
            assert effect.destination is not None, "a move says where to"
            for target in targets:
                if effect.destination is Zone.BATTLE:
                    yield from match._enter_battle(target)
                else:
                    match._move(target, effect.destination, shown=effect.at_random)
        case Action.GRANT_MANA_ON_DESTROY:
            for target in targets:
                target.mana_on_destroy = True
            match._events.append(ManaOnDestroyGranted(uids_of(targets)))
        case Action.MODIFY_POWER:
            for target in targets:
                target.modifiers.append(Modifier(source.uid, power=effect.amount))
            powers = tuple(match.power(target) if target.is_creature else 0 for target in targets)
            match._events.append(PowerChanged(uids_of(targets), effect.amount, powers))
        case Action.PREVENT_BLOCKING:
            for target in targets:
                target.modifiers.append(Modifier(source.uid, prevents_blocking=True))
            match._events.append(BlockingPrevented(uids_of(targets)))
        case Action.ENGAGE:
            for target in targets:
                target.engaged = True
            match._events.append(EngagedByEffect(uids_of(targets)))
        case Action.READY:
            for target in targets:
                target.engaged = False
            match._events.append(ReadiedByEffect(uids_of(targets)))
        case Action.LOOK:
            for known in match._known:
                known.update(uids_of(targets))
            match._events.append(LookedAt(source.owner, uids_of(targets), tuple(target.card.id for target in targets)))
        case _:
            raise TypeError(f"nothing carries out {effect.action!r}")


def _blind(source: CardInstance) -> int | None:
    """The player who can't follow the card whose effect it is, such as after it has returned to a hand, and so must not
    be sent its number."""
    players = [player for player in (0, 1) if not can_follow(source.zone, source.owner, player)]
    return players[0] if players else None


def holds(match: Match, effect: Effect, source: CardInstance) -> bool:
    """Whether what the effect asks for is true now."""
    player = source.owner
    match effect.condition:
        case None:
            return True
        case Condition.MANA:
            return len(match.zones[player][Zone.MANA]) >= effect.minimum_mana
        case Condition.SPELL_PLAYED:
            return player in match._spells_played
        case Condition.ENEMY_ENGAGED:
            return any(card.engaged for card in match.zones[1 - player][Zone.BATTLE] if card.is_creature)
        case _:
            raise TypeError(f"nothing checks {effect.condition!r}")


def _valid_targets(match: Match, effect: Effect, source: CardInstance) -> list[CardInstance]:
    owners = _affected_players(match, effect, source)
    assert effect.zone is not None, "an effect on other cards says where they are"
    return [
        card for owner in owners for card in match.zones[owner][effect.zone] if _is_target(match, effect, source, card)
    ]


def _affected_players(match: Match, effect: Effect, source: CardInstance) -> list[int]:
    assert effect.side is not None, "an effect on other cards says whose"
    return {
        Side.OWN: [source.owner],
        Side.OPPONENT: [1 - source.owner],
        Side.BOTH: [source.owner, 1 - source.owner],
    }[effect.side]


def _is_target(match: Match, effect: Effect, source: CardInstance, card: CardInstance, entered: bool = False) -> bool:
    """Entered: the card is looked at as if it were already in the battle zone, with its printed power."""
    # only ready creatures can be engaged, and only engaged ones readied
    state = {Action.ENGAGE: State.READY, Action.READY: State.ENGAGED}.get(effect.action, effect.state)
    # only compared for creatures
    power = 0
    if card.is_creature:
        power = cast(int, card.card.power) if entered else match.power(card)
    if match.is_broken(card):
        return False
    if effect.action is Action.LOOK and match.knows(source.owner, card.uid):
        return False
    return (
        effect.card_type in (None, card.card.type)
        and (effect.max_power is None or (card.is_creature and power <= effect.max_power))
        and (effect.max_cost is None or card.card.cost <= effect.max_cost)
        and (state is None or (card.engaged and not entered) == (state is State.ENGAGED))
        and (not effect.lower_power or (card.is_creature and power < match.power(source)))
        and not (effect.others_only and card is source)
    )


def _search(match: Match, effect: Effect, source: CardInstance) -> Flow:
    """Asked even when nothing matches, as whether something does is the owner's secret."""
    assert effect.count is not None, "a search says how many cards"
    # by what the cards are, as the order of the deck must not be seen
    deck = sorted(match.zones[source.owner][Zone.DECK], key=lambda card: (card.card.cost, card.card.name, card.uid))
    matching = [card for card in deck if effect.card_type in (None, card.card.type)]
    groups: tuple[tuple[int, ...], ...] = ()
    if effect.one_of_each:
        by_type = (uids_of(card for card in matching if card.card.type is kind) for kind in CardType)
        groups = tuple(group for group in by_type if group)
    amount = len(groups) if effect.one_of_each else min(effect.count, len(matching))
    found = yield Decision(
        source.owner,
        DecisionKind.SEARCH,
        uids_of(matching),
        amount,
        amount,
        source.uid,
        effect,
        cards=tuple(card.card.id for card in matching),
        others=tuple(card.card.id for card in deck if card not in matching),
        groups=groups,
        source_hidden_from=_blind(source),
    )
    # all revealed before any moves, so that they are shown together
    match._events += [Revealed(source.owner, card.card.id) for card in found]
    for card in found:
        match._move(card, Zone.HAND, shown=True)
    match._shuffle(source.owner)


def lacks_targets(match: Match, card: CardInstance) -> bool:
    """Whether every effect of the card, once played, would find nothing. A creature counts itself."""
    # a Circuit card that would not work once played is not warned about: its keyword says so
    battle = match.zones[card.owner][Zone.BATTLE]
    if Ability.CIRCUIT in card.card.abilities and not any(Ability.CIRCUIT in other.card.abilities for other in battle):
        return False
    effects = [effect for effect in card.card.effects if effect.trigger is Trigger.PLAY]
    return bool(effects) and not any(_finds_something(match, effect, card) for effect in effects)


def _finds_something(match: Match, effect: Effect, card: CardInstance) -> bool:
    if effect.itself:
        return True
    if effect.action is Action.DRAW:
        return bool(match.zones[card.owner][Zone.DECK])
    if effect.zone in (Zone.DECK, Zone.HAND):
        # only whether there are cards: what they are is secret, and the player is told the answer
        owners = _affected_players(match, effect, card)
        return any(other is not card for owner in owners for other in match.zones[owner][effect.zone])
    if _valid_targets(match, effect, card):
        return True
    itself = card.is_creature and effect.zone is Zone.BATTLE and effect.side is not Side.OPPONENT
    return itself and _is_target(match, effect, card, card, entered=True)
