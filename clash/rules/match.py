"""A match between two players.

Every command checks that the player is allowed to do it, changes the match and returns what happened. A command that is
not allowed raises IllegalMove and changes nothing.

Commands that may have to wait for a choice are generators: they yield a Decision and continue with the chosen cards. The
match keeps the paused generator until `answer` is called.
"""

import random
from collections import Counter
from collections.abc import Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from clash.cards import Ability, Action, Aura, Card, CardType, Condition, Effect, Element, Side, State, Trigger, Zone
from clash.rules.events import (
    PUBLIC_ZONES,
    STARTING_SAFEGUARDS,
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    BlockingPrevented,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    Decision,
    DecisionKind,
    DecisionNeeded,
    EffectTargeted,
    EndReason,
    EngagedByEffect,
    Event,
    Forecast,
    GameOver,
    LookedAt,
    ManaOnDestroyGranted,
    Phase,
    PhaseChanged,
    PowerChanged,
    ReadiedByEffect,
    Refusal,
    Result,
    Revealed,
    Shuffled,
    TurnEffectsEnded,
    TurnStarted,
)
from clash.rules.position import Placement, Position

STARTING_HAND = 5
# with both decks empty, this many turns in a row without progress are a draw; only public facts count, because a rule
# that looked at hands would tell each player about the other's
TURNS_UNTIL_DRAW = 10
# small enough for every JSON reader, large enough that uids can't be guessed
UID_BITS = 53


class IllegalMove(Exception):
    """The message can be shown to the player."""


@dataclass(frozen=True)
class Modifier:
    """What an effect changed about a creature until the end of the turn."""

    # the uid of the card whose effect it is
    source: int
    power: int = 0
    prevents_blocking: bool = False


@dataclass(eq=False)
class CardInstance:
    """One physical card in a match."""

    # changes whenever the card moves into a hidden zone, so that it can't be followed into or through it
    uid: int
    card: Card
    owner: int
    zone: Zone
    engaged: bool = False
    summoning_sick: bool = False
    # goes to its owner's mana zone instead of the graveyard when destroyed
    mana_on_destroy: bool = False
    # its place among the safeguards, which stays the same when others are broken
    safeguard_number: int | None = None
    # until the end of the turn or until it leaves the battle zone
    modifiers: list[Modifier] = field(default_factory=list)
    # grows with every move, so that a card that leaves and comes back counts as another object
    object_number: int = 0

    @property
    def is_creature(self) -> bool:
        return self.card.type is CardType.CREATURE


@dataclass(frozen=True)
class Attack:
    """What one creature can attack."""

    attacker: int
    creatures: tuple[int, ...]
    # how many safeguards it has to choose; 0 if it cannot attack them
    safeguards: int
    player: bool
    # for each creature that can be attacked
    forecasts: tuple[Forecast, ...] = ()
    # why each of the others can't be
    reasons: tuple[Refusal, ...] = ()


@dataclass(frozen=True)
class Payment:
    """Mana that can pay for a card."""

    uid: int
    mana: tuple[int, ...]


@dataclass(frozen=True)
class Actions:
    """Everything a player can do now, apart from answering a decision and surrendering."""

    play_as_mana: tuple[int, ...] = ()
    play: tuple[int, ...] = ()
    ready_mana: tuple[int, ...] = ()
    attacks: tuple[Attack, ...] = ()
    next_phase: bool = False
    end_turn: bool = False
    # cards in hand that can't be played, while summoning isn't over, and creatures that can't attack
    reasons: tuple[Refusal, ...] = ()
    # playable cards of which everything that they do when played would find nothing
    without_targets: tuple[int, ...] = ()
    # what later phases would allow, for a move that advances to them: cards to play after the mana phase, and attacks
    # before the attack phase
    next_play: tuple[int, ...] = ()
    next_attacks: tuple[Attack, ...] = ()
    # for each card that can be played now or after the mana phase, mana that keeps the rest of the hand playable
    payments: tuple[Payment, ...] = ()


@dataclass(frozen=True)
class _Pending:
    """A triggered effect that waits until the step that caused it is over."""

    source: CardInstance
    effect: Effect
    # in its owner's battle zone, when it triggered
    position: int


# a command that can pause for decisions: yields a Decision, receives the chosen cards
type Flow = Generator[Decision, list[CardInstance], None]


class Match:
    def __init__(
        self,
        decks: Sequence[Mapping[int, int] | Sequence[int]],
        cards: Mapping[int, Card],
        rng: random.Random,
        first_player: int | None = None,
    ):
        """The decks must be valid and complete. Without a first player, one is chosen at random. A deck that maps
        cards to copies is shuffled; a list of cards is dealt as it is, the first one on top.

        For players who could cheat, the rng must be unpredictable: it shuffles and makes the uids.
        """
        self._rng = rng
        self._used_uids: set[int] = set()
        self.turn = 1
        self.phase = Phase.MANA
        self.active_player = rng.randrange(2) if first_player is None else first_player
        self.decision: Decision | None = None
        self.result: Result | None = None
        self.zones: tuple[dict[Zone, list[CardInstance]], ...] = tuple({zone: [] for zone in Zone} for _ in decks)

        self._flow: Flow | None = None
        self._events: list[Event] = []
        # while an attack goes on, for Bloodthirst and Fortify
        self._attacker: CardInstance | None = None
        self._blocker: CardInstance | None = None
        self._pending: list[_Pending] = []
        # who played a spell this turn
        self._spells_played: set[int] = set()
        # by player, the uids of the face-down safeguards that they have looked at
        self._known: tuple[set[int], ...] = tuple(set() for _ in decks)
        self._decisions_made = 0
        # a battle, or a safeguard leaving
        self._progress_this_turn = False
        # in a row, with both decks empty
        self._turns_without_progress = 0

        shuffled_decks = [
            [cards[card_id] for card_id, copies in deck.items() for _ in range(copies)]
            if isinstance(deck, Mapping)
            else [cards[card_id] for card_id in deck]
            for deck in decks
        ]
        for deck, shuffled in zip(decks, shuffled_decks):
            if isinstance(deck, Mapping):
                rng.shuffle(shuffled)
        # after all the shuffling, so that the deal of a seed doesn't depend on how uids are made
        for player, shuffled in enumerate(shuffled_decks):
            for card in shuffled:
                self.zones[player][Zone.DECK].append(CardInstance(self._new_uid(), card, player, Zone.DECK))
            self._deal(player)

    @classmethod
    def from_position(cls, position: Position, cards: Mapping[int, Card], rng: random.Random) -> Match:
        """A match that starts in the middle of play, with nothing dealt or drawn: what the position says, and no more."""
        match = cls(([], []), cards, rng, position.active_player)
        match.turn, match.phase = position.turn, position.phase
        for player, side in enumerate(position.sides):
            for zone in Zone:
                match.zones[player][zone] = [
                    match._placed(placement, cards, player, zone, number)
                    for number, placement in enumerate(getattr(side, zone), start=1)
                ]
        return match

    def _placed(self, placement: Placement, cards: Mapping[int, Card], player: int, zone: Zone, number: int) -> CardInstance:
        instance = CardInstance(
            self._new_uid(),
            cards[placement.card],
            player,
            zone,
            engaged=placement.engaged,
            summoning_sick=placement.summoning_sick,
            mana_on_destroy=placement.mana_on_destroy,
            safeguard_number=number if zone is Zone.SAFEGUARDS else None,
        )
        if placement.power_bonus or placement.cannot_block:
            instance.modifiers.append(
                Modifier(instance.uid, power=placement.power_bonus, prevents_blocking=placement.cannot_block)
            )
        return instance

    def _deal(self, player: int) -> None:
        zones = self.zones[player]
        for zone, amount in ((Zone.SAFEGUARDS, STARTING_SAFEGUARDS), (Zone.HAND, STARTING_HAND)):
            zones[zone], zones[Zone.DECK] = zones[Zone.DECK][:amount], zones[Zone.DECK][amount:]
            for number, instance in enumerate(zones[zone], start=1):
                instance.zone = zone
                instance.safeguard_number = number if zone is Zone.SAFEGUARDS else None

    # what a player can do

    def actions(self, player: int) -> Actions:
        if self.result or self.decision or player != self.active_player:
            return Actions()

        zones = self.zones[player]
        attacks = tuple(attack for attack in map(self._possible_attack, zones[Zone.BATTLE]) if attack)
        idle = self._idle(player)
        if self.phase is Phase.ATTACK:
            return Actions(attacks=attacks, end_turn=not self._reckless_attackers(player), reasons=idle)

        mana = self._ready_mana(player)
        playable, unplayable = self._playable(player, mana)
        in_mana_phase = self.phase is Phase.MANA
        return Actions(
            play_as_mana=_uids(zones[Zone.HAND]) if in_mana_phase else (),
            play=() if in_mana_phase else _uids(playable),
            ready_mana=_uids(mana),
            next_phase=True,
            reasons=unplayable + idle,
            without_targets=_uids(card for card in playable if self._lacks_targets(card)),
            next_play=_uids(playable) if in_mana_phase else (),
            next_attacks=attacks,
            payments=self._payments(playable, mana),
        )

    def _ready_mana(self, player: int) -> list[CardInstance]:
        return [card for card in self.zones[player][Zone.MANA] if not card.engaged]

    def _payments(self, playable: list[CardInstance], mana: list[CardInstance]) -> tuple[Payment, ...]:
        costs = {card: self.cost(card) for card in playable}
        payments = []
        for card, cost in costs.items():
            left = len(mana) - cost
            needed = Counter(other.card.element for other in playable if other is not card and costs[other] <= left)
            payments.append(Payment(card.uid, _uids(_pay(card.card.element, cost, mana, needed))))
        return tuple(payments)

    def _playable(self, player: int, mana: list[CardInstance]) -> tuple[list[CardInstance], tuple[Refusal, ...]]:
        elements = {card.card.element for card in mana}
        playable, refusals = [], []
        for card in self.zones[player][Zone.HAND]:
            if self.cost(card) > len(mana):
                refusals.append(Refusal(card.uid, f"Needs {self.cost(card)} mana"))
            elif card.card.element not in elements:
                refusals.append(Refusal(card.uid, f"Needs {card.card.element} mana"))
            else:
                playable.append(card)
        return playable, tuple(refusals)

    def _idle(self, player: int) -> tuple[Refusal, ...]:
        """Why each creature that can't attack can't."""
        refusals = []
        for card in self.zones[player][Zone.BATTLE]:
            abilities = self.abilities(card)
            if not card.is_creature or self._possible_attack(card):
                continue
            if Ability.CANNOT_ATTACK in abilities:
                reason = "Can't attack"
            elif card.engaged:
                reason = "Engaged"
            elif self.is_sick(card):
                reason = "Summoned this turn"
            else:
                reason = "Nothing to attack"
            refusals.append(Refusal(card.uid, reason))
        return tuple(refusals)

    def _lacks_targets(self, card: CardInstance) -> bool:
        """Whether every effect of the card, once played, would find nothing. A creature counts itself."""
        effects = [effect for effect in card.card.effects if effect.trigger is Trigger.PLAY]
        return bool(effects) and not any(self._finds_something(effect, card) for effect in effects)

    def _finds_something(self, effect: Effect, card: CardInstance) -> bool:
        if effect.itself:
            return True
        if effect.action is Action.DRAW:
            return bool(self.zones[card.owner][Zone.DECK])
        if effect.zone in (Zone.DECK, Zone.HAND):
            # only whether there are cards: what they are is secret, and the player is told the answer
            owners = self._affected_players(effect, card)
            return any(other is not card for owner in owners for other in self.zones[owner][effect.zone])
        if self._valid_targets(effect, card):
            return True
        itself = card.is_creature and effect.zone is Zone.BATTLE and effect.side is not Side.OPPONENT
        return itself and self._is_target(effect, card, card, entered=True)

    def _reckless_attackers(self, player: int) -> list[CardInstance]:
        """Reckless creatures that can attack, which keep the turn from ending."""
        return [
            card
            for card in self.zones[player][Zone.BATTLE]
            if Ability.RECKLESS in self.abilities(card) and self._possible_attack(card)
        ]

    def knows(self, player: int, uid: int) -> bool:
        """Whether the player has looked at this face-down safeguard."""
        return uid in self._known[player]

    def _possible_attack(self, attacker: CardInstance) -> Attack | None:
        abilities = self.abilities(attacker)
        if (
            not attacker.is_creature
            or attacker.engaged
            or (attacker.summoning_sick and Ability.RUSH not in abilities)
            or Ability.CANNOT_ATTACK in abilities
        ):
            return None

        defending = self.zones[1 - attacker.owner]
        hunts = Ability.HUNTER in abilities and self.power(attacker)
        targets, refusals = [], []
        for card in defending[Zone.BATTLE]:
            if not card.is_creature:
                continue
            if card.engaged or (hunts and self.power(card) < hunts):
                targets.append(card)
            elif hunts:
                refusals.append(Refusal(card.uid, "Hunter only reaches ready creatures with lower power"))
            else:
                refusals.append(Refusal(card.uid, "Only engaged creatures can be attacked"))
        creatures = _uids(targets)
        if Ability.WARDEN in abilities:
            safeguards, player = 0, False
            refusals += [Refusal(card.uid, "A Warden only attacks creatures") for card in defending[Zone.SAFEGUARDS]]
        else:
            breaks = 2 if Ability.DOUBLE_BREAKER in abilities else 1
            safeguards = min(breaks, len(defending[Zone.SAFEGUARDS]))
            player = not defending[Zone.SAFEGUARDS]

        if not creatures and not safeguards and not player:
            return None
        attacking = self.power(attacker) + self.bloodthirst(attacker)
        forecasts = tuple(self._forecast(attacker, attacking, self._find(1 - attacker.owner, Zone.BATTLE, uid), 0) for uid in creatures)
        return Attack(attacker.uid, creatures, safeguards, player, forecasts, tuple(refusals))

    def _forecast(self, attacker: CardInstance, attacking: int, defender: CardInstance, fortify: int) -> Forecast:
        defending = self.power(defender) + fortify
        bane = Ability.BANE in self.abilities(attacker) or Ability.BANE in self.abilities(defender)
        attacker_destroyed, defender_destroyed = _outcome(attacking, defending, bane)
        return Forecast(defender.uid, attacking, defending, attacker_destroyed, defender_destroyed)

    # commands

    def play_mana(self, player: int, uid: int) -> list[Event]:
        self._check_turn(player)
        if uid not in self.actions(player).play_as_mana:
            raise IllegalMove("You can't play this card as mana now.")

        self._move(self._find(player, Zone.HAND, uid), Zone.MANA)
        self._set_phase(Phase.SUMMON)
        return self._complete()

    def next_phase(self, player: int) -> list[Event]:
        self._check_turn(player)
        if self.phase is Phase.ATTACK:
            raise IllegalMove("The attack phase is the last one. End your turn instead.")

        self._set_next_phase()
        return self._complete()

    def end_turn(self, player: int) -> list[Event]:
        self._check_turn(player)
        if self.phase is not Phase.ATTACK:
            raise IllegalMove("You can only end your turn in the attack phase.")
        if reckless := self._reckless_attackers(player):
            raise IllegalMove(f"{reckless[0].card.name} has to attack first.")
        self._end_turn(player)
        return self._complete()

    def time_out(self, player: int) -> list[Event]:
        """The player's time is up. This does the least that lets the match go on."""
        if self.result:
            raise IllegalMove("The match is over.")
        acting = self.decision.player if self.decision else self.active_player
        if player != acting:
            raise IllegalMove("It is not this player's time that is running.")

        if self.decision:
            return self.answer(player, self._default_choice(self.decision))
        return self._run(self._run_out(player))

    def _run_out(self, player: int) -> Flow:
        """Reckless creatures still attack, at random, before the turn ends."""
        while not self.result and (reckless := self._reckless_attackers(player)):
            if self.phase is not Phase.ATTACK:
                self._set_phase(Phase.ATTACK)
            attacker = reckless[0]
            attack = self._possible_attack(attacker)
            choices = [(AttackTarget.CREATURE, [uid]) for uid in attack.creatures]
            if attack.safeguards:
                safeguards = _uids(self.zones[1 - player][Zone.SAFEGUARDS])
                choices.append((AttackTarget.SAFEGUARDS, self._rng.sample(safeguards, attack.safeguards)))
            if attack.player:
                choices.append((AttackTarget.PLAYER, []))
            target, uids = self._rng.choice(choices)
            yield from self._attack(attacker, target, self._attacked(player, target, uids))
        if not self.result:
            self._end_turn(player)

    def _default_choice(self, decision: Decision) -> list[int]:
        match decision.kind:
            case DecisionKind.BLOCK | DecisionKind.REVEAL_SAFEGUARD | DecisionKind.SEARCH:
                return []
            case DecisionKind.ORDER_SAFEGUARDS:
                safeguards = self.zones[decision.player][Zone.SAFEGUARDS]
                numbers = {card.uid: card.safeguard_number for card in safeguards}
                return sorted(decision.options, key=numbers.__getitem__)
            case DecisionKind.CHOOSE_CARDS | DecisionKind.LOOK:
                return self._rng.sample(decision.options, decision.minimum)
            case _:
                raise TypeError(f"no default for {decision.kind!r}")

    def _end_turn(self, player: int) -> None:
        changed = [card for owner in (player, 1 - player) for card in self.zones[owner][Zone.BATTLE] if card.modifiers]
        for instance in changed:
            instance.modifiers = []
        if changed:
            self._events.append(TurnEffectsEnded(_uids(changed)))

        if self._progress_this_turn or any(zones[Zone.DECK] for zones in self.zones):
            self._turns_without_progress = 0
        else:
            self._turns_without_progress += 1
        self._progress_this_turn = False

        if self._turns_without_progress >= TURNS_UNTIL_DRAW:
            self._finish(None, EndReason.DRAW)
        else:
            self._start_turn(1 - player)

    def play_card(self, player: int, uid: int, mana: Sequence[int], advance: bool = False) -> list[Event]:
        """With `advance`, also from the mana phase, which is then skipped."""
        self._check_turn(player)
        ready = self._ready_mana(player)
        in_time = self.phase is Phase.SUMMON or (advance and self.phase is Phase.MANA)
        if not in_time or uid not in _uids(self._playable(player, ready)[0]):
            raise IllegalMove("You can't play this card now.")

        instance = self._find(player, Zone.HAND, uid)
        card, cost = instance.card, self.cost(instance)
        if len(mana) != cost or len(set(mana)) != len(mana) or not set(mana) <= set(_uids(ready)):
            raise IllegalMove(f"You must choose {cost} ready mana.")
        payment = [self._find(player, Zone.MANA, mana_uid) for mana_uid in mana]
        if all(paid.card.element != card.element for paid in payment):
            raise IllegalMove(f"At least one mana must be of the {card.element} element.")

        # only now, as a refused move changes nothing
        self._advance_to(Phase.SUMMON)
        self._engage(payment)
        return self._run(self._enter_battle(instance))

    def attack_creature(self, player: int, attacker: int, target: int, advance: bool = False) -> list[Event]:
        """With `advance`, also from the phases before the attack phase, which are then skipped."""
        attack = self._check_attack(player, attacker, advance)
        if target not in attack.creatures:
            raise IllegalMove("This creature can't be attacked.")
        return self._start_attack(player, attacker, AttackTarget.CREATURE, [target])

    def attack_safeguards(
        self, player: int, attacker: int, safeguards: Sequence[int], advance: bool = False
    ) -> list[Event]:
        attack = self._check_attack(player, attacker, advance)
        if not attack.safeguards:
            raise IllegalMove("This creature can't attack safeguards.")
        available = _uids(self.zones[1 - player][Zone.SAFEGUARDS])
        if len(safeguards) != attack.safeguards or len(set(safeguards)) != len(safeguards):
            raise IllegalMove(f"You must choose {attack.safeguards} safeguard(s).")
        if not set(safeguards) <= set(available):
            raise IllegalMove("This safeguard can't be attacked.")
        return self._start_attack(player, attacker, AttackTarget.SAFEGUARDS, safeguards)

    def attack_player(self, player: int, attacker: int, advance: bool = False) -> list[Event]:
        attack = self._check_attack(player, attacker, advance)
        if not attack.player:
            raise IllegalMove("This creature can't attack your opponent.")
        return self._start_attack(player, attacker, AttackTarget.PLAYER, [])

    def answer(self, player: int, chosen: Sequence[int]) -> list[Event]:
        """Answers the pending decision with the uids of the chosen options."""
        decision = self.decision
        if not decision or player != decision.player:
            raise IllegalMove("There is nothing for you to choose.")
        if not decision.minimum <= len(chosen) <= decision.maximum or len(set(chosen)) != len(chosen):
            raise IllegalMove("That is not the right number of cards.")
        if not set(chosen) <= set(decision.options):
            raise IllegalMove("You can't choose this card.")

        by_uid = {card.uid: card for zones in self.zones for zone in zones.values() for card in zone}
        self._continue([by_uid[uid] for uid in chosen])
        return self._complete()

    def surrender(self, player: int) -> list[Event]:
        if self.result:
            raise IllegalMove("The match is over.")
        self._flow = None
        self.decision = None
        self._attacker = self._blocker = None
        self._pending = []
        self._finish(1 - player, EndReason.SURRENDER)
        return self._complete()

    # checks

    def _check_turn(self, player: int) -> None:
        if self.result:
            raise IllegalMove("The match is over.")
        if self.decision:
            raise IllegalMove("A choice has to be made first.")
        if player != self.active_player:
            raise IllegalMove("It is not your turn.")

    def _check_attack(self, player: int, attacker: int, advance: bool) -> Attack:
        self._check_turn(player)
        if advance or self.phase is Phase.ATTACK:
            for card in self.zones[player][Zone.BATTLE]:
                if card.uid == attacker and (attack := self._possible_attack(card)):
                    return attack
        raise IllegalMove("This creature can't attack now.")

    # what cards are now

    def power(self, instance: CardInstance) -> int:
        """Printed, changed by auras and effects, and by Bloodthirst or Fortify while attacking or blocking."""
        power = instance.card.power + sum(amount for _, amount, _ in self.bonuses(instance))
        if instance is self._attacker:
            power += self.bloodthirst(instance)
        if instance is self._blocker:
            power += instance.card.fortify
        return power

    def bonuses(self, instance: CardInstance) -> list[tuple[int, int, bool]]:
        """Power beyond what is printed: the uid of the card it comes from, how much, and whether until end of turn."""
        auras = [(source.uid, aura.power, False) for source, aura in self._sourced_auras_on(instance) if aura.power]
        return auras + [(modifier.source, modifier.power, True) for modifier in instance.modifiers if modifier.power]

    def abilities(self, instance: CardInstance) -> frozenset[Ability]:
        return instance.card.abilities.union(*(aura.abilities for aura in self._auras_on(instance)))

    def bloodthirst(self, instance: CardInstance) -> int:
        """Bloodthirst from every source adds up."""
        return instance.card.bloodthirst + sum(aura.bloodthirst for aura in self._auras_on(instance))

    def cost(self, instance: CardInstance) -> int:
        if instance.card.type is not CardType.SPELL:
            return instance.card.cost
        lowered = sum(aura.cost for source, aura in self._working_auras(instance.owner) if aura.cost)
        return max(1, instance.card.cost + lowered)

    def _auras_on(self, instance: CardInstance) -> list[Aura]:
        return [aura for _, aura in self._sourced_auras_on(instance)]

    def _sourced_auras_on(self, instance: CardInstance) -> list[tuple[CardInstance, Aura]]:
        if instance.zone is not Zone.BATTLE or not instance.is_creature:
            return []
        return [
            (source, aura)
            for source, aura in self._working_auras(instance.owner)
            if not aura.cost
            and not (aura.others_only and source is instance)
            and aura.element in (None, instance.card.element)
            and (not aura.circuit_only or Ability.CIRCUIT in instance.card.abilities)
        ]

    def _working_auras(self, player: int) -> list[tuple[CardInstance, Aura]]:
        battle = self.zones[player][Zone.BATTLE]
        return [(source, aura) for source in battle if self._works(source) for aura in source.card.auras]

    def _works(self, source: CardInstance) -> bool:
        """A Circuit card's effects and auras need another Circuit creature beside it."""
        if Ability.CIRCUIT not in source.card.abilities:
            return True
        battle = self.zones[source.owner][Zone.BATTLE]
        return any(other is not source and Ability.CIRCUIT in other.card.abilities for other in battle)

    def _find(self, player: int, zone: Zone, uid: int) -> CardInstance:
        return next(card for card in self.zones[player][zone] if card.uid == uid)

    # running commands that can pause

    def _run(self, flow: Flow) -> list[Event]:
        self._flow = flow
        self._continue(None)
        return self._complete()

    def _continue(self, chosen: list[CardInstance] | None) -> None:
        self.decision = None
        try:
            decision = self._flow.send(chosen)
        except StopIteration:
            self._flow = None
        else:
            self._decisions_made += 1
            self.decision = replace(decision, number=self._decisions_made)
            self._events.append(DecisionNeeded(self.decision))

    def _complete(self) -> list[Event]:
        """Ends a command: returns what happened."""
        events, self._events = self._events, []
        return events

    # basic changes

    def _move(self, instance: CardInstance, destination: Zone) -> None:
        source, old_uid = instance.zone, instance.uid
        if source is Zone.SAFEGUARDS:
            self._progress_this_turn = True
        self.zones[instance.owner][source].remove(instance)
        for known in self._known:
            known.discard(old_uid)
        number = self._free_safeguard_number(instance.owner) if destination is Zone.SAFEGUARDS else None
        self.zones[instance.owner][destination].append(instance)
        instance.zone = destination
        instance.object_number += 1
        if destination not in PUBLIC_ZONES:
            instance.uid = self._new_uid()
        instance.engaged = False
        instance.summoning_sick = destination is Zone.BATTLE and instance.is_creature
        instance.mana_on_destroy = False
        instance.safeguard_number = number
        instance.modifiers = []
        self._events.append(
            CardMoved(
                old_uid, instance.uid, instance.owner, source, destination, instance.card.id,
                self.is_sick(instance), number,
            )
        )

    def is_sick(self, instance: CardInstance) -> bool:
        """Whether summoning sickness keeps the creature from attacking now."""
        return instance.summoning_sick and Ability.RUSH not in self.abilities(instance)

    def _free_safeguard_number(self, player: int) -> int:
        """The lowest number that none of the player's safeguards has."""
        taken = {card.safeguard_number for card in self.zones[player][Zone.SAFEGUARDS]}
        return next(number for number in range(1, len(taken) + 2) if number not in taken)

    def _new_uid(self) -> int:
        """A random number that no card has had in this match."""
        while (uid := self._rng.getrandbits(UID_BITS)) in self._used_uids:
            pass
        self._used_uids.add(uid)
        return uid

    def _engage(self, instances: Iterable[CardInstance]) -> None:
        instances = list(instances)
        for instance in instances:
            instance.engaged = True
        self._events.append(CardsEngaged(_uids(instances)))

    def _destroy(self, instances: Sequence[CardInstance]) -> None:
        """Cards destroyed together leave together. Their triggers wait until the current step is over."""
        # whether a Circuit card's trigger works is decided just before it leaves, with the others still there
        for instance in instances:
            if self._works(instance):
                position = self.zones[instance.owner][Zone.BATTLE].index(instance)
                self._queue(instance, Trigger.DESTROYED, position)
        for instance in instances:
            self._move(instance, Zone.MANA if instance.mana_on_destroy else Zone.GRAVEYARD)

    def _queue(self, source: CardInstance, trigger: Trigger, position: int) -> None:
        for effect in source.card.effects:
            if effect.trigger is trigger:
                self._pending.append(_Pending(source, effect, position))

    def _resolve_pending(self) -> Flow:
        """The active player's triggers first, each player's from left to right. What one causes comes right after it."""
        while self._pending:
            batch = sorted(self._pending, key=lambda pending: (pending.source.owner != self.active_player, pending.position))
            self._pending = []
            for pending in batch:
                yield from self._resolve(pending.effect, pending.source)
                yield from self._resolve_pending()

    def _draw(self, player: int) -> None:
        deck = self.zones[player][Zone.DECK]
        if deck:
            self._move(deck[0], Zone.HAND)

    def _set_next_phase(self) -> None:
        self._set_phase(Phase.SUMMON if self.phase is Phase.MANA else Phase.ATTACK)

    def _advance_to(self, phase: Phase) -> None:
        """Through every phase on the way, as if each had been passed."""
        while self.phase is not phase:
            self._set_next_phase()

    def _set_phase(self, phase: Phase) -> None:
        self.phase = phase
        self._events.append(PhaseChanged(phase))

    def _start_turn(self, player: int) -> None:
        self.turn += 1
        self.active_player = player
        self._spells_played.clear()
        self._events.append(TurnStarted(player, self.turn))
        self._set_phase(Phase.MANA)

        zones = self.zones[player]
        engaged = [card for card in zones[Zone.MANA] + zones[Zone.BATTLE] if card.engaged]
        for instance in engaged:
            instance.engaged = False
        for instance in zones[Zone.BATTLE]:
            instance.summoning_sick = False
        self._events.append(CardsReadied(_uids(engaged)))
        self._draw(player)

    def _finish(self, winner: int | None, reason: EndReason) -> None:
        self.result = Result(winner, reason)
        self._events.append(GameOver(self.result))

    # cards entering the battle zone, and effects

    def _enter_battle(self, instance: CardInstance) -> Flow:
        """Paid for, played for free from a safeguard, or put there by an effect. A spell leaves once it has resolved."""
        self._move(instance, Zone.BATTLE)
        if not instance.is_creature:
            self._spells_played.add(instance.owner)
        yield from self._trigger(instance, Trigger.PLAY)
        if not instance.is_creature and instance.zone is Zone.BATTLE:
            self._move(instance, Zone.GRAVEYARD)
        yield from self._resolve_pending()

    def _trigger(self, source: CardInstance, trigger: Trigger) -> Flow:
        """A Circuit card's trigger checks whether it works when it happens."""
        if not self._works(source):
            return
        for effect in source.card.effects:
            if effect.trigger is trigger:
                yield from self._resolve(effect, source)

    def _resolve(self, effect: Effect, source: CardInstance) -> Flow:
        if not self._holds(effect, source):
            return
        if effect.action is Action.DRAW:
            for _ in range(effect.count):
                self._draw(source.owner)
            return
        if effect.action is Action.SEARCH:
            yield from self._search(effect, source)
            return

        if effect.itself:
            targets = [source] if source.zone is Zone.BATTLE else []
        else:
            targets = self._valid_targets(effect, source)
        if targets and effect.zone in (Zone.DECK, Zone.HAND) and effect.count is not None and not effect.itself:
            # nothing to choose from: the top of a deck, or at random from a hand
            amount = min(effect.count, len(targets))
            targets = self._rng.sample(targets, amount) if effect.at_random else targets[:amount]
        elif targets and effect.count is not None and not effect.itself:
            amount = min(effect.count, len(targets))
            kind = DecisionKind.LOOK if effect.action is Action.LOOK else DecisionKind.CHOOSE_CARDS
            targets = yield Decision(source.owner, kind, _uids(targets), amount, amount, source.uid, effect)
        if not targets:
            return
        if effect.count is not None and not effect.itself:
            self._events.append(EffectTargeted(source.uid, effect.zone, _uids(targets), tuple(t.owner for t in targets)))

        match effect.action:
            case Action.DESTROY:
                self._destroy(targets)
            case Action.MOVE:
                for target in targets:
                    if effect.destination is Zone.BATTLE:
                        yield from self._enter_battle(target)
                    else:
                        self._move(target, effect.destination)
            case Action.GRANT_MANA_ON_DESTROY:
                for target in targets:
                    target.mana_on_destroy = True
                self._events.append(ManaOnDestroyGranted(_uids(targets)))
            case Action.MODIFY_POWER:
                for target in targets:
                    target.modifiers.append(Modifier(source.uid, power=effect.amount))
                self._events.append(PowerChanged(_uids(targets), effect.amount))
            case Action.PREVENT_BLOCKING:
                for target in targets:
                    target.modifiers.append(Modifier(source.uid, prevents_blocking=True))
                self._events.append(BlockingPrevented(_uids(targets)))
            case Action.ENGAGE:
                for target in targets:
                    target.engaged = True
                self._events.append(EngagedByEffect(_uids(targets)))
            case Action.READY:
                for target in targets:
                    target.engaged = False
                self._events.append(ReadiedByEffect(_uids(targets)))
            case Action.LOOK:
                self._known[source.owner].update(_uids(targets))
                self._events.append(LookedAt(source.owner, _uids(targets), tuple(target.card.id for target in targets)))

    def _holds(self, effect: Effect, source: CardInstance) -> bool:
        player = source.owner
        match effect.condition:
            case Condition.MANA:
                return len(self.zones[player][Zone.MANA]) >= effect.minimum_mana
            case Condition.SPELL_PLAYED:
                return player in self._spells_played
            case Condition.ENEMY_ENGAGED:
                return any(card.engaged for card in self.zones[1 - player][Zone.BATTLE] if card.is_creature)
        return True

    def _valid_targets(self, effect: Effect, source: CardInstance) -> list[CardInstance]:
        owners = self._affected_players(effect, source)
        return [card for owner in owners for card in self.zones[owner][effect.zone] if self._is_target(effect, source, card)]

    def _affected_players(self, effect: Effect, source: CardInstance) -> list[int]:
        return {
            Side.OWN: [source.owner],
            Side.OPPONENT: [1 - source.owner],
            Side.BOTH: [source.owner, 1 - source.owner],
        }[effect.side]

    def _is_target(self, effect: Effect, source: CardInstance, card: CardInstance, entered: bool = False) -> bool:
        """Entered: the card is looked at as if it were already in the battle zone, with its printed power."""
        # only ready creatures can be engaged, and only engaged ones readied
        state = {Action.ENGAGE: State.READY, Action.READY: State.ENGAGED}.get(effect.action, effect.state)
        power = card.card.power if entered else card.is_creature and self.power(card)
        return (
            effect.card_type in (None, card.card.type)
            and (effect.max_power is None or (card.is_creature and power <= effect.max_power))
            and (effect.max_cost is None or card.card.cost <= effect.max_cost)
            and (state is None or (card.engaged and not entered) == (state is State.ENGAGED))
            and (not effect.lower_power or (card.is_creature and power < self.power(source)))
            and not (effect.others_only and card is source)
        )

    def _search(self, effect: Effect, source: CardInstance) -> Flow:
        """Asked even when nothing matches, as whether something does is the owner's secret."""
        deck = self.zones[source.owner][Zone.DECK]
        matching = [card for card in deck if effect.card_type in (None, card.card.type)]
        found = yield Decision(
            source.owner, DecisionKind.SEARCH, _uids(matching), 0, min(effect.count, len(matching)), source.uid, effect,
            cards=tuple(card.card.id for card in matching),
        )
        for card in found:
            self._events.append(Revealed(source.owner, card.card.id))
            self._move(card, Zone.HAND)
        self._shuffle(source.owner)

    def _shuffle(self, player: int) -> None:
        """New uids for the whole deck, so that what was seen of it can't be followed."""
        deck = self.zones[player][Zone.DECK]
        self._rng.shuffle(deck)
        for card in deck:
            card.uid = self._new_uid()
        self._events.append(Shuffled(player))

    # attacking

    def _start_attack(self, player: int, attacker: int, target: AttackTarget, uids: Sequence[int]) -> list[Event]:
        attacked = self._attacked(player, target, uids)
        self._advance_to(Phase.ATTACK)
        return self._run(self._attack(self._find(player, Zone.BATTLE, attacker), target, attacked))

    def _attacked(self, player: int, target: AttackTarget, uids: Sequence[int]) -> list[CardInstance]:
        zone = Zone.SAFEGUARDS if target is AttackTarget.SAFEGUARDS else Zone.BATTLE
        return [self._find(1 - player, zone, uid) for uid in uids]

    def _attack(self, attacker: CardInstance, target: AttackTarget, targets: list[CardInstance]) -> Flow:
        self._events.append(AttackDeclared(attacker.uid, target, _uids(targets)))
        self._attacker = attacker
        self._engage([attacker])
        attacking = attacker.object_number
        attacked = [(instance, instance.object_number) for instance in targets]
        yield from self._trigger(attacker, Trigger.ATTACK)
        yield from self._resolve_pending()

        # whatever left meanwhile, even if it came back, is out of the attack
        zone = Zone.SAFEGUARDS if target is AttackTarget.SAFEGUARDS else Zone.BATTLE
        remaining = [instance for instance, number in attacked if (instance.zone, instance.object_number) == (zone, number)]
        defender_unprotected = not self.zones[1 - attacker.owner][Zone.SAFEGUARDS]
        if self._still(attacker, attacking) and (remaining if targets else defender_unprotected):
            blocker = yield from self._ask_for_blocker(attacker, target, remaining)
            if blocker:
                self._events.append(Blocked(attacker.uid, blocker.uid))
                self._blocker = blocker
                self._engage([blocker])
                self._battle(attacker, blocker)
            elif target is AttackTarget.CREATURE:
                self._battle(attacker, remaining[0])
            elif target is AttackTarget.SAFEGUARDS:
                yield from self._break_safeguards(attacker, remaining)
            else:
                self._finish(attacker.owner, EndReason.ATTACK)
                return
            yield from self._resolve_pending()

        if Ability.REBOUND in self.abilities(attacker) and self._still(attacker, attacking):
            self._move(attacker, Zone.HAND)
        self._attacker = self._blocker = None

    def _still(self, instance: CardInstance, object_number: int) -> bool:
        """Whether the creature is still in the battle zone without having left it since."""
        return instance.zone is Zone.BATTLE and instance.object_number == object_number

    def _ask_for_blocker(
        self, attacker: CardInstance, target: AttackTarget, targets: list[CardInstance]
    ) -> Generator[Decision, list[CardInstance], CardInstance | None]:
        if Ability.UNBLOCKABLE in self.abilities(attacker):
            return None
        defender = 1 - attacker.owner
        attacked = targets[0] if target is AttackTarget.CREATURE else None
        blockers, refusals = [], []
        for card in self.zones[defender][Zone.BATTLE]:
            if reason := self._why_no_block(card, attacker, attacked):
                refusals.append(Refusal(card.uid, reason))
            else:
                blockers.append(card)
        if not blockers:
            return None
        forecasts = tuple(self._forecast(attacker, self.power(attacker), card, card.card.fortify) for card in blockers)
        chosen = yield Decision(
            defender, DecisionKind.BLOCK, _uids(blockers), 0, 1, attacker.uid,
            attack_target=target, attacked=_uids(targets), forecasts=forecasts, reasons=tuple(refusals),
        )
        return chosen[0] if chosen else None

    def _why_no_block(self, card: CardInstance, attacker: CardInstance, attacked: CardInstance | None) -> str | None:
        if card is attacked:
            return "It is being attacked"
        if Ability.DEFENDER not in self.abilities(card):
            return "Not a Defender"
        if card.engaged:
            return "Engaged"
        if any(modifier.prevents_blocking for modifier in card.modifiers):
            return "Can't block this turn"
        # before Fortify, as it isn't blocking yet
        if self.power(card) <= attacker.card.guardbreaker:
            return f"Power {attacker.card.guardbreaker} or less can't block it"
        return None

    def _battle(self, attacker: CardInstance, defender: CardInstance) -> None:
        attacker_power, defender_power = self.power(attacker), self.power(defender)
        self._events.append(BattleFought(attacker.uid, defender.uid, attacker_power, defender_power))
        self._progress_this_turn = True

        bane = Ability.BANE in self.abilities(attacker) or Ability.BANE in self.abilities(defender)
        attacker_destroyed, defender_destroyed = _outcome(attacker_power, defender_power, bane)
        destroyed = [instance for instance, loses in ((defender, defender_destroyed), (attacker, attacker_destroyed)) if loses]
        self._destroy(destroyed)
        if len(destroyed) == 1:
            winner = attacker if destroyed[0] is defender else defender
            if self._works(winner):
                self._queue(winner, Trigger.WINS_BATTLE, self.zones[winner.owner][Zone.BATTLE].index(winner))

    def _break_safeguards(self, attacker: CardInstance, safeguards: list[CardInstance]) -> Flow:
        if Ability.CRUSH in self.abilities(attacker):
            for safeguard in safeguards:
                self._move(safeguard, Zone.GRAVEYARD)
            return

        owner = 1 - attacker.owner
        if len(safeguards) > 1:
            amount = len(safeguards)
            safeguards = yield Decision(
                owner, DecisionKind.ORDER_SAFEGUARDS, _uids(safeguards), amount, amount, attacker.uid
            )

        for safeguard in safeguards:
            if safeguard.zone is not Zone.SAFEGUARDS:
                continue
            # asked for every card, so that the attacker can't tell which ones have Safeguard Active
            options = (safeguard.uid,) if Ability.SAFEGUARD_ACTIVE in safeguard.card.abilities else ()
            play = yield Decision(
                owner, DecisionKind.REVEAL_SAFEGUARD, options, 0, len(options), safeguard.uid,
                revealed_card=safeguard.card.id,
            )
            if play:
                yield from self._enter_battle(safeguard)
            else:
                self._move(safeguard, Zone.HAND)


def _outcome(attacker_power: int, defender_power: int, bane: bool) -> tuple[bool, bool]:
    """Whether the attacker and whether the defender is destroyed."""
    return bane or defender_power >= attacker_power, bane or attacker_power >= defender_power


def _pay(
    element: Element, cost: int, mana: Sequence[CardInstance], needed: Mapping[Element, int]
) -> list[CardInstance]:
    """One of the element and then whatever is needed least: an element is only used up when nothing else is left,
    and then the one that the fewest cards need. The payment is in the order of the mana."""
    left = list(mana)
    have = Counter(card.card.element for card in mana)

    def harm(card: CardInstance) -> tuple[int, int, int]:
        kind = card.card.element
        need = needed.get(kind, 0)
        return need if have[kind] == 1 else 0, need, -have[kind]

    for index in range(cost):
        fitting = [card for card in left if index or card.card.element == element]
        paid = min(fitting, key=harm)
        left.remove(paid)
        have[paid.card.element] -= 1
    return [card for card in mana if card not in left]


def _uids(instances: Iterable[CardInstance]) -> tuple[int, ...]:
    return tuple(instance.uid for instance in instances)
