"""A match between two players.

Every command checks that the player is allowed to do it, changes the match and returns what happened. A command that is
not allowed raises IllegalMove and changes nothing.

Commands that may have to wait for a choice are generators: they yield a Decision and continue with the chosen cards. The
match keeps the paused generator until `answer` is called.
"""

import random
from collections.abc import Generator, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from clash.cards import Ability, Action, Card, CardType, Effect, Side, Trigger, Zone
from clash.rules.events import (
    PUBLIC_ZONES,
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    Decision,
    DecisionKind,
    DecisionNeeded,
    EndReason,
    Event,
    GameOver,
    ManaOnDestroyGranted,
    Phase,
    PhaseChanged,
    Result,
    TurnStarted,
)

STARTING_SAFEGUARDS = 5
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

    @property
    def is_creature(self) -> bool:
        return self.card.type is CardType.CREATURE

    def has(self, ability: Ability) -> bool:
        return ability in self.card.abilities


@dataclass(frozen=True)
class Attack:
    """What one creature can attack."""

    attacker: int
    creatures: tuple[int, ...]
    # how many safeguards it has to choose; 0 if it cannot attack them
    safeguards: int
    player: bool


@dataclass(frozen=True)
class Actions:
    """Everything a player can do now, apart from answering a decision and surrendering."""

    play_as_mana: tuple[int, ...] = ()
    play: tuple[int, ...] = ()
    ready_mana: tuple[int, ...] = ()
    attacks: tuple[Attack, ...] = ()
    next_phase: bool = False
    end_turn: bool = False


# a command that can pause for decisions: yields a Decision, receives the chosen cards
type Flow = Generator[Decision, list[CardInstance], None]


class Match:
    def __init__(
        self,
        decks: Sequence[Mapping[int, int]],
        cards: Mapping[int, Card],
        rng: random.Random,
        first_player: int | None = None,
    ):
        """The decks must be valid and complete. Without a first player, one is chosen at random.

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
        self._decisions_made = 0
        # a battle, or a safeguard leaving
        self._progress_this_turn = False
        # in a row, with both decks empty
        self._turns_without_progress = 0

        shuffled_decks = [[cards[card_id] for card_id, copies in deck.items() for _ in range(copies)] for deck in decks]
        for shuffled in shuffled_decks:
            rng.shuffle(shuffled)
        # after all the shuffling, so that the deal of a seed doesn't depend on how uids are made
        for player, shuffled in enumerate(shuffled_decks):
            for card in shuffled:
                self.zones[player][Zone.DECK].append(CardInstance(self._new_uid(), card, player, Zone.DECK))
            self._deal(player)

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
        if self.phase is Phase.MANA:
            return Actions(play_as_mana=_uids(zones[Zone.HAND]), next_phase=True)
        if self.phase is Phase.SUMMON:
            mana = [card for card in zones[Zone.MANA] if not card.engaged]
            elements = {card.card.element for card in mana}
            return Actions(
                play=_uids(c for c in zones[Zone.HAND] if c.card.cost <= len(mana) and c.card.element in elements),
                ready_mana=_uids(mana),
                next_phase=True,
            )
        attacks = (self._possible_attack(card) for card in zones[Zone.BATTLE])
        return Actions(attacks=tuple(attack for attack in attacks if attack), end_turn=True)

    def _possible_attack(self, attacker: CardInstance) -> Attack | None:
        if (
            not attacker.is_creature
            or attacker.engaged
            or attacker.summoning_sick
            or attacker.has(Ability.CANNOT_ATTACK)
        ):
            return None

        defending = self.zones[1 - attacker.owner]
        creatures = _uids(card for card in defending[Zone.BATTLE] if card.is_creature and card.engaged)
        if attacker.has(Ability.ONLY_ATTACKS_CREATURES):
            safeguards, player = 0, False
        else:
            safeguards = min(attacker.card.safeguards_broken, len(defending[Zone.SAFEGUARDS]))
            player = not defending[Zone.SAFEGUARDS]

        if not creatures and not safeguards and not player:
            return None
        return Attack(attacker.uid, creatures, safeguards, player)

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

        self._set_phase(Phase.SUMMON if self.phase is Phase.MANA else Phase.ATTACK)
        return self._complete()

    def end_turn(self, player: int) -> list[Event]:
        self._check_turn(player)
        if self.phase is not Phase.ATTACK:
            raise IllegalMove("You can only end your turn in the attack phase.")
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
        self._end_turn(player)
        return self._complete()

    def _default_choice(self, decision: Decision) -> list[int]:
        match decision.kind:
            case DecisionKind.BLOCK | DecisionKind.REVEAL_SAFEGUARD:
                return []
            case DecisionKind.ORDER_SAFEGUARDS:
                safeguards = self.zones[decision.player][Zone.SAFEGUARDS]
                numbers = {card.uid: card.safeguard_number for card in safeguards}
                return sorted(decision.options, key=numbers.__getitem__)
            case DecisionKind.CHOOSE_CARDS:
                return self._rng.sample(decision.options, decision.minimum)
            case _:
                raise TypeError(f"no default for {decision.kind!r}")

    def _end_turn(self, player: int) -> None:
        for owner in (player, 1 - player):
            for instance in list(self.zones[owner][Zone.BATTLE]):
                if not instance.is_creature:
                    self._move(instance, Zone.GRAVEYARD)

        if self._progress_this_turn or any(zones[Zone.DECK] for zones in self.zones):
            self._turns_without_progress = 0
        else:
            self._turns_without_progress += 1
        self._progress_this_turn = False

        if self._turns_without_progress >= TURNS_UNTIL_DRAW:
            self._finish(None, EndReason.DRAW)
        else:
            self._start_turn(1 - player)

    def play_card(self, player: int, uid: int, mana: Sequence[int]) -> list[Event]:
        self._check_turn(player)
        actions = self.actions(player)
        if uid not in actions.play:
            raise IllegalMove("You can't play this card now.")

        instance = self._find(player, Zone.HAND, uid)
        card = instance.card
        if len(mana) != card.cost or len(set(mana)) != len(mana) or not set(mana) <= set(actions.ready_mana):
            raise IllegalMove(f"You must choose {card.cost} ready mana.")
        payment = [self._find(player, Zone.MANA, mana_uid) for mana_uid in mana]
        if all(paid.card.element != card.element for paid in payment):
            raise IllegalMove(f"At least one mana must be of the {card.element} element.")

        self._engage(payment)
        return self._run(self._enter_battle(instance))

    def attack_creature(self, player: int, attacker: int, target: int) -> list[Event]:
        attack = self._check_attack(player, attacker)
        if target not in attack.creatures:
            raise IllegalMove("This creature can't be attacked.")
        return self._start_attack(player, attacker, AttackTarget.CREATURE, [target])

    def attack_safeguards(self, player: int, attacker: int, safeguards: Sequence[int]) -> list[Event]:
        attack = self._check_attack(player, attacker)
        if not attack.safeguards:
            raise IllegalMove("This creature can't attack safeguards.")
        available = _uids(self.zones[1 - player][Zone.SAFEGUARDS])
        if len(safeguards) != attack.safeguards or len(set(safeguards)) != len(safeguards):
            raise IllegalMove(f"You must choose {attack.safeguards} safeguard(s).")
        if not set(safeguards) <= set(available):
            raise IllegalMove("This safeguard can't be attacked.")
        return self._start_attack(player, attacker, AttackTarget.SAFEGUARDS, safeguards)

    def attack_player(self, player: int, attacker: int) -> list[Event]:
        attack = self._check_attack(player, attacker)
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

    def _check_attack(self, player: int, attacker: int) -> Attack:
        self._check_turn(player)
        for attack in self.actions(player).attacks:
            if attack.attacker == attacker:
                return attack
        raise IllegalMove("This creature can't attack now.")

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
        number = self._free_safeguard_number(instance.owner) if destination is Zone.SAFEGUARDS else None
        self.zones[instance.owner][destination].append(instance)
        instance.zone = destination
        if destination not in PUBLIC_ZONES:
            instance.uid = self._new_uid()
        instance.engaged = False
        instance.summoning_sick = (
            destination is Zone.BATTLE and instance.is_creature and not instance.has(Ability.ATTACKS_WHEN_SUMMONED)
        )
        instance.mana_on_destroy = False
        instance.safeguard_number = number
        self._events.append(
            CardMoved(
                old_uid, instance.uid, instance.owner, source, destination, instance.card.id, instance.summoning_sick,
                number,
            )
        )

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

    def _destroy(self, instance: CardInstance) -> None:
        self._move(instance, Zone.MANA if instance.mana_on_destroy else Zone.GRAVEYARD)

    def _draw(self, player: int) -> None:
        deck = self.zones[player][Zone.DECK]
        if deck:
            self._move(deck[0], Zone.HAND)

    def _set_phase(self, phase: Phase) -> None:
        self.phase = phase
        self._events.append(PhaseChanged(phase))

    def _start_turn(self, player: int) -> None:
        self.turn += 1
        self.active_player = player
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
        self._move(instance, Zone.BATTLE)
        yield from self._trigger(instance, Trigger.PLAY)

    def _trigger(self, source: CardInstance, trigger: Trigger) -> Flow:
        for effect in source.card.effects:
            if effect.trigger is trigger:
                yield from self._resolve(effect, source)

    def _resolve(self, effect: Effect, source: CardInstance) -> Flow:
        if effect.action is Action.DRAW:
            for _ in range(effect.count):
                self._draw(source.owner)
            return

        targets = self._valid_targets(effect, source)
        if not targets:
            return
        if effect.count is not None:
            amount = min(effect.count, len(targets))
            targets = yield Decision(
                source.owner, DecisionKind.CHOOSE_CARDS, _uids(targets), amount, amount, source.uid, effect
            )

        match effect.action:
            case Action.DESTROY:
                for target in targets:
                    self._destroy(target)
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

    def _valid_targets(self, effect: Effect, source: CardInstance) -> list[CardInstance]:
        owners = {
            Side.OWN: [source.owner],
            Side.OPPONENT: [1 - source.owner],
            Side.BOTH: [source.owner, 1 - source.owner],
        }[effect.side]
        return [
            card
            for owner in owners
            for card in self.zones[owner][effect.zone]
            if (card.is_creature or not effect.creatures_only)
            and (effect.max_power is None or card.card.power <= effect.max_power)
            and not (effect.others_only and card is source)
        ]

    # attacking

    def _start_attack(self, player: int, attacker: int, target: AttackTarget, uids: Sequence[int]) -> list[Event]:
        zone = Zone.SAFEGUARDS if target is AttackTarget.SAFEGUARDS else Zone.BATTLE
        targets = [self._find(1 - player, zone, uid) for uid in uids]
        return self._run(self._attack(self._find(player, Zone.BATTLE, attacker), target, targets))

    def _attack(self, attacker: CardInstance, target: AttackTarget, targets: list[CardInstance]) -> Flow:
        self._events.append(AttackDeclared(attacker.uid, target, _uids(targets)))
        self._engage([attacker])
        yield from self._trigger(attacker, Trigger.ATTACK)

        # the attack ends if the attacker's own effect removed the creature it was attacking
        if target is not AttackTarget.CREATURE or targets[0].zone is Zone.BATTLE:
            blocker = yield from self._ask_for_blocker(attacker, target, targets)
            if blocker:
                self._events.append(Blocked(attacker.uid, blocker.uid))
                self._engage([blocker])
                self._battle(attacker, blocker)
            elif target is AttackTarget.CREATURE:
                self._battle(attacker, targets[0])
            elif target is AttackTarget.SAFEGUARDS:
                yield from self._break_safeguards(attacker, targets)
            else:
                self._finish(attacker.owner, EndReason.ATTACK)
                return

        if attacker.has(Ability.RETURNS_AFTER_ATTACK) and attacker.zone is Zone.BATTLE:
            self._move(attacker, Zone.HAND)

    def _ask_for_blocker(
        self, attacker: CardInstance, target: AttackTarget, targets: list[CardInstance]
    ) -> Generator[Decision, list[CardInstance], CardInstance | None]:
        if attacker.has(Ability.UNBLOCKABLE):
            return None
        defender = 1 - attacker.owner
        blockers = [c for c in self.zones[defender][Zone.BATTLE] if c.has(Ability.DEFENDER) and not c.engaged]
        if not blockers:
            return None
        chosen = yield Decision(
            defender, DecisionKind.BLOCK, _uids(blockers), 0, 1, attacker.uid,
            attack_target=target, attacked=_uids(targets),
        )
        return chosen[0] if chosen else None

    def _battle(self, attacker: CardInstance, defender: CardInstance) -> None:
        attacker_power = attacker.card.power + attacker.card.attack_bonus
        defender_power = defender.card.power
        self._events.append(BattleFought(attacker.uid, defender.uid, attacker_power, defender_power))
        self._progress_this_turn = True

        both = attacker.has(Ability.DESTROYS_BOTH_IN_BATTLE) or defender.has(Ability.DESTROYS_BOTH_IN_BATTLE)
        if both or attacker_power >= defender_power:
            self._destroy(defender)
        if both or defender_power >= attacker_power:
            self._destroy(attacker)

    def _break_safeguards(self, attacker: CardInstance, safeguards: list[CardInstance]) -> Flow:
        if attacker.has(Ability.CRUSHES_SAFEGUARDS):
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
            # asked for every card, so that the attacker can't tell which ones have Safeguard Active
            options = (safeguard.uid,) if safeguard.has(Ability.SAFEGUARD_ACTIVE) else ()
            play = yield Decision(
                owner, DecisionKind.REVEAL_SAFEGUARD, options, 0, len(options), safeguard.uid,
                revealed_card=safeguard.card.id,
            )
            if play:
                yield from self._enter_battle(safeguard)
            else:
                self._move(safeguard, Zone.HAND)


def _uids(instances: Iterable[CardInstance]) -> tuple[int, ...]:
    return tuple(instance.uid for instance in instances)
