"""Which cards and buttons of the match screen do something, and what is sent to the server. Cards of the hand and mana
are dragged and clicked through the moves.

What is allowed comes from the server: the actions and the pending decision in the view. Nothing here knows the rules.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from clash.cards import Card
from clash.client import match_texts as texts
from clash.client.match_moves import Confirm, MatchMoves
from clash.protocol import messages as m
from clash.rules import Attack, AttackTarget, DecisionKind, MatchView, Phase


@dataclass(frozen=True)
class Choice:
    """Cards that the player has to choose before anything else can be done."""

    prompt: str
    options: tuple[int, ...]
    minimum: int
    maximum: int
    # text of the button that sends the chosen cards
    confirm: str
    request: Callable[[tuple[int, ...]], m.Request]
    # the card that this choice is about: the one to pay for, the attacker, or the one with the effect
    source: int
    # text of a button that chooses nothing
    decline: str | None = None
    cancellable: bool = False
    # the order of the chosen cards matters
    ordered: bool = False


@dataclass(frozen=True)
class Button:
    text: str
    press: Callable[[], None]
    enabled: bool = True
    primary: bool = False
    # does nothing but let the match go on, and always has the same place
    passes: bool = False


class MatchControls:
    def __init__(
        self, cards: Mapping[int, Card], view: MatchView, send: Callable[[m.Request], None], confirm: Confirm
    ):
        self._cards = cards
        self._send_request = send
        self.moves = MatchMoves(self, confirm)
        # while the opponent is disconnected
        self.paused = False
        # while animations are running
        self.busy = False
        self.set_view(view)

    def set_view(self, view: MatchView) -> None:
        """The match has changed."""
        self.view = view
        self.waiting = False
        self.busy = False
        self.selected: list[int] = []
        sides = view.own, view.opponent
        self._visible = {
            card.uid: card
            for side in sides
            for zone in (side.hand, side.mana, side.battle, side.safeguards, side.graveyard)
            for card in zone
        }
        self.choice = self._choice_for_decision()
        if self.revealed_card:
            # the only card there is to choose, so it needs no click
            self.selected = list(self.choice.options)
        self.moves.view_changed()

    def start_animations(self) -> None:
        """What can be done next is only known after set_view."""
        self.busy = True
        self.choice = None
        self.selected = []
        self.moves.cancel()

    def refused(self) -> None:
        """The server refused the last request, so nothing has changed."""
        self.waiting = False

    # what the screen shows

    @property
    def is_own_turn(self) -> bool:
        return self.view.active_player == self.view.player

    @property
    def can_move(self) -> bool:
        """Whether the player is free to move: it is their turn, and nothing is being waited for or chosen."""
        if self.waiting or self.paused or self.busy or self.choice:
            return False
        return self.is_own_turn and not self.view.decision and not self.view.result

    def card(self, uid: int) -> Card:
        return self._cards[self._visible[uid].card]

    def cost(self, uid: int) -> int:
        """What the card costs now."""
        return next(state.cost for state in self.view.states if state.uid == uid)

    @property
    def revealed_card(self) -> int | None:
        """The broken safeguard that this player is looking at."""
        decision = self.view.decision
        return decision.revealed_card if decision and not self.busy else None

    @property
    def clickable(self) -> Sequence[int]:
        if self.waiting or self.paused or self.busy:
            return ()
        if self.choice:
            return () if self.revealed_card else self.choice.options
        return tuple(attack.attacker for attack in self.view.actions.attacks)

    @property
    def prompt(self) -> str:
        """Empty while there is nothing to ask and nothing to wait for."""
        decision = self.view.decision
        if self.choice:
            return self.choice.prompt
        if decision and decision.player != self.view.player:
            return self._describe_waiting()
        return ""

    @property
    def buttons(self) -> list[Button]:
        if self.waiting or self.paused or self.busy or self.view.result:
            return []
        if self.choice:
            return self._choice_buttons(self.choice)
        if not self.is_own_turn or self.view.decision:
            return []

        match self.view.phase:
            case Phase.MANA:
                return [Button(texts.SKIP_MANA, lambda: self.send(m.NextPhase()), passes=True)]
            case Phase.SUMMON:
                return [Button(texts.TO_ATTACK, lambda: self.send(m.NextPhase()), passes=True)]
            case Phase.ATTACK:
                chosen = self.selected[0] if self.selected else None
                end_turn = Button(texts.END_TURN, lambda: self.send(m.EndTurn()), passes=True)
                return [*self._attack_buttons(chosen), end_turn]

    # what the player does

    def click(self, uid: int) -> None:
        if uid not in self.clickable:
            return
        if uid in self.selected:
            self.selected.remove(uid)
        elif not self.choice or self.choice.maximum == 1:
            self.selected = [uid]
        elif len(self.selected) < self.choice.maximum:
            self.selected.append(uid)

    def send(self, request: m.Request) -> None:
        self.waiting = True
        self._send_request(request)

    # choices that the player starts

    def _choice_buttons(self, choice: Choice) -> list[Button]:
        chosen = tuple(self.selected)
        buttons = []
        if choice.maximum:
            enabled = max(1, choice.minimum) <= len(chosen) <= choice.maximum
            buttons.append(Button(choice.confirm, lambda: self.send(choice.request(chosen)), enabled, primary=True))
        if choice.decline:
            buttons.append(Button(choice.decline, lambda: self.send(choice.request(())), passes=True))
        if choice.cancellable:
            buttons.append(Button("Cancel", self._cancel, passes=True))
        return buttons

    def _start(self, choice: Choice, selected: Sequence[int] = ()) -> None:
        self.choice = choice
        if not selected and len(choice.options) == choice.minimum:
            # there is nothing to decide, so the cards only have to be confirmed
            selected = choice.options
        self.selected = list(selected)

    def _cancel(self) -> None:
        self.choice = None
        self.selected = []

    def _attack_buttons(self, attacker: int | None) -> list[Button]:
        attack = next((attack for attack in self.view.actions.attacks if attack.attacker == attacker), None)
        if self.view.opponent.safeguards:
            first = Button(
                "Attack safeguards", lambda: self._attack_safeguards(attack), bool(attack and attack.safeguards), True
            )
        else:
            first = Button(
                "Attack opponent!", lambda: self.send(m.AttackPlayer(attacker)), bool(attack and attack.player), True
            )
        return [
            first,
            Button("Attack a creature", lambda: self._attack_creature(attack), bool(attack and attack.creatures), True),
        ]

    def _attack_safeguards(self, attack: Attack) -> None:
        self._start(
            Choice(
                f"Choose {texts.count_safeguards(attack.safeguards)} to break with {self.card(attack.attacker).name}.",
                tuple(card.uid for card in self.view.opponent.safeguards),
                attack.safeguards,
                attack.safeguards,
                "Attack",
                lambda safeguards: m.AttackSafeguards(attack.attacker, safeguards),
                attack.attacker,
                cancellable=True,
            )
        )

    def _attack_creature(self, attack: Attack) -> None:
        self._start(
            Choice(
                f"Choose a creature to attack with {self.card(attack.attacker).name}.",
                attack.creatures,
                1,
                1,
                "Attack",
                lambda creature: m.AttackCreature(attack.attacker, creature[0]),
                attack.attacker,
                cancellable=True,
            )
        )

    # choices that the server asks for

    def _choice_for_decision(self) -> Choice | None:
        decision = self.view.decision
        if not decision or decision.player != self.view.player:
            return None

        ordered = False
        decline = None
        match decision.kind:
            case DecisionKind.CHOOSE_CARDS:
                source = self.card(decision.source)
                prompt = f"{source.name}: {texts.describe_effect(decision.effect, decision.maximum)}"
                confirm = "Confirm"
            case DecisionKind.BLOCK:
                prompt = f"{self._describe_attack()} Choose a creature to block it with, or don't block."
                confirm, decline = "Block", "Don't block"
            case DecisionKind.ORDER_SAFEGUARDS:
                prompt = "Your safeguards were broken. Choose them in the order in which you want to look at them."
                confirm, ordered = "Confirm", True
            case DecisionKind.REVEAL_SAFEGUARD:
                number = self._visible[decision.source].safeguard_number
                prompt = f"Your safeguard {number} was {self._cards[decision.revealed_card].name}."
                if decision.options:
                    prompt += " You can play it for free."
                confirm, decline = "Play it for free", "Take it to your hand"
        return Choice(
            prompt,
            decision.options,
            decision.minimum,
            decision.maximum,
            confirm,
            lambda chosen: m.Answer(chosen, decision.number),
            decision.source,
            decline,
            ordered=ordered,
        )

    def _describe_waiting(self) -> str:
        decision = self.view.decision
        text = texts.WAITING[decision.kind]
        return f"{self._describe_attack()} {text}" if decision.kind is DecisionKind.BLOCK else text

    def _describe_attack(self) -> str:
        decision = self.view.decision
        own = decision.player == self.view.player
        attacker = f"{'Your opponent' if own else 'You'} {'attacks' if own else 'attack'}"
        whose = "your" if own else "your opponent's"
        match decision.attack_target:
            case AttackTarget.PLAYER:
                target = "you directly" if own else "your opponent directly"
            case AttackTarget.CREATURE:
                target = f"{whose} {self.card(decision.attacked[0]).name}"
            case AttackTarget.SAFEGUARDS:
                numbers = [self._visible[uid].safeguard_number for uid in decision.attacked]
                target = f"{whose} {texts.list_safeguards(numbers)}"
        return f"{attacker} {target} with {self.card(decision.source).name}."
