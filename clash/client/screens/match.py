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
    is_untouched,
    steps_for,
)
from clash.client.board import (
    Board,
    DeckView,
    GraveyardView,
    InPlace,
    collection,
    draw_moving_marks,
    pulse,
)
from clash.client.card_faces import Face
from clash.client.countdown import NO_LIMIT, Countdown
from clash.client.cursors import Cursor
from clash.client.hidden_notices import Notice
from clash.client.keywords import keywords_now
from clash.client.layout import PlacedCard
from clash.client.match_controls import Button, MatchControls
from clash.client.match_moves import Question
from clash.client.match_overlays import Overlays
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
from clash.client.match_pointer import Pointer
from clash.client.painter import Painter
from clash.client.preferences import SafeguardAsking, Speed
from clash.client.rails import GROW_TIME
from clash.client.screens.base import Screen
from clash.client.timeline import smooth
from clash.client.widgets import Dialog, SettingsPanel, add_button
from clash.protocol import messages as m
from clash.rules import (
    CardState,
    CardView,
    MatchView,
    Phase,
)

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
# in seconds: how often a creature that has to attack shakes and for how long, then how far in pixels and how fast
# a creature that has to attack rocks, again and again: how often, for how long, by how many degrees at first, and how
# many times a second it swings to each side and back
SHAKE_EVERY, SHAKE_TIME = 4.0, 0.9
# how fast a card that was let go to be played pulses while the server's answer is awaited
WAITING_PULSE = 110
SHAKE_REACH, SHAKES_A_SECOND = 8.0, 3.0
# how much faster everything is shown with fast animations
FAST_SPEED = 1.6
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
        # what the ribbon last said, which stays while the match is busy with what comes next
        self._ribbon_held: tuple[str, bool, bool] = ("", False, False)
        self._question: Dialog | None = None
        # where a card was let go, which it keeps until the match moves it
        self._dropped: PlacedCard | None = None
        # the broken safeguard that is shown large, and for how long it has been
        self._reveal_of: int | None = None
        self._reveal_time = 0.0
        # the button went down on the card whose effect chooses, from which its arrow can be dragged to a target
        self._pressed_source = False
        self.overlays = Overlays(self)
        self.pointer = Pointer(self)
        self.controls = MatchControls(self._cards, state.view, app.send, self._confirm)
        self._stage = Stage(state.view)

        self._preview = Inspector()
        # the uid and the card id of the card that the panel is about
        self._inspected: tuple[int | None, int] | None = None
        self._plates = Plate(layout.OPPONENT_PLATE), Plate(layout.OWN_PLATE)
        self.avatars = avatars_for(self._opponent, app.profile.nickname)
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
        self._take_over_arrows(steps)
        self.controls.start_animations()
        self._end_question()
        self._apply_motion()
        if self._dropped and self._dropped.zone is Zone.BATTLE:
            # the Defender flies back to where it blocks from, before the block is shown
            back = Return(self._stage.final_view, self._dropped)
            back.powers = dict(self.controls.moves.committed)
            back.attack = steps[0].attack if steps else self.overlays.attack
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
        if any(isinstance(step, Arrow) and step.at_player for step in steps):
            self.overlays.direct_attack = True
        last = Step(view, done=lambda: self._settle(view))
        last.attack = self.overlays.attack
        self._stage.add([*steps, last])
        self._stage.advance(0)




    def _take_over_arrows(self, steps: Sequence[Step]) -> None:
        """The arrows that the player let go of stay whole until the step that shows them, which doesn't grow them
        again. If no step shows them, they are gone."""
        committed, self.controls.committed_arrows = self.controls.committed_arrows, ()
        for source, targets, waiting in committed:
            shown = next((s for s in steps if isinstance(s, Arrow) and s.shows(source, targets)), None)
            if shown is None:
                continue
            shown.whole = True
            if waiting:
                for step in steps[: steps.index(shown)]:
                    step.committed += ((source, targets),)

    def _apply_motion(self) -> None:
        """How what happens is shown follows the preferences, which can change at any time."""
        preferences = self.app.preferences
        self._stage.speed = FAST_SPEED if preferences.animation_speed is Speed.FAST else 1.0
        self._stage.calm = preferences.reduced_motion

    def _settle(self, view: MatchView) -> None:
        if not self._stage.is_busy:
            # what has won the match stays as it is until the screen is left
            if not view.decision and not view.result:
                self.overlays.attack = None
            self.controls.set_view(view)
            self.overlays.direct_attack = self.overlays.direct_attack and view.result is not None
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
        last = Step(self._stage.final_view, pause, done=action)
        last.attack = self.overlays.attack
        self._stage.add([last])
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
            self._toggle_reduced_motion,
            self._toggle_fast_animations,
            self._settings_closed,
        )

    def _settings_closed(self) -> None:
        self._settings = None

    def _toggle_auto_advance(self) -> None:
        preferences = self.app.preferences
        self.app.save_preference(
            texts.AUTO_ADVANCE_TITLE, lambda: preferences.set_auto_advance(not preferences.auto_advance)
        )

    def _toggle_reduced_motion(self) -> None:
        preferences = self.app.preferences
        self.app.save_preference(
            texts.REDUCED_MOTION_TITLE, lambda: preferences.set_reduced_motion(not preferences.reduced_motion)
        )

    def _toggle_fast_animations(self) -> None:
        preferences = self.app.preferences
        speed = Speed.NORMAL if preferences.animation_speed is Speed.FAST else Speed.FAST
        self.app.save_preference(texts.FAST_ANIMATIONS_TITLE, lambda: preferences.set_animation_speed(speed))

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
                steps = steps_for(self._stage.final_view, events, self._cards, self.overlays.attack)
                if steps:
                    self.overlays.attack = steps[-1].attack
                self._play(steps, view)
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
                self._fly_back(dropped, refused=True)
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
            moves.point(self.pointer.spot_at(event.pos), event.pos)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_LEFT:
            if moves.holding is not None:
                carried = self.carried(event.pos)
                moves.release(self.pointer.spot_at(event.pos), event.pos)
                self._keep_drop(carried)
            elif self._pressed_source and (placed := self.pointer.card_at(event.pos)):
                self._choose(placed)
            self._pressed_source = False
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_RIGHT:
            if moves.holding is not None:
                carried = self.carried(event.pos)
                moves.back()
                self._fly_back(carried)
                return
            if self.controls.take_back():
                return
            placed = self.pointer.card_at(event.pos)
            self._enlarged = placed.view.card if placed else None
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_RIGHT:
            self._enlarged = None
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if self._settings:
                self._settings.close()
            elif moves.holding is not None:
                carried = self.carried(self.app.pointer())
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
            carried = self.carried(position)
        placed = self.pointer.card_at(position)
        choice = self.controls.choice
        self._pressed_source = bool(choice and placed and placed.view.uid == choice.source)
        if moves.press(placed.view.uid if placed else None, self.pointer.spot_at(position), position):
            if was_held:
                self._keep_drop(carried)
            return
        # a raised card of the hand lies over the graveyard
        if not (placed and placed.zone is Zone.HAND) and self.pointer.opens_a_tray(position):
            self._open_graveyards()
        elif placed:
            self._choose(placed)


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

    def _fly_back(self, lifted: PlacedCard | None, refused: bool = False) -> None:
        """A card of the hand or a Defender that was let go and not played goes back to where it lies, instead of
        jumping there; one that was refused shakes first. A revealed safeguard has no such place, as it is answered."""
        refused = self.controls.moves.take_refused() or refused
        if lifted is None or lifted.zone not in (Zone.HAND, Zone.BATTLE):
            return
        view = self._stage.final_view
        if lifted.view.uid in {card.uid for card in (*view.own.hand, *view.own.battle)}:
            back = Return(view, lifted, refused)
            back.attack = self.overlays.attack
            self._stage.add([back])




    def update(self, seconds: float) -> None:
        # first, so that a phase that arrives now has all of its time
        self._arming = max(0.0, self._arming - seconds)
        # the card that is revealed can appear later in this very frame, so the time must already be at zero
        if self._revealed_uid is None or self._revealed_uid != self._reveal_of:
            self._reveal_of, self._reveal_time = self._revealed_uid, 0.0
        else:
            self._reveal_time += seconds * self._stage.speed
        self.controls.moves.pass_time(seconds)
        self._apply_motion()
        # what moves by itself on the screen goes as fast as what the stage shows
        shown_seconds = seconds * self._stage.speed
        self.controls.shaking_for += seconds
        # with reduced motion the lines of the Circuits are whole at once
        self.controls.rails.tick(GROW_TIME if self._stage.calm else shown_seconds)
        turned, glow = _shake(self.controls.shaking_for)
        # with reduced motion it only glows
        self.controls.shake, self.controls.shake_glow = 0.0 if self._stage.calm else turned, glow
        shown = self._stage.view
        self._stage.advance(seconds)
        self.overlays.slide_portraits(shown_seconds)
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
            self.controls.moves.over = self.pointer.spot_at(position) if position else None
            return
        placed = self.pointer.card_at(position)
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

    def revealed_card(self) -> PlacedCard | None:
        """The broken safeguard that the player looks at, as it lies large beside the ribbon until it is let go."""
        uid = self._revealed_uid
        slot = next((placed for placed in self.board.cards if placed.view.uid == uid), None)
        if uid is None or slot is None:
            return None
        view = replace(slot.view, card=self.controls.revealed_card)
        return PlacedCard(view, Zone.SAFEGUARDS, layout.REVEALED, layout.REVEALED.size, Face.FULL)

    def _reveal_flight(self) -> PlacedCard | None:
        """The revealed safeguard as it grows from where it lies to its place beside the ribbon."""
        revealed = self.revealed_card()
        if revealed is None:
            return None
        progress = self._reveal_progress()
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

    def _turned(self, painter: Painter, shown: PlacedCard | None, revealed: PlacedCard) -> PlacedCard | None:
        """A revealed safeguard turns over on its way: its back narrows to an edge in the first half, which is drawn
        here, and its face widens from there, which is returned to be drawn."""
        progress = self._reveal_progress()
        if shown is None or progress >= 1.0:
            return shown
        size = max(1, round(shown.size[0] * abs(math.cos(math.pi * progress)))), shown.size[1]
        if progress < 0.5:
            number = revealed.view.safeguard_number or 0
            painter.safeguard(number, shown.rect.center, size, shown.angle, made_for=revealed.size[0])
            return None
        rect = pygame.Rect((0, 0), size)
        rect.center = shown.rect.center
        return PlacedCard(shown.view, shown.zone, rect, size, shown.face, shown.angle)

    def _reveal_progress(self) -> float:
        return 1.0 if self._stage.calm else smooth(min(1.0, self._reveal_time / REVEAL_TIME))

    # drawing

    def carried(self, position: tuple[int, int]) -> PlacedCard | None:
        """The held card as it follows the mouse, leaning towards where it is taken: a card of the hand as it lies in
        the hand, a Defender as it lies in the battle zone."""
        moves = self.controls.moves
        if not moves.carrying:
            return None
        held = moves.holding
        revealed = self.revealed_card()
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

    def cursor(self) -> Cursor:
        widget = super().cursor()
        position = self.mouse_position()
        if widget is not Cursor.DEFAULT or position is None:
            return widget
        return self.pointer.cursor(position)

    # what the parts of the screen read

    @property
    def stage(self) -> Stage:
        return self._stage

    @property
    def graveyards(self) -> GraveyardView | DeckView | None:
        return self._graveyards

    @property
    def hovered(self) -> int | None:
        return self._hovered

    @property
    def question(self) -> Dialog | None:
        return self._question

    def draw_natively(self, painter: Painter) -> None:
        mouse = self.mouse_position()
        # also over the widgets
        carried = self.carried(self.app.pointer())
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
                self.overlays.draw_portraits(painter)
                if over_cards:
                    over_cards()

            board.draw(
                painter,
                self.controls,
                None if self._graveyards else self._hovered,
                hidden,
                replace(in_place, over_cards=portraits_and_what_is_over, powers=powers),
                round(smooth(self.overlays.portrait[True]) * layout.HAND_SLIDE),
                round(smooth(self.overlays.portrait[False]) * layout.OPPONENT_HAND_SLIDE),
            )
            if lifted and not carried:
                strength = 0.7
                if lifted is self._dropped and self.controls.waiting:
                    # it waits for the server's answer, and shows that it is being dealt with
                    strength = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(pygame.time.get_ticks() / WAITING_PULSE))
                power, cost = self._power_of(lifted), self._cost_of(lifted)
                _draw_lifted(painter, lifted, self._cards, style.CYAN, strength, power, cost=cost)
                self._draw_held_marks(painter, lifted)
            self.overlays.draw_arrows(painter, board, mouse)
            self.overlays.draw_guard(painter, board)
            # under whatever moves or flashes
            if not self._stage.shows_banner:
                # on the middle line, which the ribbon covers while it is there
                draw_rope(painter, self._time)
                self._draw_ribbon(painter)

        self._stage.draw(painter, draw_board)
        # over the ribbon, which it would otherwise hide behind
        self.overlays.draw_forecast(painter, self.board)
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
        if revealed := self.revealed_card():
            if not carried:
                # where it was let go, while the server decides, or where it lies
                if self._dropped and self._dropped.view.uid == revealed.view.uid:
                    shown, made_for = self._dropped, None
                else:
                    shown, made_for = self._turned(painter, self._reveal_flight(), revealed), revealed.size[0]
                if shown:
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
        area = layout.RIBBON_TEXT_BESIDE if self.revealed_card() else layout.RIBBON_TEXT
        painter.paragraph(prompt, area, style.HEADING - 2, color, smallest=14, centered=True)

    @property
    def is_returning(self) -> bool:
        """Whether a card that the player let go of is flying back to where it lies."""
        return isinstance(self._stage.current, Return)

    @property
    def is_showing_events(self) -> bool:
        """Whether the match is shown going on. A card that flies back changes nothing on the board, so the guard and
        the arrow of the attack stay for it."""
        return self._stage.is_busy and not self.is_returning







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



    def _draw_plates(self, painter: Painter, view: MatchView) -> None:
        latest = self.controls.view
        acting = latest.decision.player if latest.decision and not self.controls.busy else view.active_player
        beat = pulse()
        theirs, own = self._plates
        their_avatar, own_avatar = self.avatars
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




def _shake(seconds: float) -> tuple[float, float]:
    """How far a creature that has to attack is turned, in degrees, this long after it began to rock, and how strongly
    it glows red: a short rocking that dies down, with a glow that swells and fades, again and again."""
    since = seconds % SHAKE_EVERY
    if since >= SHAKE_TIME:
        return 0.0, 0.0
    share = since / SHAKE_TIME
    return SHAKE_REACH * (1 - share) * math.sin(since * SHAKES_A_SECOND * 2 * math.pi), math.sin(math.pi * share)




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
