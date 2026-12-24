"""Which cards and buttons of the match screen do something, and what is sent to the server. Cards of the hand and mana,
attacks and blocks are dragged and clicked through the moves.

What is allowed comes from the server: the actions and the pending decision in the view. Nothing here knows the rules.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from clash.cards import Card, Zone
from clash.client import match_texts as texts
from clash.client.match_moves import Confirm, MatchMoves
from clash.client.preferences import SafeguardAsking
from clash.client.rails import Rails
from clash.protocol import messages as m
from clash.rules import AttackTarget, CardState, CardView, DecisionKind, MatchView, Phase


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
    # the card that this choice is about: the attacker, or the one with the effect
    source: int
    # text of a button that chooses nothing
    decline: str | None = None
    # the order of the chosen cards matters
    ordered: bool = False
    # chosen for an effect of the source, which an arrow from it points at
    aimed: bool = False
    # the cards lie in a graveyard, which the player looks through before choosing, so a click only selects
    in_tray: bool = False
    # the tray holds the player's deck
    search: bool = False
    # one card of each has to be chosen
    groups: tuple[tuple[int, ...], ...] = ()

    @property
    def at_once(self) -> bool:
        """A single card of the board for an effect is chosen by the click on it, as the preview is on hover."""
        return self.aimed and not self.in_tray and self.minimum == self.maximum == 1

    @property
    def chained(self) -> bool:
        """Several cards of the board, each of which keeps an arrow of its own. The last one sends them all."""
        return self.aimed and not self.in_tray and self.minimum == self.maximum > 1


@dataclass(frozen=True)
class Button:
    text: str
    press: Callable[[], None]
    enabled: bool = True
    primary: bool = False
    # does nothing but let the match go on, and always has the same place
    passes: bool = False
    # looks unavailable, and says why when pressed
    waits: bool = False


# an arrow that the player has let go of: the card it starts from, what it points at (nothing for the opponent), and
# whether it stays drawn while the answer of the server is awaited
type CommittedArrow = tuple[int, tuple[int, ...], bool]


class MatchControls:
    def __init__(
        self, cards: Mapping[int, Card], view: MatchView, send: Callable[[m.Request], None], confirm: Confirm
    ):
        self._cards = cards
        self._send_request = send
        self.moves = MatchMoves(self, confirm)
        # while the opponent is disconnected
        self.paused = False
        # what was sent last
        self.last_request: m.Request | None = None
        # the arrows of what was sent last, until the step that shows them takes them over
        self.committed_arrows: tuple[CommittedArrow, ...] = ()
        # while animations are running
        self.busy = False
        # how far the creatures that have to attack are turned at the moment, in degrees, as they rock, and how strongly
        # they glow red meanwhile
        self.shake, self.shake_glow = 0.0, 0.0
        # in seconds, since they last began to
        self.shaking_for = 0.0
        # the lines of the Circuits, whole for what is joined already
        self.rails = Rails(*([card.uid for card in side.battle if card.uid in lit] for side, lit in _lit(view)))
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
        # the cards of a deck that is searched, those that can be taken first
        self.searched: list[CardView] = []
        decision = view.decision
        if decision and decision.player == view.player and decision.kind is DecisionKind.SEARCH:
            # the others can't be chosen, so any number that no card has will do for them
            uids = (*decision.options, *range(-1, -len(decision.others) - 1, -1))
            cards = (*decision.cards, *decision.others)
            self.searched = [CardView(uid, card, False, False, False, None) for uid, card in zip(uids, cards)]
            self._visible |= {card.uid: card for card in self.searched}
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
        self.committed_arrows = ()
        if self.choice and self.choice.chained:
            self.selected = []
        if not self.choice and not self.busy:
            self.choice = self._choice_for_decision()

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

    def name_of(self, uid: int) -> str | None:
        """The name of a card that this player can tell, which a hidden one doesn't have."""
        visible = self._visible.get(uid)
        return self._cards[visible.card].name if visible and visible.card else None

    def state(self, uid: int) -> CardState | None:
        """What a card of the hand or of either battle zone is now: its power, abilities and bonuses."""
        return next((state for state in self.view.states if state.uid == uid), None)

    def cost(self, uid: int) -> int:
        """What the card costs now."""
        return next(state.cost for state in self.view.states if state.uid == uid)

    def safeguard_number(self, uid: int) -> int | None:
        return self._visible[uid].safeguard_number

    @property
    def revealed_card(self) -> int | None:
        """The broken safeguard that this player is looking at."""
        decision = self.view.decision
        return decision.revealed_card if decision and self.choice and not self.busy else None

    @property
    def revealed(self) -> Card | None:
        """The card of the broken safeguard that this player is looking at."""
        return None if self.revealed_card is None else self._cards[self.revealed_card]

    @property
    def clickable(self) -> Sequence[int]:
        if self.waiting or self.paused or self.busy:
            return ()
        if self.choice:
            return () if self.revealed_card else self.choice.options
        return ()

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
    def progress(self) -> str:
        """How many of the cards that an effect asks for are chosen, such as "1 / 2". Empty when it asks for one."""
        choice = self.choice
        if not (choice and choice.aimed and choice.maximum > 1):
            return ""
        return f"{len(self.selected)} / {choice.maximum}"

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
                if self.must_attack:
                    return [Button(texts.END_TURN, self._explain_the_wait, passes=True, waits=True)]
                return [Button(texts.END_TURN, lambda: self.send(m.EndTurn()), self.view.actions.end_turn, passes=True)]

    @property
    def must_attack(self) -> Sequence[int]:
        """The creatures that keep the turn from ending, while the player is free to attack with them."""
        return self.view.actions.must_attack if self.can_move and self.view.phase is Phase.ATTACK else ()

    def _explain_the_wait(self) -> None:
        self.moves.refuse(texts.has_to_attack(self.card(self.must_attack[0]).name))
        self.shaking_for = 0.0

    def why_dead_card_is_refused(self, uid: int) -> str | None:
        """For a destroyed card that is still seen in the battle zone, while the player chooses cards: why it can't be
        chosen there. None for the card that is choosing, which nobody tries to choose."""
        if not self.choice or self.waiting or self.paused or self.busy or uid == self.choice.source:
            return None
        if self.choice.in_tray and uid in self.choice.options:
            return texts.choose_in_graveyard(self.card(uid).name)
        return texts.destroyed_card(self.card(uid).name)

    # what the player does

    def click(self, uid: int) -> None:
        if uid not in self.clickable:
            return
        if self.choice and self.choice.at_once:
            self.send(self.choice.request((uid,)))
            return
        if self.choice and self.choice.chained:
            if uid not in self.selected:
                self.selected.append(uid)
                if len(self.selected) == self.choice.maximum:
                    self.send(self.choice.request(tuple(self.selected)))
            return
        if uid in self.selected:
            self.selected.remove(uid)
        elif self.choice and self.choice.groups:
            # takes the place of the one of its kind
            group = next(group for group in self.choice.groups if uid in group)
            self.selected = [other for other in self.selected if other not in group] + [uid]
        elif not self.choice or self.choice.maximum == 1:
            self.selected = [uid]
        elif len(self.selected) < self.choice.maximum:
            self.selected.append(uid)

    def take_safeguards_by_itself(self, asking: SafeguardAsking) -> None:
        """Answers for the player as they prefer: a broken safeguard goes to the hand, every one or each that couldn't
        be played anyway. Safeguards broken together are then taken in the order of their numbers, when all go to the
        hand, as the order matters only for what is played."""
        decision = self.view.decision
        if self.waiting or self.paused or self.busy or not self.choice or decision.player != self.view.player:
            return
        all_of_them = asking is SafeguardAsking.NEVER
        unless_playable = asking is SafeguardAsking.SAFEGUARD_ACTIVE
        match decision.kind:
            case DecisionKind.REVEAL_SAFEGUARD if all_of_them or (unless_playable and not decision.options):
                request = m.Answer((), decision.number)
            case DecisionKind.ORDER_SAFEGUARDS if all_of_them:
                in_order = sorted(decision.options, key=lambda uid: self._visible[uid].safeguard_number)
                request = m.Answer(tuple(in_order), decision.number)
            case _:
                return
        self.send(request)
        # already answered, so the board must not dim as for a choice until the server has replied
        self.choice = None
        self.selected = []

    def take_back(self) -> bool:
        """Takes back the target that was chosen last, if it has an arrow of its own."""
        if not (self.choice and self.choice.chained and self.selected) or self.waiting:
            return False
        self.selected.pop()
        return True

    def send(self, request: m.Request) -> None:
        self.waiting = True
        self.last_request = request
        self.committed_arrows = self._arrows_of(request)
        self._send_request(request)

    def _arrows_of(self, request: m.Request) -> tuple[CommittedArrow, ...]:
        """What the player aimed at for the request. A Defender that blocks is no arrow while it is dropped, so its line
        to the attacker only comes with the block."""
        decision = self.view.decision
        match request:
            case m.AttackCreature(attacker=attacker, target=target):
                return ((attacker, (target,), True),)
            case m.AttackSafeguards(attacker=attacker, safeguards=safeguards):
                return ((attacker, tuple(safeguards), True),)
            case m.AttackPlayer(attacker=attacker):
                return ((attacker, (), True),)
            case m.Answer(chosen=(blocker,)) if (
                decision and decision.attack_target is not None and decision.player == self.view.player
            ):
                return ((blocker, (decision.source,), False),)
            case m.Answer(chosen=chosen) if self.choice and self.choice.aimed and not self.choice.in_tray and chosen:
                return ((self.choice.source, tuple(chosen), True),)
        return ()

    # choices that the player starts

    def _choice_buttons(self, choice: Choice) -> list[Button]:
        chosen = tuple(self.selected)
        buttons = []
        if choice.search and not choice.maximum:
            buttons.append(Button(texts.FIND_NOTHING, lambda: self.send(choice.request(())), primary=True))
        if choice.maximum and not choice.at_once and not choice.chained:
            enabled = max(1, choice.minimum) <= len(chosen) <= choice.maximum
            buttons.append(Button(choice.confirm, lambda: self.send(choice.request(chosen)), enabled, primary=True))
        if choice.decline:
            buttons.append(Button(choice.decline, lambda: self.send(choice.request(())), passes=True))
        return buttons

    # choices that the server asks for

    def _choice_for_decision(self) -> Choice | None:
        decision = self.view.decision
        if not decision or decision.player != self.view.player:
            return None

        ordered = aimed = in_tray = search = False
        decline = None
        maximum = decision.maximum
        match decision.kind:
            case DecisionKind.SEARCH:
                source = self.card(decision.source)
                prompt = f"{source.name}: {texts.describe_search(decision.effect, decision.maximum)}"
                confirm, in_tray, search = "Confirm", True, True
            case DecisionKind.CHOOSE_CARDS | DecisionKind.LOOK:
                source = self.card(decision.source)
                prompt = f"{source.name}: {texts.describe_effect(decision.effect, decision.maximum)}"
                confirm, aimed = "Confirm", True
                in_tray = decision.effect.zone is Zone.GRAVEYARD
            case DecisionKind.BLOCK:
                prompt = f"{self._describe_attack()} {self._block_consequence()}"
                # a Defender blocks by being dragged onto the attacker, so the only button doesn't block
                confirm, decline, maximum = "", "Don't block", 0
            case DecisionKind.ORDER_SAFEGUARDS:
                prompt = "Your safeguards were broken. Choose them in the order in which you want to look at them."
                confirm, ordered = "Confirm", True
            case DecisionKind.REVEAL_SAFEGUARD:
                number = self._visible[decision.source].safeguard_number
                prompt = f"Your safeguard {number} was {self._cards[decision.revealed_card].name}."
                if decision.options:
                    prompt += " You can play it for free: drag it to the battle zone, or to your hand."
                else:
                    prompt += " Drag it to your hand."
                confirm, decline = "Play it for free", "Take it to your hand"
        return Choice(
            prompt,
            decision.options,
            decision.minimum,
            maximum,
            confirm,
            lambda chosen: m.Answer(chosen, decision.number),
            decision.source,
            decline,
            ordered=ordered,
            aimed=aimed,
            in_tray=in_tray,
            search=search,
            groups=decision.groups,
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

    def _block_consequence(self) -> str:
        decision = self.view.decision
        attacker = self.card(decision.source).name
        match decision.attack_target:
            case AttackTarget.PLAYER:
                guarded, lost = "your portrait", "lose the match"
            case AttackTarget.CREATURE:
                attacked = self.card(decision.attacked[0]).name
                guarded, lost = attacked, f"let {attacked} fight {attacker}"
            case AttackTarget.SAFEGUARDS:
                numbers = [self._visible[uid].safeguard_number for uid in decision.attacked]
                guarded = "either of them" if len(numbers) > 1 else "it"
                lost = f"lose {texts.list_safeguards(numbers)}"
        return f"Drag a Defender onto {guarded} to block, or {lost}."


def _lit(view: MatchView):
    """Each side with the uids of the creatures whose Circuit works."""
    lit = {state.uid for state in view.states if state.circuit}
    return (view.own, lit), (view.opponent, lit)
