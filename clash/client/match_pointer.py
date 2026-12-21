"""What the mouse is over on the match screen: the card that a click would be on, what a held card would be let go
on, and the cursor that says which."""

from __future__ import annotations

from typing import TYPE_CHECKING

from clash.cards import Zone
from clash.client import layout
from clash.client.board import ZONE_OF, dims, highlights
from clash.client.cursors import Cursor
from clash.client.layout import PlacedCard
from clash.client.match_moves import Area, Spot
from clash.rules import DecisionKind

if TYPE_CHECKING:
    from clash.client.screens.match import MatchScreen


class Pointer:
    def __init__(self, screen: MatchScreen):
        self._screen = screen

    def spot_at(self, position: tuple[int, int]) -> Spot | None:
        """What letting go of the held card there would be on: the guard, a card, the opponent, or one of the areas."""
        if self._screen.controls.moves.reveal_areas:
            if layout.OWN_ZONES[Zone.HAND].collidepoint(position):
                return Area.HAND
            return _area_at(position)
        if any(guard.collidepoint(position) for guard in self._screen.overlays.guards(self._screen.board)):
            return Area.GUARD
        if self._screen.controls.moves.aims_at_cards():
            placed = self._screen.board.card_at(position)
            if placed and placed.zone is not Zone.HAND:
                return placed.view.uid
            if self._screen.overlays.portrait_wanted(False) and layout.OPPONENT_PORTRAIT.collidepoint(position):
                return Area.OPPONENT
        return _area_at(position)

    def cursor(self, position: tuple[int, int]) -> Cursor:
        """What the mouse looks like there, over anything but a widget."""
        moves = self._screen.controls.moves
        if (held := moves.holding) is not None:
            if moves.reveal_areas:
                refused = self.spot_at(position) is Area.BATTLE and Area.BATTLE not in moves.reveal_areas
                return Cursor.GRABBING_FORBIDDEN if refused else Cursor.GRABBING
            if moves.aims_at_cards():
                if self.spot_at(position) in moves.open_targets:
                    return Cursor.BLOCK if moves.would_block else Cursor.ATTACK
                # a card that the held one can't reach; where it starts and what it is pinned to aren't such cards
                placed = self.card_at(position)
                if placed and placed.view.uid not in (held, *moves.pinned):
                    return Cursor.GRABBING_FORBIDDEN if moves.carrying else Cursor.FORBIDDEN
                return Cursor.GRABBING if moves.carrying else Cursor.TARGET
            area, placed = _area_at(position), self.card_at(position)
            if area is None:
                return Cursor.GRABBING
            problem = moves.problem(held, area)
            if problem and placed and moves.takes_click(placed.view.uid):
                return Cursor.POINT
            return Cursor.GRABBING_FORBIDDEN if problem else Cursor.GRABBING
        # in the order that a click looks for them
        placed = self.card_at(position)
        if not self._screen.graveyards and placed and moves.can_pick_up(placed.view.uid):
            return Cursor.GRAB
        # a raised card of the hand lies over the graveyard
        if not self._screen.graveyards and not (placed and placed.zone is Zone.HAND) and self.opens_a_tray(position):
            return Cursor.POINT
        choice = self._screen.controls.choice
        dead = placed if placed and placed.fallen_power is not None else None
        if dead and self._screen.controls.why_dead_card_is_refused(dead.view.uid):
            return Cursor.FORBIDDEN
        if placed and placed.view.uid in self._screen.controls.clickable:
            decision = self._screen.controls.view.decision
            if decision and decision.kind is DecisionKind.LOOK:
                return Cursor.LOOK
            return Cursor.TARGET if choice and choice.aimed and not choice.in_tray else Cursor.POINT
        if placed and choice and not self._screen.controls.waiting:
            uid = placed.view.uid
            # the card whose effect it is, is where its arrow starts
            if choice.aimed and not choice.in_tray and uid == choice.source:
                return Cursor.TARGET
            # what is dimmed can't be used for what is being decided
            if dims(self._screen.controls, uid, highlights(self._screen.controls).get(uid)):
                return Cursor.FORBIDDEN
        if placed and not self._screen.graveyards and moves.takes_click(placed.view.uid):
            return Cursor.POINT
        if placed and placed.view.card:
            return Cursor.INSPECT
        return Cursor.DEFAULT

    def card_at(self, position: tuple[int, int] | None) -> PlacedCard | None:
        if position is None:
            return None
        placed = (self._screen.graveyards or self._screen.board).card_at(position, self._screen.hovered)
        if self._screen.graveyards:
            return placed
        revealed = self._screen.revealed_card()
        if revealed and revealed.contains(position):
            return revealed
        # where the broken safeguard lay, it is no longer
        return None if revealed and placed and placed.view.uid == revealed.view.uid else placed

    def opens_a_tray(self, position: tuple[int, int]) -> bool:
        """Whether a click there shows cards: a graveyard, or the deck again while it is being searched."""
        choice = self._screen.controls.choice
        searching = bool(choice and choice.search)
        deck = layout.OWN_ZONES[Zone.DECK]
        return self._screen.board.is_graveyard(position) or (searching and deck.collidepoint(position))


def _area_at(position: tuple[int, int]) -> Area | None:
    for area, zone in ZONE_OF.items():
        if layout.OWN_ZONES[zone].collidepoint(position):
            return area
    theirs = (layout.OPPONENT_ZONES[zone] for zone in (Zone.MANA, Zone.BATTLE, Zone.SAFEGUARDS))
    return Area.THEIRS if any(rect.collidepoint(position) for rect in theirs) else None
