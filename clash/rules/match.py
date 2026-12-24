"""A match between two players.

Every command checks that the player is allowed to do it, changes the match and returns what happened. A command that is
not allowed raises IllegalMove and changes nothing.

Commands that may have to wait for a choice are generators: they yield a Decision and continue with the chosen cards.
The match keeps the paused generator until `answer` is called.
"""

import random
from collections import Counter, deque
from collections.abc import Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import cast

from clash.cards import Ability, Action, Aura, Card, CardType, Effect, Element, Trigger, Zone
from clash.rules import effects
from clash.rules.effects import Modifier, uids_of
from clash.rules.events import (
    PUBLIC_ZONES,
    STARTING_SAFEGUARDS,
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    Bonus,
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    CardState,
    Decision,
    DecisionKind,
    DecisionNeeded,
    EndReason,
    Event,
    Forecast,
    GameOver,
    Phase,
    PhaseChanged,
    Refusal,
    Result,
    Shuffled,
    StatesChanged,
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
    # with which it would attack, Bloodthirst included
    power: int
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
    # reckless creatures that can attack, which keep the turn from ending
    must_attack: tuple[int, ...] = ()
    # playable cards of which everything that they do when played would find nothing
    without_targets: tuple[int, ...] = ()
    # what later phases would allow, for a move that advances to them: cards to play after the mana phase, and attacks
    # before the attack phase
    next_play: tuple[int, ...] = ()
    next_attacks: tuple[Attack, ...] = ()
    # for each card that can be played now or after the mana phase, mana that keeps the rest of the hand playable
    payments: tuple[Payment, ...] = ()


@dataclass(frozen=True)
class Fallen:
    """A destroyed card that stays where it was until what it does about that is done. By the rules it is already in its
    new zone; only the players still see it in the battle zone."""

    instance: CardInstance
    # its place in the row of the battle zone, the other such cards included
    index: int
    # as it was when it was destroyed
    engaged: bool
    power: int


@dataclass(frozen=True)
class _Pending:
    """A triggered effect that waits until the step that caused it is over."""

    source: CardInstance
    effect: Effect
    # in its owner's battle zone, when it triggered
    position: int
    # which object the source was then: once it has left, even if it came back, it is another one
    object_number: int


# a command that can pause for decisions: yields a Decision, receives the chosen cards
type Flow = Generator[Decision, list[CardInstance]]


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
        # in the order in which they resolve
        self._pending: deque[_Pending] = deque()
        # what the step that is being resolved has triggered, which has no order yet
        self._triggered: list[_Pending] = []
        # safeguards that an attack has broken and that haven't been taken or played yet
        self._broken: list[CardInstance] = []
        # by card number, what the players were last told about each creature of the battle zones
        self._reported: dict[int, CardState] = {}
        # by player
        self._fallen: tuple[list[Fallen], ...] = tuple([] for _ in decks)
        # the destroyed card whose last effect is resolving
        self._departing: _Pending | None = None
        # who played a spell this turn
        self._spells_played: set[int] = set()
        # by player, the uids of the face-down safeguards that they know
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
        """A match that starts in the middle of play, with nothing dealt or drawn: what the position says, and no
        more."""
        match = cls(([], []), cards, rng, position.active_player)
        match.turn, match.phase = position.turn, position.phase
        for player, side in enumerate(position.sides):
            for zone in Zone:
                match.zones[player][zone] = [
                    match._placed(placement, cards, player, zone, number)
                    for number, placement in enumerate(getattr(side, zone), start=1)
                ]
        match.forget_events()
        return match

    def _placed(
        self, placement: Placement, cards: Mapping[int, Card], player: int, zone: Zone, number: int
    ) -> CardInstance:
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
            reckless = uids_of(self._reckless_attackers(player))
            return Actions(attacks=attacks, end_turn=not reckless, must_attack=reckless, reasons=idle)

        mana = self._ready_mana(player)
        playable, unplayable = self._playable(player, mana)
        in_mana_phase = self.phase is Phase.MANA
        return Actions(
            play_as_mana=uids_of(zones[Zone.HAND]) if in_mana_phase else (),
            play=() if in_mana_phase else uids_of(playable),
            ready_mana=uids_of(mana),
            next_phase=True,
            reasons=unplayable + idle,
            without_targets=uids_of(card for card in playable if effects.lacks_targets(self, card)),
            next_play=uids_of(playable) if in_mana_phase else (),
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
            payments.append(Payment(card.uid, uids_of(_pay(card.card.element, cost, mana, needed))))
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

    def _reckless_attackers(self, player: int) -> list[CardInstance]:
        """Reckless creatures that can attack, which keep the turn from ending."""
        return [
            card
            for card in self.zones[player][Zone.BATTLE]
            if Ability.RECKLESS in self.abilities(card) and self._possible_attack(card)
        ]

    def knows(self, player: int, uid: int) -> bool:
        """Whether the player knows what this face-down safeguard is."""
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
        creatures = uids_of(targets)
        if Ability.WARDEN in abilities:
            safeguards, player = 0, False
            refusals += [Refusal(card.uid, "A Warden only attacks creatures") for card in defending[Zone.SAFEGUARDS]]
        else:
            breaks = 2 if Ability.DOUBLE_BREAKER in abilities else 1
            safeguards = min(breaks, len(defending[Zone.SAFEGUARDS]))
            player = not defending[Zone.SAFEGUARDS]

        if not creatures and not safeguards and not player:
            return None
        attacking = self.power(attacker) + self.bloodthirst(attacker) + self.attack_bonus(attacker)
        forecasts = tuple(
            self._forecast(attacker, attacking, self._find(1 - attacker.owner, Zone.BATTLE, uid), 0)
            for uid in creatures
        )
        return Attack(attacker.uid, creatures, safeguards, player, attacking, forecasts, tuple(refusals))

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
            assert attack, "a reckless attacker is one that can attack"
            choices = [(AttackTarget.CREATURE, [uid]) for uid in attack.creatures]
            if attack.safeguards:
                safeguards = uids_of(self.zones[1 - player][Zone.SAFEGUARDS])
                choices.append((AttackTarget.SAFEGUARDS, self._rng.sample(safeguards, attack.safeguards)))
            if attack.player:
                choices.append((AttackTarget.PLAYER, []))
            target, uids = self._rng.choice(choices)
            yield from self._attack(attacker, target, self._attacked(player, target, uids))
        if not self.result:
            self._end_turn(player)

    def _default_choice(self, decision: Decision) -> list[int]:
        match decision.kind:
            case DecisionKind.BLOCK | DecisionKind.REVEAL_SAFEGUARD:
                return []
            case DecisionKind.ORDER_SAFEGUARDS:
                safeguards = self.zones[decision.player][Zone.SAFEGUARDS]
                numbers = {card.uid: card.safeguard_number for card in safeguards}
                # every safeguard has a number
                return sorted(decision.options, key=lambda uid: cast(int, numbers[uid]))
            case DecisionKind.SEARCH if decision.groups:
                return [self._rng.choice(group) for group in decision.groups]
            case DecisionKind.CHOOSE_CARDS | DecisionKind.LOOK | DecisionKind.SEARCH:
                return self._rng.sample(decision.options, decision.minimum)
            case _:
                raise TypeError(f"no default for {decision.kind!r}")

    def _end_turn(self, player: int) -> None:
        changed = [card for owner in (player, 1 - player) for card in self.zones[owner][Zone.BATTLE] if card.modifiers]
        for instance in changed:
            instance.modifiers = []
        if changed:
            self._events.append(TurnEffectsEnded(uids_of(changed)))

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
        if not in_time or uid not in uids_of(self._playable(player, ready)[0]):
            raise IllegalMove("You can't play this card now.")

        instance = self._find(player, Zone.HAND, uid)
        card, cost = instance.card, self.cost(instance)
        if len(mana) != cost or len(set(mana)) != len(mana) or not set(mana) <= set(uids_of(ready)):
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
        available = uids_of(self.zones[1 - player][Zone.SAFEGUARDS])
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
        if any(len(set(chosen) & set(group)) != 1 for group in decision.groups):
            raise IllegalMove("You have to choose one of each.")

        by_uid = {card.uid: card for zones in self.zones for zone in zones.values() for card in zone}
        self._continue([by_uid[uid] for uid in chosen])
        return self._complete()

    def surrender(self, player: int) -> list[Event]:
        if self.result:
            raise IllegalMove("The match is over.")
        self._flow = None
        self.decision = None
        self._attacker = self._blocker = None
        self._pending.clear()
        self._triggered = []
        self._broken = []
        for fallen in self._fallen:
            fallen.clear()
        self._departing = None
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
        assert instance.card.power is not None, "only creatures have power"
        power = instance.card.power + sum(amount for _, amount, _ in self.bonuses(instance))
        if instance is self._attacker:
            power += self.bloodthirst(instance)
        if instance is self._blocker:
            power += instance.card.fortify
        return power

    def attack_bonus(self, instance: CardInstance) -> int:
        """What the effects of its own attack would add to its power if they happened now, such as Ironbark Crusher
        with enough mana: shown before the attack, so that the number doesn't change when it is made."""
        if not self._works(instance):
            return 0
        return sum(
            effect.amount
            for effect in instance.card.effects
            if effect.trigger is Trigger.ATTACK
            and effect.action is Action.MODIFY_POWER
            and effect.itself
            and effects.holds(self, effect, instance)
        )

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

    def is_broken(self, instance: CardInstance) -> bool:
        """Whether it is a safeguard that waits to be taken or played, which no effect can choose any more."""
        return instance in self._broken

    def fallen(self, player: int) -> tuple[Fallen, ...]:
        """The player's destroyed cards that are still to be seen in the battle zone, from left to right."""
        return tuple(self._fallen[player])

    def _row(self, player: int) -> list[CardInstance]:
        """The cards that are seen in the battle zone, from left to right."""
        row = list(self.zones[player][Zone.BATTLE])
        for fallen in self._fallen[player]:
            row.insert(fallen.index, fallen.instance)
        return row

    def _leave_row(self, instance: CardInstance) -> None:
        """Those to the right of it close up, the destroyed ones among them too."""
        row = self._row(instance.owner)
        row.remove(instance)
        self._fallen[instance.owner][:] = [
            replace(fallen, index=row.index(fallen.instance))
            for fallen in self._fallen[instance.owner]
            if fallen.instance is not instance
        ]

    def _is_fallen(self, instance: CardInstance) -> bool:
        return any(fallen.instance is instance for fallen in self._fallen[instance.owner])

    def _depart(self) -> None:
        """The destroyed card whose effect is done is seen where it went, unless it has moved on since. It arrives there
        only now, on top of what went there while it was waited for."""
        pending, self._departing = self._departing, None
        if pending is None or not self._is_fallen(pending.source):
            return
        # destroyed again since, it waits for what that causes
        if pending.source.object_number == pending.object_number + 1:
            self._leave_row(pending.source)
            cards = self.zones[pending.source.owner][pending.source.zone]
            cards.remove(pending.source)
            cards.append(pending.source)
            self._events.append(CardDeparted(pending.source.uid, pending.source.owner))

    def state(self, instance: CardInstance) -> CardState:
        """What auras and effects make of the card now."""
        creature = instance.is_creature
        return CardState(
            uid=instance.uid,
            power=self.power(instance) if creature else None,
            abilities=tuple(sorted(self.abilities(instance))),
            bloodthirst=self.bloodthirst(instance),
            bonuses=tuple(Bonus(*bonus) for bonus in self.bonuses(instance)),
            cannot_block=any(modifier.prevents_blocking for modifier in instance.modifiers),
            cost=self.cost(instance),
            circuit=(
                instance.zone is Zone.BATTLE and Ability.CIRCUIT in instance.card.abilities and self._works(instance)
            ),
            sick=instance.zone is Zone.BATTLE and self.is_sick(instance),
        )

    def forget_events(self) -> None:
        """For a match whose cards have been put in place without playing: what holds from the start has nothing to be
        told about."""
        self.report_states()
        self._events.clear()

    def report_states(self) -> None:
        """Tells what has changed about the creatures of the battle zones, at the step that changed it, so that it can
        be shown there."""
        states = {
            card.uid: self.state(card) for zones in self.zones for card in zones[Zone.BATTLE] if card.is_creature
        }
        # of a creature that has just arrived, nothing has to be told while it is as printed
        cards = {card.uid: card for zones in self.zones for card in zones[Zone.BATTLE]}
        changed = tuple(
            state for uid, state in states.items() if state != self._reported.get(uid, _printed_state(cards[uid]))
        )
        self._reported = states
        if changed:
            self._events.append(StatesChanged(changed))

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
            assert self._flow is not None, "only a command that is waiting is continued"
            # a generator is started by sending it nothing
            decision = self._flow.send(chosen)  # type: ignore[arg-type]
        except StopIteration:
            self._flow = None
        else:
            self.report_states()
            self._decisions_made += 1
            self.decision = replace(decision, number=self._decisions_made)
            self._events.append(DecisionNeeded(self.decision))

    def _complete(self) -> list[Event]:
        """Ends a command: returns what happened."""
        self.report_states()
        events, self._events = self._events, []
        return events

    # basic changes

    def _move(
        self,
        instance: CardInstance,
        destination: Zone,
        crushed: bool = False,
        fallen_power: int | None = None,
        shown: bool = False,
        destroyed: bool = False,
    ) -> None:
        """With `fallen_power`, the card stays to be seen in the battle zone, with that power."""
        source, old_uid = instance.zone, instance.uid
        if fallen_power is not None:
            index = self._row(instance.owner).index(instance)
            self._fallen[instance.owner].append(Fallen(instance, index, instance.engaged, fallen_power))
            self._fallen[instance.owner].sort(key=lambda fallen: fallen.index)
        elif source is Zone.BATTLE or self._is_fallen(instance):
            self._leave_row(instance)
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
        # it takes no part in the attack any more, also if it comes back
        if instance is self._attacker:
            self._attacker = None
        if instance is self._blocker:
            self._blocker = None
        self._events.append(
            CardMoved(
                old_uid,
                instance.uid,
                instance.owner,
                source,
                destination,
                instance.card.id,
                self.is_sick(instance),
                number,
                crushed,
                fallen_power,
                shown,
                destroyed,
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
        self._events.append(CardsEngaged(uids_of(instances)))

    def _destroy(self, instances: Sequence[CardInstance]) -> None:
        """Cards destroyed together leave together. Their triggers wait until the current step is over, and until then
        a card with one that acts on something in sight stays to be seen where it was."""
        # whether a Circuit card's trigger works is decided just before it leaves, with the others still there, and so
        # is the power that a card is seen with
        fallen_powers = {}
        for instance in instances:
            if self._works(instance):
                position = self.zones[instance.owner][Zone.BATTLE].index(instance)
                if self._queue(instance, Trigger.DESTROYED, position):
                    fallen_powers[instance] = self.power(instance)
        for instance in instances:
            destination = Zone.MANA if instance.mana_on_destroy else Zone.GRAVEYARD
            self._move(instance, destination, fallen_power=fallen_powers.get(instance), destroyed=True)
        self.report_states()

    def _queue(self, source: CardInstance, trigger: Trigger, position: int) -> bool:
        """Whether the card does anything about the trigger besides taking cards from the top of its owner's deck. Those
        arrive after it, so they must not be seen to get anywhere before it does."""
        effects = [effect for effect in source.card.effects if effect.trigger is trigger]
        self._triggered += [_Pending(source, effect, position, source.object_number) for effect in effects]
        return any(effect.action is not Action.DRAW and effect.zone is not Zone.DECK for effect in effects)

    def _resolve_pending(self) -> Flow:
        """In the order in which they triggered: what one causes waits behind what was already waiting. Of those that
        triggered together, the active player's come first, each player's from left to right."""
        while self._pending or self._triggered:
            self._pending.extend(
                sorted(
                    self._triggered,
                    key=lambda pending: (pending.source.owner != self.active_player, pending.position),
                )
            )
            self._triggered = []
            pending = self._pending.popleft()
            is_last = not any(other.source is pending.source for other in self._pending)
            if pending.effect.trigger is Trigger.DESTROYED and is_last:
                self._departing = pending
            yield from effects.resolve(self, pending.effect, pending.source, pending.object_number)
            self.report_states()
            self._depart()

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
        self._events.append(CardsReadied(uids_of(engaged)))
        self._draw(player)

    def _finish(self, winner: int | None, reason: EndReason) -> None:
        self.result = Result(winner, reason)
        self._events.append(GameOver(self.result))

    # cards entering the battle zone, and their triggers

    def _enter_battle(self, instance: CardInstance) -> Flow:
        """Paid for, played for free from a safeguard, or put there by an effect. A spell leaves once it has
        resolved."""
        self._move(instance, Zone.BATTLE)
        self.report_states()
        # a card that brought this one back has done its part, before this one does anything
        self._depart()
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
        object_number = source.object_number
        for effect in source.card.effects:
            if effect.trigger is trigger:
                yield from effects.resolve(self, effect, source, object_number)
                self.report_states()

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
        self._attacker = attacker
        power = self.power(attacker) + self.attack_bonus(attacker)
        self._events.append(AttackDeclared(attacker.uid, target, uids_of(targets), power))
        self._engage([attacker])
        attacking = attacker.object_number
        attacked = [(instance, instance.object_number) for instance in targets]
        yield from self._trigger(attacker, Trigger.ATTACK)
        yield from self._resolve_pending()

        # whatever left meanwhile, even if it came back, is out of the attack
        zone = Zone.SAFEGUARDS if target is AttackTarget.SAFEGUARDS else Zone.BATTLE
        remaining = [
            instance for instance, number in attacked if (instance.zone, instance.object_number) == (zone, number)
        ]
        defender_unprotected = not self.zones[1 - attacker.owner][Zone.SAFEGUARDS]
        if self._still(attacker, attacking) and (remaining if targets else defender_unprotected):
            blocker = yield from self._ask_for_blocker(attacker, target, remaining)
            if blocker:
                self._blocker = blocker
                self._events.append(Blocked(attacker.uid, blocker.uid, self.power(blocker)))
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
            self.report_states()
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
            defender,
            DecisionKind.BLOCK,
            uids_of(blockers),
            0,
            1,
            attacker.uid,
            attack_target=target,
            attacked=uids_of(targets),
            forecasts=forecasts,
            reasons=tuple(refusals),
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
        # the power that it would have while blocking
        if self.power(card) + card.card.fortify <= attacker.card.guardbreaker:
            return f"Power {attacker.card.guardbreaker} or less can't block it"
        return None

    def _battle(self, attacker: CardInstance, defender: CardInstance) -> None:
        attacker_power, defender_power = self.power(attacker), self.power(defender)
        self._events.append(BattleFought(attacker.uid, defender.uid, attacker_power, defender_power))
        self._progress_this_turn = True

        bane = Ability.BANE in self.abilities(attacker) or Ability.BANE in self.abilities(defender)
        attacker_destroyed, defender_destroyed = _outcome(attacker_power, defender_power, bane)
        destroyed = [
            instance for instance, loses in ((defender, defender_destroyed), (attacker, attacker_destroyed)) if loses
        ]
        self._destroy(destroyed)
        if len(destroyed) == 1:
            winner = attacker if destroyed[0] is defender else defender
            if self._works(winner):
                self._queue(winner, Trigger.WINS_BATTLE, self.zones[winner.owner][Zone.BATTLE].index(winner))

    def _break_safeguards(self, attacker: CardInstance, safeguards: list[CardInstance]) -> Flow:
        if Ability.CRUSH in self.abilities(attacker):
            for safeguard in safeguards:
                self._move(safeguard, Zone.GRAVEYARD, crushed=True)
            return

        owner = 1 - attacker.owner
        self._broken = list(safeguards)
        if len(safeguards) > 1:
            amount = len(safeguards)
            safeguards = yield Decision(
                owner, DecisionKind.ORDER_SAFEGUARDS, uids_of(safeguards), amount, amount, attacker.uid
            )

        for safeguard in safeguards:
            self._broken.remove(safeguard)
            if safeguard.zone is not Zone.SAFEGUARDS:
                continue
            # asked for every card, so that the attacker can't tell which ones have Safeguard Active
            options = (safeguard.uid,) if Ability.SAFEGUARD_ACTIVE in safeguard.card.abilities else ()
            play = yield Decision(
                owner,
                DecisionKind.REVEAL_SAFEGUARD,
                options,
                0,
                len(options),
                safeguard.uid,
                revealed_card=safeguard.card.id,
            )
            if play:
                yield from self._enter_battle(safeguard)
            else:
                self._move(safeguard, Zone.HAND)


def _printed_state(instance: CardInstance) -> CardState:
    """The state of a creature that nothing changes."""
    card = instance.card
    abilities = tuple(sorted(card.abilities))
    sick = instance.summoning_sick and Ability.RUSH not in card.abilities
    return CardState(instance.uid, card.power, abilities, card.bloodthirst, (), False, card.cost, sick=sick)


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
