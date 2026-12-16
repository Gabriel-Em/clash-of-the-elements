import html
from collections.abc import Callable

import pygame
from pygame_gui.elements import UITextBox

from clash.cards import Zone, load_cards
from clash.client.animation import Stage, Step, deal_steps, is_untouched, steps_for
from clash.client.board import GRAVEYARD_VIEW, LEFT, WIDTH, Board, GraveyardView, PlacedCard
from clash.client.countdown import Countdown
from clash.client.drawing import card_image, draw_panel, draw_text
from clash.client.look import GOLD, LOGICAL_SIZE, MUTED_TEXT, RED, TEXT
from clash.client.match_controls import Button, MatchControls
from clash.client.screens.base import Screen
from clash.client.widgets import CardPreview, ChatPanel, add_button, style
from clash.protocol import messages as m
from clash.rules import CardView, MatchView, Phase, SideView

OPPONENT_INFO = pygame.Rect(16, 10, 300, 66)
OWN_INFO = pygame.Rect(16, 826, 300, 66)
TURN_PANEL = pygame.Rect(1324, 10, 262, 92)
ACTION_PANEL = pygame.Rect(1324, 108, 262, 372)
MAX_BUTTONS = 3

LARGE_CARD = 434, 600
# how long the last position stays visible before the result is shown
FINAL_PAUSE = 0.8
# seconds from which the time is shown in red
LITTLE_TIME = 10


class MatchScreen(Screen):
    def __init__(self, app, state: m.MatchState):
        super().__init__(app)
        self._cards = load_cards()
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
        self._last_mouse_position: tuple[int, int] | None = None
        self._is_over = False
        self.controls = MatchControls(self._cards, state.view, app.send)
        self._stage = Stage(state.view)

        self._preview = CardPreview(self.ui, (16, 82, 300, 738))
        self._add_action_panel()
        self._close_button = add_button(
            self.ui, (GRAVEYARD_VIEW.right - 116, GRAVEYARD_VIEW.top + 12, 100, 38), "Close", self._close_graveyards
        )
        self.chat = ChatPanel(
            self.ui, (1324, 486, 262, 406), "Chat", app.room_chat, lambda text: app.send(m.SendChat(text))
        )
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

    def _add_action_panel(self) -> None:
        left, width = ACTION_PANEL.left + 12, ACTION_PANEL.width - 24
        self._prompt = UITextBox(
            "", pygame.Rect(left, ACTION_PANEL.top + 8, width, 162), self.ui, object_id=style("prompt")
        )
        self._shown_prompt = None
        self._shown_buttons = None
        self._buttons = [
            add_button(
                self.ui,
                (left, ACTION_PANEL.top + 176 + 46 * index, width, 40),
                "",
                lambda index=index: self._press(index),
                "primary" if index == 0 else None,
            )
            for index in range(MAX_BUTTONS)
        ]
        add_button(self.ui, (left, ACTION_PANEL.bottom - 48, width, 38), "Surrender", self._ask_to_surrender)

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
        self._show_controls()

    def _show_controls(self) -> None:
        """Updates the texts and buttons that have changed, because building them takes time."""
        prompt = self._pause_text() if self._countdown else self._stage.text or self.controls.prompt
        if self._plays_on:
            prompt = f"{self._opponent} was disconnected. Their turns are short until they are back. {prompt}"
        if prompt != self._shown_prompt:
            self._shown_prompt = prompt
            self._prompt.clear()
            self._prompt.append_html_text(html.escape(prompt))

        buttons = self.controls.buttons
        shown = [(button.text, button.enabled) for button in buttons]
        if shown != self._shown_buttons:
            self._shown_buttons = shown
            for index, widget in enumerate(self._buttons):
                _show_button(widget, buttons[index] if index < len(buttons) else None)

    def _press(self, index: int) -> None:
        self.controls.buttons[index].press()
        self._show_controls()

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

    def _pause_text(self) -> str:
        return f"{self._opponent} was disconnected and has {self._countdown} to come back. The match is paused."

    def _ask_to_surrender(self) -> None:
        self.app.ask(
            "Surrender",
            "Are you sure that you want to surrender? This counts as a loss.",
            [("Surrender", self._surrender), ("Cancel", None)],
        )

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
        self.chat.handle_event(event)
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
            elif not GRAVEYARD_VIEW.collidepoint(position):
                self._close_graveyards()
        elif self.board.is_graveyard(position):
            self._open_graveyards()
        elif placed := self.board.card_at(position):
            self.controls.click(placed.view.uid)

    def _card_at(self, position: tuple[int, int] | None) -> PlacedCard | None:
        if position is None:
            return None
        return (self._graveyards or self.board).card_at(position)

    def update(self, seconds: float) -> None:
        shown = self._stage.view
        self._stage.advance(seconds)
        if self._graveyards and self._stage.view is not shown:
            self._graveyards = GraveyardView(self._stage.view)
        self._show_controls()
        position = self.mouse_position()
        if position == self._last_mouse_position:
            # a mouse that only happens to lie on a card must not hide the card that was just revealed
            return
        self._last_mouse_position = position
        placed = self._card_at(position)
        if placed and placed.view.card:
            self._preview.show(self._cards[placed.view.card], _describe_state(placed.view))
        elif placed and placed.view.uid == self._revealed_uid:
            self._preview.show(self._cards[self.controls.revealed_card])

    @property
    def _revealed_uid(self) -> int | None:
        return self.controls.choice.source if self.controls.revealed_card else None

    # drawing

    def draw(self, surface: pygame.Surface) -> None:
        view = self._stage.view
        _draw_info(surface, OPPONENT_INFO, self._opponent, view.opponent)
        _draw_info(surface, OWN_INFO, self.app.profile.nickname, view.own)
        self._preview.draw(surface)
        self._draw_turn(surface)
        self._draw_action_panel(surface)

        placed = self._card_at(self.mouse_position())
        hovered = placed.view.uid if placed else None
        board_hovered = None if self._graveyards else hovered
        self._stage.draw(
            surface, lambda board, hidden: board.draw(surface, self.controls, board_hovered, hidden)
        )
        if self._graveyards:
            self._graveyards.draw(surface, self.controls, hovered)
        if self._enlarged:
            _draw_enlarged(surface, self._enlarged)

    def _draw_turn(self, surface: pygame.Surface) -> None:
        view = self._stage.view
        draw_panel(surface, TURN_PANEL)
        title, color = ("Your turn", GOLD) if view.active_player == view.player else ("Opponent's turn", TEXT)
        draw_text(surface, title, (TURN_PANEL.left + 12, TURN_PANEL.top + 20), 22, color, bold=True)
        draw_text(
            surface, f"Turn {view.turn}", (TURN_PANEL.right - 12, TURN_PANEL.top + 20), 14, MUTED_TEXT, anchor="midright"
        )
        if self._time:
            urgent = self._time.seconds_left <= LITTLE_TIME
            position = TURN_PANEL.left + 12, TURN_PANEL.top + 43
            draw_text(surface, self.clock_text, position, 15, RED if urgent else TEXT, bold=True)
        for index, phase in enumerate(Phase):
            pill = pygame.Rect(TURN_PANEL.left + 10 + index * 82, TURN_PANEL.top + 58, 78, 28)
            current = phase is view.phase
            pygame.draw.rect(surface, "#b8862f" if current else "#0c1220", pill, border_radius=6)
            draw_text(
                surface, phase.capitalize(), pill.center, 14, "#ffffff" if current else MUTED_TEXT, current, "center"
            )

    def _draw_action_panel(self, surface: pygame.Surface) -> None:
        draw_panel(surface, ACTION_PANEL)
        if self.controls.choice or self._countdown:
            pygame.draw.rect(surface, GOLD, ACTION_PANEL, width=2, border_radius=10)


def _draw_enlarged(surface: pygame.Surface, card_id: int) -> None:
    rect = pygame.Rect((0, 0), LARGE_CARD)
    rect.center = LEFT + WIDTH // 2, LOGICAL_SIZE[1] // 2
    pygame.draw.rect(surface, GOLD, rect.inflate(10, 10), border_radius=10)
    surface.blit(card_image(card_id, LARGE_CARD), rect)


def _show_button(widget, button: Button | None) -> None:
    if button is None:
        widget.hide()
        return
    widget.show()
    widget.set_text(button.text)
    if button.enabled:
        widget.enable()
    else:
        widget.disable()


def _describe_state(card: CardView) -> tuple[str, ...]:
    notes = []
    if card.engaged:
        notes.append("Engaged until its owner's next turn.")
    if card.summoning_sick:
        notes.append("zz: it can't attack this turn.")
    if card.mana_on_destroy:
        notes.append("M: it goes to its owner's mana zone when it is destroyed.")
    return tuple(notes)


def _draw_info(surface: pygame.Surface, rect: pygame.Rect, nickname: str, side: SideView) -> None:
    draw_panel(surface, rect)
    draw_text(surface, nickname, (rect.left + 12, rect.top + 20), 18, GOLD, bold=True)
    counts = {
        Zone.HAND: side.hand_count,
        Zone.MANA: len(side.mana),
        Zone.GRAVEYARD: len(side.graveyard),
        Zone.DECK: side.deck_count,
    }
    names = {Zone.GRAVEYARD: "Grave"}
    text = "   ".join(f"{names.get(zone, zone.capitalize())} {count}" for zone, count in counts.items())
    draw_text(surface, text, (rect.left + 12, rect.top + 47), 15, TEXT)
