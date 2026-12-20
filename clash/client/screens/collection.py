from collections.abc import Callable

import pygame
from pygame_gui import UI_DROP_DOWN_MENU_CHANGED
from pygame_gui.elements import UIDropDownMenu

from clash.cards import CardType, Element, load_cards
from clash.cards.decks import DECK_SIZE, MAX_COPIES, MAX_NAME_LENGTH, InvalidDeck, validate_deck_name
from clash.client.card_filter import COMPARISONS, CardFilter
from clash.client.drawing import card_image, draw_panel, draw_text
from clash.client.look import ELEMENT_COLORS, GOLD, GREEN, MUTED_TEXT, TEXT
from clash.client.row_list import Row, RowList
from clash.client.screens.base import Screen
from clash.client.widgets import CardPreview, add_button, add_label, style
from clash.protocol import messages as m

ANY = "Any"
IN_DECK = "In the deck"
NOT_IN_DECK = "Not in the deck"

COLUMNS, ROWS = 5, 3
CARDS_PER_PAGE = COLUMNS * ROWS
CARD_SIZE = 142, 199
GRID = pygame.Rect(360, 176, COLUMNS * 160 - 16, ROWS * 209 - 10)

DECKS_PANEL = pygame.Rect(1164, 96, 396, 276)
CONTENTS_PANEL = pygame.Rect(1164, 388, 396, 472)


class CollectionScreen(Screen):
    """Shows all cards and edits decks. Changes to a deck are kept here until they are saved."""

    def __init__(self, app):
        super().__init__(app)
        self._cards = load_cards()
        self._deck_id: int | None = None
        # the selected deck with the changes that are not saved yet
        self._deck: dict[int, int] = {}
        self._page = 0

        add_label(self.ui, (40, 24, 310, 56), "Collection", "title")
        self._hint = add_label(self.ui, (360, 34, 960, 40), "", "muted")
        add_button(self.ui, (1364, 30, 196, 48), "Back to lobby", self.go_back)
        self._preview = CardPreview(self.ui, (40, 96, 300, 764))

        self._add_filters()
        self._previous_button = add_button(self.ui, (360, 812, 130, 48), "Previous", lambda: self._turn_page(-1))
        self._page_label = add_label(self.ui, (660, 812, 200, 48), "", "muted")
        self._next_button = add_button(self.ui, (1014, 812, 130, 48), "Next", lambda: self._turn_page(1))

        self.deck_list = RowList(pygame.Rect(1180, 144, 364, 160), 32)
        add_button(self.ui, (1180, 316, 176, 42), "Create deck", self.create_deck)
        self._delete_button = add_button(self.ui, (1368, 316, 176, 42), "Delete deck", self.delete_deck)
        self.contents = RowList(pygame.Rect(1180, 456, 364, 334), 30)
        self._save_button = add_button(self.ui, (1180, 802, 176, 42), "Save", self.save, "primary")
        self._undo_button = add_button(self.ui, (1368, 802, 176, 42), "Undo changes", self.undo)

        self._preview.show(self._cards[1])
        self._apply_filters()
        self._select_deck(app.decks[0].id if app.decks else None)

    # filters and pages

    def _add_filters(self) -> None:
        creatures = [card for card in self._cards.values() if card.power]
        costs = sorted({card.cost for card in self._cards.values()})
        powers = sorted({card.power for card in creatures})
        comparisons = list(COMPARISONS)
        self.type_menu = self._add_menu(360, 122, "Type", [ANY, *(kind.capitalize() for kind in CardType)])
        self.element_menu = self._add_menu(492, 106, "Element", [ANY, *Element])
        self.cost_comparison_menu = self._add_menu(608, 70, "Cost", comparisons)
        self.cost_menu = self._add_menu(680, 82, "", [ANY, *map(str, costs)])
        self.power_comparison_menu = self._add_menu(772, 70, "Power", comparisons)
        self.power_menu = self._add_menu(844, 96, "", [ANY, *map(str, powers)])
        self.deck_menu = self._add_menu(950, 194, "Deck", [ANY, IN_DECK, NOT_IN_DECK])

    def _add_menu(self, left: int, width: int, label: str, options: list[str]) -> UIDropDownMenu:
        if label:
            add_label(self.ui, (left, 90, width, 26), label, "muted")
        options = [str(option) for option in options]
        return UIDropDownMenu(options, options[0], pygame.Rect(left, 118, width, 40), self.ui)

    def _apply_filters(self) -> None:
        def chosen(menu: UIDropDownMenu) -> str | None:
            text = menu.selected_option[0]
            return None if text == ANY else text

        kind, element = chosen(self.type_menu), chosen(self.element_menu)
        cost, power = chosen(self.cost_menu), chosen(self.power_menu)
        self._filter = CardFilter(
            type=CardType(kind.lower()) if kind else None,
            element=Element(element) if element else None,
            cost=int(cost) if cost else None,
            cost_comparison=chosen(self.cost_comparison_menu),
            power=int(power) if power else None,
            power_comparison=chosen(self.power_comparison_menu),
        )
        self._page = 0
        self._find_shown_cards()

    def _find_shown_cards(self) -> None:
        """Also needed whenever the deck changes, because one of the filters depends on it."""
        deck_filter = self.deck_menu.selected_option[0]
        self._shown_cards = [
            card
            for card in self._cards.values()
            if self._filter.matches(card)
            and (deck_filter == ANY or (card.id in self._deck) == (deck_filter == IN_DECK))
        ]
        self._turn_page(0)

    def _turn_page(self, pages: int) -> None:
        last_page = max(0, (len(self._shown_cards) - 1) // CARDS_PER_PAGE)
        self._page = max(0, min(self._page + pages, last_page))
        self._page_label.set_text(f"Page {self._page + 1} of {last_page + 1}")
        _enable(self._previous_button, self._page > 0)
        _enable(self._next_button, self._page < last_page)

    def card_rects(self) -> dict[int, pygame.Rect]:
        """Where the cards of the current page are, by card id."""
        page = self._shown_cards[self._page * CARDS_PER_PAGE :][:CARDS_PER_PAGE]
        return {
            card.id: pygame.Rect(
                GRID.left + index % COLUMNS * (CARD_SIZE[0] + 18),
                GRID.top + index // COLUMNS * (CARD_SIZE[1] + 10),
                *CARD_SIZE,
            )
            for index, card in enumerate(page)
        }

    def _card_at(self, position: tuple[int, int]) -> int | None:
        return next((card_id for card_id, rect in self.card_rects().items() if rect.collidepoint(position)), None)

    # the selected deck

    def _saved_deck(self) -> dict[int, int]:
        return next((deck.cards for deck in self.app.decks if deck.id == self._deck_id), {})

    def _has_changes(self) -> bool:
        return self._deck != self._saved_deck()

    def _select_deck(self, deck_id: int | None) -> None:
        self._deck_id = deck_id
        self._deck = dict(self._saved_deck())
        self._show_decks()
        if deck_id is not None:
            self.deck_list.show(deck_id)
        self._show_hint()

    def _show_decks(self) -> None:
        """After anything about the decks has changed."""
        self._find_shown_cards()
        rows = []
        for deck in self.app.decks:
            changed = deck.id == self._deck_id and self._has_changes()
            size = sum((self._deck if deck.id == self._deck_id else deck.cards).values())
            color = GREEN if size == DECK_SIZE else MUTED_TEXT
            rows.append(Row(deck.id, f"{deck.name} *" if changed else deck.name, f"{size}/{DECK_SIZE}", color))
        self.deck_list.set_rows(rows)
        self.deck_list.selected = self._deck_id

        cards = sorted((self._cards[card_id] for card_id in self._deck), key=lambda card: (card.cost, card.name))
        self.contents.set_rows(
            [
                Row(
                    card.id, f"{card.cost}   {card.name}", f"x{self._deck[card.id]}", GOLD, ELEMENT_COLORS[card.element]
                )
                for card in cards
            ]
        )
        _enable(self._delete_button, self._deck_id is not None)
        _enable(self._save_button, self._has_changes())
        _enable(self._undo_button, self._has_changes())

    def _show_hint(self, problem: str = "") -> None:
        if problem:
            text = problem
        elif self._deck_id is None:
            text = "Create a deck to put cards into it."
        else:
            text = "Left click: add a copy to the deck.   Right click: remove a copy."
        self._hint.change_object_id(style("bad" if problem else "muted"))
        self._hint.set_text(text)

    def _add_card(self, card_id: int) -> None:
        copies = self._deck.get(card_id, 0)
        if self._deck_id is None:
            self._show_hint("Create a deck first.")
        elif copies == MAX_COPIES:
            self._show_hint(f"A deck can have at most {MAX_COPIES} copies of {self._cards[card_id].name}.")
        elif sum(self._deck.values()) == DECK_SIZE:
            self._show_hint(f"The deck is complete: it has {DECK_SIZE} cards.")
        else:
            self._deck[card_id] = copies + 1
            self._show_decks()
            self.contents.show(card_id)
            self._show_hint()

    def _remove_card(self, card_id: int) -> None:
        if card_id not in self._deck:
            return
        self._deck[card_id] -= 1
        if not self._deck[card_id]:
            del self._deck[card_id]
        self._show_decks()
        self._show_hint()

    def save(self) -> None:
        self.app.send(m.SaveDeck(self._deck_id, dict(self._deck)))

    def undo(self) -> None:
        self._select_deck(self._deck_id)

    def create_deck(self) -> None:
        self._after_saving(lambda: self._ask_for_name("Enter a name for the new deck."))

    def _ask_for_name(self, text: str) -> None:
        self.app.prompt("Create a deck", text, "Create", MAX_NAME_LENGTH, self._create_named_deck)

    def _create_named_deck(self, name: str) -> None:
        try:
            validate_deck_name(name)
        except InvalidDeck as problem:
            self._ask_for_name(str(problem))
        else:
            self.app.send(m.CreateDeck(name))

    def delete_deck(self) -> None:
        deck_id = self._deck_id
        name = next(deck.name for deck in self.app.decks if deck.id == deck_id)
        self.app.ask(
            "Delete deck",
            f'Do you want to delete "{name}"? This can\'t be undone.',
            [("Delete", lambda: self.app.send(m.DeleteDeck(deck_id))), ("Cancel", None)],
        )

    def go_back(self) -> None:
        # imported here because the lobby leads to this screen
        from clash.client.screens.lobby import LobbyScreen

        self._after_saving(lambda: self.app.show(LobbyScreen))

    def _after_saving(self, action: Callable[[], None]) -> None:
        """Before leaving a deck with changes, asks what to do with them."""
        if not self._has_changes():
            action()
            return

        def save_first() -> None:
            self.save()
            action()

        def discard() -> None:
            self.undo()
            action()

        self.app.ask(
            "Unsaved changes",
            "The deck has changes that are not saved.",
            [("Save", save_first), ("Discard", discard), ("Cancel", None)],
        )

    # events

    def handle_event(self, event: pygame.Event) -> None:
        super().handle_event(event)
        if event.type == UI_DROP_DOWN_MENU_CHANGED:
            self._apply_filters()
        elif event.type == pygame.MOUSEBUTTONDOWN:
            self._click(event.pos, event.button)
        elif event.type == pygame.MOUSEWHEEL:
            self._scroll(event.y)

    def _click(self, position: tuple[int, int], button: int) -> None:
        card_id = self._card_at(position) or self.contents.row_at(position)
        deck_id = self.deck_list.row_at(position)
        if card_id and button == pygame.BUTTON_LEFT:
            self._add_card(card_id)
        elif card_id and button == pygame.BUTTON_RIGHT:
            self._remove_card(card_id)
        elif deck_id and deck_id != self._deck_id and button == pygame.BUTTON_LEFT:
            self._after_saving(lambda: self._select_deck(deck_id))

    def _scroll(self, amount: int) -> None:
        position = self.app.pointer()
        if GRID.collidepoint(position):
            self._turn_page(-amount)
        for row_list in (self.deck_list, self.contents):
            if row_list.rect.collidepoint(position):
                row_list.scroll(amount)

    def handle_update(self, update: m.Update) -> None:
        match update:
            case m.DecksChanged(created=created) if created is not None:
                self._select_deck(created)
            case m.DecksChanged(decks=decks):
                if self._deck_id not in [deck.id for deck in decks]:
                    self._select_deck(decks[0].id if decks else None)
                else:
                    self._show_decks()
            case _:
                super().handle_update(update)

    def update(self, seconds: float) -> None:
        if position := self.mouse_position():
            card_id = self._card_at(position) or self.contents.row_at(position)
            if card_id:
                self._preview.show(self._cards[card_id])

    # drawing

    def draw(self, surface: pygame.Surface) -> None:
        position = self.mouse_position() or (-1, -1)
        self._preview.draw(surface)
        self._draw_cards(surface, self._card_at(position))

        draw_panel(surface, DECKS_PANEL)
        draw_text(surface, "Decks", (1180, 121), 22, GOLD, bold=True)
        self.deck_list.draw(surface, self.deck_list.row_at(position))

        draw_panel(surface, CONTENTS_PANEL)
        self._draw_progress(surface)
        self.contents.draw(surface, self.contents.row_at(position))

    def _draw_cards(self, surface: pygame.Surface, hovered: int | None) -> None:
        if not self._shown_cards:
            draw_text(surface, "No card matches the filters.", GRID.center, 20, MUTED_TEXT, anchor="center")
        for card_id, rect in self.card_rects().items():
            copies = self._deck.get(card_id, 0)
            image = card_image(card_id, CARD_SIZE)
            if copies == MAX_COPIES:
                surface.fill("#05070d", rect)
                image.set_alpha(110)
            surface.blit(image, rect)
            image.set_alpha(255)
            if card_id == hovered:
                pygame.draw.rect(surface, GOLD, rect.inflate(6, 6), width=3, border_radius=5)
            if copies:
                _draw_copies(surface, rect, copies)

    def _draw_progress(self, surface: pygame.Surface) -> None:
        name = next((deck.name for deck in self.app.decks if deck.id == self._deck_id), "No deck selected")
        size = sum(self._deck.values())
        color = GREEN if size == DECK_SIZE else TEXT
        draw_text(surface, name, (1180, 413), 22, GOLD, bold=True)
        draw_text(surface, f"{size}/{DECK_SIZE}", (1544, 413), 20, color, bold=True, anchor="midright")
        bar = pygame.Rect(1180, 436, 364, 8)
        pygame.draw.rect(surface, "#0c1220", bar, border_radius=4)
        if size:
            pygame.draw.rect(surface, color, (*bar.topleft, bar.width * size // DECK_SIZE, 8), border_radius=4)


def _draw_copies(surface: pygame.Surface, card: pygame.Rect, copies: int) -> None:
    """Cuts off the top right corner of the card. A circle would look like the cost on the left."""
    size = 58
    corner = [(card.right - size, card.top), (card.right, card.top), (card.right, card.top + size)]
    pygame.draw.polygon(surface, GOLD, corner)
    pygame.draw.line(surface, "#141c2e", corner[0], corner[2], width=3)
    draw_text(surface, f"x{copies}", (card.right - 18, card.top + 16), 19, "#141c2e", bold=True, anchor="center")


def _enable(button, enabled: bool) -> None:
    if enabled:
        button.enable()
    else:
        button.disable()
