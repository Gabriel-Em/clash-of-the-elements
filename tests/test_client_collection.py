import pygame
import pytest
from table import ANY_DECK, CARDS
from window import Window

from clash.cards import CardType, Element
from clash.client.card_filter import CardFilter
from clash.client.row_list import Row, RowList
from clash.client.screens.collection import CollectionScreen
from clash.client.screens.lobby import LobbyScreen
from clash.protocol import messages as m

PROFILE = m.Profile("alice", "Alice", "alice@example.com", 0, 0)
BARAQ, CATACLYSM, CYCLONIUS = 1, 2, 3
SMALL, FULL = m.DeckInfo(5, "Small", {BARAQ: 1, CYCLONIUS: 3}), m.DeckInfo(6, "Full", ANY_DECK)


# filters


def names(**filters):
    return [card.name for card in CARDS.values() if CardFilter(**filters).matches(card)]


CHEAP_CIRCUIT = ["Ember Node", "Pulse Skimmer", "Moss-Core Drone", "Thimble-Gale Moth", "Ossuary Wisp"]


def test_no_filter_shows_every_card():
    assert len(names()) == 100


def test_filter_by_type_and_element():
    assert names(type=CardType.SPELL) == [
        "Cataclysm", "Decadence of Life", "Black Plague", "Elemental Burn", "Tsunami",
        "Flare Trap", "Meltdown Barrage", "Breach Ignition", "Deep Scan", "Spiral Surge",
        "Updraft Snatch", "Trade-Wind Toll", "Grave Snare", "Soul Reclamation",
        "Overdrive Pulse", "Cryo-Veil", "Crosswind Snare", "Belfry Squall", "Leyline Surge", "Terra Reclamation",
        "Grave Dredge", "Archive Uplink", "Overgrowth Call", "Tectonic Verdict", "Hollow Whisper",
    ]
    air = [
        "Baraq", "Cataclysm", "Cyclonius", "Flux", "Volta", "Galewing Drake", "Updraft Snatch", "Trade-Wind Toll",
        "Thistledown Swarm", "Crosswind Snare", "Belfry Squall", "Spindle-Wind Duelist", "Twin-Gale Binder",
        "Iron-Vane Weathercock", "Clothesline Phantom", "Diving-Bell Ray",
        "Thimble-Gale Moth", "Brass-Chime Starling", "Gale-Spur Artificer", "Stormwake Albatross",
    ]
    assert names(element=Element.AIR) == air
    air_spells = ["Cataclysm", "Updraft Snatch", "Trade-Wind Toll", "Crosswind Snare", "Belfry Squall"]
    assert names(type=CardType.SPELL, element=Element.AIR) == air_spells


def test_filter_by_cost():
    cheapest = ["Jollish", "Spark Skitterer", "Bastion Cub", "Thistledown Swarm", "Crypt Gnat"]
    cheapest += CHEAP_CIRCUIT
    assert names(cost=1) == cheapest
    assert names(cost=1, cost_comparison="<=") == cheapest
    dearest = ["Baraq", "Siorvys, Forest Aegis", "Rockoz", "Eliondrox", "Leviathan Nexus", "Pelagic Arbiter"]
    dearest += ["Ignis Core Sovereign", "Apex Vault Titan", "Stormwake Albatross", "Abyssal Necrolord"]
    assert names(cost=7, cost_comparison=">=") == dearest
    assert names(cost=8) == ["Leviathan Nexus", "Apex Vault Titan", "Stormwake Albatross", "Abyssal Necrolord"]
    assert names(cost=10) == []


def test_filter_by_power_hides_spells():
    assert names(power=500) == ["Ejzif"]
    weakest = ["Volta", "Araneidae", "Ejzif", "Jollish", "Crypt Gnat", *CHEAP_CIRCUIT]
    assert names(power=1000, power_comparison="<=") == weakest
    assert names(power=7000, power_comparison=">=") == ["Jugguro, The Protector", "Eliondrox", "Apex Vault Titan"]
    assert len(names(power=500, power_comparison=">=")) == 75


# lists


def row_list(count):
    rows = RowList(pygame.Rect(100, 100, 200, 100), 20)
    rows.set_rows([Row(key, f"row {key}") for key in range(1, count + 1)])
    return rows


def test_rows_are_found_by_position():
    rows = row_list(3)

    assert [rows.row_at((150, y)) for y in (99, 100, 119, 120, 159, 160)] == [None, 1, 1, 2, 3, None]
    assert rows.row_at((99, 110)) is None
    assert row_list(0).row_at((150, 110)) is None


def test_list_scrolls_only_as_far_as_its_rows_go():
    rows = row_list(8)

    rows.scroll(5)
    assert rows.row_at((150, 100)) == 1
    rows.scroll(-1)
    assert rows.row_at((150, 100)) == 2
    rows.scroll(-50)
    assert (rows.row_at((150, 100)), rows.row_at((150, 199))) == (4, 8)

    rows.set_rows([Row(1, "only one")])
    assert rows.row_at((150, 100)) == 1


def test_list_scrolls_to_a_row():
    rows = row_list(10)

    rows.show(9)
    assert rows.row_at((150, 199)) == 9
    rows.show(7)
    assert rows.row_at((150, 199)) == 9
    rows.show(2)
    assert rows.row_at((150, 100)) == 2


# the screen


def open_collection(*decks):
    window = Window()
    window.connect()
    window.receive(m.LoggedIn(PROFILE, decks, None))
    window.click("Collection")
    assert isinstance(window.app.screen, CollectionScreen)
    return window


@pytest.fixture
def window():
    return open_collection(SMALL, FULL)


def add(window, *card_ids):
    for card_id in card_ids:
        window.click_at(window.app.screen.card_rects()[card_id].center)


def remove(window, *card_ids):
    for card_id in card_ids:
        window.click_at(window.app.screen.contents.rect_of(card_id).center, pygame.BUTTON_RIGHT)


def select(window, deck):
    window.click_at(window.app.screen.deck_list.rect_of(deck.id).center)


def save(window):
    """Returns what was sent, or None if the Save button can't be pressed."""
    before = len(window.sent)
    window.click("Save")
    return window.sent[-1] if len(window.sent) > before else None


def test_cards_are_added_and_removed_with_a_click(window):
    add(window, BARAQ, CATACLYSM)
    remove(window, CYCLONIUS)
    assert window.sent == []

    assert save(window) == m.SaveDeck(SMALL.id, {BARAQ: 2, CATACLYSM: 1, CYCLONIUS: 2})


def test_copies_are_also_added_from_the_deck_list(window):
    row = window.app.screen.contents.rect_of(BARAQ).center
    window.click_at(row)
    window.click_at(row)
    window.click_at(row, pygame.BUTTON_RIGHT)
    assert save(window).cards == {BARAQ: 2, CYCLONIUS: 3}

    for _ in range(3):
        window.click_at(row)

    assert window.shows("at most 4 copies of Baraq")
    assert save(window).cards == {BARAQ: 4, CYCLONIUS: 3}


def test_copies_are_also_removed_from_the_cards(window):
    cards = window.app.screen.card_rects()
    window.click_at(cards[CYCLONIUS].center, pygame.BUTTON_RIGHT)
    window.click_at(cards[CATACLYSM].center, pygame.BUTTON_RIGHT)

    assert save(window).cards == {BARAQ: 1, CYCLONIUS: 2}


def test_mouse_buttons_are_explained(window):
    assert window.shows("Left click: add a copy")
    assert window.shows("Right click: remove a copy")


def test_removing_the_last_copy_removes_the_card(window):
    remove(window, BARAQ)

    assert save(window) == m.SaveDeck(SMALL.id, {CYCLONIUS: 3})


def test_fifth_copy_is_not_added(window):
    add(window, CYCLONIUS, CYCLONIUS)

    assert window.shows("at most 4 copies of Cyclonius")
    assert save(window).cards == {BARAQ: 1, CYCLONIUS: 4}


def test_forty_first_card_is_not_added(window):
    select(window, FULL)
    window.click("Next")
    add(window, 20)

    assert window.shows("The deck is complete")
    assert save(window) is None


def test_only_changed_decks_can_be_saved(window):
    assert save(window) is None
    add(window, BARAQ)
    remove(window, BARAQ)
    assert save(window) is None
    add(window, BARAQ)
    assert save(window)

    window.receive(m.DecksChanged((m.DeckInfo(5, "Small", {BARAQ: 2, CYCLONIUS: 3}), FULL)))

    assert save(window) is None


def test_changes_are_kept_when_the_server_refuses_them(window):
    add(window, BARAQ)
    window.click("Save")
    window.receive(m.Rejected("SaveDeck", "Something is wrong."))
    window.press(pygame.K_RETURN)

    assert save(window) == m.SaveDeck(SMALL.id, {BARAQ: 2, CYCLONIUS: 3})


def test_undoing_changes(window):
    add(window, BARAQ, CATACLYSM)

    window.click("Undo changes")

    assert save(window) is None
    add(window, CATACLYSM)
    assert save(window).cards == {BARAQ: 1, CYCLONIUS: 3, CATACLYSM: 1}


def test_selecting_another_deck(window):
    select(window, FULL)
    remove(window, BARAQ)

    assert save(window) == m.SaveDeck(FULL.id, ANY_DECK | {BARAQ: 3})


@pytest.mark.parametrize(
    ("answer", "sent", "next_deck"),
    [
        ("Save", [m.SaveDeck(SMALL.id, {BARAQ: 2, CYCLONIUS: 3})], FULL.id),
        ("Discard", [], FULL.id),
        ("Cancel", [], SMALL.id),
    ],
)
def test_leaving_a_deck_with_changes_asks_what_to_do(window, answer, sent, next_deck):
    add(window, BARAQ)
    select(window, FULL)
    assert window.shows("The deck has changes that are not saved.")

    window.click(answer)

    assert window.sent == sent
    assert window.app.screen.deck_list.selected == next_deck
    if answer == "Cancel":
        assert save(window).cards == {BARAQ: 2, CYCLONIUS: 3}


def test_going_back_to_the_lobby(window):
    add(window, BARAQ)
    window.click("Back to lobby")
    window.press(pygame.K_ESCAPE)
    assert isinstance(window.app.screen, CollectionScreen)
    window.click("Undo changes")

    window.click("Back to lobby")

    assert isinstance(window.app.screen, LobbyScreen)


# creating and deleting


def test_creating_the_first_deck():
    window = open_collection()
    assert window.shows("Create a deck to put cards into it.")
    add(window, BARAQ)
    assert window.shows("Create a deck first.")

    window.click("Create deck")
    window.type("My deck")
    window.press(pygame.K_RETURN)
    assert window.sent == [m.CreateDeck("My deck")]
    window.receive(m.DecksChanged((m.DeckInfo(9, "My deck", {}),), created=9))
    add(window, BARAQ)

    assert save(window) == m.SaveDeck(9, {BARAQ: 1})


def test_new_deck_is_selected(window):
    window.receive(m.DecksChanged((SMALL, FULL, m.DeckInfo(9, "New", {})), created=9))
    add(window, BARAQ)

    assert save(window) == m.SaveDeck(9, {BARAQ: 1})


def test_invalid_deck_name_is_asked_for_again(window):
    window.click("Create deck")
    window.press(pygame.K_RETURN)
    assert window.shows("between 1 and 15 characters")
    window.type("no_underscore")
    window.press(pygame.K_RETURN)
    assert window.shows("letters, digits and spaces")
    assert window.sent == []

    window.type("Fine")
    window.click("Create")

    assert window.sent == [m.CreateDeck("Fine")]


def test_creating_a_deck_can_be_cancelled(window):
    window.click("Create deck")
    window.type("Never mind")
    window.press(pygame.K_ESCAPE)

    assert window.sent == []
    assert not window.app.dialog


def test_discarded_changes_stay_discarded_when_creating_is_cancelled(window):
    add(window, BARAQ)
    window.click("Create deck")
    window.click("Discard")
    window.press(pygame.K_ESCAPE)

    assert save(window) is None


def test_deleting_a_deck_asks_first(window):
    window.click("Delete deck")
    assert window.shows('Do you want to delete "Small"?')
    window.press(pygame.K_ESCAPE)
    assert window.sent == []

    window.click("Delete deck")
    window.click("Delete")

    assert window.sent == [m.DeleteDeck(SMALL.id)]


def test_deleted_deck_can_not_be_edited_any_more(window):
    # with changes that were never saved
    add(window, BARAQ)
    window.click("Delete deck")
    window.click("Delete")
    window.receive(m.DecksChanged((FULL,)))
    assert window.app.screen.deck_list.selected == FULL.id
    assert save(window) is None

    window.click("Delete deck")
    window.click("Delete")
    window.receive(m.DecksChanged(()))
    sent = len(window.sent)
    add(window, BARAQ)
    for button in ("Save", "Undo changes", "Delete deck"):
        window.click(button)

    assert window.shows("Create a deck first.")
    assert len(window.sent) == sent
    assert not window.app.dialog


# browsing


def test_pages(window):
    assert window.shows("Page 1 of 7")
    assert list(window.app.screen.card_rects()) == list(range(1, 16))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(16, 31))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(31, 46))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(46, 61))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(61, 76))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(76, 91))
    window.click("Next")
    assert list(window.app.screen.card_rects()) == list(range(91, 101))
    window.click("Next")
    assert window.shows("Page 7 of 7")
    window.click("Previous")
    assert window.shows("Page 6 of 7")


def test_mouse_wheel_turns_pages_only_over_the_cards(window):
    window.scroll(window.app.screen.card_rects()[8].center, -1)
    assert window.shows("Page 2 of 7")
    window.scroll(window.app.screen.contents.rect.center, 1)
    assert window.shows("Page 2 of 7")
    window.scroll(window.app.screen.card_rects()[20].center, 1)
    assert window.shows("Page 1 of 7")


def test_filters_work_together_and_go_back_to_the_first_page(window):
    screen = window.app.screen
    window.click("Next")
    window.choose(screen.type_menu, "Creature")
    assert window.shows("Page 1 of 5")
    window.choose(screen.element_menu, "Fire")
    assert list(screen.card_rects()) == [17, 18, 19, 20, 21, 27, 31, 32, 56, 57, 58, 81, 82, 83, 84]
    assert window.shows("Page 1 of 1")
    window.choose(screen.cost_menu, "2")
    assert list(screen.card_rects()) == [19, 20, 56]
    window.choose(screen.cost_comparison_menu, ">=")
    assert list(screen.card_rects()) == [17, 18, 19, 20, 21, 31, 32, 56, 57, 58, 82, 83, 84]
    window.choose(screen.power_comparison_menu, "<=")
    window.choose(screen.power_menu, "3000")
    assert list(screen.card_rects()) == [19, 20, 21, 56, 82, 83]
    window.choose(screen.cost_menu, "9")
    assert list(screen.card_rects()) == []
    window.click_at((700, 400))

    assert window.sent == []


def test_clicking_an_open_menu_does_not_add_the_card_behind_it(window):
    screen = window.app.screen
    window.click_at(screen.element_menu.rect.center)
    entries = screen.element_menu.menu_states["expanded"].options_selection_list.item_list
    water = next(item["button_element"] for item in entries if item["text"] == "Water")
    assert screen._card_at(water.rect.center) == CATACLYSM

    window.click_at(water.rect.center)

    assert list(screen.card_rects()) == [22, 23, 24, 25, 26, 33, 34, 35, 36, 47, 48, 59, 71, 72, 73]
    assert save(window) is None


def test_clicks_do_not_go_through_a_dialog(window):
    window.click("Create deck")
    add(window, BARAQ, 8)
    window.press(pygame.K_ESCAPE)

    assert save(window) is None


def test_card_under_the_mouse_is_shown_large(window):
    screen = window.app.screen
    pygame.mouse.set_pos(screen.card_rects()[4].center)
    window.frames()
    # as printed on the card: the keyword, without its marks or its explanation
    assert window.shows("Rebound")
    assert not window.shows("*")
    assert not window.shows("After this creature attacks")

    pygame.mouse.set_pos(screen.contents.rect_of(CYCLONIUS).center)
    window.frames()

    assert window.shows("Cost: 3   Power: 2500")
    assert window.shows("Race: Elemental")


def test_middle_click_does_not_change_the_deck(window):
    window.click_at(window.app.screen.card_rects()[BARAQ].center, pygame.BUTTON_MIDDLE)

    assert save(window) is None


def test_showing_only_the_cards_in_the_deck(window):
    screen = window.app.screen
    window.choose(screen.deck_menu, "In the deck")
    assert list(screen.card_rects()) == [BARAQ, CYCLONIUS]

    remove(window, BARAQ)
    assert list(screen.card_rects()) == [CYCLONIUS]
    select(window, FULL)
    window.click("Discard")
    assert list(screen.card_rects()) == list(range(1, 11))
    window.choose(screen.type_menu, "Spell")
    assert list(screen.card_rects()) == [CATACLYSM, 6]
    window.choose(screen.deck_menu, "Any")
    # the first page of 15 of the 25 spells
    assert list(screen.card_rects()) == [2, 6, 12, 16, 26, 28, 29, 30, 34, 35, 41, 42, 44, 45, 46]


def test_showing_only_the_cards_that_are_not_in_the_deck(window):
    screen = window.app.screen
    window.choose(screen.deck_menu, "Not in the deck")
    assert list(screen.card_rects())[:3] == [2, 4, 5]
    assert len(screen._shown_cards) == 98

    add(window, CATACLYSM)
    assert list(screen.card_rects())[:3] == [4, 5, 6]
    remove(window, CATACLYSM)
    assert list(screen.card_rects())[:3] == [2, 4, 5]


def test_page_stays_the_same_while_the_deck_filter_follows_the_deck(window):
    screen = window.app.screen
    window.choose(screen.deck_menu, "Not in the deck")
    window.click("Next")

    add(window, 20)

    assert window.shows("Page 2 of 7")


def test_undoing_updates_the_deck_filter(window):
    screen = window.app.screen
    window.choose(screen.deck_menu, "In the deck")
    remove(window, BARAQ)
    window.click("Undo changes")

    assert list(screen.card_rects()) == [BARAQ, CYCLONIUS]


def test_long_deck_contents_can_be_scrolled():
    deck = {card_id: 1 for card_id in range(1, 27)}
    window = open_collection(m.DeckInfo(5, "Everything", deck))
    contents = window.app.screen.contents
    # sorted by cost: Jollish first, Eliondrox last
    assert contents.row_at((contents.rect.centerx, contents.rect.top + 5)) == 23

    window.scroll(contents.rect.center, -50)
    remove(window, 17)

    assert save(window).cards == {card_id: 1 for card_id in range(1, 27) if card_id != 17}
