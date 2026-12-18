"""What the gestures on the board mean: cards dragged into mana or into battle, and the mana that pays for them.

What is allowed comes from the server: the actions, the reasons and the suggested payments in the view. Nothing here
knows the rules, except that a payment needs a card of the right element.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from clash.cards import CardType
from clash.client import match_texts as texts
from clash.client.hidden_notices import Notice
from clash.client.interaction import Clicked, Dropped, Gesture, Grip, Interaction, Missed, Outcome, Point, Targets
from clash.protocol import messages as m
from clash.rules import MatchView, Phase

if TYPE_CHECKING:
    from clash.client.match_controls import MatchControls

# in seconds, how long the reason of a refusal is shown
REFUSAL_TIME = 5.0


class Area(StrEnum):
    """Where a card can be let go."""

    MANA = "mana"
    BATTLE = "battle"
    # where the opponent's cards lie
    THEIRS = "theirs"


# what has a meaning as a target, in each phase; the rest says why not
TARGETS = {
    Phase.MANA: Targets(frozenset({Area.MANA, Area.BATTLE})),
    Phase.SUMMON: Targets(frozenset({Area.BATTLE})),
    Phase.ATTACK: Targets(frozenset()),
}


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
        self._confirm = confirm
        self._interaction = Interaction()
        # mana that the player selected to pay with, in the order of the clicks
        self.selected: list[int] = []
        # where the mouse has the held card
        self.over: Area | None = None
        self.refusal: str | None = None
        self._refusal_left = 0.0
        self._advanced: MatchView | None = None

    def view_changed(self) -> None:
        ready = set(self._controls.view.actions.ready_mana)
        self.selected = [uid for uid in self.selected if uid in ready]
        self._sync()

    def _sync(self) -> None:
        controls = self._controls
        if not controls.can_move:
            self._interaction.wait()
            return
        self._interaction.resume()
        view = controls.view
        carry = Gesture(Grip.CARRY, (TARGETS[view.phase],))
        # also cards that can't be played, so that dropping one says why
        self._interaction.offer({card.uid: carry for card in view.own.hand}, clickable=view.actions.ready_mana)

    # what the screen shows

    @property
    def holding(self) -> int | None:
        self._sync()
        return self._interaction.source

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
        if held is None or self.problem(held, Area.BATTLE):
            return ()
        return self._payment(held)

    @property
    def open_areas(self) -> set[Area]:
        held = self.holding
        return {area for area in (Area.MANA, Area.BATTLE) if held is not None and not self.problem(held, area)}

    @property
    def invites_mana(self) -> bool:
        return bool(self._controls.can_move and self._controls.view.actions.play_as_mana)

    def takes_click(self, uid: int) -> bool:
        return self._controls.can_move and uid in self._controls.view.actions.ready_mana

    def problem(self, uid: int, area: Area) -> str | None:
        """Why the card can't be let go there."""
        controls = self._controls
        view, name = controls.view, controls.card(uid).name
        if area is Area.THEIRS:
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

    def press(self, card: int | None, area: Area | None, position: Point) -> bool:
        """Returns whether the press was for the moves, and so for nothing else."""
        self._sync()
        was_held = self._interaction.source is not None
        self.over = area
        outcome = self._interaction.press(card, area, position)
        self._follow(outcome)
        return was_held or outcome is not None or self._interaction.source is not None

    def point(self, area: Area | None, position: Point) -> None:
        self.over = area
        self._interaction.move(position)

    def release(self, area: Area | None, position: Point) -> None:
        self._sync()
        self._follow(self._interaction.release(area, position))

    def back(self) -> None:
        self._interaction.back()

    def cancel(self) -> None:
        self._interaction.cancel()

    def clear_selection(self) -> None:
        self.selected = []

    def _follow(self, outcome: Outcome | None) -> None:
        match outcome:
            case Clicked(card=uid):
                if uid in self.selected:
                    self.selected.remove(uid)
                else:
                    self.selected.append(uid)
            case Dropped(card=uid, on=(area,)) | Missed(card=uid, on=area):
                self._drop(uid, area)

    def _drop(self, uid: int, area: Area) -> None:
        if problem := self.problem(uid, area):
            self.refusal, self._refusal_left = problem, REFUSAL_TIME
            return
        self.refusal = None
        if area is Area.MANA:
            self._controls.send(m.PlayMana(uid))
            return
        view = self._controls.view
        request = m.PlayCard(uid, self._payment(uid), advance=view.phase is Phase.MANA)
        self._ask(self._questions(uid, request), request, view)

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
