"""What the gestures on the board mean: cards dragged into mana or into battle, the mana that pays for them, arrows from
attackers to what they attack, and Defenders dragged onto what is attacked.

What is allowed comes from the server: the actions, the decision, the reasons, the forecasts and the suggested payments
in the view. Nothing here knows the rules, except that a payment needs a card of the right element.
"""

from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from clash.cards import CardType
from clash.client import match_texts as texts
from clash.client.hidden_notices import Notice
from clash.client.interaction import (
    Clicked,
    Dropped,
    Gesture,
    Grip,
    Interaction,
    Missed,
    Outcome,
    Point,
    State,
    Targets,
)
from clash.protocol import messages as m
from clash.rules import Attack, Decision, DecisionKind, Forecast, MatchView, Phase, Refusal

if TYPE_CHECKING:
    from clash.client.match_controls import MatchControls

# in seconds, how long the reason of a refusal is shown
REFUSAL_TIME = 5.0


class Area(StrEnum):
    """Where a card can be let go, other than on a card."""

    MANA = "mana"
    BATTLE = "battle"
    # where the opponent's cards lie
    THEIRS = "theirs"
    # where the opponent's hand is, which an arrow attacks the opponent on
    OPPONENT = "opponent"
    # on what is attacked, where a Defender is dragged to block
    GUARD = "guard"
    # the player's own hand, where a broken safeguard is taken
    HAND = "hand"


# what has a meaning as a target for a card of the hand, in each phase; the rest says why not
TARGETS = {
    Phase.MANA: Targets(frozenset({Area.MANA, Area.BATTLE})),
    Phase.SUMMON: Targets(frozenset({Area.BATTLE})),
    Phase.ATTACK: Targets(frozenset()),
}

# where a card can be let go, or what an arrow can point at: an area, or the uid of a card
type Spot = Area | int


@dataclass(frozen=True)
class Question:
    notice: Notice
    title: str
    text: str
    # on the button that goes on
    go_on: str


# asks the player; the callable is what going on does, and canceling does nothing
type Confirm = Callable[[Question, Callable[[], None]], None]


class MatchMoves:
    def __init__(self, controls: MatchControls, confirm: Confirm):
        self._controls = controls
        # the view that the moves were last worked out for, and those moves
        self._moves_of: tuple[MatchView, dict[int, Gesture], tuple[int, ...]] | None = None
        self._confirm = confirm
        self._interaction = Interaction()
        # mana that the player selected to pay with, in the order of the clicks
        self.selected: list[int] = []
        # what the mouse has the held card or arrow over
        self.over: Spot | None = None
        self.refusal: str | None = None
        # an attack on the opponent has been let go on their portrait, and was not sent yet or is not settled
        self.aimed_at_player = False
        self._refusal_left = 0.0
        # a move was refused, and the card that was let go has not yet been sent back for it
        self._just_refused = False
        self._advanced: MatchView | None = None
        # the number of the creature that was let go on what it attacks, or on the guard, and was not settled yet
        self.committed: dict[int, int] = {}

    def view_changed(self) -> None:
        self.aimed_at_player = False
        self.committed = {}
        ready = set(self._controls.view.actions.ready_mana)
        self.selected = [uid for uid in self.selected if uid in ready]
        self._sync()

    def _sync(self) -> None:
        controls = self._controls
        if block := self._block:
            self._interaction.resume()
            carry = Gesture(Grip.CARRY, (Targets(frozenset({Area.GUARD})),))
            reasons = [refusal.uid for refusal in block.reasons]
            self._interaction.offer({uid: carry for uid in block.options}, clickable=reasons)
            return
        if reveal := self._reveal:
            self._interaction.resume()
            carry = Gesture(Grip.CARRY, (Targets(frozenset(self.reveal_areas)),))
            self._interaction.offer({reveal.source: carry})
            return
        if not controls.can_move:
            self._interaction.wait()
            return
        self._interaction.resume()
        view = controls.view
        # asked for many times in every frame, and only another view changes what can be moved
        if self._moves_of is None or self._moves_of[0] is not view:
            self._moves_of = view, *self._moves_in(view)
        self._interaction.offer(self._moves_of[1], clickable=self._moves_of[2])

    def _moves_in(self, view: MatchView) -> tuple[dict[int, Gesture], tuple[int, ...]]:
        """What can be done with the cards on the player's own turn, and which others a click is meant for."""
        carry = Gesture(Grip.CARRY, (TARGETS[view.phase],))
        # also cards that can't be played, so that dropping one says why
        gestures = {card.uid: carry for card in view.own.hand}
        gestures |= {attack.attacker: Gesture(Grip.AIM, self._attack_targets(attack)) for attack in self._attacks}
        idle = [refusal.uid for refusal in view.actions.reasons if refusal.uid not in gestures]
        return gestures, (*view.actions.ready_mana, *idle)

    def _attack_targets(self, attack: Attack) -> tuple[Targets, ...]:
        groups = []
        if attack.creatures:
            groups.append(Targets(frozenset(attack.creatures)))
        if attack.safeguards:
            safeguards = frozenset(card.uid for card in self._controls.view.opponent.safeguards)
            groups.append(Targets(safeguards, attack.safeguards))
        if attack.player:
            groups.append(Targets(frozenset({Area.OPPONENT})))
        return tuple(groups)

    @property
    def _attacks(self) -> tuple[Attack, ...]:
        """Also before the attack phase, for an attack that passes the phases on the way."""
        actions = self._controls.view.actions
        return actions.attacks if self._controls.view.phase is Phase.ATTACK else actions.next_attacks

    @property
    def _reveal(self) -> Decision | None:
        """The broken safeguard that this player looks at, while they are free to decide what becomes of it."""
        controls = self._controls
        decision = controls.view.decision
        if controls.waiting or controls.paused or controls.busy or controls.view.result or not controls.choice:
            return None
        if decision and decision.kind is DecisionKind.REVEAL_SAFEGUARD and decision.player == controls.view.player:
            return decision
        return None

    @property
    def reveal_areas(self) -> set[Area]:
        """Where the revealed safeguard can be let go: always in the hand, and in the battle zone if it can be
        played."""
        reveal = self._reveal
        if not reveal:
            return set()
        return {Area.HAND, Area.BATTLE} if reveal.options else {Area.HAND}

    @property
    def _block(self) -> Decision | None:
        """The block that this player decides on, while they are free to."""
        controls = self._controls
        decision = controls.view.decision
        if controls.waiting or controls.paused or controls.busy or controls.view.result:
            return None
        if decision and decision.kind is DecisionKind.BLOCK and decision.player == controls.view.player:
            return decision
        return None

    # what the screen shows

    @property
    def holding(self) -> int | None:
        self._sync()
        return self._interaction.source

    @property
    def aiming(self) -> bool:
        """Whether an arrow follows the mouse."""
        self._sync()
        return self._interaction.state is State.AIMING

    @property
    def carrying(self) -> bool:
        """Whether the held card itself follows the mouse."""
        return self.holding is not None and self._interaction.grip is Grip.CARRY

    @property
    def pinned(self) -> tuple[Hashable, ...]:
        """Targets of the arrow that are already chosen, in the order they were."""
        return self._interaction.pinned

    @property
    def open_targets(self) -> set[Hashable]:
        """What the held card or arrow can still be let go on."""
        self._sync()
        return self._interaction.open_targets

    @property
    def usable(self) -> Sequence[int]:
        """Cards of the hand that can do something in this phase."""
        if not self._controls.can_move:
            return ()
        actions = self._controls.view.actions
        return actions.play_as_mana or actions.play

    @property
    def paying(self) -> tuple[int, ...]:
        """The mana that would pay for the held card."""
        held = self.holding
        if held is None or not self._in_hand(held) or self.problem(held, Area.BATTLE):
            return ()
        return self._payment(held)

    @property
    def open_areas(self) -> set[Area]:
        held = self.holding
        if held is None or not self._in_hand(held):
            return set()
        return {area for area in (Area.MANA, Area.BATTLE) if not self.problem(held, area)}

    @property
    def invites_mana(self) -> bool:
        return bool(self._controls.can_move and self._controls.view.actions.play_as_mana)

    @property
    def forecast(self) -> Forecast | None:
        """What the battle would do that letting go where the mouse is starts."""
        held, over = self.holding, self.over
        if not self.aims_at_cards() or over not in self.open_targets:
            return None
        if block := self._block:
            return next(forecast for forecast in block.forecasts if forecast.creature == held)
        attack = next(attack for attack in self._attacks if attack.attacker == held)
        return next((forecast for forecast in attack.forecasts if forecast.creature == over), None)

    @property
    def preview(self) -> dict[int, int]:
        """By uid, the number that the held creature would fight with where the mouse is, so that its card shows what
        the forecast says: an attacker over what it can reach, a Defender over the guard."""
        held = self.holding
        if held is None or self._in_hand(held) or self._reveal:
            return {}
        if block := self._block:
            if self.over is not Area.GUARD:
                return {}
            return {held: next(f.defender_power for f in block.forecasts if f.creature == held)}
        if not (self.pinned or self.over in self.open_targets):
            return {}
        return {held: next(attack.power for attack in self._attacks if attack.attacker == held)}

    @property
    def guards(self) -> bool:
        """Whether the guard is there, as the player decides on a block."""
        return self._block is not None

    @property
    def would_block(self) -> bool:
        """Whether letting go now would block."""
        return self.guards and self.holding is not None and self.over is Area.GUARD

    def can_pick_up(self, uid: int) -> bool:
        """Whether a press on the card picks it up, or starts an arrow from it."""
        self._sync()
        return self._interaction.can_pick_up(uid)

    def takes_click(self, uid: int) -> bool:
        return self._controls.can_move and uid in self._controls.view.actions.ready_mana

    def aims_at_cards(self) -> bool:
        """Whether the held card is let go on cards, rather than on areas."""
        held = self.holding
        return held is not None and not self._in_hand(held) and not self._reveal

    def problem(self, uid: int, area: Area) -> str | None:
        """Why the card of the hand can't be let go there."""
        controls = self._controls
        view, name = controls.view, controls.card(uid).name
        if area in (Area.THEIRS, Area.OPPONENT):
            return texts.DROP_ON_OWN_SIDE
        if area is Area.MANA:
            return None if uid in view.actions.play_as_mana else texts.MANA_IS_OVER
        if view.phase is Phase.ATTACK:
            return texts.SUMMONING_IS_OVER
        for refusal in view.actions.reasons:
            if refusal.uid == uid:
                return texts.cannot_play(name, refusal.reason)
        if self.selected:
            cost = controls.cost(uid)
            if len(self.selected) != cost:
                return texts.wrong_amount(name, cost, len(self.selected))
            element = controls.card(uid).element
            if all(controls.card(mana).element != element for mana in self.selected):
                return texts.wrong_element(name, element)
        return None

    # what the player does

    def press(self, card: int | None, spot: Spot | None, position: Point) -> bool:
        """Returns whether the press was for the moves, and so for nothing else."""
        self._sync()
        was_held = self._interaction.source is not None
        if not was_held:
            self.committed = {}
        self.over = spot
        outcome = self._interaction.press(card, spot, position)
        self._follow(outcome)
        return was_held or outcome is not None or self._interaction.source is not None

    def point(self, spot: Spot | None, position: Point) -> None:
        self.over = spot
        self._interaction.move(position)

    def release(self, spot: Spot | None, position: Point) -> None:
        self._sync()
        self._follow(self._interaction.release(spot, position))

    def back(self) -> None:
        self._interaction.back()

    def cancel(self) -> None:
        self._interaction.cancel()

    def clear_selection(self) -> None:
        self.selected = []

    def _follow(self, outcome: Outcome | None) -> None:
        match outcome:
            case Clicked(card=uid):
                self._clicked(uid)
            case Dropped(card=uid, on=on) if self._block:
                self.committed = {uid: next(f.defender_power for f in self._block.forecasts if f.creature == uid)}
                self.refuse(None)
                self._controls.send(m.Answer((uid,), self._block.number))
            case Dropped(card=uid, on=(area,)) | Missed(card=uid, on=area) if (
                self._reveal and uid == self._reveal.source
            ):
                self._answer_reveal(uid, area)
            case Missed(card=uid, on=Area.HAND) if self._in_hand(uid):
                pass
            case Dropped(card=uid, on=on) if not self._in_hand(uid):
                self._attack(uid, on)
            case Missed(card=uid, on=spot) if not self._in_hand(uid):
                self._missed_target(uid, spot)
            case Dropped(card=uid, on=(area,)) | Missed(card=uid, on=area):
                self._drop(uid, area)

    def _answer_reveal(self, uid: int, area: Hashable) -> None:
        reveal = self._reveal
        if area is Area.HAND:
            self.refuse(None)
            self._controls.send(m.Answer((), reveal.number))
        elif area is Area.BATTLE and reveal.options:
            self.refuse(None)
            self._controls.send(m.Answer((uid,), reveal.number))
        elif area is Area.BATTLE:
            self.refuse(texts.only_to_the_hand(self._controls.revealed.name))

    def _clicked(self, uid: int) -> None:
        if uid in self._controls.view.actions.ready_mana and not self._block:
            if uid in self.selected:
                self.selected.remove(uid)
            else:
                self.selected.append(uid)
            return
        reasons = self._block.reasons if self._block else self._controls.view.actions.reasons
        self.refuse(self._reason(uid, reasons))

    def _missed_target(self, uid: int, spot: Spot) -> None:
        """A card that an arrow can't point at says why."""
        if self._block or not isinstance(spot, int):
            return
        attack = next(attack for attack in self._attacks if attack.attacker == uid)
        self.refuse(self._reason(spot, attack.reasons))

    def _reason(self, uid: int, reasons: Sequence[Refusal]) -> str | None:
        reason = next((refusal.reason for refusal in reasons if refusal.uid == uid), None)
        return reason and texts.refusal(self._name(uid), reason)

    def _name(self, uid: int) -> str:
        number = self._controls.safeguard_number(uid)
        return f"Safeguard {number}" if number else self._controls.card(uid).name

    def refuse(self, reason: str | None) -> None:
        self.refusal, self._refusal_left = reason, REFUSAL_TIME
        self._just_refused = reason is not None

    def take_refused(self) -> bool:
        """Whether the last move was refused since this was last asked."""
        refused, self._just_refused = self._just_refused, False
        return refused

    def _attack(self, attacker: int, on: tuple[Hashable, ...]) -> None:
        self.aimed_at_player = on == (Area.OPPONENT,)
        view = self._controls.view
        advance = view.phase is not Phase.ATTACK
        attack = next(attack for attack in self._attacks if attack.attacker == attacker)
        self.committed = {attacker: attack.power}
        if on == (Area.OPPONENT,):
            request = m.AttackPlayer(attacker, advance)
        elif on[0] in attack.creatures:
            request = m.AttackCreature(attacker, on[0], advance)
        else:
            request = m.AttackSafeguards(attacker, on, advance)
        self.refuse(None)
        questions = []
        if view.phase is Phase.MANA and view.own.hand:
            questions.append(Question(Notice.ATTACK_FROM_MANA, texts.ATTACK_TITLE, texts.ATTACK_FROM_MANA, "Attack"))
        elif view.phase is Phase.SUMMON and view.actions.play:
            text = texts.ATTACK_FROM_SUMMON
            questions.append(Question(Notice.ATTACK_FROM_SUMMON, texts.ATTACK_TITLE, text, "Attack"))
        self._ask(questions, request, view)

    def _drop(self, uid: int, area: Area) -> None:
        if problem := self.problem(uid, area):
            self.refuse(problem)
            return
        self.refuse(None)
        if area is Area.MANA:
            self._controls.send(m.PlayMana(uid))
            return
        view = self._controls.view
        request = m.PlayCard(uid, self._payment(uid), advance=view.phase is Phase.MANA)
        self._ask(self._questions(uid, request), request, view)

    def _in_hand(self, uid: int) -> bool:
        return any(card.uid == uid for card in self._controls.view.own.hand)

    def _payment(self, uid: int) -> tuple[int, ...]:
        if self.selected:
            return tuple(self.selected)
        return next((payment.mana for payment in self._controls.view.actions.payments if payment.uid == uid), ())

    def _questions(self, uid: int, request: m.PlayCard) -> list[Question]:
        card = self._controls.card(uid)
        questions = []
        if request.advance:
            verb = "Summon" if card.type is CardType.CREATURE else "Play"
            text = texts.skips_mana(verb, card.name)
            questions.append(Question(Notice.SKIP_MANA, texts.SKIP_MANA_TITLE, text, f"{verb} and skip mana"))
        if not self.selected:
            text = texts.automatic_payment(card.name, len(request.mana))
            questions.append(Question(Notice.AUTOMATIC_PAYMENT, texts.PAYMENT_TITLE, text, "Pay"))
        if card.type is CardType.SPELL and uid in self._controls.view.actions.without_targets:
            text = texts.without_targets(card.name)
            questions.append(Question(Notice.SPELL_WITHOUT_TARGETS, texts.NO_TARGET_TITLE, text, "Play anyway"))
        return questions

    def _ask(self, questions: Sequence[Question], request: m.Request, asked_in: MatchView) -> None:
        """One after the other, and nothing is sent before the last answer."""
        # the match may have gone on while the player was asked
        if self._controls.view is not asked_in or not self._controls.can_move:
            return
        if not questions:
            self._controls.send(request)
            return
        self._confirm(questions[0], lambda: self._ask(questions[1:], request, asked_in))

    # by itself

    def pass_time(self, seconds: float) -> None:
        self._refusal_left -= seconds
        if self._refusal_left <= 0:
            self.refusal = None

    def advance_by_itself(self) -> None:
        """Out of a phase in which nothing is left to do. Never out of the attack phase, as that ends the turn."""
        controls = self._controls
        view = controls.view
        if view is self._advanced or not controls.can_move or self.holding is not None:
            return
        if (view.phase is Phase.MANA and not view.actions.play_as_mana) or (
            view.phase is Phase.SUMMON and not view.actions.play
        ):
            # once for each view, so that a refused advance isn't sent again and again
            self._advanced = view
            controls.send(m.NextPhase())
