import pygame
from pygame_gui.elements import UIPanel

from clash.client.screens.base import Screen
from clash.client.screens.lobby import LobbyScreen
from clash.client.widgets import add_button, add_label
from clash.protocol import messages as m
from clash.rules import EndReason

TITLES = {
    m.Outcome.VICTORY: "VICTORY",
    m.Outcome.DEFEAT: "DEFEAT",
    m.Outcome.DRAW: "DRAW",
    m.Outcome.ABANDONED: "MATCH ABANDONED",
}
EXPLANATIONS = {
    (m.Outcome.VICTORY, EndReason.ATTACK): "Your attack got through to your opponent.",
    (m.Outcome.VICTORY, EndReason.SURRENDER): "Your opponent surrendered.",
    (m.Outcome.VICTORY, EndReason.DISCONNECT): "Your opponent did not come back in time.",
    (m.Outcome.DEFEAT, EndReason.ATTACK): "Your opponent's attack got through to you.",
    (m.Outcome.DEFEAT, EndReason.SURRENDER): "You surrendered.",
    (m.Outcome.DEFEAT, EndReason.DISCONNECT): "You did not come back in time.",
    (m.Outcome.DRAW, EndReason.DRAW): "The decks were empty and 10 turns passed without a battle or a lost safeguard.",
    (m.Outcome.ABANDONED, None): "Both players left.",
}


class ResultScreen(Screen):
    def __init__(self, app, outcome: m.Outcome, reason: EndReason | None):
        super().__init__(app)
        panel = UIPanel(pygame.Rect(460, 240, 680, 400), manager=self.ui)
        look = {m.Outcome.VICTORY: "victory", m.Outcome.DEFEAT: "defeat"}.get(outcome, "draw")
        add_label(self.ui, (0, 46, 674, 90), TITLES[outcome], look, panel)
        add_label(self.ui, (0, 160, 674, 36), EXPLANATIONS[outcome, reason], "centered", panel)
        self._record = add_label(self.ui, (0, 204, 674, 36), "", "centered", panel)
        add_button(self.ui, (157, 290, 360, 60), "Back to lobby", lambda: app.show(LobbyScreen), "primary", panel)
        self._show_record()

    def _show_record(self) -> None:
        profile = self.app.profile
        self._record.set_text(f"You have won {profile.games_won} and lost {profile.games_lost} matches.")

    def handle_update(self, update: m.Update) -> None:
        if isinstance(update, m.ProfileChanged):
            self._show_record()
        else:
            super().handle_update(update)
