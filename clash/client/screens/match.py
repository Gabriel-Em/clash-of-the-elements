import time
from collections import deque
from collections.abc import Callable, Mapping

import pygame

from clash.cards import Card, Zone
from clash.client import layout, skin, style
from clash.client import match_texts as texts
from clash.client.animation import Glide, Return, Stage, Step, deal_steps, draw_arrow, is_untouched, steps_for
from clash.client.board import ZONE_OF, Board, GraveyardView, InPlace, collection, pulse
from clash.client.card_faces import Face
from clash.client.countdown import NO_LIMIT, Countdown
from clash.client.cursors import Cursor
from clash.client.hidden_notices import Notice
from clash.client.layout import PlacedCard
from clash.client.match_controls import Button, MatchControls
from clash.client.match_moves import Area, Question, Spot
from clash.client.match_panels import Inspector, MatchChat, Plate, avatars_for, draw_rope, draw_tooltip, draw_turn
from clash.client.painter import Painter
from clash.client.preferences import SafeguardAsking
from clash.client.screens.base import Screen
from clash.client.style import Typeface
from clash.client.widgets import Dialog, SettingsPanel, add_button
from clash.protocol import messages as m
from clash.rules import CardView, MatchView, Phase

# how long the last position stays visible before the result is shown
FINAL_PAUSE = 0.8
# the button that passed to the attack phase ends the turn next, which a double click must not do
ARMING_TIME = 0.3
# of the button that sends the cards chosen in a graveyard
TRAY_CONFIRM_WIDTH = 190
# a question appears under the mouse that has just let go of a card, where the second click of a double click lands
QUESTION_HOLD = 0.4
# what lies behind the ribbon, such as the middle line of the arena, hardly shows through it
RIBBON_OPACITY = 0.95
# of every frame, for making images of cards before they appear
PREPARING_TIME = 0.003
# more would push each other out of the cache
PREPARED_CARDS = 32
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
        # each arena has its line where the middle of the board is
        self._arena = state.arena
        self._countdown: Countdown | None = None
        # the opponent is disconnected and has no pause left
        self._plays_on = False
        self._time: Countdown | None = None
        self._time_of: int | None = None
        # shown in front of the board while it is open
        self._graveyards: GraveyardView | None = None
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
        self.controls = MatchControls(self._cards, state.view, app.send, self._confirm)
        self._stage = Stage(state.view)

        self._preview = Inspector()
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
        if not self._preview.card and state.view.own.hand:
            self._preview.show(self._cards[state.view.own.hand[0].card])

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
            steps = [Return(self._stage.final_view, self._dropped), *steps]
            self._dropped = None
        elif self._dropped:
            for step in steps:
                if isinstance(step, Glide):
                    step.start_from(self._dropped)
        if self._graveyards and (self._opened_for_choice or chose_in_tray):
            # the choice has been made, and what it does happens on the board
            self._close_graveyards()
        self._stage.add([*steps, Step(view, done=lambda: self._settle(view))])
        self._stage.advance(0)

    def _settle(self, view: MatchView) -> None:
        if not self._stage.is_busy:
            self.controls.set_view(view)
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
        is_needed = bool(graveyard & set(options))
        if is_needed or (self._graveyards and not self._opened_for_choice):
            self._open_graveyards(for_choice=is_needed and not self._graveyards)
        else:
            self._close_graveyards()

        if self.controls.revealed_card:
            self._preview.show(self._cards[self.controls.revealed_card])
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
        self._settings = SettingsPanel(self.ui, self._toggle_auto_advance, self._choose_asking, self._settings_closed)

    def _settings_closed(self) -> None:
        self._settings = None

    def _toggle_auto_advance(self) -> None:
        preferences = self.app.preferences
        self.app.save_preference(
            texts.AUTO_ADVANCE_TITLE, lambda: preferences.set_auto_advance(not preferences.auto_advance)
        )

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
        self._graveyards = GraveyardView(self._stage.view)
        self._close_button.show()

    def _close_graveyards(self) -> None:
        self._graveyards = None
        self._close_button.hide()

    # events

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.MatchUpdate(events=events, view=view):
                if view.result:
                    self._time = None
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
            case m.Rejected():
                self.controls.refused()
                # it snaps back
                self._dropped = None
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
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_RIGHT:
            if moves.holding is not None:
                moves.back()
                return
            placed = self._card_at(event.pos)
            self._enlarged = placed.view.card if placed else None
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_RIGHT:
            self._enlarged = None
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            if self._settings:
                self._settings.close()
            elif moves.holding is not None:
                moves.back()
            elif self._graveyards:
                self._close_graveyards()
            else:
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
        if moves.press(placed.view.uid if placed else None, self._spot_at(position), position):
            if was_held:
                self._keep_drop(carried)
            return
        # a raised card of the hand lies over the graveyard
        if not (placed and placed.zone is Zone.HAND) and self.board.is_graveyard(position):
            self._open_graveyards()
        elif placed:
            self.controls.click(placed.view.uid)

    def _keep_drop(self, carried: PlacedCard | None) -> None:
        """A card that was played waits where it was let go, instead of jumping back into the hand first, and so does a
        Defender until it flies back to block."""
        if carried and (self.controls.waiting or self._question):
            self._dropped = carried

    def _spot_at(self, position: tuple[int, int]) -> Spot | None:
        """What letting go of the held card there would be on: the guard, a card, the opponent, or one of the areas."""
        if any(guard.collidepoint(position) for guard in self._guards(self.board)):
            return Area.GUARD
        if self.controls.moves.aims_at_cards():
            placed = self.board.card_at(position)
            if placed and placed.zone is not Zone.HAND:
                return placed.view.uid
            if layout.OPPONENT_HAND.collidepoint(position):
                return Area.OPPONENT
        return _area_at(position)

    def cursor(self) -> Cursor:
        widget = super().cursor()
        position = self.mouse_position()
        if widget is not Cursor.DEFAULT or position is None:
            return widget
        moves = self.controls.moves
        if (held := moves.holding) is not None:
            if moves.aims_at_cards():
                if self._spot_at(position) in moves.open_targets:
                    return Cursor.BLOCK if moves.would_block else Cursor.ATTACK
                return Cursor.GRABBING if moves.carrying else Cursor.TARGET
            area, placed = _area_at(position), self._card_at(position)
            if area is None:
                return Cursor.GRABBING
            problem = moves.problem(held, area)
            if problem and placed and moves.takes_click(placed.view.uid):
                return Cursor.POINT
            return Cursor.FORBIDDEN if problem else Cursor.GRABBING
        # in the order that a click looks for them
        placed = self._card_at(position)
        if not self._graveyards and placed and moves.can_pick_up(placed.view.uid):
            return Cursor.GRAB
        # a raised card of the hand lies over the graveyard
        if not self._graveyards and not (placed and placed.zone is Zone.HAND) and self.board.is_graveyard(position):
            return Cursor.POINT
        if placed and placed.view.uid in self.controls.clickable:
            choice = self.controls.choice
            return Cursor.TARGET if choice and choice.aimed and not choice.in_tray else Cursor.POINT
        if placed and not self._graveyards and moves.takes_click(placed.view.uid):
            return Cursor.POINT
        if placed and placed.view.card:
            return Cursor.INSPECT
        return Cursor.DEFAULT

    def _card_at(self, position: tuple[int, int] | None) -> PlacedCard | None:
        if position is None:
            return None
        return (self._graveyards or self.board).card_at(position, self._hovered)

    def update(self, seconds: float) -> None:
        # first, so that a phase that arrives now has all of its time
        self._arming = max(0.0, self._arming - seconds)
        self.controls.moves.pass_time(seconds)
        shown = self._stage.view
        self._stage.advance(seconds)
        if self._graveyards and self._stage.view is not shown:
            self._graveyards = GraveyardView(self._stage.view)
        if self._dropped and not (self.app.dialog or self.controls.waiting or self._stage.is_busy):
            self._dropped = None
        preferences = self.app.preferences
        if not self.app.dialog:
            self.controls.take_safeguards_by_itself(preferences.safeguard_asking)
        if preferences.auto_advance and not (self.app.dialog or self._graveyards):
            self.controls.moves.advance_by_itself()
        self._ribbon_held = self._ribbon_look()
        self._show_buttons()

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
            self._preview.show(self._cards[placed.view.card], _describe_state(placed.view))
        elif placed and placed.view.uid == self._revealed_uid:
            self._preview.show(self._cards[self.controls.revealed_card])

    @property
    def _revealed_uid(self) -> int | None:
        return self.controls.choice.source if self.controls.revealed_card else None

    # drawing

    def _carried(self, position: tuple[int, int]) -> PlacedCard | None:
        """The held card as it follows the mouse, leaning towards where it is taken: a card of the hand as it lies in
        the hand, a Defender as it lies in the battle zone."""
        moves = self.controls.moves
        if not moves.carrying:
            return None
        held = moves.holding
        placed = next(placed for placed in self.board.cards if placed.view.uid == held)
        if placed.zone is Zone.HAND:
            size, face = layout.card_size(layout.HAND_WIDTH), Face.FULL
        else:
            size, face = placed.size, placed.face
        rect = pygame.Rect((0, 0), size)
        rect.center = position
        return PlacedCard(placed.view, placed.zone, rect, size, face, layout.held_tilt(position))

    def draw_natively(self, painter: Painter) -> None:
        mouse = self.mouse_position()
        # also over the widgets
        carried = self._carried(self.app.pointer())
        painter.background(self._arena, layout.RIBBON.centery / layout.SCREEN.height)

        def draw_board(board: Board, in_place: InPlace) -> None:
            lifted = carried or self._dropped
            # a Defender is held from the battle zone; a card that was played only waits while it is in the hand
            from_battle = lifted is not None and lifted.zone is Zone.BATTLE
            own = (*board.view.own.hand, *(board.view.own.battle if from_battle else ()))
            if not (lifted and any(card.uid == lifted.view.uid for card in own)):
                lifted = None
            hidden = frozenset({lifted.view.uid} if lifted else ())
            board.draw(painter, self.controls, None if self._graveyards else self._hovered, hidden, in_place)
            if lifted and not carried:
                _draw_lifted(painter, lifted, self._cards)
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
        if carried:
            # a Defender over a guard glows as the guard does, as it covers most of it
            blocking = self.controls.moves.would_block
            _draw_lifted(painter, carried, self._cards, style.GOOD if blocking else style.CYAN, 1.0 if blocking else 0.7)

        if self._enlarged:
            painter.shade(0.5)
            size = layout.card_size(layout.ENLARGED_WIDTH)
            card = self._cards[self._enlarged]
            painter.card(card, layout.Face.FULL, layout.SCREEN.center, size)
        elif mouse:
            for plate in self._plates:
                if tooltip := plate.tooltip_at(mouse):
                    draw_tooltip(painter, tooltip, mouse)
        self._prepare(painter)

    def _prepare(self, painter: Painter) -> None:
        if self._prepared_scale != painter.scale:
            self._prepared_scale = painter.scale
            painter.prepare_panel(layout.TRAY)
            in_hand = [self._cards[view.card] for view in self.controls.view.own.hand]
            first = dict.fromkeys(card.id for card in in_hand + list(self._cards.values()))
            cards = [self._cards[card_id] for card_id in first][:PREPARED_CARDS]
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
        painter.paragraph(prompt, layout.RIBBON_TEXT, style.HEADING - 2, color, smallest=14, centered=True)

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
        if decision and decision.attack_target and not self._stage.is_busy and decision.source in placed:
            start = placed[decision.source].rect.center
            for end in self._incoming_ends(board):
                draw_arrow(painter, start, end, 1.0)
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
            return [layout.hand_of(decision.player == board.view.player).center]
        return [placed[uid].center for uid in decision.attacked if uid in placed]

    def _guards(self, board: Board) -> list[pygame.Rect]:
        """Where a Defender is dragged to block, on what is attacked, while the player decides on a block. A Defender on
        any of them blocks the whole attack."""
        decision = board.view.decision
        if not self.controls.moves.guards or self._stage.is_busy or not decision:
            return []
        placed = {card.view.uid: card.rect for card in board.cards}
        return layout.guards_on([placed[uid] for uid in decision.attacked if uid in placed])

    def _draw_guard(self, painter: Painter, board: Board) -> None:
        blocking = self.controls.moves.would_block
        # it keeps its color: the arrow that moves to the Defender and the stronger glow say enough
        color = style.CYAN
        for guard in self._guards(board):
            if blocking:
                # wide and bright enough to show around the Defender that is held over it
                for reach in (60, 36, 12):
                    painter.halo(guard.center, guard.size, color, reach, strength=1.0)
            else:
                painter.halo(guard.center, guard.size, color, 20, strength=0.45 + 0.4 * pulse(), hollow=True)
            # what it lies on still shows through
            painter.nine_slice("tooltip_9slice", guard, 14, opacity=0.8 if blocking else 0.55)
            side = min(56, guard.width - 30)
            shield = pygame.Rect(0, 0, side, side)
            shield.center = guard.centerx, guard.centery - 10
            painter.image("icons/icon_shield.png", shield, color=color)
            label = (guard.centerx, shield.bottom + 14)
            painter.text(texts.GUARD, label, style.SMALL, color, Typeface.DISPLAY, "center")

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
            near = next((guard for guard in guards if mouse and guard.collidepoint(mouse)), guards[0] if guards else None)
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
        for index, widget in enumerate(self._buttons):
            button = self._shown.get(index)
            if not button:
                continue
            passes = index == pass_place
            ends = passes and button.text == texts.END_TURN
            primary = button.primary or ends or passes and nothing_else
            kind = skin.Kind.PRIMARY if primary else skin.Kind.SECONDARY
            beat = pulse() if passes and nothing_else else 0.0
            skin.draw_button(painter, widget, kind, PHASE_BUTTON_ICONS.get(button.text), pulse=beat)
        skin.draw_button(painter, self._close_button, skin.Kind.SECONDARY)
        skin.draw_button(painter, self._tray_confirm, skin.Kind.PRIMARY)
        skin.draw_button(painter, self._surrender_button, skin.Kind.DANGER, "icon_surrender")
        skin.draw_icon_button(painter, self._settings_button, "icon_settings")
        if self._settings:
            skin.draw_settings(painter, self._settings, self.app.preferences)


def _area_at(position: tuple[int, int]) -> Area | None:
    for area, zone in ZONE_OF.items():
        if layout.OWN_ZONES[zone].collidepoint(position):
            return area
    theirs = (layout.OPPONENT_ZONES[zone] for zone in (Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS))
    return Area.THEIRS if any(rect.collidepoint(position) for rect in theirs) else None


def _draw_lifted(
    painter: Painter, lifted: PlacedCard, cards: Mapping[int, Card], glow: str = style.CYAN, strength: float = 0.7
) -> None:
    center = lifted.rect.center
    painter.halo(center, lifted.size, glow, 18, lifted.angle, strength)
    if strength >= 1.0:
        painter.halo(center, lifted.size, glow, 34, lifted.angle, strength)
    painter.card(cards[lifted.view.card], lifted.face, center, lifted.size, lifted.angle)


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
