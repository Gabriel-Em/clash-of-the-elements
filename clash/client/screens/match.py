import time
from collections import deque
from collections.abc import Callable

import pygame

from clash.client import layout, skin, style
from clash.client import match_texts as texts
from clash.client.animation import Stage, Step, deal_steps, is_untouched, steps_for
from clash.client.board import Board, GraveyardView, collection, pulse
from clash.client.card_faces import Face
from clash.client.countdown import Countdown
from clash.client.cursors import Cursor
from clash.client.layout import PlacedCard
from clash.client.hidden_notices import Notice
from clash.client.match_controls import Button, MatchControls
from clash.client.match_panels import Inspector, MatchChat, Plate, avatars_for, draw_rope, draw_tooltip, draw_turn
from clash.client.painter import Painter
from clash.client.screens.base import Screen
from clash.client.widgets import add_button
from clash.protocol import messages as m
from clash.rules import CardView, MatchView

# how long the last position stays visible before the result is shown
FINAL_PAUSE = 0.8
# the button that passed to the attack phase ends the turn next, which a double click must not do
ARMING_TIME = 0.5
NEXT_PHASE, END_TURN = "Next phase", "End turn"
# of every frame, for making images of cards before they appear
PREPARING_TIME = 0.003
# more would push each other out of the cache
PREPARED_CARDS = 32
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
        self._last_pass: str | None = None
        self._arming = 0.0
        self.controls = MatchControls(self._cards, state.view, app.send, self._confirm)
        self._stage = Stage(state.view)

        self._preview = Inspector()
        self._plates = Plate(layout.OPPONENT_PLATE), Plate(layout.OWN_PLATE)
        self._avatars = avatars_for(self._opponent, app.profile.nickname)
        self._add_buttons()
        self.chat = MatchChat(self.ui, app.room_chat, lambda text: app.send(m.SendChat(text)))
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
        self._surrender_button = add_button(self.ui, layout.SURRENDER, "Surrender", self._ask_to_surrender)

    # the state of the match

    @property
    def board(self) -> Board:
        return self._stage.board

    def _play(self, steps: list[Step], view: MatchView) -> None:
        """Shows the steps, after the ones that are still running. The view is the one that the server sent."""
        self.controls.start_animations()
        if self._graveyards and self._opened_for_choice:
            # the choice has been made, and what it does happens on the board
            self._close_graveyards()
        self._stage.add([*steps, Step(view, done=lambda: self._settle(view))])
        self._stage.advance(0)

    def _settle(self, view: MatchView) -> None:
        if not self._stage.is_busy:
            self.controls.set_view(view)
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
        for button in self.controls.buttons:
            if button.passes:
                placed[pass_place] = button
            else:
                placed[actions] = button
                actions += 1
        self._shown = placed

        passing = placed.get(pass_place)
        if passing:
            if passing.text == END_TURN and self._last_pass == NEXT_PHASE:
                self._arming = ARMING_TIME
            self._last_pass = passing.text
        arming = self._arming > 0

        shown = arming, tuple((index, button.text, button.enabled) for index, button in placed.items())
        if shown == self._shown_buttons:
            return
        self._shown_buttons = shown
        for index, widget in enumerate(self._buttons):
            _show_button(widget, placed.get(index), disabled=arming and index == pass_place)

    def _press(self, index: int) -> None:
        if button := self._shown.get(index):
            button.press()
            self._show_buttons()

    def _pause(self, seconds_left: int) -> None:
        """The opponent is disconnected. Without seconds left, the match goes on."""
        self._countdown = Countdown(seconds_left) if seconds_left else None
        self._plays_on = not seconds_left
        self.controls.paused = bool(seconds_left)

    @property
    def clock_text(self) -> str:
        if not self._time:
            return ""
        whose = "Your" if self._time_of == self.controls.view.player else "Their"
        return f"{whose} time {self._time}"

    @property
    def prompt(self) -> str:
        if self._countdown:
            return f"{self._opponent} was disconnected and has {self._countdown} to come back. The match is paused."
        prompt = self._stage.text or self.controls.prompt
        if self._plays_on:
            return f"{self._opponent} was disconnected. Their turns are short until they are back. {prompt}"
        return prompt

    def _ask_to_surrender(self) -> None:
        self.app.ask(
            "Surrender",
            "Are you sure that you want to surrender? This counts as a loss.",
            [("Surrender", self._surrender), ("Cancel", None)],
        )

    def _confirm(self, notice: Notice, text: str, proceed: Callable[[], None]) -> None:
        if notice in self.app.notices:
            proceed()
            return
        title, go_on = texts.CONFIRMATIONS[notice]

        def answered(confirmed: bool) -> None:
            if dialog.hidden:
                self.app.hide_notice(notice)
            if confirmed:
                proceed()

        buttons = [(go_on, lambda: answered(True)), ("Cancel", lambda: answered(False))]
        dialog = self.app.ask(title, text, buttons, hideable=True)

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
                self._time = Countdown(update.milliseconds / 1000, update.starts_in / 1000, update.running)
            case m.RoomChat(line=line):
                self.chat.add(line)
            case m.Rejected():
                self.controls.refused()
                super().handle_update(update)
            case _:
                super().handle_update(update)

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        self.chat.handle_event(event, self.app.pointer())
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_LEFT:
            self._click(event.pos)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_RIGHT:
            placed = self._card_at(event.pos)
            self._enlarged = placed.view.card if placed else None
        elif event.type == pygame.MOUSEBUTTONUP and event.button == pygame.BUTTON_RIGHT:
            self._enlarged = None
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self._close_graveyards()

    def _click(self, position: tuple[int, int]) -> None:
        if self._graveyards:
            placed = self._graveyards.card_at(position)
            if placed:
                self.controls.click(placed.view.uid)
            elif not layout.TRAY.collidepoint(position):
                self._close_graveyards()
        elif self.board.is_graveyard(position):
            self._open_graveyards()
        elif placed := self._card_at(position):
            self.controls.click(placed.view.uid)

    def cursor(self) -> Cursor:
        widget = super().cursor()
        position = self.mouse_position()
        if widget is not Cursor.DEFAULT or position is None:
            return widget
        # in the order that a click looks for them
        if not self._graveyards and self.board.is_graveyard(position):
            return Cursor.POINT
        placed = self._card_at(position)
        if placed and placed.view.uid in self.controls.clickable:
            return Cursor.POINT
        if placed and placed.view.card:
            return Cursor.INSPECT
        return Cursor.DEFAULT

    def _card_at(self, position: tuple[int, int] | None) -> PlacedCard | None:
        if position is None:
            return None
        return (self._graveyards or self.board).card_at(position, self._hovered)

    def update(self, seconds: float) -> None:
        shown = self._stage.view
        self._stage.advance(seconds)
        if self._graveyards and self._stage.view is not shown:
            self._graveyards = GraveyardView(self._stage.view)
        self._arming = max(0.0, self._arming - seconds)
        self._show_buttons()

        position = self.mouse_position()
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

    def draw_natively(self, painter: Painter) -> None:
        mouse = self.mouse_position()
        painter.background("match")

        def draw_board(board: Board, hidden: frozenset[int]) -> None:
            if self._graveyards:
                board.draw(painter, self.controls, None, hidden)
            else:
                board.draw(painter, self.controls, self._hovered, hidden, mouse)
            # under whatever moves or flashes
            if not self._stage.shows_banner:
                self._draw_ribbon(painter)
                draw_rope(painter, self._time)

        self._stage.draw(painter, draw_board)
        if self._graveyards:
            self._graveyards.draw(painter, self.controls, self._hovered)

        view = self._stage.view
        self._draw_plates(painter, view)
        self._preview.draw(painter)
        draw_turn(painter, view, self._time, self.clock_text)
        self.chat.draw(painter)
        self._draw_buttons(painter)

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

    def _draw_ribbon(self, painter: Painter) -> None:
        rect = layout.RIBBON
        needs_attention = bool(self.controls.choice or self._countdown)
        if needs_attention:
            painter.halo(rect.center, rect.size, style.GOLD, 20, strength=0.3 + 0.3 * pulse())
            painter.nine_slice("banner_3slice", rect, 32)
        else:
            painter.nine_slice("banner_3slice", rect, 32, opacity=0.55)
        color = style.GOLD if needs_attention else style.TEXT
        painter.paragraph(self.prompt, rect.inflate(-150, -22), style.HEADING - 2, color, smallest=14, centered=True)

    def _draw_plates(self, painter: Painter, view: MatchView) -> None:
        latest = self.controls.view
        acting = latest.decision.player if latest.decision and not self.controls.busy else view.active_player
        beat = pulse()
        theirs, own = self._plates
        their_avatar, own_avatar = self._avatars
        theirs.draw(painter, self._opponent, their_avatar, view.opponent, acting != view.player, beat)
        own.draw(painter, self.app.profile.nickname, own_avatar, view.own, acting == view.player, beat)

    def _draw_buttons(self, painter: Painter) -> None:
        pass_place = len(self._places) - 1
        nothing_else = not self.controls.clickable and not self.controls.choice
        for index, widget in enumerate(self._buttons):
            button = self._shown.get(index)
            if not button:
                continue
            kind = skin.Kind.PRIMARY if button.primary or index == pass_place and nothing_else else skin.Kind.SECONDARY
            beat = pulse() if index == pass_place and nothing_else else 0.0
            skin.draw_button(painter, widget, kind, pulse=beat)
        skin.draw_button(painter, self._close_button, skin.Kind.SECONDARY)
        skin.draw_button(painter, self._surrender_button, skin.Kind.DANGER, "icon_surrender")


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
