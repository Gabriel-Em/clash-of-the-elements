"""Plays random matches and checks after every command what must always be true."""

import random
from collections import Counter
from dataclasses import replace

import pytest
from table import CARDS, ME, OPPONENT

from clash.cards import CardType, Zone
from clash.cards.decks import DECK_SIZE, MAX_COPIES, load_premade_decks
from clash.client.match_events import apply_event
from clash.rules import (
    CardMoved,
    CardsEngaged,
    CardsReadied,
    DecisionNeeded,
    GameOver,
    IllegalMove,
    ManaOnDestroyGranted,
    Match,
    PhaseChanged,
    TurnStarted,
    view_for,
)

TURN_LIMIT = 200
SHOWN_ZONES = [Zone.HAND, Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS, Zone.GRAVEYARD]


class Spectator:
    """Follows a match from one player's side using only the first view and the events that player receives."""

    def __init__(self, match, player):
        self.player = player
        view = view_for(match, player)
        # what the client shows while it plays the animations
        self.view = view
        self.cards = {}
        self.zones = {}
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
                case CardMoved(uid=uid, owner=owner, source=source, destination=destination, card=card):
                    if source is Zone.DECK:
                        self.zones[owner, source] -= 1
                    else:
                        self.zones[owner, source].remove(uid)
                    self.zones[owner, destination].append(uid)
                    self.cards[uid] = card
                    self.engaged.discard(uid)
                    self.granted.discard(uid)
                case CardsEngaged(uids=uids):
                    self.engaged.update(uids)
                case CardsReadied(uids=uids):
                    self.engaged.difference_update(uids)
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
        assert replace(self.view, decision=view.decision, actions=view.actions, result=view.result) == view
        assert self.turn == (view.turn, view.active_player, view.phase)
        assert (self.decision, self.result) == (view.decision, view.result)
        for owner, side in ((self.player, view.own), (1 - self.player, view.opponent)):
            assert self.zones[owner, Zone.DECK] == side.deck_count
            for zone in SHOWN_ZONES:
                shown = getattr(side, zone)
                assert self.zones[owner, zone] == [card.uid for card in shown]
                for card in shown:
                    assert (card.uid in self.engaged, card.uid in self.granted) == (card.engaged, card.mana_on_destroy)
                    # the opponent's hand is not shown, even cards that were seen on their way there
                    if not (zone is Zone.HAND and owner != self.player):
                        assert self.cards[card.uid] == card.card


def check_rules(match, owned_cards):
    for player in (ME, OPPONENT):
        instances = [(zone, card) for zone, cards in match.zones[player].items() for card in cards]
        assert Counter((card.uid, card.card.id) for _, card in instances) == owned_cards[player]
        assert len(match.zones[player][Zone.SAFEGUARDS]) <= 5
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
        assert actions.next_phase or actions.end_turn


def random_deck(rng):
    return Counter(rng.sample([card_id for card_id in CARDS for _ in range(MAX_COPIES)], DECK_SIZE))


def random_command(match, rng, attack_rate):
    """Returns a legal command."""
    if match.decision:
        decision = match.decision
        amount = rng.randint(decision.minimum, decision.maximum)
        return match.answer, (decision.player, rng.sample(decision.options, amount))

    player = match.active_player
    actions = match.actions(player)
    if rng.random() < (attack_rate if actions.attacks else 0.9):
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
    card = next(c.card for c in match.zones[player][Zone.HAND] if c.uid == uid)
    first = rng.choice([m for m in ready_mana if mana[m].element == card.element])
    others = [m for m in ready_mana if m != first]
    return [first, *rng.sample(others, card.cost - 1)]


def try_illegal_commands(match, rng):
    """Whatever the player who is not to act tries, it is rejected and changes nothing."""
    before = view_for(match, ME), view_for(match, OPPONENT)
    waiting = 1 - (match.decision.player if match.decision else match.active_player)
    uids = [rng.randint(-1, 90) for _ in range(rng.randint(0, 3))]
    for command, arguments in [
        (match.next_phase, (waiting,)),
        (match.end_turn, (waiting,)),
        (match.answer, (waiting, uids)),
        (match.play_mana, (waiting, rng.randint(1, 80))),
        (match.play_card, (waiting, rng.randint(1, 80), uids)),
        (match.attack_safeguards, (waiting, rng.randint(1, 80), uids)),
        (match.attack_creature, (waiting, rng.randint(1, 80), rng.randint(1, 80))),
        (match.attack_player, (waiting, rng.randint(1, 80))),
    ]:
        with pytest.raises(IllegalMove):
            command(*arguments)
    assert (view_for(match, ME), view_for(match, OPPONENT)) == before


def play_random_match(seed, started=lambda match: None, watch=lambda match, events: None):
    """The functions are called when the match starts, and after every command."""
    rng = random.Random(seed)
    match = Match((random_deck(rng), random_deck(rng)), CARDS, rng)
    # in some matches nobody attacks much until a deck has run out
    patient = rng.random() < 0.3
    owned = [Counter((c.uid, c.card.id) for zone in match.zones[p].values() for c in zone) for p in (ME, OPPONENT)]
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


def test_random_matches_keep_every_rule():
    matches = [play_random_match(seed) for seed in range(100)]

    assert all(match.result for match in matches)
    reasons = Counter(match.result.reason for match in matches)
    assert set(reasons) == {"attack", "draw"}
    assert reasons["attack"] >= 90
    assert any(not zones[Zone.DECK] for match in matches for zones in match.zones)


def test_matches_go_on_with_empty_decks():
    decks = list(load_premade_decks(CARDS).values())
    match = Match((decks[0], decks[1]), CARDS, random.Random(5))

    # nobody plays anything, so both decks run out after 30 draws each
    for _ in range(70):
        match.next_phase(match.active_player)
        match.next_phase(match.active_player)
        match.end_turn(match.active_player)

    for player in (ME, OPPONENT):
        assert (len(match.zones[player][Zone.DECK]), len(match.zones[player][Zone.HAND])) == (0, 35)
    assert match.result is None
