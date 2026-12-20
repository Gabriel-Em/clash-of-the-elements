import pygame
from pygame_gui.elements import UIPanel, UIScrollingContainer, UISelectionList

from clash.client.screens.base import Screen
from clash.client.screens.collection import CollectionScreen
from clash.client.widgets import ChatPanel, add_button, add_label, set_fitting_text
from clash.protocol import messages as m

STATUS_TEXTS = {m.UserStatus.LOBBY: "", m.UserStatus.ROOM: "in a room", m.UserStatus.MATCH: "in a match"}
ROOM_HEIGHT = 62


class LobbyScreen(Screen):
    def __init__(self, app):
        super().__init__(app)
        add_label(self.ui, (40, 24, 600, 56), "Lobby", "title")

        self._room_panel = UIPanel(pygame.Rect(40, 96, 1000, 400), manager=self.ui)
        add_label(self.ui, (20, 14, 400, 34), "Rooms", "heading", self._room_panel)
        self.create_button = add_button(
            self.ui, (820, 12, 160, 42), "Create room", lambda: app.send(m.CreateRoom()), "primary", self._room_panel
        )
        self.join_buttons = {}
        self._room_list = None
        self._shown = None

        self.chat = ChatPanel(
            self.ui, (40, 516, 1000, 344), "Chat", app.lobby_chat, lambda text: app.send(m.SendChat(text)),
            app.profile.nickname,
        )
        self.fields = [self.chat.field]

        profile = UIPanel(pygame.Rect(1060, 96, 500, 130), manager=self.ui)
        self._nickname = add_label(self.ui, (20, 14, 460, 44), "", "name", profile)
        self._record = add_label(self.ui, (20, 66, 460, 34), "", "muted", profile)

        users = UIPanel(pygame.Rect(1060, 246, 500, 546), manager=self.ui)
        self._user_heading = add_label(self.ui, (20, 14, 460, 34), "", "heading", users)
        self.user_list = UISelectionList(pygame.Rect(16, 60, 462, 464), [], self.ui, container=users)

        add_button(self.ui, (1060, 812, 320, 48), "Collection", lambda: app.show(CollectionScreen))
        add_button(self.ui, (1392, 812, 168, 48), "Quit", app.quit)

        self._show_profile()
        self._show_lobby()

    def _show_profile(self) -> None:
        profile = self.app.profile
        set_fitting_text(self._nickname, profile.nickname)
        self._record.set_text(f"{profile.games_won} won, {profile.games_lost} lost")

    def _show_lobby(self) -> None:
        """Rebuilds only what changed, because rebuilding a list while someone uses it gets in their way."""
        lobby, shown = self.app.lobby, self._shown
        self._shown = lobby
        if not shown or shown.users != lobby.users:
            self._show_users(lobby)
        if not shown or shown.rooms != lobby.rooms:
            self._show_rooms(lobby)

    def _show_users(self, lobby: m.LobbyState) -> None:
        self._user_heading.set_text(f"Online ({len(lobby.users)})")
        self.user_list.set_item_list([_describe_user(user) for user in lobby.users])

    def _show_rooms(self, lobby: m.LobbyState) -> None:
        scroll = 0.0
        if self._room_list:
            if self._room_list.vert_scroll_bar:
                scroll = self._room_list.vert_scroll_bar.start_percentage
            self._room_list.kill()
        self._room_list = UIScrollingContainer(
            pygame.Rect(16, 66, 966, 316), self.ui, container=self._room_panel, allow_scroll_x=False
        )
        self._room_list.set_scrollable_area_dimensions((940, max(1, len(lobby.rooms) * (ROOM_HEIGHT + 8))))
        self.join_buttons = {}
        if not lobby.rooms:
            add_label(self.ui, (4, 4, 900, 40), "There are no rooms. Create one!", "muted", self._room_list)
        for index, room in enumerate(lobby.rooms):
            self._add_room(room, index * (ROOM_HEIGHT + 8))
        if scroll:
            self._room_list.vert_scroll_bar.set_scroll_from_start_percentage(scroll)

    def _add_room(self, room: m.RoomInfo, top: int) -> None:
        row = UIPanel(pygame.Rect(0, top, 936, ROOM_HEIGHT), manager=self.ui, container=self._room_list)
        set_fitting_text(add_label(self.ui, (16, 8, 280, 42), "", "player", row), room.owner)
        if room.guest:
            add_label(self.ui, (300, 8, 34, 42), "vs", "muted", row)
            set_fitting_text(add_label(self.ui, (342, 8, 280, 42), "", "player", row), room.guest)
        if room.in_progress:
            state = "Match in progress"
        else:
            state = "Full" if room.guest else "Waiting for a player"
        add_label(self.ui, (640, 8, 170, 42), state, "muted", row)
        button = add_button(
            self.ui, (816, 8, 104, 42), "Join", lambda: self.app.send(m.JoinRoom(room.id)), container=row
        )
        if room.guest:
            button.disable()
        self.join_buttons[room.id] = button

    def update(self, seconds: float) -> None:
        # once a frame, however many states have arrived, as a flood of them would otherwise stall the window
        self._show_lobby()

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        self.chat.handle_event(event)

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.LobbyChat(line=line):
                self.chat.add(line)
            case m.Rejected(request=request, reason=reason) if request == m.SendChat.__name__:
                self.chat.refused(reason)
            case m.ProfileChanged():
                self._show_profile()
            case _:
                super().handle_update(update)


def _describe_user(user: m.OnlineUser) -> str:
    status = STATUS_TEXTS[user.status]
    return f"{user.nickname}  ({status})" if status else user.nickname
