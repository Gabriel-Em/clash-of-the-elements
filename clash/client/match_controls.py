"""Which cards and buttons of the match screen do something, and what is sent to the server.

What is allowed comes from the server: the actions and the pending decision in the view. Nothing here knows the rules,
except that a payment needs a card of the right element.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from clash.cards import Card, CardType
from clash.client import match_texts as texts
from clash.client.hidden_notices import Notice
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
    # mana to pay with, whose zone lights up instead of every card in it
    pays: bool = False
    is_valid: Callable[[Sequence[int]], bool] = lambda chosen: True


@dataclass(frozen=True)
class Button:
    text: str
    press: Callable[[], None]
    enabled: bool = True
    primary: bool = False
    # does nothing but let the match go on, and always has the same place
    passes: bool = False


# asks the player to confirm what the text says; the callable is what confirming does
type Confirm = Callable[[Notice, str, Callable[[], None]], None]


class MatchControls:
    def __init__(
        self, cards: Mapping[int, Card], view: MatchView, send: Callable[[m.Request], None], confirm: Confirm
    ):
        self._cards = cards
        self._send_request = send
        self._confirm = confirm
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

    def start_animations(self) -> None:
        """What can be done next is only known after set_view."""
        self.busy = True
        self.choice = None
        self.selected = []

    def refused(self) -> None:
        """The server refused the last request, so nothing has changed."""
        self.waiting = False

    # what the screen shows

    @property
    def is_own_turn(self) -> bool:
        return self.view.active_player == self.view.player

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
        actions = self.view.actions
        return actions.play_as_mana or actions.play or tuple(attack.attacker for attack in actions.attacks)

    @property
    def prompt(self) -> str:
        decision = self.view.decision
        if self.choice:
            return self.choice.prompt
        if decision and decision.player != self.view.player:
            return self._describe_waiting()
        if not self.is_own_turn:
            return "It is your opponent's turn."
        return (texts.IDLE if self.clickable else texts.NOTHING_TO_DO)[self.view.phase]

    @property
    def buttons(self) -> list[Button]:
        if self.waiting or self.paused or self.busy or self.view.result:
            return []
        if self.choice:
            return self._choice_buttons(self.choice)
        if not self.is_own_turn or self.view.decision:
            return []

        chosen = self.selected[0] if self.selected else None
        next_phase = Button("Next phase", lambda: self._send(m.NextPhase()), passes=True)
        match self.view.phase:
            case Phase.MANA:
                return [
                    Button("Play as mana", lambda: self._send(m.PlayMana(chosen)), chosen is not None, primary=True),
                    next_phase,
                ]
            case Phase.SUMMON:
                return [Button("Play card", lambda: self._pay_for(chosen), chosen is not None, primary=True), next_phase]
            case Phase.ATTACK:
                return [*self._attack_buttons(chosen), Button("End turn", lambda: self._send(m.EndTurn()), passes=True)]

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

    def _send(self, request: m.Request) -> None:
        self.waiting = True
        self._send_request(request)

    # choices that the player starts

    def _choice_buttons(self, choice: Choice) -> list[Button]:
        chosen = tuple(self.selected)
        buttons = []
        if choice.maximum:
            enabled = max(1, choice.minimum) <= len(chosen) <= choice.maximum and choice.is_valid(chosen)
            buttons.append(Button(choice.confirm, lambda: self._send(choice.request(chosen)), enabled, primary=True))
        if choice.decline:
            buttons.append(Button(choice.decline, lambda: self._send(choice.request(())), passes=True))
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

    def _pay_for(self, uid: int) -> None:
        card = self._card(uid)
        if card.type is CardType.SPELL and uid in self.view.actions.without_targets:
            self._confirm(Notice.SPELL_WITHOUT_TARGETS, texts.without_targets(card.name), lambda: self._go_on_paying(uid))
        else:
            self._start_paying(uid)

    def _go_on_paying(self, uid: int) -> None:
        # the match may have gone on while the player was asked
        if uid in self.clickable and not self.choice:
            self._start_paying(uid)

    def _start_paying(self, uid: int) -> None:
        card = self._card(uid)
        self._start(
            Choice(
                f"Choose {card.cost} mana to pay for {card.name}. At least one must be {card.element}.",
                self.view.actions.ready_mana,
                card.cost,
                card.cost,
                "Pay",
                lambda mana: m.PlayCard(uid, mana),
                uid,
                cancellable=True,
                pays=True,
                is_valid=lambda mana: any(self._card(paid).element == card.element for paid in mana),
            ),
            self._suggest_payment(card),
        )

    def _suggest_payment(self, card: Card) -> list[int]:
        """The first mana that can pay for the card."""
        mana = self.view.actions.ready_mana
        right_element = next(uid for uid in mana if self._card(uid).element == card.element)
        others = [uid for uid in mana if uid != right_element][: card.cost - 1]
        return sorted([right_element, *others], key=mana.index)

    def _attack_buttons(self, attacker: int | None) -> list[Button]:
        attack = next((attack for attack in self.view.actions.attacks if attack.attacker == attacker), None)
        if self.view.opponent.safeguards:
            first = Button(
                "Attack safeguards", lambda: self._attack_safeguards(attack), bool(attack and attack.safeguards), True
            )
        else:
            first = Button(
                "Attack opponent!", lambda: self._send(m.AttackPlayer(attacker)), bool(attack and attack.player), True
            )
        return [
            first,
            Button("Attack a creature", lambda: self._attack_creature(attack), bool(attack and attack.creatures), True),
        ]

    def _attack_safeguards(self, attack: Attack) -> None:
        self._start(
            Choice(
                f"Choose {texts.count_safeguards(attack.safeguards)} to break with {self._card(attack.attacker).name}.",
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
                f"Choose a creature to attack with {self._card(attack.attacker).name}.",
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
                source = self._card(decision.source)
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
                target = f"{whose} {self._card(decision.attacked[0]).name}"
            case AttackTarget.SAFEGUARDS:
                numbers = [self._visible[uid].safeguard_number for uid in decision.attacked]
                target = f"{whose} {texts.list_safeguards(numbers)}"
        return f"{attacker} {target} with {self._card(decision.source).name}."

    def _card(self, uid: int) -> Card:
        return self._cards[self._visible[uid].card]
