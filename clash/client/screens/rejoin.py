import pygame
from pygame_gui.elements import UIPanel

from clash.client.countdown import Countdown
from clash.client.screens.base import Screen
from clash.client.widgets import add_button, add_label, set_fitting_text
from clash.protocol import messages as m


class RejoinScreen(Screen):
    """After logging in while a match is in progress. The match is the only place to go."""

    def __init__(self, app, match: m.MatchToRejoin):
        super().__init__(app)
        self._countdown = Countdown(match.seconds_left)
        panel = UIPanel(pygame.Rect(460, 280, 680, 330), manager=self.ui)
        add_label(self.ui, (40, 26, 600, 56), "Your match is in progress", "title", panel)
        opponent = add_label(self.ui, (40, 100, 600, 40), "", container=panel)
        set_fitting_text(opponent, f"You are playing against {match.opponent}.")
        self.time_left = add_label(self.ui, (40, 140, 600, 40), "", "muted", panel)
        self.rejoin_button = add_button(self.ui, (40, 220, 594, 64), "Rejoin", self.rejoin, "primary", panel)
        self.update(0)

    def rejoin(self) -> None:
        self.rejoin_button.disable()
        self.app.send(m.Rejoin())

    def update(self, seconds: float) -> None:
        if self._countdown.seconds_left:
            text = f"It goes on without you in {self._countdown}."
        else:
            text = "The match goes on without you, with short turns for you."
        self.time_left.set_text(text)
