"""Uses the client the way a person does: with the mouse and the keyboard."""

import time

import pygame
from pygame_gui.elements import UIButton, UILabel, UITextBox

from clash.client.app import App
from clash.client.connection import Connected
from clash.client.hidden_notices import HiddenNotices
from clash.client.look import LOGICAL_SIZE
from clash.client.preferences import Preferences
from clash.client.style import DESIGN_SIZE

PATIENCE = 10


class FakeConnection:
    """Takes the place of the network: the test decides what arrives, and sees what was sent."""

    def __init__(self):
        self.inbox = []
        self.sent = []
        self.closed = False

    def poll(self):
        arrived, self.inbox = self.inbox, []
        return arrived

    def send(self, request):
        self.sent.append(request)

    def close(self):
        self.closed = True


class NoLogins:
    """Remembers nothing."""

    def load(self):
        return None


class NoScreen:
    """Takes the place of the window and the graphics card: a point of it is the same point of every screen."""

    size = DESIGN_SIZE

    def __init__(self):
        # a surface of its own, so that a test can have more than one window
        self.canvas = pygame.Surface(LOGICAL_SIZE)
        self.title = ""
        self.cursor = None

    def set_title(self, title):
        self.title = title

    def set_cursor(self, cursor):
        self.cursor = cursor

    def pointer(self, size):
        return pygame.mouse.get_pos()

    def on_canvas(self, event, size):
        return event

    def texture(self, surface, additive=False):
        return surface.get_size()

    def draw(self, *arguments, **options):
        pass

    def fill(self, *arguments):
        pass

    def clear(self):
        pass

    def draw_canvas(self):
        pass


class Window:
    watches_animations = False

    def __init__(self, connect=None, logins=None, auto_advance=False, by_clicks=False):
        """Auto-advance is off, unless the test is about it, so that a phase stays where the test put it."""
        self.by_clicks = by_clicks
        self.connections = []

        def connect_fake():
            self.connections.append(FakeConnection())
            return self.connections[-1]

        preferences = Preferences(None)
        preferences.set_auto_advance(auto_advance)
        self.app = App(NoScreen(), connect or connect_fake, logins or NoLogins(), HiddenNotices(None), preferences)

    @property
    def sent(self):
        return self.connections[-1].sent

    def receive(self, *updates):
        self.connections[-1].inbox += updates
        self.frames()

    def connect(self):
        self.receive(Connected())

    def frames(self, count=3):
        for _ in range(count):
            # animations are over after one frame, unless the test is about them
            stage = getattr(self.app.screen, "_stage", None)
            is_animating = stage is not None and stage.is_busy and not self.watches_animations
            self.app.step(60 if is_animating else 0.02)
            self.app.draw()

    def wait_for(self, condition):
        """For updates from a real server."""
        deadline = time.monotonic() + PATIENCE
        while not condition():
            assert time.monotonic() < deadline, f"gave up waiting, the window shows: {self.texts()}"
            self.frames(1)
            pygame.time.wait(1)
        self.frames()

    # looking

    def _visible(self, kind):
        return [e for e in self.app.ui.get_sprite_group().sprites() if isinstance(e, kind) and e.visible]

    def texts(self):
        boxes = ["".join(_box_text(box)) for box in self._visible(UITextBox)]
        labels = [element.text for element in self._visible(UILabel | UIButton) if element.text]
        # the match writes its texts itself
        return labels + boxes + self.app.painter.texts

    def shows(self, text):
        return any(text in shown for shown in self.texts())

    def button(self, text):
        found = [button for button in self._visible(UIButton) if button.text == text]
        assert found, f"there is no button {text!r}, only {self.texts()}"
        # a dialog is in front of the rest
        return found[-1]

    # doing

    def click_at(self, position, button=pygame.BUTTON_LEFT):
        pygame.mouse.set_pos(position)
        self.frames(1)
        for event_type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.Event(event_type, button=button, pos=position))
            self.frames(1)
        self.frames()

    def drag(self, start, end):
        pygame.mouse.set_pos(start)
        self.frames(1)
        pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
        self.frames(1)
        pygame.mouse.set_pos(end)
        pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=end, rel=(1, 1), buttons=(1, 0, 0)))
        self.frames(1)
        pygame.event.post(pygame.Event(pygame.MOUSEBUTTONUP, button=pygame.BUTTON_LEFT, pos=end))
        self.frames()

    def move(self, start, end):
        """What a drag does, by dragging or, in a window that is played by clicks, by a click on each end."""
        if self.by_clicks:
            self.click_at(start)
            self.click_at(end)
        else:
            self.drag(start, end)

    def answer(self, text):
        """Presses a button of a question, once it takes a press."""
        self.frames(25)
        self.click(text)

    def card_position(self, uid):
        """A point of the match screen where this card can be clicked, even if others cover a part of it."""
        screen = self.app.screen
        shown = screen._graveyards or screen.board
        rect = next(placed.rect for placed in shown.cards if placed.view.uid == uid).clip((0, 0, *DESIGN_SIZE))
        for y in (rect.centery, rect.top + 14, rect.bottom - 6):
            for x in range(rect.left + 2, rect.right, 3):
                placed = shown.card_at((x, y))
                if placed and placed.view.uid == uid:
                    return x, y
        raise AssertionError(f"card {uid} is completely covered")

    def scroll(self, position, amount):
        """Positive amounts scroll up."""
        pygame.mouse.set_pos(position)
        self.frames(1)
        pygame.event.post(pygame.Event(pygame.MOUSEWHEEL, x=0, y=amount, precise_x=0.0, precise_y=float(amount)))
        self.frames()

    def choose(self, menu, option):
        """Opens a dropdown and clicks one of its entries."""
        self.click_at(menu.rect.center)
        entries = menu.menu_states["expanded"].options_selection_list.item_list
        entry = next(item["button_element"] for item in entries if item["text"] == option)
        assert entry, f"{option} is not visible without scrolling"
        self.click_at(entry.rect.center)

    def click(self, text):
        self.click_at(self.button(text).rect.center)

    def type(self, text):
        for character in text:
            pygame.event.post(pygame.Event(pygame.TEXTINPUT, text=character))
        self.frames()

    def press(self, key, mod=0):
        for event_type in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.Event(event_type, key=key, mod=mod, unicode="", scancode=0))
            self.frames(1)
        self.frames()

    def fill(self, *texts):
        """Types into the text fields one after the other, going from each to the next with Tab."""
        for index, text in enumerate(texts):
            if index:
                self.press(pygame.K_TAB)
            self.type(text)


def _box_text(box):
    for row in box.text_box_layout.layout_rows:
        yield from (chunk.text for chunk in row.items if hasattr(chunk, "text"))
