"""Plays random matches and checks after every command what must always be true."""

import random
from collections import Counter
from copy import deepcopy
from dataclasses import fields, is_dataclass, replace

import pytest
from table import CARDS, ME, OPPONENT

from clash.cards import Ability, CardType, Zone
from clash.cards.decks import DECK_SIZE, MAX_COPIES, load_premade_decks, load_testing_decks
from clash.client.match_events import apply_event
from clash.rules import (
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    DecisionKind,
    DecisionNeeded,
    EngagedByEffect,
    GameOver,
    IllegalMove,
    LookedAt,
    ManaOnDestroyGranted,
    Match,
    PhaseChanged,
    ReadiedByEffect,
    TurnStarted,
    view_for,
)

TURN_LIMIT = 200
SHOWN_ZONES = [Zone.HAND, Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS, Zone.GRAVEYARD]
# every number that is not listed here counts as the number of a card, so that a new field can't hide a leak
OTHER_NUMBERS = frozenset(
    "player turn owner active_player winner card revealed_card safeguard_number deck_count hand_count minimum maximum"
    " attacker_power defender_power count max_power max_cost minimum_mana amount power cost bloodthirst"
    " index fallen_power others".split()
)


def card_numbers(value, field=None):
    """The numbers of cards anywhere in something that is sent to a player."""
    if field in OTHER_NUMBERS:
        return
    if is_dataclass(value):
        for part in fields(value):
            # how many safeguards an attack takes, unlike the safeguards of a side
            if part.name != "safeguards" or type(getattr(value, part.name)) is not int:
                yield from card_numbers(getattr(value, part.name), part.name)
    elif isinstance(value, tuple):
        for item in value:
            yield from card_numbers(item)
    elif type(value) is int:
        yield value


class Spectator:
    """Follows a match from one player's side using only the first view and the events that player receives."""

    def __init__(self, match, player):
        self.player = player
        view = view_for(match, player)
        # what the client shows while it plays the animations
        self.view = view
        self.cards = {}
        self.zones = {}
        self.hand_counts = {player: view.own.hand_count, 1 - player: view.opponent.hand_count}
        for owner, side in ((player, view.own), (1 - player, view.opponent)):
            for zone in SHOWN_ZONES:
                self.zones[owner, zone] = [card.uid for card in getattr(side, zone)]
                for card in getattr(side, zone):
                    self.cards[card.uid] = card.card
            self.zones[owner, Zone.DECK] = side.deck_count
        self.engaged, self.granted = set(), set()
        self.turn = (view.turn, view.active_player, view.phase)
        self.decision = view.decision
        self.result = view.result

    def follow(self, events):
        self.decision = None
        for event in (event.seen_by(self.player) for event in events):
            self.view = apply_event(self.view, event)
            match event:
                case CardMoved(
                    uid=uid, new_uid=new_uid, owner=owner, source=source, destination=destination, card=card
                ):
                    if source is Zone.HAND:
                        self.hand_counts[owner] -= 1
                    if destination is Zone.HAND:
                        self.hand_counts[owner] += 1
                    if source is Zone.DECK:
                        self.zones[owner, source] -= 1
                    elif source is not Zone.HAND or owner == self.player:
                        self.zones[owner, source].remove(uid)
                    if destination is not Zone.HAND or owner == self.player:
                        self.zones[owner, destination].append(new_uid)
                        self.cards[new_uid] = card
                    self.engaged.discard(uid)
                    self.granted.discard(uid)
                case CardDeparted(uid=uid, owner=owner):
                    # a destroyed card that was waited for arrives last
                    for zone in (Zone.GRAVEYARD, Zone.MANA):
                        if uid in self.zones[owner, zone]:
                            self.zones[owner, zone].remove(uid)
                            self.zones[owner, zone].append(uid)
                case LookedAt(uids=uids, cards=cards):
                    self.cards.update(zip(uids, cards))
                case CardsEngaged(uids=uids):
                    self.engaged.update(uids)
                case CardsReadied(uids=uids) | ReadiedByEffect(uids=uids):
                    self.engaged.difference_update(uids)
                case EngagedByEffect(uids=uids):
                    self.engaged.update(uids)
                case ManaOnDestroyGranted(uids=uids):
                    self.granted.update(uids)
                case TurnStarted(player=player, turn=turn):
                    self.turn = (turn, player, self.turn[2])
                case PhaseChanged(phase=phase):
                    self.turn = (*self.turn[:2], phase)
                case DecisionNeeded(decision=decision):
                    self.decision = decision
                case GameOver(result=result):
                    self.result = result

    def check(self, match):
        view = view_for(match, self.player)
        # what auras and effects make of the cards only comes with views, never from events
        derived = dict(decision=view.decision, actions=view.actions, result=view.result, states=view.states)
        assert replace(self.view, **derived) == view
        assert self.turn == (view.turn, view.active_player, view.phase)
        assert (self.decision, self.result) == (view.decision, view.result)
        for owner, side in ((self.player, view.own), (1 - self.player, view.opponent)):
            assert self.zones[owner, Zone.DECK] == side.deck_count
            assert self.hand_counts[owner] == side.hand_count == len(match.zones[owner][Zone.HAND])
            # the opponent's hand is only a number, even cards that were seen on their way there
            assert owner == self.player or side.hand == ()
            for zone in SHOWN_ZONES:
                shown = getattr(side, zone)
                assert self.zones[owner, zone] == [card.uid for card in shown]
                for card in shown:
                    assert (card.uid in self.engaged, card.uid in self.granted) == (card.engaged, card.mana_on_destroy)
                    assert self.cards[card.uid] == card.card


def check_rules(match, owned_cards):
    for player in (ME, OPPONENT):
        instances = [(zone, card) for zone, cards in match.zones[player].items() for card in cards]
        assert Counter((id(card), card.card.id) for _, card in instances) == owned_cards[player]
        assert len({card.uid for _, card in instances}) == len(instances)
        numbers = [card.safeguard_number for card in match.zones[player][Zone.SAFEGUARDS]]
        assert len(set(numbers)) == len(numbers)
        for zone, card in instances:
            assert (card.zone, card.owner) == (zone, player)
            assert not card.engaged or zone in (Zone.MANA, Zone.BATTLE)
            assert not (card.summoning_sick or card.mana_on_destroy) or zone is Zone.BATTLE
            assert (card.safeguard_number is not None) == (zone is Zone.SAFEGUARDS)
            assert not card.engaged or zone is Zone.MANA or card.card.type is CardType.CREATURE

    if match.result:
        assert match.decision is None
        return
    if match.decision:
        decision = match.decision
        assert 0 <= decision.minimum <= decision.maximum <= len(decision.options)
        assert len(set(decision.options)) == len(decision.options)
    else:
        actions = match.actions(match.active_player)
        # only a reckless creature that can attack keeps the turn from ending
        assert actions.next_phase or actions.end_turn or reckless_attacks(match, actions)


def reckless_attacks(match, actions):
    battle = {card.uid: card for card in match.zones[match.active_player][Zone.BATTLE]}
    return [attack for attack in actions.attacks if Ability.RECKLESS in match.abilities(battle[attack.attacker])]


def random_deck(rng):
    return Counter(rng.sample([card_id for card_id in CARDS for _ in range(MAX_COPIES)], DECK_SIZE))


def random_command(match, rng, attack_rate):
    """Returns a legal command."""
    if match.decision:
        decision = match.decision
        if decision.groups:
            return match.answer, (decision.player, [rng.choice(group) for group in decision.groups])
        amount = rng.randint(decision.minimum, decision.maximum)
        return match.answer, (decision.player, rng.sample(decision.options, amount))

    player = match.active_player
    actions = match.actions(player)
    forced = not (actions.next_phase or actions.end_turn)
    if forced or rng.random() < (attack_rate if actions.attacks else 0.9):
        if actions.play_as_mana:
            return match.play_mana, (player, rng.choice(actions.play_as_mana))
        if actions.play:
            uid = rng.choice(actions.play)
            return match.play_card, (player, uid, random_payment(match, player, uid, actions.ready_mana, rng))
        if actions.attacks:
            attack = rng.choice(actions.attacks)
            if attack.player:
                return match.attack_player, (player, attack.attacker)
            if attack.creatures and (not attack.safeguards or rng.random() < 0.4):
                return match.attack_creature, (player, attack.attacker, rng.choice(attack.creatures))
            safeguards = [card.uid for card in match.zones[1 - player][Zone.SAFEGUARDS]]
            return match.attack_safeguards, (player, attack.attacker, rng.sample(safeguards, attack.safeguards))
    return (match.next_phase if actions.next_phase else match.end_turn), (player,)


def random_payment(match, player, uid, ready_mana, rng):
    mana = {card.uid: card.card for card in match.zones[player][Zone.MANA]}
    instance = next(c for c in match.zones[player][Zone.HAND] if c.uid == uid)
    card = instance.card
    first = rng.choice([m for m in ready_mana if mana[m].element == card.element])
    others = [m for m in ready_mana if m != first]
    return [first, *rng.sample(others, match.cost(instance) - 1)]


def try_illegal_commands(match, rng):
    """Whatever the player who is not to act tries, it is rejected and changes nothing."""
    before = view_for(match, ME), view_for(match, OPPONENT)
    waiting = 1 - (match.decision.player if match.decision else match.active_player)
    real = [card.uid for zones in match.zones for zone in zones.values() for card in zone]
    uids = [rng.choice([-1, *real]) for _ in range(rng.randint(0, 3))]
    for command, arguments in [
        (match.next_phase, (waiting,)),
        (match.end_turn, (waiting,)),
        (match.answer, (waiting, uids)),
        (match.play_mana, (waiting, rng.choice(real))),
        (match.play_card, (waiting, rng.choice(real), uids)),
        (match.attack_safeguards, (waiting, rng.choice(real), uids)),
        (match.attack_creature, (waiting, rng.choice(real), rng.choice(real))),
        (match.attack_player, (waiting, rng.choice(real))),
    ]:
        with pytest.raises(IllegalMove):
            command(*arguments)
    assert (view_for(match, ME), view_for(match, OPPONENT)) == before


def play_random_match(seed, started=lambda match: None, watch=lambda match, events: None, decks=None):
    """The functions are called when the match starts, and after every command. Without decks, they are random."""
    rng = random.Random(seed)
    match = Match(decks or (random_deck(rng), random_deck(rng)), CARDS, rng)
    # in some matches nobody attacks much until a deck has run out
    patient = rng.random() < 0.3
    owned = [Counter((id(c), c.card.id) for zone in match.zones[p].values() for c in zone) for p in (ME, OPPONENT)]
    assert [sum(cards.values()) for cards in owned] == [40, 40]
    spectators = [Spectator(match, player) for player in (ME, OPPONENT)]
    started(match)

    while not match.result and match.turn <= TURN_LIMIT:
        try_illegal_commands(match, rng)
        waiting = patient and all(zones[Zone.DECK] for zones in match.zones)
        command, arguments = random_command(match, rng, attack_rate=0.02 if waiting else 0.9)
        events = command(*arguments)
        check_rules(match, owned)
        watch(match, events)
        for spectator in spectators:
            spectator.follow(events)
            spectator.check(match)
    return match


# a match that both decks run out in, and nobody can win after: draws are too rare for a hundred seeds to hold one
DRAWN_SEED = 599


@pytest.mark.slow
def test_random_matches_keep_every_rule():
    matches = [play_random_match(seed) for seed in (*range(100), DRAWN_SEED)]

    assert all(match.result for match in matches)
    reasons = Counter(match.result.reason for match in matches)
    assert set(reasons) == {"attack", "draw"}
    assert reasons["attack"] >= 90
    assert any(not zones[Zone.DECK] for match in matches for zones in match.zones)


@pytest.mark.slow
def test_no_hidden_card_has_a_number_that_the_player_was_ever_sent():
    for seed in range(60):
        sent = {ME: set(), OPPONENT: set()}

        def watch(match, events=()):
            for player in (ME, OPPONENT):
                for value in (*(event.seen_by(player) for event in events), view_for(match, player)):
                    sent[player].update(card_numbers(value))
                unknown = [(1 - player, Zone.HAND), (1 - player, Zone.DECK)]
                # whoever searches their deck is sent its cards' numbers, which the shuffle then replaces
                decision = match.decision
                if not (decision and decision.kind is DecisionKind.SEARCH and decision.player == player):
                    unknown.append((player, Zone.DECK))
                for owner, zone in unknown:
                    known = sent[player] & {card.uid for card in match.zones[owner][zone]}
                    assert not known, f"seed {seed}: player {player} can follow cards in the {zone} of player {owner}"

        play_random_match(seed, started=watch, watch=watch)


def test_matches_go_on_with_empty_decks():
    decks = list(load_premade_decks(CARDS).values())
    match = Match((decks[0], decks[1]), CARDS, random.Random(5))

    def pass_turn():
        match.next_phase(match.active_player)
        match.next_phase(match.active_player)
        match.end_turn(match.active_player)

    # nobody plays anything, so both decks are empty from turn 61 on
    for _ in range(69):
        pass_turn()

    for player in (ME, OPPONENT):
        assert (len(match.zones[player][Zone.DECK]), len(match.zones[player][Zone.HAND])) == (0, 35)
    assert match.result is None
    pass_turn()
    assert match.result.reason == "draw"


@pytest.mark.slow
def test_random_matches_with_the_testing_decks_keep_every_rule():
    decks = list(load_testing_decks(CARDS).values())

    for seed, pair in enumerate((first, second) for first in decks for second in decks):
        assert play_random_match(seed, decks=pair).result


def test_skipping_a_phase_is_the_same_as_passing_it_and_then_moving():
    """The two commands are the reference for the one that advances."""
    compared = Counter()

    def at_once_and_step_by_step(match, player, passes, name, *arguments):
        at_once, stepwise = deepcopy(match), deepcopy(match)
        events = getattr(at_once, name)(player, *arguments, advance=True)
        expected = []
        for _ in range(passes):
            expected += stepwise.next_phase(player)
        expected += getattr(stepwise, name)(player, *arguments)
        assert events == expected
        players = (ME, OPPONENT)
        assert [view_for(at_once, each) for each in players] == [view_for(stepwise, each) for each in players]
        compared[name] += 1

    for seed in range(12):
        rng = random.Random(seed)
        match = Match((random_deck(rng), random_deck(rng)), CARDS, random.Random(seed))
        for _ in range(250):
            if match.result:
                break
            player = match.active_player
            actions = match.actions(player)
            if not match.decision and match.phase.value in ("mana", "summon"):
                in_mana = match.phase.value == "mana"
                if in_mana:
                    for payment in actions.payments:
                        assert payment.uid in actions.next_play
                        at_once_and_step_by_step(match, player, 1, "play_card", payment.uid, list(payment.mana))
                for attack in actions.next_attacks:
                    passes = 2 if in_mana else 1
                    if attack.safeguards:
                        chosen = [card.uid for card in match.zones[1 - player][Zone.SAFEGUARDS][: attack.safeguards]]
                        at_once_and_step_by_step(match, player, passes, "attack_safeguards", attack.attacker, chosen)
                    if attack.player:
                        at_once_and_step_by_step(match, player, passes, "attack_player", attack.attacker)
                    for creature in attack.creatures:
                        at_once_and_step_by_step(match, player, passes, "attack_creature", attack.attacker, creature)
            command, arguments = random_command(match, rng, attack_rate=0.8)
            command(*arguments)

    assert min(compared[name] for name in ("play_card", "attack_safeguards", "attack_creature")) > 20, compared
