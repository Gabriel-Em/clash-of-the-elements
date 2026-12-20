import pygame
from pygame_gui import UI_SELECTION_LIST_NEW_SELECTION
from pygame_gui.elements import UIPanel, UISelectionList

from clash.cards.decks import DECK_SIZE, is_playable
from clash.client.screens.base import Screen
from clash.client.widgets import ChatPanel, add_button, add_label, set_fitting_text, style
from clash.protocol import messages as m


class RoomScreen(Screen):
    """Two players choose their decks and get ready."""

    def __init__(self, app):
        super().__init__(app)
        add_label(self.ui, (40, 24, 600, 56), "Room", "title")
        self._seats = [self._add_seat(40, "Owner"), self._add_seat(530, "Guest")]

        decks = UIPanel(pygame.Rect(40, 286, 960, 486), manager=self.ui)
        add_label(self.ui, (20, 14, 900, 34), "Choose your deck", "heading", decks)
        add_label(self.ui, (20, 48, 900, 28), f"Only decks with {DECK_SIZE} cards can be played.", "muted", decks)
        # two decks can have the same name, so every entry also carries the number of its deck
        self.deck_list = UISelectionList(
            pygame.Rect(16, 84, 922, 380),
            [(deck.name, str(deck.id)) for deck in app.decks if is_playable(deck.cards)],
            self.ui,
            container=decks,
        )

        self.chat = ChatPanel(
            self.ui, (1020, 96, 540, 764), "Chat", app.room_chat, lambda text: app.send(m.SendChat(text)),
            app.profile.nickname,
        )
        self.fields = [self.chat.field]
        self.ready_button = add_button(self.ui, (40, 792, 630, 68), "", self.toggle_ready, "primary")
        add_button(self.ui, (690, 792, 310, 68), "Leave", lambda: app.send(m.LeaveRoom()))
        self._show_room()

    def _add_seat(self, left: int, role: str):
        panel = UIPanel(pygame.Rect(left, 96, 470, 170), manager=self.ui)
        add_label(self.ui, (20, 12, 420, 30), role, "muted", panel)
        return add_label(self.ui, (20, 46, 430, 46), "", "name", panel), add_label(
            self.ui, (20, 104, 430, 36), "", "muted", panel
        )

    @property
    def _is_ready(self) -> bool:
        room = self.app.room
        return room.owner_ready if room.owner == self.app.profile.nickname else room.guest_ready

    def toggle_ready(self) -> None:
        self.app.send(m.SetReady(not self._is_ready))

    def _show_room(self) -> None:
        room = self.app.room
        players = [(room.owner, room.owner_ready), (room.guest, room.guest_ready)]
        for (name_label, state_label), (nickname, ready) in zip(self._seats, players):
            name_label.change_object_id(style("name" if nickname else "muted"))
            set_fitting_text(name_label, nickname or "Waiting for a player...")
            state_label.change_object_id(style("good" if ready else "muted"))
            state_label.set_text("" if not nickname else "Ready" if ready else "Not ready")

        if not room.guest:
            self._set_ready_button("Waiting for a player", enabled=False)
        elif room.deck_id is None:
            self._set_ready_button("Choose a deck first", enabled=False)
        else:
            self._set_ready_button("I'm not ready" if self._is_ready else "I'm ready", enabled=True)

    def _set_ready_button(self, text: str, enabled: bool) -> None:
        self.ready_button.set_text(text)
        if enabled:
            self.ready_button.enable()
        else:
            self.ready_button.disable()

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        self.chat.handle_event(event)
        if event.type == UI_SELECTION_LIST_NEW_SELECTION and event.ui_element is self.deck_list:
            _, deck_id = self.deck_list.get_single_selection(include_object_id=True)
            self.app.send(m.ChooseDeck(int(deck_id)))

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.RoomState():
                self._show_room()
            case m.RoomChat(line=line):
                self.chat.add(line)
            case m.Rejected(request=request, reason=reason) if request == m.SendChat.__name__:
                self.chat.refused(reason)
            case _:
                super().handle_update(update)
