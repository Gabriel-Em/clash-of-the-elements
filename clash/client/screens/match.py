import math
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

import pygame

from clash.cards import Card, Zone
from clash.client import layout, skin, style
from clash.client import match_texts as texts
from clash.client.animation import (
    REVEAL_TIME,
    Arrow,
    Glide,
    Return,
    Stage,
    Step,
    deal_steps,
    draw_arrow,
    is_untouched,
    steps_for,
)
from clash.client.board import (
    DEFENDED,
    TARGET,
    ZONE_OF,
    Board,
    DeckView,
    GraveyardView,
    InPlace,
    collection,
    dims,
    draw_moving_marks,
    highlights,
    pulse,
)
from clash.client.card_faces import Face
from clash.client.countdown import NO_LIMIT, Countdown
from clash.client.cursors import Cursor
from clash.client.hidden_notices import Notice
from clash.client.keywords import keywords_now
from clash.client.layout import PlacedCard, round_at
from clash.client.match_controls import Button, MatchControls
from clash.client.match_moves import Area, Question, Spot
from clash.client.match_panels import (
    Aura,
    Inspector,
    MatchChat,
    Plate,
    avatars_for,
    draw_middle_line,
    draw_rope,
    draw_tooltip,
    draw_turn,
)
from clash.client.painter import Painter
from clash.client.preferences import SafeguardAsking
from clash.client.screens.base import Screen
from clash.client.style import Typeface
from clash.client.widgets import Dialog, SettingsPanel, add_button
from clash.protocol import messages as m
from clash.rules import (
    AttackDeclared,
    AttackTarget,
    BattleFought,
    Blocked,
    CardMoved,
    CardState,
    CardView,
    DecisionKind,
    GameOver,
    MatchView,
    Phase,
    TurnStarted,
)
from clash.rules.events import Event

# how long the last position stays visible before the result is shown
FINAL_PAUSE = 0.8
# the button that passed to the attack phase ends the turn next, which a double click must not do
ARMING_TIME = 0.3
# the questions before an attack that skips phases, which the settings ask about together
EARLY_ATTACK_NOTICES = (Notice.ATTACK_FROM_MANA, Notice.ATTACK_FROM_SUMMON)
# of the button that sends the cards chosen in a graveyard
TRAY_CONFIRM_WIDTH = 190
# a question appears under the mouse that has just let go of a card, where the second click of a double click lands
QUESTION_HOLD = 0.4
# what lies behind the ribbon, such as the middle line of the arena, hardly shows through it
RIBBON_OPACITY = 0.95
# in seconds, for the portrait to come in and go out
PORTRAIT_TIME = 0.25
# how far the light around a guard and around a portrait reaches, as for cards: a soft one and a tight one
GUARD_LIGHT, GUARD_EDGE_LIGHT = 22, 8
# the light around the opponent's portrait while the arrow is on it, as reach and strength: wide and not at full
# strength, as layers that are close and full burn to white and cover the rim of the frame
AIMED_LIGHT = ((44, 0.7), (26, 0.55))
# how far under the rim of the frame that light begins: its inner edge is hard, and would show beside the rim
AIMED_LIGHT_UNDER = 2
# in seconds: how often a creature that has to attack shakes and for how long, then how far in pixels and how fast
SHAKE_EVERY, SHAKE_TIME = 2.0, 0.5
SHAKE_REACH, SHAKES_A_SECOND = 7, 9
# of every frame, for making images of cards before they appear
PREPARING_TIME = 0.003
PHASE_BUTTON_ICONS = {
    texts.SKIP_MANA: "icon_next_phase",
    texts.TO_ATTACK: "icon_next_phase",
    texts.END_TURN: "icon_end_turn",
}
PREPARED_SIZES = (
    (Face.COMPACT, layout.BATTLE_WIDTH),
    (Face.MANA, layout.MANA_WIDTH),
    (Face.COMPACT, layout.BACK_ROW_WIDTH),
    (Face.FULL, layout.HAND_WIDTH),
    (Face.FULL, layout.INSPECTED_CARD.width),
    (Face.FULL, layout.TRAY_WIDTH),
    (Face.FULL, layout.RAISED_WIDTH),
    (Face.MANA, layout.MANA_SMALL_WIDTH),
)


class MatchScreen(Screen):
    SIZE = style.DESIGN_SIZE
    DRAWS_NATIVELY = True

    def __init__(self, app, state: m.MatchState):
        super().__init__(app)
        self._cards = collection()
        self._opponent = state.opponent
        self._deck = state.deck
        # each arena has its line where the middle of the board is
        self._arena = state.arena
        self._countdown: Countdown | None = None
        # the opponent is disconnected and has no pause left
        self._plays_on = False
        self._time: Countdown | None = None
        self._time_of: int | None = None
        # shown in front of the board while it is open
        self._graveyards: GraveyardView | DeckView | None = None
        # opened to choose a card, not by the player
        self._opened_for_choice = False
        # shown as long as the right mouse button is held down
        self._enlarged: int | None = None
        self._hovered: int | None = None
        self._last_mouse_position: tuple[int, int] | None = None
        self._is_over = False
        self._to_prepare: deque[tuple] = deque()
        self._prepared_scale: float | None = None
        self._seen_phase = state.view.turn, state.view.phase
        self._arming = 0.0
        # a direct attack is being shown or settled
        self._direct_attack = False
        # by whether it is the player's own: how far the portrait has come, from 0 out of view to 1 at rest
        self._portrait = {False: 0.0, True: 0.0}
        # what the ribbon last said, which stays while the match is busy with what comes next
        self._ribbon_held: tuple[str, bool, bool] = ("", False, False)
        self._question: Dialog | None = None
        # where a card was let go, which it keeps until the match moves it
        self._dropped: PlacedCard | None = None
        # the attack that its attacker's own effect interrupts with a choice: the attacker, what it attacks (none for a
        # player) and whether it is the player's own
        self._attack: tuple[int, tuple[int, ...], bool] | None = None
        # the broken safeguard that is shown large, and for how long it has been
        self._reveal_of: int | None = None
        self._reveal_time = 0.0
        # the button went down on the card whose effect chooses, from which its arrow can be dragged to a target
        self._pressed_source = False
        self.controls = MatchControls(self._cards, state.view, app.send, self._confirm)
        self._stage = Stage(state.view)

        self._preview = Inspector()
        # the uid and the card id of the card that the panel is about
        self._inspected: tuple[int | None, int] | None = None
        self._plates = Plate(layout.OPPONENT_PLATE), Plate(layout.OWN_PLATE)
        self._avatars = avatars_for(self._opponent, app.profile.nickname)
        self._add_buttons()
        self.chat = MatchChat(self.ui, app.room_chat, lambda text: app.send(m.SendChat(text)), app.profile.nickname)
        self.fields = [self.chat.field]

        if state.opponent_seconds_left is not None:
            self._pause(state.opponent_seconds_left)
        self._show_view()
        if is_untouched(state.view):
            start, steps = deal_steps(state.view)
            self._stage = Stage(start)
            self._play(steps, state.view)
        if not self._inspected and state.view.own.hand:
            first = state.view.own.hand[0]
            self._inspected = first.uid, first.card
            self._refresh_panel()

    def _add_buttons(self) -> None:
        self._shown_buttons = None
        self._shown: dict[int, Button] = {}
        # the last place is the one that passes
        self._places = (*layout.ACTION_BUTTONS, layout.PASS_BUTTON)
        self._buttons = [
            add_button(self.ui, place, "", lambda index=index: self._press(index))
            for index, place in enumerate(self._places)
        ]
        tray = layout.TRAY
        close = pygame.Rect(tray.right - 160, tray.top + 14, 140, 52)
        self._close_button = add_button(self.ui, close, "Close", self._close_graveyards)
        # next to it, while cards of a graveyard are chosen
        confirm = pygame.Rect(close.left - 24 - TRAY_CONFIRM_WIDTH, close.top, TRAY_CONFIRM_WIDTH, close.height)
        self._tray_confirm = add_button(self.ui, confirm, "Confirm", self._press_tray_confirm)
        self._tray_button: Button | None = None
        self._surrender_button = add_button(self.ui, layout.SURRENDER, "Surrender", self._ask_to_surrender)
        self._settings_button = add_button(self.ui, layout.SETTINGS, "Settings", self._open_settings)
        self._settings: SettingsPanel | None = None

    # the state of the match

    @property
    def board(self) -> Board:
        return self._stage.board

    def _play(self, steps: list[Step], view: MatchView) -> None:
        """Shows the steps, after the ones that are still running. The view is the one that the server sent."""
        chose_in_tray = bool(self.controls.choice and self.controls.choice.in_tray)
        self.controls.start_animations()
        self._end_question()
        if self._dropped and self._dropped.zone is Zone.BATTLE:
            # the Defender flies back to where it blocks from, before the block is shown
            back = Return(self._stage.final_view, self._dropped)
            back.powers = dict(self.controls.moves.committed)
            steps = [back, *steps]
            self._dropped = None
        elif self._dropped:
            # only the first move of the card: after that it moves from where it lies
            for step in steps:
                if isinstance(step, Glide) and step.start_from(self._dropped):
                    break
        if self._graveyards and (self._opened_for_choice or chose_in_tray):
            # the choice has been made, and what it does happens on the board
            self._close_graveyards()
        self._direct_attack = self._direct_attack or any(isinstance(step, Arrow) and step.at_player for step in steps)
        self._stage.add([*steps, Step(view, done=lambda: self._settle(view))])
        self._stage.advance(0)

    def _remember_attack(self, events: Sequence[Event], view: MatchView) -> None:
        """The line of an attack stays on the board from its declaration until what it does has begun: through the
        effects that its attacker has on the way, and the choices they ask for."""
        for event in events:
            if isinstance(event, AttackDeclared):
                targets = () if event.target is AttackTarget.PLAYER else event.uids
                self._attack = event.attacker, targets, view.active_player == view.player
            elif self._attack and _ends_the_attack(event, self._attack[0]):
                self._attack = None

    def _portrait_wanted(self, own: bool) -> bool:
        """Whether a player's portrait is wanted, as the thing that a direct attack meets: the opponent's from the
        moment that a creature that can attack them is held until the attack is settled, the player's own while they are
        attacked. It stays through everything in between, and goes out only if the creature is let go elsewhere."""
        view, moves, controls = self.controls.view, self.controls.moves, self.controls
        decision = view.decision
        direct = self._direct_attack or bool(decision and decision.attack_target is AttackTarget.PLAYER)
        attacking = view.active_player == view.player
        if own:
            return direct and not attacking
        sent = controls.waiting and isinstance(controls.last_request, m.AttackPlayer)
        asked = moves.aimed_at_player and bool(self._question)
        aiming = moves.aiming and Area.OPPONENT in moves.open_targets
        return attacking and (direct or sent or asked or aiming)

    def _slide_portraits(self, seconds: float) -> None:
        for own in (False, True):
            goal = 1.0 if self._portrait_wanted(own) else 0.0
            step = seconds / PORTRAIT_TIME
            come = self._portrait[own]
            self._portrait[own] = min(goal, come + step) if goal else max(0.0, come - step)
        # the hand is out of the way from the moment that the portrait is wanted
        self.board.hand_away = self._portrait_wanted(True)

    def _settle(self, view: MatchView) -> None:
        if not self._stage.is_busy:
            if not view.decision:
                self._attack = None
            self.controls.set_view(view)
            self._direct_attack = False
            phase = view.turn, view.phase
            if phase != self._seen_phase and view.phase is Phase.ATTACK and self.controls.is_own_turn:
                # only a mouse resting on the button can double click it; after a play it rests on the card
                if layout.PASS_BUTTON.collidepoint(self.app.pointer()):
                    self._arming = ARMING_TIME
            self._seen_phase = phase
            self._show_view()

    def when_ready(self, action: Callable[[], None]) -> None:
        self._is_over = True
        pause = FINAL_PAUSE if self._stage.is_busy else 0.0
        self._stage.add([Step(self._stage.final_view, pause, done=action)])
        self._stage.advance(0)

    def _show_view(self) -> None:
        """After the match has changed and everything has been shown."""
        options = self.controls.choice.options if self.controls.choice else ()
        graveyard = {card.uid for card in self.controls.view.own.graveyard}
        # cards in a graveyard lie on top of each other, so they can only be chosen in the open view
        choice = self.controls.choice
        is_needed = bool(graveyard & set(options)) or bool(choice and choice.search)
        if is_needed or (self._graveyards and not self._opened_for_choice):
            self._open_graveyards(for_choice=is_needed and not self._graveyards)
        else:
            self._close_graveyards()

        if self.controls.revealed_card:
            self._inspected = self.controls.choice.source, self.controls.revealed_card
        self._show_buttons()

    def _show_buttons(self) -> None:
        """Updates the buttons that have changed, because building them takes time."""
        pass_place = len(self._places) - 1
        placed: dict[int, Button] = {}
        actions = 0
        in_tray = self._chooses_in_tray()
        tray_button = None
        for button in self.controls.buttons:
            if button.passes:
                placed[pass_place] = button
            elif in_tray and button.primary:
                tray_button = button
            else:
                placed[actions] = button
                actions += 1
        self._shown = placed
        self._tray_button = tray_button
        arming = self._arming > 0

        tray = tray_button and (tray_button.text, tray_button.enabled)
        shown = arming, tray, tuple((index, button.text, button.enabled) for index, button in placed.items())
        if shown == self._shown_buttons:
            return
        self._shown_buttons = shown
        for index, widget in enumerate(self._buttons):
            _show_button(widget, placed.get(index), disabled=arming and index == pass_place)
        _show_button(self._tray_confirm, tray_button, disabled=False)

    def _chooses_in_tray(self) -> bool:
        """Whether cards of a graveyard are being chosen, with the graveyards open."""
        choice = self.controls.choice
        return bool(self._graveyards and choice and choice.in_tray)

    def _press(self, index: int) -> None:
        if button := self._shown.get(index):
            button.press()
            self._show_buttons()

    def _press_tray_confirm(self) -> None:
        if self._tray_button:
            self._tray_button.press()
            self._show_buttons()

    def _pause(self, seconds_left: int) -> None:
        """The opponent is disconnected. Without seconds left, the match goes on."""
        self._countdown = Countdown(seconds_left) if seconds_left else None
        self._plays_on = not seconds_left
        self.controls.paused = bool(seconds_left)
        if seconds_left:
            self.controls.moves.cancel()
            self._end_question()

    @property
    def clock_text(self) -> str:
        if not self._time:
            return ""
        whose = "Your" if self._time_of == self.controls.view.player else "Their"
        return f"{whose} time {self._time}"

    @property
    def prompt(self) -> str:
        """What the ribbon says, which isn't there without it."""
        if self._countdown:
            return f"{self._opponent} was disconnected and has {self._countdown} to come back. The match is paused."
        moves = self.controls.moves
        blocking = texts.lets_go_to_block(self.controls.card(moves.holding).name) if moves.would_block else ""
        prompt = moves.refusal or self._stage.text or blocking or self._choice_prompt()
        if self._plays_on:
            return f"{self._opponent} was disconnected. Their turns are short until they are back. {prompt}".rstrip()
        return prompt

    def _choice_prompt(self) -> str:
        """What the player is asked, with how many of the cards that are asked for have been chosen."""
        prompt, progress = self.controls.prompt, self.controls.progress
        return f"{prompt} ({progress})" if prompt and progress else prompt

    def _ask_to_surrender(self) -> None:
        self.app.ask(
            "Surrender",
            "Are you sure that you want to surrender? This counts as a loss.",
            [("Surrender", self._surrender), ("Cancel", None)],
        )

    def _confirm(self, question: Question, proceed: Callable[[], None], about_the_match: bool = True) -> None:
        """A question about the match is taken back when the match goes on."""
        if question.notice in self.app.notices:
            proceed()
            return

        def answered(confirmed: bool) -> None:
            if about_the_match:
                self._question = None
            then = proceed if confirmed else None
            if dialog.hidden:
                self.app.hide_notice(question.notice, then)
            elif then:
                then()

        buttons = [(question.go_on, lambda: answered(True)), ("Cancel", lambda: answered(False))]
        dialog = self.app.ask(question.title, question.text, buttons, hideable=True)
        dialog.hold(QUESTION_HOLD)
        if about_the_match:
            self._question = dialog

    def _end_question(self) -> None:
        """What was asked is about a match that has gone on."""
        if self._question and self._question is self.app.dialog:
            self._question.dismiss()
        self._question = None

    def _open_settings(self) -> None:
        if self._settings:
            return
        self.controls.moves.cancel()
        self._settings = SettingsPanel(
            self.ui,
            self._toggle_auto_advance,
            self._toggle_early_attack,
            self._choose_asking,
            self._settings_closed,
        )

    def _settings_closed(self) -> None:
        self._settings = None

    def _toggle_auto_advance(self) -> None:
        preferences = self.app.preferences
        self.app.save_preference(
            texts.AUTO_ADVANCE_TITLE, lambda: preferences.set_auto_advance(not preferences.auto_advance)
        )

    @property
    def _asks_early_attack(self) -> bool:
        return not any(notice in self.app.notices for notice in EARLY_ATTACK_NOTICES)

    def _toggle_early_attack(self) -> None:
        ask = not self._asks_early_attack
        notices = self.app.notices

        def change() -> None:
            for notice in EARLY_ATTACK_NOTICES:
                if ask:
                    notices.show(notice)
                else:
                    notices.hide(notice)

        self.app.save_preference(texts.EARLY_ATTACK_TITLE, change)

    def _choose_asking(self, asking: SafeguardAsking) -> None:
        preferences = self.app.preferences
        if asking is preferences.safeguard_asking:
            return

        def choose() -> None:
            self.app.save_preference(texts.SAFEGUARDS_TITLE, lambda: preferences.set_safeguard_asking(asking))

        if asking is SafeguardAsking.SAFEGUARD_ACTIVE:
            question = Question(
                Notice.SAFEGUARD_ACTIVE_TELLS, texts.SAFEGUARD_ACTIVE_TITLE, texts.SAFEGUARD_ACTIVE_TELLS, "Turn it on"
            )
            self._confirm(question, choose, about_the_match=False)
        else:
            choose()

    def _surrender(self) -> None:
        # the match can end while the player is asked
        if not self._is_over:
            self.app.send(m.Surrender())

    def _open_graveyards(self, for_choice: bool = False) -> None:
        self._opened_for_choice = for_choice
        self._graveyards = self._graveyard_view()
        self._close_button.show()

    def _graveyard_view(self) -> GraveyardView | DeckView:
        """The deck while it is searched. The cards that can be chosen come first while cards of a graveyard are
        chosen."""
        choice = self.controls.choice
        if choice and choice.search:
            return DeckView(self.controls.searched)
        return GraveyardView(self._stage.view, choice.options if choice and choice.in_tray else ())

    def _close_graveyards(self) -> None:
        self._graveyards = None
        self._close_button.hide()

    # events

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.MatchUpdate(events=events, view=view):
                if view.result:
                    self._time = None
                self._remember_attack(events, view)
                self._play(steps_for(self._stage.final_view, events, self._cards), view)
            case m.OpponentDisconnected(seconds_left=seconds_left):
                self._pause(seconds_left)
            case m.OpponentReconnected():
                self._countdown = None
                self._plays_on = False
                self.controls.paused = False
            case m.ClockChanged():
                self._time_of = update.player
                limit = update.milliseconds / 1000
                self._time = None if limit > NO_LIMIT else Countdown(limit, update.starts_in / 1000, update.running)
            case m.RoomChat(line=line):
                self.chat.add(line)
            case m.Rejected(request=request, reason=reason) if request == m.SendChat.__name__:
                self.chat.refused(reason)
            case m.Rejected():
                self.controls.refused()
                dropped, self._dropped = self._dropped, None
                self._fly_back(dropped)
                super().handle_update(update)
            case _:
                super().handle_update(update)

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        self.chat.handle_event(event, self.app.pointer())
        moves = self.controls.moves
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_LEFT:
            self._click(event.pos)
        elif event.type == pygame.MOUSEMOTION:
            moves.point(self._spot_at(event.pos), event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_LEFT:
            if moves.holding is not None:
                carried = self._carried(event.pos)
                moves.release(self._spot_at(event.pos), event.pos)
                self._keep_drop(carried)
            elif self._pressed_source and (placed := self._card_at(event.pos)):
                self._choose(placed)
            self._pressed_source = False
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_RIGHT:
            if moves.holding is not None:
                carried = self._carried(event.pos)
                moves.back()
                self._fly_back(carried)
                return
            if self.controls.take_back():
                return
            placed = self._card_at(event.pos)
            self._enlarged = placed.view.card if placed else None
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_RIGHT:
            self._enlarged = None
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if self._settings:
                self._settings.close()
            elif moves.holding is not None:
                carried = self._carried(self.app.pointer())
                moves.back()
                self._fly_back(carried)
            elif self._graveyards:
                self._close_graveyards()
            elif not self.controls.take_back():
                moves.clear_selection()
        elif event.type == pygame.WINDOWFOCUSLOST:
            # the button can come up where the game doesn't see it
            moves.cancel()

    def _click(self, position: tuple[int, int]) -> None:
        if self._graveyards:
            placed = self._graveyards.card_at(position)
            if placed:
                self.controls.click(placed.view.uid)
            elif not layout.TRAY.collidepoint(position):
                self._close_graveyards()
            return

        moves = self.controls.moves
        was_held = moves.holding is not None
        if was_held:
            # the cards of the hand don't rise while one is held
            self._hovered = None
            carried = self._carried(position)
        placed = self._card_at(position)
        choice = self.controls.choice
        self._pressed_source = bool(choice and placed and placed.view.uid == choice.source)
        if moves.press(placed.view.uid if placed else None, self._spot_at(position), position):
            if was_held:
                self._keep_drop(carried)
            return
        # a raised card of the hand lies over the graveyard
        if not (placed and placed.zone is Zone.HAND) and self._opens_a_tray(position):
            self._open_graveyards()
        elif placed:
            self._choose(placed)

    def _opens_a_tray(self, position: tuple[int, int]) -> bool:
        """Whether a click there shows cards: a graveyard, or the deck again while it is being searched."""
        choice = self.controls.choice
        searching = bool(choice and choice.search)
        return self.board.is_graveyard(position) or (searching and layout.OWN_ZONES[Zone.DECK].collidepoint(position))

    def _choose(self, placed: PlacedCard) -> None:
        """A click on a card of the board. A destroyed one is only chosen where it went, in the graveyards, and says so
        to whoever tries."""
        if placed.fallen_power is None:
            self.controls.click(placed.view.uid)
        elif reason := self.controls.why_dead_card_is_refused(placed.view.uid):
            self.controls.moves.refuse(reason)

    def _keep_drop(self, carried: PlacedCard | None) -> None:
        """A card that was played waits where it was let go, instead of jumping back into the hand first, and so does a
        Defender until it flies back to block."""
        if carried and (self.controls.waiting or self._question):
            self._dropped = carried
        elif self.controls.moves.holding is None:
            # a click that picks a card up leaves it held
            self._fly_back(carried)

    def _fly_back(self, lifted: PlacedCard | None) -> None:
        """A card of the hand or a Defender that was let go and not played goes back to where it lies, instead of
        jumping there. A revealed safeguard has no such place, as it is answered."""
        if lifted is None or lifted.zone not in (Zone.HAND, Zone.BATTLE):
            return
        view = self._stage.final_view
        if lifted.view.uid in {card.uid for card in (*view.own.hand, *view.own.battle)}:
            self._stage.add([Return(view, lifted)])

    def _spot_at(self, position: tuple[int, int]) -> Spot | None:
        """What letting go of the held card there would be on: the guard, a card, the opponent, or one of the areas."""
        if self.controls.moves.reveal_areas:
            if layout.OWN_ZONES[Zone.HAND].collidepoint(position):
                return Area.HAND
            return _area_at(position)
        if any(guard.collidepoint(position) for guard in self._guards(self.board)):
            return Area.GUARD
        if self.controls.moves.aims_at_cards():
            placed = self.board.card_at(position)
            if placed and placed.zone is not Zone.HAND:
                return placed.view.uid
            if self._portrait_wanted(False) and layout.OPPONENT_PORTRAIT.collidepoint(position):
                return Area.OPPONENT
        return _area_at(position)

    def cursor(self) -> Cursor:
        widget = super().cursor()
        position = self.mouse_position()
        if widget is not Cursor.DEFAULT or position is None:
            return widget
        moves = self.controls.moves
        if (held := moves.holding) is not None:
            if moves.reveal_areas:
                refused = self._spot_at(position) is Area.BATTLE and Area.BATTLE not in moves.reveal_areas
                return Cursor.GRABBING_FORBIDDEN if refused else Cursor.GRABBING
            if moves.aims_at_cards():
                if self._spot_at(position) in moves.open_targets:
                    return Cursor.BLOCK if moves.would_block else Cursor.ATTACK
                # a card that the held one can't reach; where it starts and what it is pinned to aren't such cards
                placed = self._card_at(position)
                if placed and placed.view.uid not in (held, *moves.pinned):
                    return Cursor.GRABBING_FORBIDDEN if moves.carrying else Cursor.FORBIDDEN
                return Cursor.GRABBING if moves.carrying else Cursor.TARGET
            area, placed = _area_at(position), self._card_at(position)
            if area is None:
                return Cursor.GRABBING
            problem = moves.problem(held, area)
            if problem and placed and moves.takes_click(placed.view.uid):
                return Cursor.POINT
            return Cursor.GRABBING_FORBIDDEN if problem else Cursor.GRABBING
        # in the order that a click looks for them
        placed = self._card_at(position)
        if not self._graveyards and placed and moves.can_pick_up(placed.view.uid):
            return Cursor.GRAB
        # a raised card of the hand lies over the graveyard
        if not self._graveyards and not (placed and placed.zone is Zone.HAND) and self._opens_a_tray(position):
            return Cursor.POINT
        choice = self.controls.choice
        is_dead = placed is not None and placed.fallen_power is not None
        if is_dead and self.controls.why_dead_card_is_refused(placed.view.uid):
            return Cursor.FORBIDDEN
        if placed and placed.view.uid in self.controls.clickable:
            decision = self.controls.view.decision
            if decision and decision.kind is DecisionKind.LOOK:
                return Cursor.LOOK
            return Cursor.TARGET if choice and choice.aimed and not choice.in_tray else Cursor.POINT
        if placed and choice and not self.controls.waiting:
            uid = placed.view.uid
            # the card whose effect it is, is where its arrow starts
            if choice.aimed and not choice.in_tray and uid == choice.source:
                return Cursor.TARGET
            # what is dimmed can't be used for what is being decided
            if dims(self.controls, uid, highlights(self.controls).get(uid)):
                return Cursor.FORBIDDEN
        if placed and not self._graveyards and moves.takes_click(placed.view.uid):
            return Cursor.POINT
        if placed and placed.view.card:
            return Cursor.INSPECT
        return Cursor.DEFAULT

    def _card_at(self, position: tuple[int, int] | None) -> PlacedCard | None:
        if position is None:
            return None
        placed = (self._graveyards or self.board).card_at(position, self._hovered)
        if self._graveyards:
            return placed
        revealed = self._revealed_card()
        if revealed and revealed.contains(position):
            return revealed
        # where the broken safeguard lay, it is no longer
        return None if revealed and placed and placed.view.uid == revealed.view.uid else placed

    def update(self, seconds: float) -> None:
        # first, so that a phase that arrives now has all of its time
        self._arming = max(0.0, self._arming - seconds)
        # the card that is revealed can appear later in this very frame, so the time must already be at zero
        if self._revealed_uid is None or self._revealed_uid != self._reveal_of:
            self._reveal_of, self._reveal_time = self._revealed_uid, 0.0
        else:
            self._reveal_time += seconds
        self.controls.moves.pass_time(seconds)
        self.controls.shaking_for += seconds
        self.controls.shake = _shake(self.controls.shaking_for)
        shown = self._stage.view
        self._stage.advance(seconds)
        self._slide_portraits(seconds)
        if self._graveyards and self._stage.view is not shown:
            self._graveyards = self._graveyard_view()
        if self._dropped and not (self.app.dialog or self.controls.waiting or self._stage.is_busy):
            self._dropped = None
        preferences = self.app.preferences
        if not self.app.dialog:
            self.controls.take_safeguards_by_itself(preferences.safeguard_asking)
        if preferences.auto_advance and not (self.app.dialog or self._graveyards):
            self.controls.moves.advance_by_itself()
        self._ribbon_held = self._ribbon_look()
        self._show_buttons()

        self._inspect_what_the_mouse_is_over()
        self._refresh_panel()

    def _inspect_what_the_mouse_is_over(self) -> None:
        position = self.mouse_position()
        if self.controls.moves.holding is not None:
            self._hovered = None
            self.controls.moves.over = self._spot_at(position) if position else None
            return
        placed = self._card_at(position)
        self._hovered = placed.view.uid if placed else None
        if position == self._last_mouse_position:
            # a mouse that only happens to lie on a card must not hide the card that was just revealed
            return
        self._last_mouse_position = position
        if placed and placed.view.card:
            self._inspected = placed.view.uid, placed.view.card
        elif placed and placed.view.uid == self._revealed_uid:
            self._inspected = placed.view.uid, self.controls.revealed_card

    def _refresh_panel(self) -> None:
        """Shows the inspected card as it is now: with what the board's card has while it is on the board, and as
        printed once it has left, or anywhere that it can't be told apart."""
        if not self._inspected:
            return
        uid, card_id = self._inspected
        card = self._cards[card_id]
        view = self._stage.view
        found = next(
            (
                (zone, held)
                for side in (view.own, view.opponent)
                for zone in (Zone.BATTLE, Zone.HAND, Zone.MANA, Zone.GRAVEYARD)
                for held in getattr(side, zone)
                if held.uid == uid and held.card == card_id
            ),
            None,
        )
        if not found:
            self._preview.show(card)
            return
        zone, held = found
        state = self.controls.state(uid) if zone is Zone.BATTLE else None
        # what the card on the board is drawn with
        power = {**self._stage.powers, **self._previews()}.get(uid) or (state and state.power)
        keywords = state and keywords_now(card, state.abilities, state.cannot_block, state.bloodthirst)
        in_hand = self.controls.state(uid) if zone is Zone.HAND else None
        self._preview.show(
            card,
            _describe_state(held),
            power if state else None,
            self._describe_auras(state),
            keywords,
            cost=in_hand and in_hand.cost,
        )

    @property
    def _revealed_uid(self) -> int | None:
        return self.controls.choice.source if self.controls.revealed_card else None

    def _revealed_card(self) -> PlacedCard | None:
        """The broken safeguard that the player looks at, as it lies large beside the ribbon until it is let go."""
        uid = self._revealed_uid
        slot = next((placed for placed in self.board.cards if placed.view.uid == uid), None)
        if uid is None or slot is None:
            return None
        view = replace(slot.view, card=self.controls.revealed_card)
        return PlacedCard(view, Zone.SAFEGUARDS, layout.REVEALED, layout.REVEALED.size, Face.FULL)

    def _reveal_flight(self) -> PlacedCard | None:
        """The revealed safeguard as it grows from where it lies to its place beside the ribbon."""
        revealed = self._revealed_card()
        if revealed is None:
            return None
        progress = _eased(min(1.0, self._reveal_time / REVEAL_TIME))
        if progress >= 1.0:
            return revealed
        slot = next(placed for placed in self.board.cards if placed.view.uid == revealed.view.uid)
        size = (
            round(slot.size[0] + (revealed.size[0] - slot.size[0]) * progress),
            round(slot.size[1] + (revealed.size[1] - slot.size[1]) * progress),
        )
        rect = pygame.Rect((0, 0), size)
        rect.center = tuple(round(a + (b - a) * progress) for a, b in zip(slot.rect.center, revealed.rect.center))
        return PlacedCard(revealed.view, Zone.SAFEGUARDS, rect, size, Face.FULL, slot.angle * (1 - progress))

    # drawing

    def _carried(self, position: tuple[int, int]) -> PlacedCard | None:
        """The held card as it follows the mouse, leaning towards where it is taken: a card of the hand as it lies in
        the hand, a Defender as it lies in the battle zone."""
        moves = self.controls.moves
        if not moves.carrying:
            return None
        held = moves.holding
        revealed = self._revealed_card()
        if revealed and revealed.view.uid == held:
            placed = revealed
        else:
            placed = next(placed for placed in self.board.cards if placed.view.uid == held)
        if placed.zone is Zone.HAND:
            size, face = layout.card_size(layout.HAND_WIDTH), Face.FULL
        else:
            size, face = placed.size, placed.face
        rect = pygame.Rect((0, 0), size)
        rect.center = position
        return PlacedCard(placed.view, placed.zone, rect, size, face, layout.held_tilt(position))

    def _previews(self) -> Mapping[int, int]:
        """By uid, numbers that the board shows before the match has them: of what the player holds over a target, and
        of what was let go there while it is asked about or the server decides."""
        moves = self.controls.moves
        if moves.holding is None and (self._question or self.controls.waiting):
            return moves.committed
        return moves.preview

    def _power_of(self, placed: PlacedCard) -> int | None:
        """What a creature that is held over the board has now. None for a card of the hand."""
        if placed.zone is not Zone.BATTLE:
            return None
        state = self.controls.state(placed.view.uid)
        return self._previews().get(placed.view.uid) or (state and state.power)

    def _cost_of(self, placed: PlacedCard) -> int | None:
        """What a card of the hand that is held costs now."""
        state = self.controls.state(placed.view.uid) if placed.zone is Zone.HAND else None
        return state and state.cost

    def _draw_held_marks(self, painter: Painter, held: PlacedCard) -> None:
        """A Defender that is held keeps its marks."""
        if held.zone is Zone.BATTLE:
            state = self.controls.state(held.view.uid)
            draw_moving_marks(painter, held.view, held.rect.center, held.size, held.angle, state)

    def draw_natively(self, painter: Painter) -> None:
        mouse = self.mouse_position()
        # also over the widgets
        carried = self._carried(self.app.pointer())
        painter.background(self._arena, layout.RIBBON.centery / layout.SCREEN.height)
        draw_middle_line(painter, pygame.time.get_ticks())

        def draw_board(board: Board, in_place: InPlace) -> None:
            lifted = carried or self._dropped
            # a Defender is held from the battle zone; a card that was played only waits while it is in the hand
            from_battle = lifted is not None and lifted.zone is Zone.BATTLE
            own = (*board.view.own.hand, *(board.view.own.battle if from_battle else ()))
            if not (lifted and any(card.uid == lifted.view.uid for card in own)):
                lifted = None
            hidden = frozenset({lifted.view.uid} if lifted else ()) | frozenset(
                {self._revealed_uid} if self._revealed_uid is not None else ()
            )
            over_cards = in_place.over_cards
            powers = {**in_place.powers, **self._previews()}

            def portraits_and_what_is_over() -> None:
                self._draw_portraits(painter)
                if over_cards:
                    over_cards()

            board.draw(
                painter,
                self.controls,
                None if self._graveyards else self._hovered,
                hidden,
                replace(in_place, over_cards=portraits_and_what_is_over, powers=powers),
                round(_eased(self._portrait[True]) * layout.HAND_SLIDE),
                round(_eased(self._portrait[False]) * layout.OPPONENT_HAND_SLIDE),
            )
            if lifted and not carried:
                _draw_lifted(painter, lifted, self._cards, power=self._power_of(lifted), cost=self._cost_of(lifted))
                self._draw_held_marks(painter, lifted)
            self._draw_arrows(painter, board, mouse)
            self._draw_guard(painter, board)
            # under whatever moves or flashes
            if not self._stage.shows_banner:
                # on the middle line, which the ribbon covers while it is there
                draw_rope(painter, self._time)
                self._draw_ribbon(painter)

        self._stage.draw(painter, draw_board)
        # over the ribbon, which it would otherwise hide behind
        self._draw_forecast(painter, self.board)
        if self._graveyards:
            self._graveyards.draw(painter, self.controls, self._hovered)
            if self._chooses_in_tray():
                # between the titles and the buttons, as the ribbon is behind the graveyards
                room = pygame.Rect(layout.TRAY.left + 430, layout.TRAY.top + 10, 0, 66)
                room.width = self._tray_confirm.rect.left - 20 - room.left
                painter.paragraph(self._choice_prompt(), room, style.BODY - 2, style.GOLD, smallest=13)

        view = self._stage.view
        self._draw_plates(painter, view)
        self._preview.draw(painter)
        draw_turn(painter, view, self._time, self.clock_text)
        self.chat.draw(painter)
        self._draw_buttons(painter)
        if revealed := self._revealed_card():
            if not carried:
                # where it was let go, while the server decides, or where it lies
                if self._dropped and self._dropped.view.uid == revealed.view.uid:
                    shown, made_for = self._dropped, None
                else:
                    shown, made_for = self._reveal_flight(), revealed.size[0]
                _draw_lifted(painter, shown, self._cards, style.GOLD, 0.6 + 0.4 * pulse(), made_for=made_for)
        if carried:
            # a Defender over a guard glows as the guard does, as it covers most of it
            blocking = self.controls.moves.would_block
            glow, strength = (style.GOOD, 1.0) if blocking else (style.CYAN, 0.7)
            power, cost = self._power_of(carried), self._cost_of(carried)
            _draw_lifted(painter, carried, self._cards, glow, strength, power, cost=cost)
            self._draw_held_marks(painter, carried)

        if self._enlarged:
            painter.shade(0.5)
            size = layout.card_size(layout.ENLARGED_WIDTH)
            card = self._cards[self._enlarged]
            painter.card(card, layout.Face.FULL, layout.SCREEN.center, size)
        elif mouse and self.controls.moves.holding is None:
            for plate in self._plates:
                if tooltip := plate.tooltip_at(mouse):
                    draw_tooltip(painter, tooltip, mouse)
        # over whatever is going on
        if self._settings:
            skin.draw_settings(painter, self._settings, self.app.preferences, self._asks_early_attack)
        self._prepare(painter)

    def _prepare(self, painter: Painter) -> None:
        if self._prepared_scale != painter.scale:
            self._prepared_scale = painter.scale
            painter.prepare_panel(layout.TRAY)
            in_hand = [self._cards[view.card] for view in self.controls.view.own.hand]
            # the hand first, then the rest of the deck, which all fits into the cache up to 4K
            cards = [self._cards[card_id] for card_id in dict.fromkeys([*(card.id for card in in_hand), *self._deck])]
            self._to_prepare = deque((card, face, width) for card in cards for face, width in PREPARED_SIZES)
        started = time.perf_counter()
        while self._to_prepare:
            painter.prepare_card(*self._to_prepare.popleft())
            if time.perf_counter() - started >= PREPARING_TIME:
                break

    def _ribbon_look(self) -> tuple[str, bool, bool]:
        """What the ribbon says, whether that is a refusal, and whether it asks for attention. In the moments between
        one text and the next, while the match is busy, it is what the ribbon last said, so that the ribbon doesn't
        leave and come back."""
        prompt = self.prompt
        if prompt:
            refused = bool(self.controls.moves.refusal)
            return prompt, refused, bool(self.controls.choice or self._countdown or refused)
        return self._ribbon_held if self.controls.waiting or self._stage.is_busy else ("", False, False)

    def _draw_ribbon(self, painter: Painter) -> None:
        prompt, refused, needs_attention = self._ribbon_look()
        if not prompt:
            return
        rect = layout.RIBBON
        if needs_attention:
            painter.halo(rect.center, rect.size, style.GOLD, 20, strength=0.3 + 0.3 * pulse())
            painter.nine_slice("banner_3slice", rect, 32)
        else:
            painter.nine_slice("banner_3slice", rect, 32, opacity=RIBBON_OPACITY)
        color = style.WARNING if refused else style.GOLD if needs_attention else style.TEXT
        area = layout.RIBBON_TEXT_BESIDE if self._revealed_card() else layout.RIBBON_TEXT
        painter.paragraph(prompt, area, style.HEADING - 2, color, smallest=14, centered=True)

    @property
    def _is_returning(self) -> bool:
        """Whether a card that the player let go of is flying back to where it lies."""
        return isinstance(self._stage.current, Return)

    @property
    def _is_showing_events(self) -> bool:
        """Whether the match is shown going on. A card that flies back changes nothing on the board, so the guard and
        the arrow of the attack stay for it."""
        return self._stage.is_busy and not self._is_returning

    def _draw_arrows(self, painter: Painter, board: Board, mouse: tuple[int, int] | None) -> None:
        """The arrow that the player aims, and the attack that waits for the decision to block."""
        placed = {card.view.uid: card for card in board.cards}
        moves = self.controls.moves
        held = moves.holding
        if moves.aiming and held in placed:
            start = placed[held].rect.center
            for target in moves.pinned:
                draw_arrow(painter, start, placed[target].rect.center, 1.0)
            if mouse:
                draw_arrow(painter, start, mouse, 1.0)
        decision = board.view.decision
        if decision and decision.attack_target and not self._is_showing_events and decision.source in placed:
            start = placed[decision.source].rect.center
            for end in self._incoming_ends(board):
                draw_arrow(painter, start, end, 1.0)
        step = self._stage.current
        declaring = isinstance(step, Arrow) and self._attack and step.is_between(*self._attack[:2])
        # the decision to block draws the line of the attack itself
        if self._attack and not declaring and not (decision and decision.attack_target):
            attacker, targets, own = self._attack
            if attacker in placed:
                for target in targets:
                    if target in placed:
                        draw_arrow(painter, placed[attacker].rect.center, placed[target].rect.center, 1.0)
                if not targets:
                    draw_arrow(painter, placed[attacker].rect.center, layout.portrait(not own).center, 1.0)
        choice = self.controls.choice
        if choice and choice.chained and not self._stage.is_busy and choice.source in placed:
            for target in self.controls.selected:
                draw_arrow(painter, placed[choice.source].rect.center, placed[target].rect.center, 1.0)
        if aimed := self._choice_arrow(board, mouse):
            draw_arrow(painter, *aimed, 1.0)

    def _choice_arrow(
        self, board: Board, mouse: tuple[int, int] | None
    ) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """From the card whose effect chooses cards to the mouse, while the player chooses them."""
        choice = self.controls.choice
        # cards of a graveyard are chosen where they lie, with nothing to aim at
        if not (choice and choice.aimed and not choice.in_tray and mouse) or self._stage.is_busy or self._graveyards:
            return None
        source = next((placed for placed in board.cards if placed.view.uid == choice.source), None)
        return (source.rect.center, mouse) if source else None

    def _incoming_ends(self, board: Board) -> list[tuple[int, int]]:
        """Where the arrow of the attack that waits for the block points: at what is attacked, or at the Defender that
        letting go would block with."""
        decision = board.view.decision
        if self.controls.moves.would_block:
            mouse = self.mouse_position()
            carried = self._carried(mouse) if mouse else None
            if carried:
                return [carried.rect.center]
        placed = {card.view.uid: card.rect for card in board.cards}
        if not decision.attacked:
            return [layout.portrait(decision.player == board.view.player).center]
        return [placed[uid].center for uid in decision.attacked if uid in placed]

    def _guards(self, board: Board) -> list[pygame.Rect]:
        """Where a Defender is dragged to block, on what is attacked, while the player decides on a block. A Defender on
        any of them blocks the whole attack."""
        decision = board.view.decision
        if not (self.controls.moves.guards or self._is_returning) or self._is_showing_events or not decision:
            return []
        placed = {card.view.uid: card.rect for card in board.cards}
        return layout.guards_on([placed[uid] for uid in decision.attacked if uid in placed])

    def _draw_guard(self, painter: Painter, board: Board) -> None:
        # it looks the same with a Defender over it: the glow of the cards and the ribbon say what would happen, and
        # the card must show through
        color = style.CYAN
        for guard in self._guards(board):
            if isinstance(guard, layout.Round):
                # a circle over the portrait, which is where it is now, and looks as the other guards do
                center = layout.portrait(True, _eased(self._portrait[True])).center
                guard = round_at(center, guard.width)
                self._draw_round_guard(painter, guard, color)
            else:
                painter.halo(guard.center, guard.size, color, 20, strength=0.45 + 0.4 * pulse(), hollow=True)
                # what it lies on still shows through
                painter.nine_slice("tooltip_9slice", guard, 14, opacity=0.55)
            side = min(56, guard.width - 30)
            shield = pygame.Rect(0, 0, side, side)
            shield.center = guard.centerx, guard.centery - 10
            painter.image("icons/icon_shield.png", shield, color=color)
            label = (guard.centerx, shield.bottom + 14)
            painter.text(texts.GUARD, label, style.SMALL, color, Typeface.DISPLAY, "center")

    @staticmethod
    def _draw_round_guard(painter: Painter, guard: layout.Round, color: str) -> None:
        """The guard of the portrait: the translucent panel and the glow of the others, as a circle."""
        strength = 0.6 + 0.4 * pulse()
        painter.disc(guard.center, guard.radius, color, fill=0.55, ring=0.9, light=strength, reach=GUARD_LIGHT)
        painter.disc(guard.center, guard.radius, color, light=strength, reach=GUARD_EDGE_LIGHT)

    def _describe_auras(self, state: CardState | None) -> tuple[Aura, ...]:
        """The effects that change a creature for a while or for as long as another card stays, one line for each: green
        when they help it, and red when they harm it."""
        if not state:
            return ()
        lines = [Aura("It can't block until the end of the turn.", good=False)] if state.cannot_block else []
        for bonus in state.bonuses:
            source = self.controls.name_of(bonus.source)
            if bonus.until_end_of_turn:
                when = "until the end of the turn" + (f", from {source}" if source else "")
            else:
                when = f"from an ability of {source or 'another card'}"
            lines.append(Aura(f"{bonus.amount:+} power {when}.", good=bonus.amount > 0))
        return tuple(lines)

    def _draw_portraits(self, painter: Painter) -> None:
        """A player in the round frame of their avatar, as a card: the opponent's glows red where the arrow lets go on
        it, and the player's own has the guard over it, where a Defender is dragged to block."""
        moves = self.controls.moves
        for own in (False, True):
            if self._portrait[own] <= 0:
                continue
            rect = layout.portrait(own, _eased(self._portrait[own]))
            reachable = not own and moves.aiming and Area.OPPONENT in moves.open_targets
            if reachable and moves.over is not Area.OPPONENT:
                under = rect.radius - AIMED_LIGHT_UNDER
                painter.disc(rect.center, under, TARGET.color, light=TARGET.strength, reach=TARGET.reach)
            if not own and moves.over is Area.OPPONENT:
                for reach, strength in AIMED_LIGHT:
                    under = rect.radius - AIMED_LIGHT_UNDER
                    painter.disc(rect.center, under, style.DANGER, light=strength, reach=reach)
            elif own and moves.would_block:
                # the strong light of what a Defender held over its guard would save
                for reach in (DEFENDED.reach, DEFENDED.inner, GUARD_EDGE_LIGHT):
                    painter.disc(rect.center, rect.radius, DEFENDED.color, light=1.0, reach=reach)
            painter.portrait(self._avatars[own], rect.inflate(-14, -14))
            painter.avatar_frame(rect)

    def _draw_forecast(self, painter: Painter, board: Board) -> None:
        """Both powers and what the battle would do, at the card that letting go would fight, or at the guard."""
        moves = self.controls.moves
        forecast = moves.forecast
        if not forecast:
            return
        placed = {card.view.uid: card.rect for card in board.cards}
        if moves.would_block:
            mouse = self.mouse_position()
            guards = self._guards(board)
            # beside the guard that the Defender is held over
            near = next(
                (guard for guard in guards if mouse and guard.collidepoint(mouse)), guards[0] if guards else None
            )
            attacker, defender = board.view.decision.source, moves.holding
        elif moves.over in placed:
            attacker, defender, near = moves.holding, moves.over, placed[moves.over]
        else:
            return
        if near is None:
            return
        names = self.controls.card(attacker).name, self.controls.card(defender).name
        rect = pygame.Rect(0, 0, 300, 70)
        if moves.would_block:
            # beside the guard, which lies between the ribbon and the safeguards
            rect.midleft = near.right + 12, near.centery
            if rect.right > layout.BOARD_LEFT + layout.BOARD_WIDTH:
                rect.midright = near.left - 12, near.centery
        else:
            rect.midbottom = near.centerx, near.top - 8
            if rect.top < layout.SCREEN.top + 8:
                rect.midtop = near.centerx, near.bottom + 8
        rect.clamp_ip(layout.SCREEN)
        painter.nine_slice("tooltip_9slice", rect, 14)
        if moves.would_block:
            painter.image("icons/icon_shield.png", pygame.Rect(rect.left + 12, rect.top + 10, 26, 26), color=style.GOOD)
        powers = f"{forecast.attacker_power}  vs  {forecast.defender_power}"
        painter.text(powers, (rect.centerx, rect.top + 23), style.BODY, style.TEXT, Typeface.DISPLAY, "center")
        result = texts.forecast(*names, forecast.attacker_destroyed, forecast.defender_destroyed)
        painter.text(result, (rect.centerx, rect.bottom - 20), style.SMALL, style.SOFT_TEXT, anchor="center")

    def _draw_plates(self, painter: Painter, view: MatchView) -> None:
        latest = self.controls.view
        acting = latest.decision.player if latest.decision and not self.controls.busy else view.active_player
        beat = pulse()
        theirs, own = self._plates
        their_avatar, own_avatar = self._avatars
        theirs.draw(painter, self._opponent, their_avatar, view.opponent, self._cards, acting != view.player, beat)
        own.draw(painter, self.app.profile.nickname, own_avatar, view.own, self._cards, acting == view.player, beat)

    def _draw_buttons(self, painter: Painter) -> None:
        pass_place = len(self._places) - 1
        nothing_else = not (self.controls.clickable or self.controls.choice or self.controls.moves.usable)
        # a card or an arrow that is moved over a button is on its way somewhere else
        calm = self.controls.moves.holding is not None
        for index, widget in enumerate(self._buttons):
            button = self._shown.get(index)
            if not button:
                continue
            passes = index == pass_place
            ends = passes and button.text == texts.END_TURN and not button.waits
            primary = button.primary or ends or passes and nothing_else
            kind = skin.Kind.PRIMARY if primary else skin.Kind.SECONDARY
            beat = pulse() if passes and nothing_else else 0.0
            icon = PHASE_BUTTON_ICONS.get(button.text)
            skin.draw_button(painter, widget, kind, icon, pulse=beat, calm=calm, waits=button.waits)
        skin.draw_button(painter, self._close_button, skin.Kind.SECONDARY, calm=calm)
        skin.draw_button(painter, self._tray_confirm, skin.Kind.PRIMARY, calm=calm)
        skin.draw_button(painter, self._surrender_button, skin.Kind.DANGER, "icon_surrender", calm=calm)
        skin.draw_icon_button(painter, self._settings_button, "icon_settings", calm=calm)


def _ends_the_attack(event: Event, attacker: int) -> bool:
    """Whether the event is what the attack leads to: a block, a battle, a safeguard that breaks, or the end of it."""
    if isinstance(event, CardMoved):
        return event.uid == attacker or event.source is Zone.SAFEGUARDS
    return isinstance(event, Blocked | BattleFought | TurnStarted | GameOver)


def _shake(seconds: float) -> int:
    """How far to the side a creature that has to attack is, this long after it began to shake: a short shake that dies
    down, again and again."""
    since = seconds % SHAKE_EVERY
    if since >= SHAKE_TIME:
        return 0
    return round(SHAKE_REACH * (1 - since / SHAKE_TIME) * math.sin(since * SHAKES_A_SECOND * 2 * math.pi))


def _eased(progress: float) -> float:
    return progress * progress * (3 - 2 * progress)


def _area_at(position: tuple[int, int]) -> Area | None:
    for area, zone in ZONE_OF.items():
        if layout.OWN_ZONES[zone].collidepoint(position):
            return area
    theirs = (layout.OPPONENT_ZONES[zone] for zone in (Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS))
    return Area.THEIRS if any(rect.collidepoint(position) for rect in theirs) else None


def _draw_lifted(
    painter: Painter,
    lifted: PlacedCard,
    cards: Mapping[int, Card],
    glow: str = style.CYAN,
    strength: float = 0.7,
    power: int | None = None,
    made_for: int | None = None,
    cost: int | None = None,
) -> None:
    """With `made_for`, one image of that width is scaled to every size on the way, so that none of them is made."""
    center = lifted.rect.center
    painter.halo(center, lifted.size, glow, 18, lifted.angle, strength)
    if strength >= 1.0:
        painter.halo(center, lifted.size, glow, 34, lifted.angle, strength)
    card = cards[lifted.view.card]
    painter.card(card, lifted.face, center, lifted.size, lifted.angle, power=power, made_for=made_for, cost=cost)


def _show_button(widget, button: Button | None, disabled: bool) -> None:
    if button is None:
        widget.hide()
        return
    widget.show()
    widget.set_text(button.text)
    if button.enabled and not disabled:
        widget.enable()
    else:
        widget.disable()


def _describe_state(card: CardView) -> tuple[str, ...]:
    notes = []
    if card.engaged:
        notes.append("Engaged until its owner's next turn.")
    if card.summoning_sick:
        notes.append("Just summoned, so it can't attack this turn.")
    if card.mana_on_destroy:
        notes.append("It goes to its owner's mana zone when it is destroyed.")
    return tuple(notes)
