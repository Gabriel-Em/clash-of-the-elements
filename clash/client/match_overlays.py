"""What the match screen draws over the board and that no single card of it holds: the arrows of attacks and effects,
the guards that a Defender is dragged to, the portraits that a direct attack meets, and the forecast of a battle."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, cast

import pygame

from clash.client import layout, style
from clash.client import match_texts as texts
from clash.client.animation import Arrow, AttackLine, draw_arrow, draw_charge
from clash.client.board import ATTACKER, DEFENDED, TARGET, Board, pulse
from clash.client.layout import PlacedCard, round_at
from clash.client.match_moves import Area
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.client.timeline import smooth
from clash.protocol import messages as m
from clash.rules import AttackTarget

if TYPE_CHECKING:
    from clash.client.screens.match import MatchScreen

# in seconds, how often light runs along an attack while the opponent decides whether to block
WAITING_PULSE = 1.4
# in seconds, for the portrait to come in and go out; long enough for it to be seen settling back
PORTRAIT_TIME = 0.35
# how far the portrait goes past its place as it comes in: the larger, the farther (about 5 percent of its way)
PORTRAIT_PAST = 1.2
# how far the light around a guard and around a portrait reaches, as for cards: a soft one and a tight one
GUARD_LIGHT, GUARD_EDGE_LIGHT = 22, 8
# the light around the opponent's portrait while the arrow is on it, as reach and strength: wide and not at full
# strength, as layers that are close and full burn to white and cover the rim of the frame
AIMED_LIGHT = ((44, 0.7), (26, 0.55))
# how far under the rim of the frame that light begins: its inner edge is hard, and would show beside the rim
AIMED_LIGHT_UNDER = 2


class Overlays:
    def __init__(self, screen: MatchScreen):
        self._screen = screen
        # by whether it is the player's own: how far the portrait has come, from 0 out of view to 1 at rest
        self.portrait = {False: 0.0, True: 0.0}
        # and whether it is coming in, rather than going out
        self._coming = {False: False, True: False}
        # a direct attack is being shown or settled
        self.direct_attack = False
        # the line of an attack that stays once everything has been shown, such as while its attacker's effect asks
        self.attack: AttackLine | None = None

    def portrait_wanted(self, own: bool) -> bool:
        """Whether a player's portrait is wanted, as the thing that a direct attack meets: the opponent's from the
        moment that a creature that can attack them is held until the attack is settled, the player's own while they are
        attacked. It stays through everything in between, and goes out only if the creature is let go elsewhere."""
        view, moves, controls = self._screen.controls.view, self._screen.controls.moves, self._screen.controls
        decision = view.decision
        direct = self.direct_attack or bool(decision and decision.attack_target is AttackTarget.PLAYER)
        attacking = view.active_player == view.player
        if own:
            return direct and not attacking
        sent = controls.waiting and isinstance(controls.last_request, m.AttackPlayer)
        asked = moves.aimed_at_player and bool(self._screen.question)
        aiming = moves.aiming and Area.OPPONENT in moves.open_targets
        return attacking and (direct or sent or asked or aiming)

    def portrait_place(self, own: bool) -> float:
        """Where the portrait is on its way, from 0 out of view to 1 at rest: coming in, it goes a little past its place
        and settles back once; going out, it starts and ends gently."""
        come = self.portrait[own]
        if not self._coming[own]:
            return smooth(come)
        return 1 + (PORTRAIT_PAST + 1) * (come - 1) ** 3 + PORTRAIT_PAST * (come - 1) ** 2

    def slide_portraits(self, seconds: float) -> None:
        for own in (False, True):
            goal = 1.0 if self.portrait_wanted(own) else 0.0
            self._coming[own] = bool(goal)
            step = seconds / PORTRAIT_TIME
            come = self.portrait[own]
            if self._screen.app.preferences.reduced_motion:
                step = 1.0
            self.portrait[own] = min(goal, come + step) if goal else max(0.0, come - step)
        # the hand is out of the way from the moment that the portrait is wanted
        self._screen.board.hand_away = self.portrait_wanted(True)

    def draw_arrows(self, painter: Painter, board: Board, mouse: tuple[int, int] | None) -> None:
        """The arrow that the player aims, and the attack that waits for the decision to block."""
        placed = {card.view.uid: card for card in board.cards}
        moves = self._screen.controls.moves
        held = moves.holding
        if moves.aiming and held in placed:
            start = placed[held].rect.center
            for target in moves.pinned:
                # what an arrow is pinned to is a card
                draw_arrow(painter, start, placed[cast(int, target)].rect.center, 1.0)
            if mouse:
                draw_arrow(painter, start, mouse, 1.0)
        decision = board.view.decision
        if decision and decision.attack_target and not self._screen.is_showing_events and decision.source in placed:
            start = placed[decision.source].rect.center
            # while the opponent decides, light keeps running along the attack, which is still going on
            undecided = decision.player != board.view.player and not self._screen.app.preferences.reduced_motion
            for end in self.incoming_ends(board):
                draw_arrow(painter, start, end, 1.0)
                if undecided:
                    at = pygame.time.get_ticks() / 1000 / WAITING_PULSE % 1
                    draw_charge(painter, start, end, smooth(at), ATTACKER.color, 0.6 * math.sin(math.pi * at))
        step = self._screen.stage.current
        controls = self._screen.controls
        # what the player let go of, until the step that shows it
        waiting = [(s, t) for s, t, drawn in controls.committed_arrows if drawn] if controls.waiting else []
        for source, targets in (*waiting, *(step.committed if step else ())):
            self._draw_whole(painter, placed, source, targets)
        line = step.attack if step else self.attack
        declaring = isinstance(step, Arrow) and line and step.is_between(*line[:2])
        # the decision to block draws the line of the attack itself
        if line and not declaring and not (decision and decision.attack_target):
            attacker, targets, own = line
            # a broken safeguard that its owner looks at is no longer where it lay
            revealed = self._screen.revealed_card()
            if attacker in placed:
                for target in targets:
                    if target in placed and not (revealed and target == revealed.view.uid):
                        draw_arrow(painter, placed[attacker].rect.center, placed[target].rect.center, 1.0)
                if not targets:
                    draw_arrow(painter, placed[attacker].rect.center, layout.portrait(not own).center, 1.0)
        choice = self._screen.controls.choice
        if choice and choice.chained and not self._screen.stage.is_busy and choice.source in placed:
            for target in self._screen.controls.selected:
                draw_arrow(painter, placed[choice.source].rect.center, placed[target].rect.center, 1.0)
        if aimed := self.choice_arrow(board, mouse):
            draw_arrow(painter, *aimed, 1.0)

    @staticmethod
    def _draw_whole(
        painter: Painter, placed: Mapping[int, PlacedCard], source: int, targets: Sequence[int]
    ) -> None:
        """An arrow of the player's, from a card to others, or to the opponent."""
        if source not in placed:
            return
        start = placed[source].rect.center
        for target in targets:
            if target in placed:
                draw_arrow(painter, start, placed[target].rect.center, 1.0)
        if not targets:
            draw_arrow(painter, start, layout.portrait(False).center, 1.0)

    def choice_arrow(
        self, board: Board, mouse: tuple[int, int] | None
    ) -> tuple[tuple[int, int], tuple[int, int]] | None:
        """From the card whose effect chooses cards to the mouse, while the player chooses them."""
        choice = self._screen.controls.choice
        # cards of a graveyard are chosen where they lie, with nothing to aim at
        busy = self._screen.stage.is_busy or self._screen.graveyards
        if not (choice and choice.aimed and not choice.in_tray and mouse) or busy:
            return None
        source = next((placed for placed in board.cards if placed.view.uid == choice.source), None)
        return (source.rect.center, mouse) if source else None

    def incoming_ends(self, board: Board) -> list[tuple[int, int]]:
        """Where the arrow of the attack that waits for the block points: at what is attacked, or at the Defender that
        letting go would block with."""
        decision = board.view.decision
        assert decision is not None, "an attack waits for the block"
        if self._screen.controls.moves.would_block:
            mouse = self._screen.mouse_position()
            carried = self._screen.carried(mouse) if mouse else None
            if carried:
                return [carried.rect.center]
        placed = {card.view.uid: card.rect for card in board.cards}
        if not decision.attacked:
            return [layout.portrait(decision.player == board.view.player).center]
        return [placed[uid].center for uid in decision.attacked if uid in placed]

    def guards(self, board: Board) -> list[pygame.Rect]:
        """Where a Defender is dragged to block, on what is attacked, while the player decides on a block. A Defender on
        any of them blocks the whole attack."""
        decision = board.view.decision
        screen = self._screen
        if not (screen.controls.moves.guards or screen.is_returning) or screen.is_showing_events or not decision:
            return []
        placed = {card.view.uid: card.rect for card in board.cards}
        return layout.guards_on([placed[uid] for uid in decision.attacked if uid in placed])

    def draw_guard(self, painter: Painter, board: Board) -> None:
        # it looks the same with a Defender over it: the glow of the cards and the ribbon say what would happen, and
        # the card must show through
        color = style.CYAN
        for guard in self.guards(board):
            if isinstance(guard, layout.Round):
                # a circle over the portrait, which is where it is now, and looks as the other guards do
                center = layout.portrait(True, self.portrait_place(True)).center
                guard = round_at(center, guard.width)
                self.draw_round_guard(painter, guard, color)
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
    def draw_round_guard(painter: Painter, guard: layout.Round, color: str) -> None:
        """The guard of the portrait: the translucent panel and the glow of the others, as a circle."""
        strength = 0.6 + 0.4 * pulse()
        painter.disc(guard.center, guard.radius, color, fill=0.55, ring=0.9, light=strength, reach=GUARD_LIGHT)
        painter.disc(guard.center, guard.radius, color, light=strength, reach=GUARD_EDGE_LIGHT)

    def draw_portraits(self, painter: Painter) -> None:
        """A player in the round frame of their avatar, as a card: the opponent's glows red where the arrow lets go on
        it, and the player's own has the guard over it, where a Defender is dragged to block."""
        moves = self._screen.controls.moves
        for own in (False, True):
            if self.portrait[own] <= 0:
                continue
            rect = layout.portrait(own, self.portrait_place(own))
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
            painter.portrait(self._screen.avatars[own], rect.inflate(-14, -14))
            painter.avatar_frame(rect)

    def draw_forecast(self, painter: Painter, board: Board) -> None:
        """Both powers and what the battle would do, at the card that letting go would fight, or at the guard."""
        moves = self._screen.controls.moves
        forecast = moves.forecast
        if not forecast:
            return
        placed = {card.view.uid: card.rect for card in board.cards}
        if moves.would_block:
            mouse = self._screen.mouse_position()
            guards = self.guards(board)
            # beside the guard that the Defender is held over
            near = next(
                (guard for guard in guards if mouse and guard.collidepoint(mouse)), guards[0] if guards else None
            )
            decision = board.view.decision
            assert decision is not None, "a block is being decided"
            attacker, defender = decision.source, moves.holding
        elif moves.over in placed:
            attacker, defender, near = moves.holding, moves.over, placed[moves.over]
        else:
            return
        if near is None:
            return
        # both are cards while there is a forecast
        card = self._screen.controls.card
        names = card(cast(int, attacker)).name, card(cast(int, defender)).name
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
