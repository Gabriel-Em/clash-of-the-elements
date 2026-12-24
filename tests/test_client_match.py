import itertools

import pygame
import pytest
from table import ANY_DECK, BY_NAME, CARDS, ME, OPPONENT, Table, engaged, sick
from window import NoScreen, Window

from clash.cards import Ability, Element, Zone
from clash.client import board, layout, match_overlays, match_panels, skin, style
from clash.client import board as board_module
from clash.client.animation import REVEAL_TIME, Glide, Return
from clash.client.board import (
    ATTACKER,
    DEFENDED,
    GRANTED,
    SELECTED,
    TARGET,
    Board,
    dims,
    glowing_zones,
    highlights,
    zone_lights,
)
from clash.client.card_faces import Face
from clash.client.cursors import Cursor
from clash.client.hidden_notices import HiddenNotices, Notice
from clash.client.layout import OPPONENT_PLATE, OPPONENT_ZONES, OWN_PLATE, OWN_ZONES, SCREEN, spread
from clash.client.match_controls import MatchControls
from clash.client.match_events import apply_event
from clash.client.match_moves import Area
from clash.client.match_panels import AURA_ICON, AVATARS, Aura, MatchChat, Plate, avatars_for, mana_by_element
from clash.client.painter import Painter
from clash.client.preferences import Preferences, SafeguardAsking
from clash.client.screens import match as match_screen
from clash.client.screens.match import MatchScreen, _describe_state
from clash.client.style import Typeface
from clash.protocol import messages as m
from clash.rules import CardState, DecisionKind, LookedAt, Phase, view_for
from clash.rules.match import Modifier

PROFILE = m.Profile("alice", "Alice", "alice@example.com", 0, 0)
AREA = pygame.Rect(100, 50, 400, 100)


class MatchWindow(Window):
    def __init__(self, table, player=ME, auto_advance=False):
        super().__init__(auto_advance=auto_advance)
        self.table, self.player = table, player
        # straight into the match: logging in and the lobby have tests of their own
        self.app.connected = True
        self.app.profile, self.app.decks = PROFILE, (m.DeckInfo(1, "Deck", ANY_DECK),)
        # as the server does, the cards that the player owns
        deck = tuple(sorted({instance.card.id for zone in table.match.zones[player].values() for instance in zone}))
        self.receive(m.MatchState("Bobby", view_for(table.match, player), (), None, "match_arena_1", deck))
        assert isinstance(self.app.screen, MatchScreen)

    @property
    def screen(self):
        return self.app.screen

    def click_card(self, *uids, button=pygame.BUTTON_LEFT):
        for uid in uids:
            self.click_at(self.card_position(uid), button)

    def match_changed(self):
        self.receive(m.MatchUpdate((), view_for(self.table.match, self.player)))

    def drop_card(self, uid, zone):
        self.drag(self.card_position(uid), OWN_ZONES[zone].center)

    def hover(self, position):
        pygame.mouse.set_pos(position)
        self.frames()


def selected(window):
    return window.screen.controls.selected


# where the cards lie


def test_few_cards_lie_next_to_each_other():
    rects = spread(AREA, [(80, 100)] * 3, 10, centered=False)

    assert [rect.left for rect in rects] == [100, 190, 280]
    assert all(rect.centery == AREA.centery for rect in rects)


def test_cards_can_be_centered():
    rects = spread(AREA, [(80, 100)] * 3, 10, centered=True)

    assert rects[0].left - AREA.left == AREA.right - rects[-1].right


@pytest.mark.parametrize("count", [1, 2, 5, 12, 40])
@pytest.mark.parametrize("centered", [False, True])
def test_all_cards_stay_inside_and_every_one_can_be_reached(count, centered):
    sizes = [(80, 100) if index % 3 else (100, 80) for index in range(count)]

    rects = spread(AREA, sizes, 10, centered)

    assert len(rects) == count
    assert all(AREA.left <= rect.left and rect.right <= AREA.right for rect in rects)
    assert all(left.left < right.left for left, right in zip(rects, rects[1:]))
    assert [rect.size for rect in rects] == sizes


def test_nothing_to_spread():
    assert spread(AREA, [], 10, centered=True) == []


def test_zones_do_not_overlap_and_lie_in_the_right_order():
    zones = list(OPPONENT_ZONES.values()) + list(OWN_ZONES.values())

    assert all(not a.colliderect(b) for i, a in enumerate(zones) for b in zones[i + 1 :])
    middle_to_edge = [Zone.BATTLE, Zone.SAFEGUARDS, Zone.MANA]
    assert [zone for zone in sorted(middle_to_edge, key=lambda z: OWN_ZONES[z].top)] == middle_to_edge
    assert [zone for zone in sorted(middle_to_edge, key=lambda z: -OPPONENT_ZONES[z].top)] == middle_to_edge
    assert OWN_ZONES[Zone.HAND].top > OWN_ZONES[Zone.MANA].top


def test_every_card_lies_in_its_zone():
    table = Table(
        mine={"hand": ["Flux"] * 12, "battle": [engaged("Zrul"), "Baraq"] * 8, "mana": [engaged("June"), "June"] * 12},
        theirs={"hand": ["Flux"] * 3, "battle": ["Hulor"], "mana": ["June"], "graveyard": ["Volta", "Ejzif"]},
    )
    board = Board(view_for(table.match, ME))

    for player, zones in ((ME, OWN_ZONES), (OPPONENT, OPPONENT_ZONES)):
        for zone in (Zone.BATTLE, Zone.MANA, Zone.SAFEGUARDS, Zone.HAND):
            uids = {card.uid for card in table.match.zones[player][zone]}
            placed = [card for card in board.cards if card.view.uid in uids]
            # the opponent's hand is only a number
            assert len(placed) == (0 if (player, zone) == (OPPONENT, Zone.HAND) else len(uids))
            for card in placed:
                if zone is Zone.HAND:
                    # a fan, of which the screen shows the top
                    assert zones[zone].left <= card.rect.left and card.rect.right <= zones[zone].right
                    assert card.rect.top >= zones[zone].top and card.rect.clip(SCREEN).height > 60
                else:
                    assert zones[zone].contains(card.rect), (player, zone)


def test_engaged_cards_lie_sideways():
    table = Table(mine={"battle": ["Zrul", engaged("Baraq")], "mana": [engaged("June")]})
    rects = {placed.view.uid: placed.rect for placed in Board(view_for(table.match, ME)).cards}

    assert rects[table.mine("Zrul")].height > rects[table.mine("Zrul")].width
    for name in ("Baraq", "June"):
        assert rects[table.mine(name)].width > rects[table.mine(name)].height


def test_safeguards_keep_their_places():
    table = Table(theirs={"safeguards": ["Flux", "June", "Baraq"]})
    uid = table.safeguards(3)[0]

    def position():
        return next(p.rect for p in Board(view_for(table.match, ME)).cards if p.view.uid == uid)

    before = position()
    del table.match.zones[OPPONENT][Zone.SAFEGUARDS][0]

    assert position() == before


@pytest.mark.parametrize("count", [6, 7, 9, 12, 20, 35])
@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_any_number_of_safeguards_fits_and_each_can_be_clicked(count, player):
    table = Table(mine={"safeguards": ["Flux"] * count})
    safeguards = table.match.zones[ME][Zone.SAFEGUARDS]
    # one that filled a gap comes last in the zone, but still lies at its number
    safeguards.append(safeguards.pop(1))
    board = Board(view_for(table.match, player))
    area = (OWN_ZONES if player == ME else OPPONENT_ZONES)[Zone.SAFEGUARDS]
    uids = {card.uid for card in safeguards}

    placed = sorted((p for p in board.cards if p.view.uid in uids), key=lambda p: p.view.safeguard_number)

    assert len(placed) == count
    assert all(area.contains(card.rect) for card in placed)
    assert all(left.rect.left < right.rect.left for left, right in zip(placed, placed[1:]))
    for card in placed:
        assert board.card_at((card.rect.left + 3, card.rect.centery)).view.uid == card.view.uid


def test_sixth_safeguard_can_be_attacked_with_the_mouse():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux"] * 6})
    window = MatchWindow(table)
    [sixth] = table.safeguards(6)

    window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(sixth))

    assert window.sent == [m.AttackSafeguards(table.mine("Zrul", "battle"), (sixth,))]


def test_raised_card_of_the_hand_stays_under_the_mouse_where_it_has_risen_to():
    table = Table(mine={"hand": ["Flux", "June", "Baraq"]})
    window = MatchWindow(table)
    uid = table.mine("June", "hand")
    position = window.card_position(uid)
    window.hover(position)

    window.hover((position[0], 800))

    assert window.screen._hovered == uid
    window.hover((position[0], 600))
    assert window.screen._hovered != uid


def test_plate_counts_the_mana_of_each_element():
    table = Table(mine={"mana": ["Zrul", engaged("Zrul"), "Flux", "June"]}, theirs={"mana": ["Terrane"]})
    view = view_for(table.match, ME)

    assert mana_by_element(view.own, CARDS) == {
        Element.AIR: 1,
        Element.EARTH: 0,
        Element.ETHER: 0,
        Element.FIRE: 2,
        Element.WATER: 1,
    }
    assert mana_by_element(view.opponent, CARDS)[Element.EARTH] == 1


# measured in the row of the mana: the ring of the portrait ends at 101 of the plate, and the art of the corner begins
# at 309
RING_ENDS, CORNER_BEGINS = 101, 309


def test_mana_of_each_element_is_named_under_the_mouse_and_inside_the_plate():
    plate = Plate(OWN_PLATE)

    assert [element for element, _ in plate.elements] == list(Element)
    for element, area in plate.elements:
        assert plate.tooltip_at(area.center) == f"{element} mana"
        # clear of the corners of the panel and of the portrait
        assert OWN_PLATE.left + RING_ENDS + 6 <= area.left and area.right <= OWN_PLATE.left + CORNER_BEGINS - 8
    places = [area for _, area in plate.elements] + plate.counters
    assert not any(first.colliderect(second) for first, second in itertools.combinations(places, 2))


class DrawingOrder(NoScreen):
    """Keeps where everything was drawn, in the order it was drawn."""

    def __init__(self):
        super().__init__()
        self.drawn = []

    def draw(self, texture, center, size, *arguments):
        self.drawn.append((tuple(round(value) for value in center), tuple(round(value) for value in size)))


def test_deck_lies_like_a_pile_whose_bottom_card_is_in_line_with_the_row():
    table = Table()
    board = Board(view_for(table.match, ME))
    screen = DrawingOrder()
    deck = OWN_ZONES[Zone.DECK]
    size = layout.card_size(layout.BACK_ROW_WIDTH)

    board.draw(Painter(screen), MatchControls(CARDS, board.view, lambda request: None, lambda *question: None), None)

    pile = [center for center, drawn in screen.drawn if drawn == size and deck.collidepoint(center)]
    assert len(pile) > 1
    # in the order they are drawn: the bottom card first, in line with the safeguards beside it
    assert pile[0] == deck.center
    assert all(upper[0] < lower[0] and upper[1] < lower[1] for lower, upper in zip(pile, pile[1:]))


def test_raised_card_of_the_hand_lies_over_the_count_of_the_graveyard():
    table = Table(mine={"hand": ["Zrul"] * 9, "graveyard": ["Flux", "Baraq"]})
    board = Board(view_for(table.match, ME))
    # the card at the right end of the hand rises over the graveyard
    card = max((placed for placed in board.cards if placed.zone is Zone.HAND), key=lambda placed: placed.rect.right)
    rising = layout.raised(card).rect
    count = pygame.Rect(0, 0, 50, 30)
    count.midbottom = OWN_ZONES[Zone.GRAVEYARD].centerx, OWN_ZONES[Zone.GRAVEYARD].bottom - 4
    assert rising.colliderect(count)
    screen = DrawingOrder()

    controls = MatchControls(CARDS, board.view, lambda request: None, lambda *question: None)
    board.draw(Painter(screen), controls, card.view.uid)

    assert screen.drawn.index((rising.center, rising.size)) > screen.drawn.index((count.center, count.size))


def numbers_drawn_on(board, view, safeguard):
    """The badges with the number of this safeguard, relative to it. Those of its neighbors begin at other places."""
    screen = DrawingOrder()
    board.draw(Painter(screen), MatchControls(CARDS, view, lambda request: None, lambda *question: None), None)
    badges = []
    for center, size in screen.drawn:
        if size == (28, 28) and center[0] == safeguard.rect.left + 15 and safeguard.rect.collidepoint(center):
            badge = pygame.Rect((0, 0), size)
            badge.center = center[0] - safeguard.rect.left, center[1] - safeguard.rect.top
            badges.append(badge)
    return badges


# of a safeguard, which is 94 by 132: the cost, the element and the plate with the power
PRINTED_CORNERS = [pygame.Rect(0, 0, 30, 30), pygame.Rect(64, 0, 30, 30), pygame.Rect(20, 112, 54, 20)]


@pytest.mark.parametrize("count", [5, 12, 35])
def test_number_of_a_revealed_safeguard_covers_nothing_that_is_printed_on_it(count):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life"] + ["Hulor"] * (count - 1)})
    table.attack_safeguards("Zrul", 1)
    view = view_for(table.match, OPPONENT)
    board = Board(view)
    revealed = next(placed for placed in board.cards if placed.view.uid == view.decision.source)

    [badge] = numbers_drawn_on(board, view, revealed)

    assert badge.collidelist(PRINTED_CORNERS) == -1


def test_number_of_a_crowded_safeguard_that_was_looked_at_stays_clear_of_its_eye(monkeypatch):
    table = Table(theirs={"safeguards": ["Decadence of Life"] + ["Hulor"] * 11})
    uid = table.safeguards(1)[0]
    looked_at = LookedAt(ME, (uid,), (BY_NAME["Decadence of Life"].id,))
    view = apply_event(view_for(table.match, ME), looked_at)
    board = Board(view)
    known = next(placed for placed in board.cards if placed.view.uid == uid)
    eyes = []
    monkeypatch.setattr(board_module, "draw_eye", lambda painter, center, size: eyes.append((center, size)))

    [badge] = numbers_drawn_on(board, view, known)

    assert [center for center, _ in eyes] == [known.rect.center]
    # the eye lies below the middle of the card
    assert badge.bottom < known.rect.height // 2


@pytest.mark.parametrize(
    ("count", "top"), [(0, (0, 0)), (1, (-3, -2)), (10, (-3, -2)), (11, (-6, -4)), (21, (-9, -6)), (40, (-9, -6))]
)
@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_count_of_a_deck_lies_on_its_top_card(count, top, player):
    table = Table(mine={"deck": ["Hulor"] * count})
    board = Board(view_for(table.match, player))
    deck = (OWN_ZONES if player == ME else OPPONENT_ZONES)[Zone.DECK]
    screen = DrawingOrder()

    board.draw(Painter(screen), MatchControls(CARDS, board.view, lambda request: None, lambda *question: None), None)

    labels = [center for center, size in screen.drawn if size == (50, 30) and deck.collidepoint(center)]
    # at the bottom of the card, as the count of a graveyard
    assert labels == [(deck.centerx + top[0], deck.bottom - 19 + top[1])]


class Colors(NoScreen):
    """Keeps the color that everything was drawn in, and where."""

    def __init__(self):
        super().__init__()
        self.drawn = []

    def draw(self, texture, center, size, angle=0.0, opacity=1.0, color="white"):
        self.drawn.append((tuple(round(value) for value in center), max(pygame.Color(color)[:3])))


def colors_drawn(table):
    view = view_for(table.match, ME)
    board = Board(view)
    screen = Colors()
    board.draw(Painter(screen), MatchControls(CARDS, view, lambda request: None, lambda *question: None), None)
    return board, screen.drawn


def test_whatever_can_not_be_chosen_steps_back_with_all_that_is_on_it():
    sleepy = ("Orkallion", {"summoning_sick": True, "mana_on_destroy": True})
    table = Table(
        mine={"hand": ["Black Plague"], "battle": [sleepy], "graveyard": ["June"]},
        theirs={"battle": ["Baraq"], "hand": ["Flux"] * 3},
    )
    table.play("Black Plague")
    board, drawn = colors_drawn(table)
    orkallion = next(placed.rect for placed in board.cards if placed.view.uid == table.mine("Orkallion", "battle"))
    places = {
        "own deck": OWN_ZONES[Zone.DECK],
        "opponent's deck": OPPONENT_ZONES[Zone.DECK],
        "count of the graveyard": pygame.Rect(
            OWN_ZONES[Zone.GRAVEYARD].centerx - 5, OWN_ZONES[Zone.GRAVEYARD].bottom - 26, 10, 14
        ),
        "opponent's hand": layout.opponent_hand(3)[1][0].clip(SCREEN),
        "creature and its marks": orkallion,
    }

    for name, place in places.items():
        brightness = [
            bright
            for center, bright in drawn
            if place.collidepoint(center) or (name == "opponent's hand" and center[1] < 40)
        ]
        assert brightness, name
        # the dimmed color of cards is #56606e
        assert max(brightness) <= 0x6E, name


def test_nothing_steps_back_while_there_is_nothing_to_choose():
    board, drawn = colors_drawn(Table(theirs={"hand": ["Flux"] * 3}))

    for zones in (OWN_ZONES, OPPONENT_ZONES):
        assert max(bright for center, bright in drawn if zones[Zone.DECK].collidepoint(center)) == 255
    assert max(bright for center, bright in drawn if center[1] < 40) == 255


def test_top_card_is_found_where_cards_overlap():
    table = Table(mine={"hand": ["Flux"] * 20})
    board = Board(view_for(table.match, ME))
    hand = [card.uid for card in table.match.zones[ME][Zone.HAND]]
    rects = {placed.view.uid: placed.rect for placed in board.cards}

    for uid in hand:
        rect = rects[uid]
        assert any(board.card_at((x, rect.top + 30)).view.uid == uid for x in range(rect.left + 12, rect.left + 30))
    assert board.card_at((rects[hand[0]].right - 3, rects[hand[0]].top + 40)).view.uid != hand[0]


# playing with the mouse


def test_playing_mana_by_dragging():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Baraq", "Flux"]}))

    window.drop_card(window.table.mine("Flux"), Zone.MANA)

    assert window.sent == [m.PlayMana(window.table.mine("Flux"))]


def test_playing_mana_by_clicking_the_card_and_then_the_zone():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Baraq", "Flux"]}))
    window.click_card(window.table.mine("Flux"))

    window.click_at(OWN_ZONES[Zone.MANA].center)

    assert window.sent == [m.PlayMana(window.table.mine("Flux"))]


def test_playing_a_card_with_the_mana_that_was_chosen_for_it():
    table = Table(mine={"hand": ["Orkallion"]})
    window = MatchWindow(table)

    window.drop_card(table.mine("Orkallion"), Zone.BATTLE)
    assert window.shows("4 mana will pay for Orkallion.")
    window.answer("Pay")

    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]
    # the Water, and of the others one each: every element stays payable
    assert window.sent == [m.PlayCard(table.mine("Orkallion"), (mana[0], mana[2], mana[4], mana[8]))]


def test_playing_a_card_with_mana_selected_by_hand():
    table = Table(mine={"hand": ["Orkallion"]})
    window = MatchWindow(table)
    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]
    window.click_card(mana[0], mana[1], mana[2], mana[8])
    window.click_card(mana[1], mana[5])

    window.drop_card(table.mine("Orkallion"), Zone.BATTLE)

    assert window.app.dialog is None
    assert window.sent == [m.PlayCard(table.mine("Orkallion"), (mana[0], mana[2], mana[8], mana[5]))]


def spell_without_target():
    window = MatchWindow(Table(mine={"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    window.app.notices.hide(Notice.AUTOMATIC_PAYMENT)
    window.drop_card(window.table.mine("Elemental Burn"), Zone.BATTLE)
    return window


def test_spell_without_a_target_asks_first():
    window = spell_without_target()
    assert window.shows("Elemental Burn has nothing to target right now")
    assert window.sent == []

    window.click("Cancel")
    assert window.sent == []
    window.drop_card(window.table.mine("Elemental Burn"), Zone.BATTLE)
    window.answer("Play anyway")

    assert [type(request) for request in window.sent] == [m.PlayCard]
    assert Notice.SPELL_WITHOUT_TARGETS not in window.app.notices


def test_question_about_a_spell_without_a_target_can_be_hidden_from_then_on():
    window = spell_without_target()
    window.click_at(window.app.dialog.hide_box.rect.center)
    window.answer("Play anyway")
    assert Notice.SPELL_WITHOUT_TARGETS in window.app.notices
    assert [type(request) for request in window.sent] == [m.PlayCard]
    window.screen.controls.refused()
    window.sent.clear()

    window.drop_card(window.table.mine("Elemental Burn"), Zone.BATTLE)

    assert not window.shows("nothing to target")
    assert [type(request) for request in window.sent] == [m.PlayCard]


@pytest.mark.parametrize("place", ["no_such_folder/hidden_notices.json", "a_folder"])
@pytest.mark.parametrize(("answer", "pays"), [("Play anyway", True), ("Cancel", False)])
def test_hidden_question_that_can_not_be_saved_says_so_and_lasts_while_the_client_runs(
    tmp_path, caplog, place, answer, pays
):
    (tmp_path / "a_folder").mkdir()
    window = MatchWindow(Table(mine={"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    burn = window.table.mine("Elemental Burn")
    window.click_card(*[card.uid for card in window.table.match.zones[ME][Zone.MANA]])
    window.app.notices = HiddenNotices(tmp_path / place)
    window.drop_card(burn, Zone.BATTLE)
    window.click_at(window.app.dialog.hide_box.rect.center)

    window.answer(answer)

    assert window.app.dialog.text.startswith("Your choice could not be saved on this computer")
    assert "hidden notice" in caplog.text
    assert window.sent == []
    window.click("OK")
    assert bool(window.sent) is pays
    if pays:
        window.screen.controls.refused()
        window.sent.clear()
    window.drop_card(burn, Zone.BATTLE)
    # not asked again, and nothing more to tell
    assert window.app.dialog is None
    assert [type(request) for request in window.sent] == [m.PlayCard]


def test_while_a_card_is_held_the_zone_it_can_go_to_glows_and_of_the_mana_only_what_will_pay():
    table = Table(mine={"hand": ["Orkallion"], "mana": ["June", "Zrul", "Zrul", "Zrul", "Zrul", "Flux"]})
    window = MatchWindow(table)
    controls = window.screen.controls
    assert glowing_zones(controls) == set()

    window.click_card(table.mine("Orkallion"))
    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]

    assert glowing_zones(controls) == {Zone.BATTLE}
    lit = highlights(controls)
    assert {uid: lit[uid] for uid in mana if uid in lit} == {uid: SELECTED for uid in controls.moves.paying}
    assert len(controls.moves.paying) == 4
    # the others can still be chosen, so they don't step back
    assert not any(dims(controls, uid, None) for uid in mana)

    window.press(pygame.K_ESCAPE)
    assert glowing_zones(controls) == set()


def test_both_zones_glow_while_a_card_that_could_be_played_is_held_during_mana():
    table = Table(Phase.MANA, {"hand": ["Jollish", "Eliondrox"], "mana": ["June"]})
    window = MatchWindow(table)

    window.click_card(table.mine("Jollish"))
    assert glowing_zones(window.screen.controls) == {Zone.MANA, Zone.BATTLE}
    # the first click on another card puts the held one back
    window.click_card(table.mine("Eliondrox"))
    assert glowing_zones(window.screen.controls) == set()
    window.click_card(table.mine("Eliondrox"))

    assert glowing_zones(window.screen.controls) == {Zone.MANA}


def test_what_the_arrow_is_over_lights_up_above_the_rest_and_the_arrow_follows_the_mouse():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Rockoz"))
    controls = window.screen.controls
    safeguards = table.safeguards(1, 2, 3, 4, 5)
    fourth, fifth = (next(p.rect for p in window.screen.board.cards if p.view.uid == uid) for uid in safeguards[3:])
    assert glowing_zones(controls) == set()
    assert highlights(controls)[table.mine("Rockoz")] == ATTACKER
    assert {highlights(controls)[uid] for uid in safeguards} == {TARGET}

    window.hover(fourth.center)
    assert [uid for uid in safeguards if highlights(controls).get(uid) == SELECTED] == [safeguards[3]]
    window.hover(((fourth.right + fifth.left) // 2, fourth.centery))

    assert {highlights(controls)[uid] for uid in safeguards} == {TARGET}


def test_attacking_safeguards_by_clicks_only():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Zrul"]})
    window = MatchWindow(table)
    second, fifth = table.safeguards(2, 5)

    window.click_card(table.mine("Rockoz"), second)
    assert window.sent == []
    window.click_card(fifth)

    assert window.sent == [m.AttackSafeguards(table.mine("Rockoz"), (second, fifth))]


def test_attacking_a_creature_by_dragging_an_arrow_and_being_told_why_another_cant_be():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Zrul"]}, {"battle": ["Flux", engaged("Ejzif")]})
    window = MatchWindow(table)
    zrul = window.card_position(table.mine("Zrul", "battle"))

    window.drag(zrul, window.card_position(table.theirs("Flux")))
    assert window.shows("Flux: Only engaged creatures can be attacked.")
    window.drag(zrul, window.card_position(table.theirs("Ejzif")))

    assert window.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Ejzif"))]


@pytest.mark.parametrize("hand", [["Flux", "June"], []])
def test_attacking_the_opponent_on_their_portrait_that_comes_in_when_a_creature_that_can_attack_them_is_held(hand):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [], "hand": hand})
    window = MatchWindow(table)
    zrul = window.card_position(table.mine("Zrul", "battle"))
    assert window.screen.overlays.portrait[False] == 0
    window.drag(zrul, OPPONENT_PLATE.center)
    assert window.sent == []
    # where the hand hangs is no target any longer, with cards in it or without, away from the portrait
    window.drag(zrul, (layout.OPPONENT_HAND.left + 12, layout.OPPONENT_HAND.centery))
    assert window.sent == []

    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    assert window.screen.overlays.portrait[False] == 1.0
    assert cursor_at(window, layout.OPPONENT_PORTRAIT.center) == Cursor.ATTACK
    window.click_at(layout.OPPONENT_PORTRAIT.center)

    assert window.sent == [m.AttackPlayer(table.mine("Zrul", "battle"))]


def portrait_progress(window, own, frames=1, step=0.02):
    values = []
    for _ in range(frames):
        window.app.step(step)
        values.append(window.screen.overlays.portrait[own])
    return values


def test_the_portrait_of_the_opponent_stays_in_from_the_moment_it_is_dropped_on_until_the_attack_is_settled():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [], "battle": ["Jugguro, The Protector"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    window.click_at(layout.OPPONENT_PORTRAIT.center)
    assert [type(request) for request in window.sent] == [m.AttackPlayer]

    # while the server decides, while the attack is shown and while the opponent decides, it never moves out
    before = []
    before += portrait_progress(window, False, 30)
    events = table.attack_player("Zrul")
    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(table.match, ME)))
    before += portrait_progress(window, False, 200)

    assert set(before) == {1.0}
    assert window.screen.controls.view.decision


def test_the_portrait_goes_out_after_the_attack_that_was_blocked_is_settled():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [], "battle": ["Jugguro, The Protector"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    window.click_at(layout.OPPONENT_PORTRAIT.center)
    events = table.attack_player("Zrul")
    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(table.match, ME)))
    window.frames(60)
    assert window.screen.overlays.portrait[False] == 1.0

    events = table.match.answer(OPPONENT, [table.theirs("Jugguro, The Protector")])
    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(table.match, ME)))
    window.frames(100)

    assert window.screen.overlays.portrait[False] == 0.0


def test_the_portrait_stays_while_the_question_about_the_attack_is_open():
    table = Table(Phase.SUMMON, {"battle": ["Zrul"], "hand": ["Flux"]}, {"safeguards": []})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)

    window.click_at(layout.OPPONENT_PORTRAIT.center)
    assert window.app.dialog
    shown = portrait_progress(window, False, 40)

    assert set(shown) == {1.0}
    window.answer("Cancel")
    window.frames(60)
    assert window.screen.overlays.portrait[False] == 0.0


def test_the_hand_of_the_opponent_slides_out_of_view_as_their_portrait_slides_in(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [], "hand": ["Flux", "June"]})
    window = MatchWindow(table)
    cards = []

    def backs():
        painter = Painter(Written())
        monkeypatch.setattr(
            painter,
            "card",
            lambda card, face, center, *a, **k: cards.append(center) if card is None and face is Face.COMPACT else None,
        )
        cards.clear()
        window.screen.board.draw(
            painter,
            window.screen.controls,
            None,
            hand_lift=round(window.screen.overlays.portrait[False] * layout.OPPONENT_HAND_SLIDE),
        )
        return [center for center in cards if layout.OPPONENT_HAND.left <= center[0] <= layout.OPPONENT_HAND.right]

    resting = backs()
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    lifted = backs()

    assert len(resting) == len(lifted) == 2
    assert all(after[1] <= before[1] - layout.OPPONENT_HAND_SLIDE for before, after in zip(resting, lifted))
    # nothing of it is left on the screen
    assert all(center[1] + layout.card_size(layout.OPPONENT_HAND_WIDTH)[1] / 2 <= 0 for center in lifted)


def test_the_portraits_rest_clear_of_the_cards_of_the_battle_zones():
    # the cards of a battle zone lie between 245 and 441 for the opponent and 503 and 699 for the player
    opponent_cards = max(
        card.rect.top
        for card in layout.place_side(view_for(Table(theirs={"battle": ["Zrul"]}).match, ME).opponent, False, CARDS)
        if card.zone is Zone.BATTLE
    )
    own_cards = min(
        card.rect.bottom
        for card in layout.place_side(view_for(Table(mine={"battle": ["Zrul"]}).match, ME).own, True, CARDS)
        if card.zone is Zone.BATTLE
    )

    assert layout.OPPONENT_PORTRAIT.bottom <= opponent_cards
    assert layout.OWN_PORTRAIT.top >= own_cards


def test_the_portrait_of_the_opponent_goes_out_again_when_the_creature_is_let_go():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": []})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    assert window.screen.overlays.portrait[False] == 1.0

    window.press(pygame.K_ESCAPE)
    window.frames(30)

    assert window.screen.overlays.portrait[False] == 0.0
    assert window.screen.pointer.spot_at(layout.OPPONENT_PORTRAIT.center) is not Area.OPPONENT


def test_the_portrait_is_not_there_for_creatures_that_cannot_attack_the_opponent_or_while_they_have_safeguards():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux"]})
    window = MatchWindow(table)

    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)

    assert window.screen.overlays.portrait[False] == 0.0


def test_the_portrait_of_the_opponent_glows_red_while_the_arrow_is_over_it(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": []})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.frames(30)
    painter, lights = Painter(Written()), []
    monkeypatch.setattr(painter, "disc", lambda center, radius, color, **options: lights.append((color, options)))

    window.screen.overlays.draw_portraits(painter)
    # faintly, as anything that the arrow can reach
    assert [(color, options["light"]) for color, options in lights] == [(TARGET.color, TARGET.strength)]
    lights.clear()
    window.hover(layout.OPPONENT_PORTRAIT.center)
    window.screen.overlays.draw_portraits(painter)

    # two wide lights below full strength: bright, without burning to white over the frame
    assert [(color, options["light"], options["reach"]) for color, options in lights] == [
        (style.DANGER, 0.7, 44),
        (style.DANGER, 0.55, 26),
    ]


def test_arrow_shows_the_forecast_on_the_creature_it_points_at():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Volta")]})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    assert not window.shows("vs")

    window.hover(window.card_position(table.theirs("Volta")))

    assert window.shows("3000  vs  1000")
    assert window.shows("Volta is destroyed")


def test_cursor_shows_what_an_arrow_would_do():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Volta"), "Flux"]})
    window = MatchWindow(table)
    assert cursor_at(window, window.card_position(table.mine("Zrul", "battle"))) == Cursor.GRAB
    window.click_card(table.mine("Zrul", "battle"))

    assert cursor_at(window, window.card_position(table.theirs("Volta"))) == Cursor.ATTACK
    assert cursor_at(window, window.card_position(table.theirs("Flux"))) == Cursor.FORBIDDEN
    assert cursor_at(window, (700, 300)) == Cursor.TARGET


def test_attack_from_the_summon_phase_asks_first():
    table = Table(
        Phase.SUMMON, {"battle": ["Zrul"], "hand": ["Hulor"], "mana": ["Zrul"] * 2}, {"battle": [engaged("Volta")]}
    )
    window = MatchWindow(table)

    window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(table.theirs("Volta")))
    assert window.sent == []
    window.answer("Attack")

    assert window.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Volta"), advance=True)]


def test_buttons_disappear_until_the_server_has_answered():
    window = MatchWindow(Table(Phase.ATTACK))
    window.click("End turn")
    assert not any(window.shows(text) for text in ("End turn", "Attack safeguards"))
    window.table.match.end_turn(ME)

    window.match_changed()

    assert window.shows("Opponent's turn")
    assert not window.shows("End turn")


def test_refused_move_can_be_tried_again():
    window = MatchWindow(Table(Phase.ATTACK))
    window.click("End turn")
    window.receive(m.Rejected("EndTurn", "That is not possible."))
    assert window.shows("That is not possible.")
    window.press(pygame.K_RETURN)

    window.click("End turn")

    assert window.sent == [m.EndTurn(), m.EndTurn()]


def test_refused_chat_message_leaves_the_move_that_is_on_its_way():
    window = MatchWindow(Table(Phase.ATTACK))
    window.click("End turn")

    window.receive(m.Rejected("SendChat", "Wait a moment."))

    assert window.app.dialog is None
    assert window.shows("Wait a moment.")
    # the server hasn't answered the move yet, so it can't be made again
    assert not window.shows("End turn")
    assert window.sent == [m.EndTurn()]


def test_cards_of_the_opponent_can_not_be_selected():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Flux"]})
    window = MatchWindow(table)

    window.click_card(table.theirs("Flux"))

    assert selected(window) == []


def test_choosing_for_an_effect_on_the_board():
    table = Table(mine={"hand": ["Black Plague"]}, theirs={"battle": ["Flux", "Baraq"]})
    table.play("Black Plague")
    window = MatchWindow(table)
    assert not window.app.dialog

    window.click_card(table.theirs("Baraq"))

    assert window.sent == [m.Answer((table.theirs("Baraq"),), 1)]


def test_arrow_runs_from_the_card_whose_effect_chooses_to_the_mouse_and_the_cursor_targets():
    table = Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Flux"]})
    table.play("Baraq")
    window = MatchWindow(table)
    zrul, flux = window.card_position(table.theirs("Zrul")), window.card_position(table.theirs("Flux"))

    assert cursor_at(window, zrul) == Cursor.TARGET
    assert window.screen.overlays.choice_arrow(window.screen.board, zrul) == (
        rect_of(window, table.mine("Baraq", "battle")).center,
        zrul,
    )
    assert cursor_at(window, flux) != Cursor.TARGET


def guards(window):
    return window.screen.overlays.guards(window.screen.board)


def guard(window):
    [only] = guards(window)
    return only


def rect_of(window, uid):
    return next(placed.rect for placed in window.screen.board.cards if placed.view.uid == uid)


def test_blocking_by_dragging_the_defender_onto_the_guard_on_the_attacked_safeguard():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor", "Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)
    assert window.shows("Drag a Defender onto it to block, or lose safeguard 1.")
    assert window.shows("Block")
    jugguro, zrul = table.theirs("Jugguro, The Protector"), table.mine("Zrul", "battle")
    [attacked] = table.safeguards(1, player=OPPONENT)
    # on top of the safeguard
    assert guard(window).contains(rect_of(window, attacked))

    window.drag(window.card_position(jugguro), window.card_position(zrul))
    assert window.sent == []
    window.drag(window.card_position(jugguro), guard(window).center)

    assert window.sent == [m.Answer((jugguro,), 1)]


@pytest.mark.parametrize("onto", [0, 1])
def test_double_breaker_shows_a_guard_on_each_safeguard_and_either_blocks_the_whole_attack(onto):
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Rockoz", 2, 4)
    window = MatchWindow(table, OPPONENT)
    attacked = table.safeguards(2, 4, player=OPPONENT)
    shown = guards(window)
    assert window.shows("Drag a Defender onto either of them to block, or lose safeguards 2 and 4.")
    assert len(shown) == 2
    assert all(any(g.contains(rect_of(window, uid)) for g in shown) for uid in attacked)

    jugguro = table.theirs("Jugguro, The Protector")
    window.drag(window.card_position(jugguro), shown[onto].center)

    assert window.sent == [m.Answer((jugguro,), 1)]


def test_guard_lies_on_the_attacked_creature():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector", engaged("Baraq")]})
    table.attack_creature("Zrul", "Baraq")
    window = MatchWindow(table, OPPONENT)
    jugguro, baraq = table.theirs("Jugguro, The Protector"), table.theirs("Baraq")
    assert guard(window).contains(rect_of(window, baraq))

    window.drag(window.card_position(jugguro), guard(window).center)

    assert window.sent == [m.Answer((jugguro,), 1)]


def test_a_direct_attack_brings_the_own_portrait_in_as_the_guard_and_the_hand_slides_away():
    table = Table(
        Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"], "safeguards": [], "hand": ["Flux"]}
    )
    table.attack_player("Zrul")
    window = MatchWindow(table, OPPONENT)
    window.frames(30)
    flux = next(placed for placed in window.screen.board.cards if placed.view.card == BY_NAME["Flux"].id)
    jugguro = window.card_position(table.theirs("Jugguro, The Protector"))
    [portrait] = guards(window)

    assert isinstance(portrait, layout.Round) and portrait == layout.OWN_GUARD
    assert window.screen.overlays.portrait[True] == 1.0
    # the hand has slid out of view and takes no click, so that nothing of it lies under the portrait
    assert window.screen.board.card_at(flux.rect.center) is None
    # the corner of the square around the portrait is no part of it
    window.drag(jugguro, (portrait.left + 4, portrait.top + 4))
    assert window.sent == []
    assert window.shows("Block")

    window.drag(jugguro, portrait.center)

    assert window.sent == [m.Answer((table.theirs("Jugguro, The Protector"),), 1)]


def test_the_guard_of_the_portrait_is_a_circle_over_it_that_looks_as_the_other_guards_do(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"], "safeguards": []})
    table.attack_player("Zrul")
    window = MatchWindow(table, OPPONENT)
    window.frames(30)
    painter, discs, others = Painter(Written()), [], []
    monkeypatch.setattr(
        painter, "disc", lambda center, radius, color, **options: discs.append((center, radius, color, options))
    )
    monkeypatch.setattr(painter, "image", lambda name, *a, **k: others.append(name))
    monkeypatch.setattr(painter, "text", lambda text, *a, **k: others.append(text))

    window.screen.overlays.draw_guard(painter, window.screen.board)

    # a translucent panel with an edge, and the light of a guard, both a soft one and a tight one, over the portrait
    [(center, radius, color, soft), (_, _, _, tight)] = discs
    assert center == layout.OWN_PORTRAIT.center and radius == layout.OWN_GUARD.width / 2 > layout.OWN_PORTRAIT.width / 2
    assert color == style.CYAN and (soft["fill"], soft["ring"]) == (0.55, 0.9)
    assert soft["reach"] > tight["reach"] and 0.6 <= soft["light"] <= 1.0 and tight["light"] == soft["light"]
    assert others == ["icons/icon_shield.png", "Block"]


def test_the_portrait_glows_strongly_and_in_gold_while_a_defender_is_held_over_its_guard(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"], "safeguards": []})
    table.attack_player("Zrul")
    window = MatchWindow(table, OPPONENT)
    window.frames(30)
    painter, lights = Painter(Written()), []
    monkeypatch.setattr(painter, "disc", lambda center, radius, color, **options: lights.append((color, options)))
    window.screen.overlays.draw_portraits(painter)
    assert lights == []

    window.click_card(table.theirs("Jugguro, The Protector"))
    window.hover(layout.OWN_GUARD.center)
    assert window.screen.controls.moves.would_block
    window.screen.overlays.draw_portraits(painter)

    assert [(color, options["light"]) for color, options in lights] == [(DEFENDED.color, 1.0)] * 3
    assert [options["reach"] for _, options in lights] == [DEFENDED.reach, DEFENDED.inner, 8]


def test_the_hand_slides_back_and_the_portrait_goes_out_when_the_block_is_made():
    table = Table(
        Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"], "safeguards": [], "hand": ["Flux"]}
    )
    table.attack_player("Zrul")
    window = MatchWindow(table, OPPONENT)
    window.frames(30)
    assert window.screen.overlays.portrait[True] == 1.0 and window.screen.board.hand_away

    events = table.match.answer(OPPONENT, [table.theirs("Jugguro, The Protector")])
    window.receive(m.MatchUpdate(tuple(event.seen_by(OPPONENT) for event in events), view_for(table.match, OPPONENT)))
    window.frames(60)

    assert not table.match.result
    assert window.screen.overlays.portrait[True] == 0.0 and not window.screen.board.hand_away


def test_guard_is_shown_only_to_the_player_who_decides_on_the_block():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 3)

    assert guards(MatchWindow(table, OPPONENT))
    assert guards(MatchWindow(table, ME)) == []


def test_defender_let_go_on_the_guard_waits_there_and_then_flies_back_before_the_block_is_shown():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    window.watches_animations = True
    jugguro = table.theirs("Jugguro, The Protector")
    place = next(placed for placed in window.screen.board.cards if placed.view.uid == jugguro)
    let_go = guard(window).center
    window.drag(window.card_position(jugguro), let_go)
    assert window.sent == [m.Answer((jugguro,), 1)]
    assert window.screen._dropped.rect.center == let_go

    events = table.match.answer(OPPONENT, (jugguro,))
    window.receive(m.MatchUpdate(tuple(event.seen_by(OPPONENT) for event in events), view_for(table.match, OPPONENT)))

    first = window.screen._stage._steps[0]
    assert isinstance(first, Return)
    start, end = first._poses
    assert tuple(start.center) == let_go and tuple(end.center) == place.rect.center
    assert window.screen._dropped is None


def flight(window):
    """The step that carries a card that the player let go of back to where it lies, with where it starts and ends."""
    step = window.screen._stage.current
    assert isinstance(step, Return), f"{step!r} is shown, not a card flying back"
    start, end = step._poses
    return tuple(start.center), tuple(end.center)


def test_defender_let_go_away_from_the_guard_flies_back_to_its_place():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    window.watches_animations = True
    jugguro = table.theirs("Jugguro, The Protector")
    place = rect_of(window, jugguro).center
    let_go = OWN_ZONES[Zone.MANA].center

    window.drag(window.card_position(jugguro), let_go)

    assert window.sent == []
    assert flight(window) == (let_go, place)
    window.frames(30)
    assert not window.screen._stage.is_busy


class CardsDrawn(Painter):
    """A painter that keeps what cards are drawn, and where and how large."""

    def __init__(self, display):
        super().__init__(display)
        self.cards = []

    def card(self, card, face, center, size, *arguments, **options):
        self.cards.append((card.name if card else None, tuple(center), tuple(size)))
        super().card(card, face, center, size, *arguments, **options)


def test_card_that_flies_back_to_the_hand_under_the_mouse_is_drawn_once_and_not_also_raised_in_the_hand():
    table = Table(Phase.SUMMON, {"hand": ["Flux", "Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    flux = table.mine("Flux")
    place = rect_of(window, flux).center

    window.drag(window.card_position(flux), place)

    assert isinstance(window.screen._stage.current, Return)
    assert window.screen._hovered == flux
    painter = CardsDrawn(NoScreen())
    window.screen.draw_natively(painter)
    # not the inspector, which draws it large on the left
    drawn = [card for card in painter.cards if card[0] == "Flux" and card[2][0] < layout.ENLARGED_WIDTH // 2]
    assert len(drawn) == 1
    assert drawn[0][2] == layout.card_size(layout.HAND_WIDTH)


def test_card_that_is_let_go_near_its_place_flies_back_faster_than_one_let_go_far_away():
    table = Table(Phase.SUMMON, {"hand": ["Flux", "Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    flux = table.mine("Flux")
    place = rect_of(window, flux).center
    times = []

    parts = []
    for let_go in ((place[0], place[1] - 60), OWN_ZONES[Zone.BATTLE].center):
        window.drag(window.card_position(flux), let_go)
        timeline = window.screen._stage.current.timeline
        # the flight alone: a card that is refused shakes first
        times.append(timeline.parts[-1].seconds)
        parts.append([part.name for part in timeline.parts])
        window.frames(60)

    assert times[0] < times[1] <= 0.3
    assert times[0] >= 0.1
    # let go over the hand, and refused for want of mana
    assert parts == [["play"], ["shake", "play"]]


def test_card_that_cannot_be_played_flies_back_to_the_hand_from_where_it_was_let_go():
    table = Table(Phase.SUMMON, {"hand": ["Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    baraq = table.mine("Baraq")
    place = rect_of(window, baraq).center

    window.drop_card(baraq, Zone.BATTLE)

    assert window.sent == []
    assert flight(window) == (OWN_ZONES[Zone.BATTLE].center, place)


def test_card_let_go_on_the_hand_flies_back_to_it():
    table = Table(Phase.SUMMON, {"hand": ["Flux", "Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    flux = table.mine("Flux")
    place = rect_of(window, flux).center
    let_go = (place[0], OWN_ZONES[Zone.HAND].top - 120)

    window.drag(window.card_position(flux), let_go)

    assert window.sent == []
    assert flight(window) == (let_go, place)


@pytest.mark.parametrize("take_back", ["escape", "right click"])
def test_card_that_is_taken_back_flies_back_to_the_hand(take_back):
    table = Table(Phase.SUMMON, {"hand": ["Flux", "Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    flux = table.mine("Flux")
    place = rect_of(window, flux).center
    start, held = window.card_position(flux), (900, 600)
    pygame.mouse.set_pos(start)
    window.frames(1)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)
    pygame.mouse.set_pos(held)
    pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=held, rel=(1, 1), buttons=(1, 0, 0)))
    window.frames(1)
    assert window.screen.controls.moves.holding == flux

    if take_back == "escape":
        pygame.event.post(pygame.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="", scancode=0))
    else:
        pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_RIGHT, pos=held))
    window.frames(1)

    assert flight(window) == (held, place)


def test_card_that_is_played_does_not_fly_back():
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    window.app.notices.hide(Notice.AUTOMATIC_PAYMENT)
    window.watches_animations = True

    window.drop_card(table.mine("Qroax"), Zone.BATTLE)

    assert window.sent
    assert not isinstance(window.screen._stage.current, Return)


def test_card_that_the_server_refuses_flies_back_from_where_it_waited():
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    window.app.notices.hide(Notice.AUTOMATIC_PAYMENT)
    window.watches_animations = True
    qroax = table.mine("Qroax")
    place = rect_of(window, qroax).center
    window.drop_card(qroax, Zone.BATTLE)
    assert window.screen._dropped.rect.center == OWN_ZONES[Zone.BATTLE].center

    window.receive(m.Rejected(window.sent[-1].__class__.__name__, "Not now."))

    assert flight(window) == (OWN_ZONES[Zone.BATTLE].center, place)
    assert window.screen._dropped is None


def test_guard_and_arrow_of_the_attack_stay_while_a_defender_let_go_elsewhere_flies_back(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    window.watches_animations = True
    jugguro = table.theirs("Jugguro, The Protector")
    before = guard(window)
    arrow_before = list(arrows_drawn(window, monkeypatch))
    assert arrow_before

    window.drag(window.card_position(jugguro), OWN_ZONES[Zone.MANA].center)

    assert isinstance(window.screen._stage.current, Return)
    assert guards(window) == [before]
    assert arrows_drawn(window, monkeypatch) == arrow_before


def test_guard_and_arrow_of_the_attack_stay_while_a_defender_let_go_on_the_guard_flies_back_to_block(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    window.watches_animations = True
    jugguro = table.theirs("Jugguro, The Protector")
    before = guard(window)
    arrow_before = list(arrows_drawn(window, monkeypatch))
    window.drag(window.card_position(jugguro), before.center)
    events = table.match.answer(OPPONENT, (jugguro,))
    window.receive(m.MatchUpdate(tuple(event.seen_by(OPPONENT) for event in events), view_for(table.match, OPPONENT)))
    assert isinstance(window.screen._stage.current, Return)

    assert guards(window) == [before]
    assert arrows_drawn(window, monkeypatch) == arrow_before

    # once it is there, the block is shown and the guard has done its work
    window.frames(30)
    assert guards(window) == []


def test_defender_held_over_the_guard_takes_the_arrow_of_the_attack_and_the_ribbon_says_what_letting_go_does():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    [attacked] = table.safeguards(3, player=OPPONENT)
    board = window.screen.board
    assert window.screen.overlays.incoming_ends(board) == [rect_of(window, attacked).center]
    window.click_card(table.theirs("Jugguro, The Protector"))
    assert not window.shows("Let go to block")

    window.hover(guard(window).center)

    held = window.screen.carried(guard(window).center)
    assert window.screen.overlays.incoming_ends(board) == [held.rect.center]
    assert window.shows("Let go to block with Jugguro, The Protector.")
    window.hover((400, 600))
    assert window.screen.overlays.incoming_ends(board) == [rect_of(window, attacked).center]
    assert not window.shows("Let go to block")


@pytest.mark.parametrize("over", [Area.BATTLE, Area.MANA, None])
def test_no_zone_lights_up_while_a_defender_is_held_wherever_it_is(over):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    window.click_card(table.theirs("Jugguro, The Protector"))
    controls = window.screen.controls
    controls.moves.point(over, (900, 600))

    assert zone_lights(controls) == {}


def test_zone_that_a_card_of_the_hand_cant_go_to_lights_up_red_under_it():
    table = Table(Phase.ATTACK, {"hand": ["Jollish"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Jollish"))
    controls = window.screen.controls
    controls.moves.point(Area.BATTLE, (900, 600))

    assert zone_lights(controls)[Zone.BATTLE][0] == style.DANGER


def test_defender_held_over_the_guard_shows_what_blocking_would_do():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    jugguro, zrul = table.theirs("Jugguro, The Protector"), table.mine("Zrul", "battle")
    [attacked] = table.safeguards(3, player=OPPONENT)
    window.click_card(jugguro)
    assert cursor_at(window, window.card_position(zrul)) == Cursor.GRABBING_FORBIDDEN

    assert cursor_at(window, guard(window).center) == Cursor.BLOCK

    controls = window.screen.controls
    assert {highlights(controls)[uid] for uid in (jugguro, zrul)} == {GRANTED}
    # what it would save glows gold and stronger than the light of a chosen card
    assert highlights(controls)[attacked] == DEFENDED
    assert DEFENDED.color == style.GOLD and DEFENDED.reach > SELECTED.reach
    # two lights, as around the Defender that is held over the guard (18 and 34)
    assert (DEFENDED.inner, DEFENDED.reach) == (18, 34)
    assert window.shows("3000  vs  7000")
    assert window.shows("Zrul is destroyed")


class Strokes:
    """What a guard is drawn with, without how strong the light pulses at that moment."""

    def __init__(self):
        self.drawn = []

    def halo(self, center, size, color, reach, angle=0.0, strength=1.0, hollow=False):
        self.drawn.append(("halo", tuple(center), tuple(size), color, reach, hollow))

    def nine_slice(self, name, rect, border, opacity=1.0, color="white"):
        self.drawn.append(("panel", name, tuple(rect), opacity))

    def image(self, name, rect, *arguments, **options):
        self.drawn.append(("image", name, tuple(rect), options.get("color")))

    def text(self, text, *arguments, **options):
        self.drawn.append(("text", text))


def buttons_drawn(window):
    strokes = Strokes()
    strokes.scale, strokes.pixels = 1.0, lambda length: round(length)
    window.screen._draw_buttons(strokes)
    return strokes.drawn


class LightsDrawn(Painter):
    """A painter that keeps the lights that are drawn with it."""

    def __init__(self, display):
        super().__init__(display)
        self.lights = []

    def halo(self, center, size, color, reach, angle=0.0, strength=1.0, hollow=False):
        self.lights.append(("halo", tuple(center), tuple(size), color))

    def disc(self, center, radius, color, *arguments, **options):
        self.lights.append(("disc", tuple(center), radius, color)) if options.get("light") else None

    def light(self, name, center, size, *arguments, **options):
        self.lights.append(("light", name, tuple(center)))


@pytest.mark.parametrize("player, own_turn", [(ME, True), (OPPONENT, False)])
def test_plate_of_the_player_whose_turn_it_is_glows_as_a_whole_and_the_other_does_not(player, own_turn):
    table = Table(Phase.SUMMON, {"hand": ["Flux"]})
    window = MatchWindow(table, player)
    painter = LightsDrawn(NoScreen())

    window.screen._draw_plates(painter, window.screen.board.view)

    glowing = OWN_PLATE if own_turn else OPPONENT_PLATE
    quiet = OPPONENT_PLATE if own_turn else OWN_PLATE
    around = [light for light in painter.lights if light[0] == "halo" and light[2] == tuple(glowing.size)]
    assert around and all(light[1] == tuple(glowing.center) and light[3] == style.GOLD for light in around)
    assert not [light for light in painter.lights if light[1:2] == (tuple(quiet.center),)]
    # the portrait has no light of its own
    assert not [light for light in painter.lights if light[0] in ("disc", "light")]


def tooltips_shown(window, monkeypatch):
    shown = []
    monkeypatch.setattr(match_screen, "draw_tooltip", lambda painter, text, position: shown.append(text))
    window.app.draw()
    return shown


def test_tooltip_of_a_plate_shows_unless_a_card_is_held_over_it(monkeypatch):
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    plate = next(plate for plate in window.screen._plates if plate.rect == OWN_PLATE)
    over_mana = plate.elements[0][1].center
    window.hover(over_mana)
    assert tooltips_shown(window, monkeypatch) == [plate.tooltip_at(over_mana)]

    window.hover((10, 10))
    start = window.card_position(table.mine("Qroax"))
    pygame.mouse.set_pos(start)
    window.frames(1)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)
    pygame.mouse.set_pos(over_mana)
    pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=over_mana, rel=(1, 1), buttons=(1, 0, 0)))
    window.frames(2)
    assert window.screen.controls.moves.holding == table.mine("Qroax")

    assert tooltips_shown(window, monkeypatch) == []


def test_button_under_the_mouse_lights_up_unless_a_card_is_held_over_it():
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    pass_button = layout.PASS_BUTTON.center

    window.hover(pass_button)
    assert any(call[0] == "halo" and call[1] == pass_button for call in buttons_drawn(window))
    assert any(call[0] == "panel" and "_hover" in call[1] for call in buttons_drawn(window))

    window.hover((10, 10))
    start = window.card_position(table.mine("Qroax"))
    pygame.mouse.set_pos(start)
    window.frames(1)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)
    pygame.mouse.set_pos(pass_button)
    pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=pass_button, rel=(1, 1), buttons=(1, 0, 0)))
    window.frames(2)
    assert window.screen.controls.moves.holding == table.mine("Qroax")

    drawn = buttons_drawn(window)
    assert not any(call[0] == "halo" and call[1] == pass_button for call in drawn)
    assert not any(call[0] == "panel" and "_hover" in call[1] for call in drawn)


@pytest.mark.parametrize("attacked", [("safeguards", 3), ("creature", "Flux")])
def test_guard_looks_the_same_with_a_defender_held_over_it_and_without(attacked):
    kind, target = attacked
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector", engaged("Flux")]})
    table.attack_safeguards("Zrul", target) if kind == "safeguards" else table.attack_creature("Zrul", target)
    window = MatchWindow(table, OPPONENT)
    jugguro = table.theirs("Jugguro, The Protector")

    def drawn():
        strokes = Strokes()
        window.screen.overlays.draw_guard(strokes, window.screen.board)
        return strokes.drawn

    before = drawn()
    window.click_card(jugguro)
    window.hover(guard(window).center)
    assert window.screen.controls.moves.would_block

    assert before and drawn() == before


def test_revealed_safeguard_is_shown_and_other_cards_can_still_be_looked_at():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life", "Flux"]})
    pygame.mouse.set_pos(OWN_ZONES[Zone.MANA].center)
    window = MatchWindow(table, OPPONENT)
    table.attack_safeguards("Zrul", 1)
    # the mouse happens to lie on a card
    pygame.mouse.set_pos(window.card_position(table.mine("Zrul", "battle")))
    window.frames()
    assert window.screen._preview.card.name == "Zrul"
    assert window.shows("It can attack the turn it is summoned.")

    window.match_changed()
    assert window.shows("Your safeguard 1 was Decadence of Life.")
    assert window.screen._preview.card.name == "Decadence of Life"
    x, y = window.card_position(table.mine("Zrul", "battle"))
    window.hover((x + 1, y))
    assert window.screen._preview.card.name == "Zrul"
    window.hover(layout.REVEALED.center)
    assert window.screen._preview.card.name == "Decadence of Life"

    window.click("Play it for free")

    assert window.sent == [m.Answer(tuple(table.safeguards(1)), 1)]


# looking at cards


def test_card_under_the_mouse_is_explained_with_its_state():
    table = Table(
        mine={"battle": [sick("June")]}, theirs={"battle": [engaged("Baraq")], "hand": ["Flux"], "mana": ["Volta"]}
    )
    table.find(OPPONENT, "Baraq").mana_on_destroy = True
    window = MatchWindow(table)

    window.hover(window.card_position(table.theirs("Baraq")))
    assert window.screen._preview.card.name == "Baraq"
    assert window.shows("Engaged until its owner's next turn.")
    assert window.shows("mana zone when it is destroyed")
    window.hover(window.card_position(table.mine("June", "battle")))
    assert window.shows("it can't attack this turn")
    window.hover(window.card_position(table.theirs("Volta")))
    assert window.screen._preview.card.name == "Volta"


def test_face_down_cards_reveal_nothing():
    table = Table(mine={"hand": ["Flux"], "safeguards": ["Baraq"]}, theirs={"safeguards": ["June"]})
    window = MatchWindow(table)
    assert window.screen._preview.card.name == "Flux"

    for uid in (*table.safeguards(1), *table.safeguards(1, player=ME)):
        window.hover(window.card_position(uid))
        assert window.screen._preview.card.name == "Flux"


def test_card_is_enlarged_while_the_right_button_is_held_down():
    table = Table(mine={"hand": ["Flux"]})
    window = MatchWindow(table)
    position = window.card_position(table.mine("Flux"))
    pygame.mouse.set_pos(position)

    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=3, pos=position))
    window.frames()
    assert window.screen._enlarged == BY_NAME["Flux"].id
    assert (selected(window), window.screen.controls.moves.holding) == ([], None)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONUP, button=3, pos=(5, 5)))
    window.frames()

    assert window.screen._enlarged is None


# texts in their panels


class Written(NoScreen):
    """Keeps every piece of text that is drawn: its image and where that lies."""

    def __init__(self):
        super().__init__()
        self.drawn = []

    def texture(self, surface, additive=False):
        return surface

    def draw(self, texture, center, size, *arguments, **options):
        rect = pygame.Rect(0, 0, round(size[0]), round(size[1]))
        rect.center = round(center[0]), round(center[1])
        self.drawn.append((texture, rect))


@pytest.mark.parametrize("phase", list(Phase))
@pytest.mark.parametrize("opponent", ["Bobby", "PlayerTwo", "player_with_a_long_name"])
def test_notice_of_a_player_who_left_stays_in_one_row_with_what_there_is_to_do(phase, opponent):
    window = MatchWindow(Table(phase, {"hand": ["Flux"], "battle": ["Zrul"]}))
    window.receive(m.OpponentDisconnected(0))
    window.screen._opponent = opponent
    screen = Written()

    window.screen._draw_ribbon(Painter(screen))

    # the banner is higher than any row of text
    texts = [rect for _, rect in screen.drawn if rect.height < 45]
    assert len(texts) == 1
    # between the gems of the banner
    assert layout.RIBBON.left + 40 <= texts[0].left and texts[0].right <= layout.RIBBON.right - 40


def test_longest_prompt_stays_between_the_lights_of_the_banner():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}))
    window.receive(m.OpponentDisconnected(0))
    window.screen._opponent = "W" * 30
    screen = Written()

    window.screen._draw_ribbon(Painter(screen))

    for _, rect in screen.drawn:
        if rect.height < 45:
            # its lines of light are 17 from the top and from the bottom
            assert layout.RIBBON.top + 14 <= rect.top and rect.bottom <= layout.RIBBON.bottom - 14
            assert layout.RIBBON.left + 40 <= rect.left and rect.right <= layout.RIBBON.right - 40


TENS = [
    (10, 10, 10, 10, 0),
    (10, 10, 10, 0, 10),
    (10, 10, 0, 10, 10),
    (10, 0, 10, 10, 10),
    (0, 10, 10, 10, 10),
    (20, 10, 10, 0, 0),
    (0, 0, 10, 10, 20),
    (0, 0, 0, 0, 40),
    (38, 0, 0, 0, 2),
    (1, 8, 10, 10, 11),
    (9, 9, 9, 9, 4),
    (0, 0, 0, 0, 0),
]
OF_ELEMENT = ("Flux", "Terrane", "Ejzif", "Zrul", "June")


@pytest.mark.parametrize("counts", TENS)
@pytest.mark.parametrize("scale", [2 / 3, 5 / 6, 1.0, 4 / 3])
def test_mana_of_two_digits_stays_off_the_next_element_and_off_the_corner(counts, scale):
    table = Table(mine={"mana": [name for name, count in zip(OF_ELEMENT, counts) for _ in range(count)]})
    plate = Plate(OWN_PLATE)
    screen = Written()
    painter = Painter(screen)
    painter._set_size((round(1920 * scale), round(1080 * scale)))

    plate.draw(painter, "Alice", AVATARS[0], view_for(table.match, ME).own, CARDS, False, 0.0)

    top, bottom = ((OWN_PLATE.top + at) * painter.scale for at in (86, 112))
    row = sorted(
        (rect for _, rect in screen.drawn if top <= rect.centery <= bottom and rect.height < 40),
        key=lambda rect: rect.left,
    )
    assert len(row) == 10
    for number, icon in zip(row[1::2], row[2::2]):
        assert number.right < icon.left
    for icon, number in zip(row[0::2], row[1::2]):
        assert icon.right <= number.left + 1
    assert row[-1].right <= (OWN_PLATE.left + CORNER_BEGINS - 8) * painter.scale + 1
    assert row[0].left >= (OWN_PLATE.left + RING_ENDS + 6) * painter.scale - 1
    # a tooltip still finds each
    for element, area in plate.elements:
        assert plate.tooltip_at(area.center) == f"{element} mana"


@pytest.mark.parametrize(
    ("counts", "apart"), [((0, 0, 0, 0, 0), 13), ((1, 2, 3, 4, 5), 13), ((9, 9, 9, 9, 4), 13), ((10, 10, 10, 10, 0), 6)]
)
def test_mana_of_each_element_stands_well_apart_from_the_next(counts, apart):
    table = Table(mine={"mana": [name for name, count in zip(OF_ELEMENT, counts) for _ in range(count)]})
    plate = Plate(OWN_PLATE)

    plate.draw(Painter(NoScreen()), "Alice", AVATARS[0], view_for(table.match, ME).own, CARDS, False, 0.0)

    places = [area for _, area in plate.elements]
    assert all(following.left - area.right >= apart for area, following in zip(places, places[1:]))


def test_plates_are_as_wide_as_the_inspected_card_below_and_above_them():
    for plate in (layout.OPPONENT_PLATE, layout.OWN_PLATE):
        assert (plate.left, plate.right) == (layout.INSPECTED_CARD.left, layout.INSPECTED_CARD.right)


@pytest.mark.parametrize("height", [720, 900, 1009, 1080, 1200, 1440])
@pytest.mark.parametrize("count", [9, 24, 40])
def test_count_lies_in_the_middle_of_its_label_or_up_to_a_pixel_below(height, count):
    table = Table(mine={"deck": ["Hulor"] * count})
    board = Board(view_for(table.match, ME))
    screen = Written()
    painter = Painter(screen)
    painter._set_size((height * 16 // 9, height))

    board.draw(painter, MatchControls(CARDS, board.view, lambda request: None, lambda *question: None), None)

    deck = OWN_ZONES[Zone.DECK]
    layers = min(3, (count + 9) // 10)
    middle = painter._to_window((deck.centerx - 3 * layers, deck.bottom - 19 - 2 * layers))
    digits, rect = next(
        (texture, rect)
        for texture, rect in reversed(screen.drawn)
        if rect.collidepoint(middle) and rect.width < 40 * painter.scale
    )
    ink = digits.get_bounding_rect()
    assert -0.01 <= rect.top + (ink.top + ink.bottom) / 2 - middle[1] <= 1.01


# dragging


def cursor_at(window, position):
    window.hover(position)
    return window.app.display.cursor


@pytest.mark.parametrize("count", [7, 9, 12])
def test_raised_card_over_the_graveyard_is_picked_up_and_the_graveyard_stays_closed(count):
    table = Table(Phase.MANA, {"hand": ["Flux"] * count, "graveyard": ["June"]})
    window = MatchWindow(table)
    last = max(
        (placed for placed in window.screen.board.cards if placed.zone is Zone.HAND),
        key=lambda placed: placed.rect.right,
    )
    over_the_graveyard = layout.raised(last).rect.clip(OWN_ZONES[Zone.GRAVEYARD]).center
    window.hover(window.card_position(last.view.uid))
    window.hover(over_the_graveyard)
    assert window.app.display.cursor == Cursor.GRAB

    window.click_at(over_the_graveyard)

    assert window.screen._graveyards is None
    assert window.screen.controls.moves.holding == last.view.uid


def test_double_click_on_a_raised_card_over_the_mana_zone_puts_nothing_into_mana():
    table = Table(Phase.MANA, {"hand": ["Flux"] * 9})
    window = MatchWindow(table)
    first = min(
        (placed for placed in window.screen.board.cards if placed.zone is Zone.HAND),
        key=lambda placed: placed.rect.left,
    )
    over_the_mana = layout.raised(first).rect.clip(OWN_ZONES[Zone.MANA]).center
    window.hover(window.card_position(first.view.uid))
    window.hover(over_the_mana)

    window.click_at(over_the_mana)
    window.click_at(over_the_mana)

    assert window.sent == []
    assert window.screen.controls.moves.holding is None


def test_right_button_cancels_while_a_card_is_held_and_enlarges_nothing():
    table = Table(Phase.MANA, {"hand": ["Flux"]}, {"battle": ["Baraq"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Flux"))
    over = window.card_position(table.theirs("Baraq"))

    pygame.mouse.set_pos(over)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_RIGHT, pos=over))
    window.frames()

    assert (window.screen.controls.moves.holding, window.screen._enlarged) == (None, None)


def test_button_that_comes_up_after_a_drag_was_canceled_plays_nothing():
    table = Table(Phase.MANA, {"hand": ["Flux"]})
    window = MatchWindow(table)
    start, end = window.card_position(table.mine("Flux")), OWN_ZONES[Zone.MANA].center
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)

    window.press(pygame.K_ESCAPE)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONUP, button=pygame.BUTTON_LEFT, pos=end))
    window.frames()

    assert window.sent == []


def test_losing_the_focus_lets_go_of_the_card():
    table = Table(Phase.MANA, {"hand": ["Flux"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Flux"))

    pygame.event.post(pygame.Event(pygame.WINDOWFOCUSLOST, window=None))
    window.frames()

    assert window.screen.controls.moves.holding is None


@pytest.mark.parametrize("end", [(-40, 500), (2500, 700), (513, 1200)])
def test_mouse_released_outside_the_window_plays_nothing(end):
    table = Table(Phase.MANA, {"hand": ["Flux"]})
    window = MatchWindow(table)

    window.drag(window.card_position(table.mine("Flux")), end)

    assert window.sent == []
    assert window.screen.controls.moves.holding is None


# the match goes on while the player is holding something


def test_an_update_while_a_card_is_held_lets_go_of_it_and_the_button_that_comes_up_plays_nothing():
    table = Table(Phase.MANA, {"hand": ["Flux"]})
    window = MatchWindow(table)
    start = window.card_position(table.mine("Flux"))
    pygame.mouse.set_pos(start)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)
    pygame.mouse.set_pos(OWN_ZONES[Zone.MANA].center)
    pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=OWN_ZONES[Zone.MANA].center, rel=(1, 1), buttons=(1, 0, 0)))
    window.frames(1)
    assert window.screen.controls.moves.carrying

    # the turn ends, as it does when the time runs out
    table.match.time_out(ME)
    window.match_changed()
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONUP, button=pygame.BUTTON_LEFT, pos=OWN_ZONES[Zone.MANA].center))
    window.frames()

    assert window.screen.controls.moves.holding is None
    assert window.sent == []


def test_an_update_while_an_arrow_is_aimed_takes_it_back():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    assert window.screen.controls.moves.aiming

    table.match.time_out(ME)
    window.match_changed()

    assert not window.screen.controls.moves.aiming and window.screen.controls.moves.holding is None
    assert window.sent == []


def test_an_update_while_a_defender_is_held_lets_go_of_it():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)
    window.click_card(table.theirs("Jugguro, The Protector"))
    assert window.screen.controls.moves.holding

    # the time to block runs out, and the server answers for the player
    table.match.time_out(OPPONENT)
    window.receive(m.MatchUpdate((), view_for(table.match, OPPONENT)))

    assert window.screen.controls.moves.holding is None
    # the block was answered, and what comes next is asked on its own
    assert window.screen.controls.view.decision.kind is not DecisionKind.BLOCK


# the opponent goes away while the player chooses


def choosing_windows():
    ejzif = Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux", "Zrul"]})
    ejzif.play("Ejzif")
    baraq = Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta"]})
    baraq.play("Baraq")
    revealed = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life", "Flux"]})
    revealed.attack_safeguards("Zrul", 1)
    blocking = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Jugguro, The Protector"]})
    blocking.attack_safeguards("Zrul", 1)
    ordering = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"safeguards": ["Flux", "June", "Baraq"]})
    ordering.attack_safeguards("Rockoz", 1, 2)
    return {
        "cards of a graveyard": (ejzif, ME),
        "cards of the board": (baraq, ME),
        "a broken safeguard": (revealed, OPPONENT),
        "a block": (blocking, OPPONENT),
        "the order of safeguards": (ordering, OPPONENT),
    }


@pytest.mark.parametrize("name", list(choosing_windows()))
def test_a_choice_waits_while_the_opponent_is_gone_and_goes_on_when_they_are_back(name):
    table, player = choosing_windows()[name]
    window = MatchWindow(table, player)
    controls = window.screen.controls
    asked = controls.prompt
    assert asked and (
        controls.buttons or controls.clickable or controls.moves.can_pick_up(controls.view.decision.source)
    )

    window.receive(m.OpponentDisconnected(40))

    assert not controls.buttons and not controls.clickable
    assert controls.moves.holding is None
    assert window.shows("to come back")
    window.receive(m.OpponentReconnected())

    assert controls.prompt == asked
    assert controls.buttons or controls.clickable or controls.moves.can_pick_up(controls.view.decision.source)
    assert not window.shows("to come back")


@pytest.mark.parametrize("name", list(choosing_windows()))
def test_a_player_who_rejoins_in_the_middle_of_a_choice_can_make_it(name):
    """A window that is opened for a rejoined match is shown the match as it stands, with the choice."""
    table, player = choosing_windows()[name]
    window = MatchWindow(table, player)

    window.frames(3)

    controls = window.screen.controls
    assert controls.view.decision and controls.view.decision.player == player
    assert controls.choice
    assert window.shows(controls.choice.prompt[:30])
    answers = {
        "cards of a graveyard": lambda: (window.click_card(table.mine("Flux", "graveyard")), window.click("Confirm")),
        "cards of the board": lambda: window.click_card(table.theirs("Zrul")),
        "a broken safeguard": lambda: window.click("Take it to your hand"),
        "a block": lambda: window.click("Don't block"),
        "the order of safeguards": lambda: (
            window.click_card(*table.safeguards(2, 1)),
            window.click("Confirm"),
        ),
    }

    answers[name]()

    assert [type(request) for request in window.sent] == [m.Answer]


def test_escape_takes_the_selection_of_mana_back():
    table = Table(Phase.SUMMON)
    window = MatchWindow(table)
    window.click_card(table.mine("June", "mana"))
    assert window.screen.controls.moves.selected

    window.press(pygame.K_ESCAPE)

    assert window.screen.controls.moves.selected == []


def test_space_passes_no_phase():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}))

    window.press(pygame.K_SPACE)

    assert window.sent == []


def test_cursor_shows_what_letting_go_would_do():
    table = Table(mine={"hand": ["Jollish"], "mana": ["June"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Jollish"))

    assert cursor_at(window, OWN_ZONES[Zone.BATTLE].center) == Cursor.GRABBING
    assert cursor_at(window, OPPONENT_ZONES[Zone.BATTLE].center) == Cursor.GRABBING_FORBIDDEN
    assert cursor_at(window, window.card_position(table.mine("June", "mana"))) == Cursor.POINT
    own_mana = OWN_ZONES[Zone.MANA]
    assert cursor_at(window, (own_mana.right - 20, own_mana.centery)) == Cursor.GRABBING_FORBIDDEN


def test_cursor_forbids_the_battle_zone_for_a_card_that_cant_be_paid():
    table = Table(Phase.MANA, {"hand": ["Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Baraq"))

    assert cursor_at(window, OWN_ZONES[Zone.BATTLE].center) == Cursor.GRABBING_FORBIDDEN
    assert cursor_at(window, OWN_ZONES[Zone.MANA].center) == Cursor.GRABBING


@pytest.mark.parametrize(
    "position", [OWN_ZONES[Zone.BATTLE].center, OWN_ZONES[Zone.MANA].center, (700, 530), (1100, 300), (966, 600)]
)
def test_held_card_stays_a_card_of_the_hand_right_under_the_mouse(position):
    table = Table(mine={"hand": ["Jollish"], "battle": ["Zrul"] * 3, "mana": ["June"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Jollish"))
    window.hover(position)

    carried = window.screen.carried(position)

    assert carried.rect.center == position
    assert (carried.face, carried.size) == (Face.FULL, layout.card_size(layout.HAND_WIDTH))
    assert carried.angle == layout.held_tilt(position)


def test_held_card_leans_with_where_it_is_moved():
    table = Table(mine={"hand": ["Jollish"], "mana": ["June"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Jollish"))

    angles = []
    for x in (400, 966, 1500):
        window.hover((x, 601))
        angles.append(window.screen.carried((x, 601)).angle)

    assert angles[0] < -20 and angles[1] == 0 and angles[2] > 20


def test_battle_zone_makes_no_room_while_a_card_is_held_over_it():
    table = Table(mine={"hand": ["Jollish"], "battle": ["Zrul"], "mana": ["June"]})
    window = MatchWindow(table)
    zrul = table.mine("Zrul", "battle")

    def zrul_rect():
        return next(placed.rect for placed in window.screen.board.cards if placed.view.uid == zrul)

    before = zrul_rect()
    window.click_card(table.mine("Jollish"))
    window.hover(OWN_ZONES[Zone.BATTLE].center)

    assert window.screen.controls.moves.over is Area.BATTLE
    assert Zone.BATTLE in glowing_zones(window.screen.controls)
    assert zrul_rect() == before


def dropped_and_played(window, table, uid, zone):
    """Lets go of the card over the zone, and the match plays it."""
    window.watches_animations = True
    window.app.notices.hide(Notice.AUTOMATIC_PAYMENT)
    window.drag(window.card_position(uid), OWN_ZONES[zone].center)
    [request] = window.sent
    if zone is Zone.MANA:
        events = table.match.play_mana(ME, uid)
    else:
        events = table.match.play_card(ME, uid, request.mana)
    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(table.match, ME)))
    # past the mana that pays, to where the card moves
    stage = window.screen._stage
    while not (isinstance(stage._steps[0], Glide) and stage._steps[0]._moves):
        stage.advance(stage._steps[0].duration)
    return stage._steps[0]


@pytest.mark.parametrize("zone, face, width", [(Zone.BATTLE, Face.COMPACT, 140)])
def test_dropped_card_travels_as_a_card_of_the_hand_to_its_place_and_only_then_takes_the_face_of_the_zone(
    zone, face, width
):
    phase = Phase.SUMMON if zone is Zone.BATTLE else Phase.MANA
    table = Table(phase, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    qroax = table.mine("Qroax")

    glide = dropped_and_played(window, table, qroax, zone)

    [(start, end)] = glide._travels
    assert (start.face, start.size) == (Face.FULL, layout.card_size(layout.HAND_WIDTH))
    assert start.center == OWN_ZONES[zone].center
    place = next(placed for placed in Board(glide.after).cards if placed.view.uid == qroax and placed.zone is zone)
    assert (end.face, end.center, end.size) == (Face.FULL, pygame.Vector2(place.rect.center), place.size)
    assert end.size[0] == width
    # the board after it shows the card in its zone
    assert place.face is face


def test_card_dropped_on_the_mana_zone_condenses_where_it_was_let_go_and_travels_as_a_mana_card():
    table = Table(Phase.MANA, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    qroax = table.mine("Qroax")

    play = dropped_and_played(window, table, qroax, Zone.MANA)

    [(start, full, mana, end)] = play._condensing
    assert (full.face, full.size, full.center) == (Face.FULL, layout.card_size(layout.HAND_WIDTH), start.center)
    assert full.center == OWN_ZONES[Zone.MANA].center and mana.face is Face.MANA
    place = next(placed for placed in Board(play.after).cards if placed.view.uid == qroax)
    assert (end.face, end.center, end.size[0]) == (Face.MANA, pygame.Vector2(place.rect.center), 88)


def moves_of(window, uid):
    """The steps that move the card, in the order they are shown, running or waiting."""
    stage = window.screen._stage
    steps = [stage.current, *list(stage._steps)[1:]] if stage.current else []
    return [step for step in steps if isinstance(step, Glide) and any(uid in (m.uid, m.new_uid) for m in step._moves)]


def test_spell_dropped_from_the_hand_flies_to_the_graveyard_from_where_it_lies_and_not_from_where_it_was_let_go():
    table = Table(mine={"hand": ["Belfry Squall"]}, theirs={"battle": ["Flux", "Hulor"]})
    window = MatchWindow(table)
    belfry = table.mine("Belfry Squall")

    dropped_and_played(window, table, belfry, Zone.BATTLE)

    moves = moves_of(window, belfry)
    # into the battle zone from where it was let go, then into the graveyard from the battle zone
    assert [move._lifted is not None for move in moves] == [True, False]


def test_card_let_go_on_the_battle_zone_is_drawn_once_on_its_way_and_not_left_where_it_was_let_go():
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    qroax = table.mine("Qroax")
    glide = dropped_and_played(window, table, qroax, Zone.BATTLE)
    let_go = OWN_ZONES[Zone.BATTLE].center
    place = next(placed for placed in Board(glide.after).cards if placed.view.uid == qroax)
    # halfway through its flight, before it arrives and changes into the card of the battle zone
    window.screen._stage.advance(glide.timeline.parts[0].seconds / 2)
    drawn = []
    card = window.app.painter.card

    def recording(printed, face, center, *arguments, **options):
        if printed and printed.name == "Qroax":
            drawn.append(tuple(map(round, center)))
        card(printed, face, center, *arguments, **options)

    window.app.painter.card = recording
    window.app.draw()

    [center] = drawn
    assert center != let_go and center != place.rect.center
    assert min(let_go[0], place.rect.centerx) <= center[0] <= max(let_go[0], place.rect.centerx)


def test_cards_of_the_battle_zone_make_room_for_the_card_that_was_let_go():
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2, "battle": ["Jollish"]})
    window = MatchWindow(table)
    jollish = table.mine("Jollish", "battle")

    glide = dropped_and_played(window, table, table.mine("Qroax"), Zone.BATTLE)

    start, end = glide._shifts[jollish]
    assert end.center.x < start.center.x


def test_dropped_card_flies_from_where_it_was_let_go():
    table = Table(Phase.MANA, {"hand": ["Flux"], "mana": ["June"]})
    window = MatchWindow(table)
    window.watches_animations = True
    flux, end = table.mine("Flux"), (560, 760)
    window.drag(window.card_position(flux), end)

    events = table.match.play_mana(ME, flux)
    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(table.match, ME)))

    [(start, _)] = window.screen._stage._steps[0]._travels
    assert tuple(start.center) == end


# questions


def drop_that_asks_three_times():
    table = Table(Phase.MANA, {"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4})
    window = MatchWindow(table)
    window.drop_card(table.mine("Elemental Burn"), Zone.BATTLE)
    return window


def test_questions_are_notices_one_after_the_other_each_with_its_own_box():
    window = drop_that_asks_three_times()
    titles = []

    for go_on in ("Play and skip mana", "Pay", "Play anyway"):
        assert window.sent == []
        assert window.app.dialog.hide_box.text == "Don't ask again"
        assert not window.app.dialog.hide_box.is_checked
        titles.append(window.app.dialog.title)
        window.answer(go_on)

    assert titles == ["Skip mana?", "Mana chosen for you", "Nothing to target"]
    assert window.app.dialog is None
    assert [request.advance for request in window.sent] == [True]


def test_each_box_hides_only_its_own_question():
    window = drop_that_asks_three_times()
    window.answer("Play and skip mana")
    window.click_at(window.app.dialog.hide_box.rect.center)
    window.answer("Pay")

    window.click("Cancel")

    assert Notice.AUTOMATIC_PAYMENT in window.app.notices
    assert Notice.SKIP_MANA not in window.app.notices and Notice.SPELL_WITHOUT_TARGETS not in window.app.notices


def test_second_click_of_a_double_click_answers_no_question():
    window = drop_that_asks_three_times()
    first = window.app.dialog

    window.click_at(first.buttons[0].rect.center)
    window.press(pygame.K_RETURN)
    assert window.app.dialog is first

    window.answer("Play and skip mana")
    second = window.app.dialog
    window.click_at(second.buttons[0].rect.center)
    assert window.app.dialog is second


def test_question_can_be_canceled_at_once():
    window = drop_that_asks_three_times()

    window.press(pygame.K_ESCAPE)

    assert window.app.dialog is None
    assert window.sent == []


def test_labels_of_a_question_fit_on_its_buttons():
    window = drop_that_asks_three_times()
    buttons = window.app.dialog.buttons
    font = style.font(style.Typeface.DISPLAY, 18)

    for button in buttons:
        assert font.size(button.text)[0] <= button.rect.width - 22, button.text
    assert not buttons[0].rect.colliderect(buttons[1].rect)
    assert all(window.app.dialog.rect.contains(button.rect) for button in buttons)


def test_question_closes_when_the_turn_runs_out():
    window = drop_that_asks_three_times()
    events = window.table.match.time_out(ME)

    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(window.table.match, ME)))

    assert window.app.dialog is None
    assert window.sent == []


def test_question_closes_when_the_match_pauses():
    window = drop_that_asks_three_times()

    window.receive(m.OpponentDisconnected(50))

    assert window.app.dialog is None


def test_question_about_surrendering_stays_when_the_turn_runs_out():
    window = MatchWindow(Table(Phase.MANA))
    window.click("Surrender")
    events = window.table.match.time_out(ME)

    window.receive(m.MatchUpdate(tuple(event.seen_by(ME) for event in events), view_for(window.table.match, ME)))

    assert window.app.dialog.title == "Surrender"


# auto-advance


def test_empty_phase_passes_by_itself():
    window = MatchWindow(Table(Phase.MANA), auto_advance=True)

    assert window.sent == [m.NextPhase()]


def test_phase_with_something_to_do_never_passes_by_itself():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}), auto_advance=True)
    window.frames(100)

    assert window.sent == []


def open_settings(window):
    window.click("Settings")
    assert window.shows("When a safeguard of yours is broken")


def test_auto_advance_is_switched_in_the_settings_and_advances_at_once():
    window = MatchWindow(Table(Phase.MANA))
    assert window.sent == []
    open_settings(window)

    window.click("Auto-advance")

    assert window.app.preferences.auto_advance
    assert window.sent == [m.NextPhase()]
    window.click("Auto-advance")
    assert not window.app.preferences.auto_advance


def test_settings_close_with_the_button_and_with_escape():
    window = MatchWindow(Table(Phase.MANA))

    open_settings(window)
    window.click("Close")
    assert not window.shows("When a safeguard of yours is broken")
    open_settings(window)
    window.press(pygame.K_ESCAPE)

    assert not window.shows("When a safeguard of yours is broken")
    open_settings(window)


def test_nothing_of_the_match_takes_a_click_while_the_settings_are_open():
    table = Table(Phase.MANA, {"hand": ["Flux"]})
    window = MatchWindow(table)
    open_settings(window)

    window.click_at(window.button("Skip mana").rect.center)

    assert window.sent == []


def test_broken_safeguards_are_asked_about_every_time_by_default():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)

    assert window.app.preferences.safeguard_asking is SafeguardAsking.ALWAYS
    assert window.sent == []


def test_broken_safeguard_goes_to_the_hand_without_asking_once_the_player_never_wants_to_be_asked():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)
    assert window.shows("Decadence of Life")
    assert window.sent == []
    open_settings(window)

    window.click("Never ask me")

    assert window.app.preferences.safeguard_asking is SafeguardAsking.NEVER
    assert window.sent == [m.Answer((), 1)]


def test_asking_only_for_safeguard_active_says_first_that_the_opponent_can_tell():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)
    open_settings(window)

    window.click("Ask only for Safeguard Active")
    assert window.app.dialog.text.startswith("Your opponent will be able to tell")
    window.answer("Cancel")
    assert window.app.preferences.safeguard_asking is SafeguardAsking.ALWAYS
    assert window.sent == []
    window.click("Ask only for Safeguard Active")
    window.answer("Turn it on")

    assert window.app.preferences.safeguard_asking is SafeguardAsking.SAFEGUARD_ACTIVE
    # Flux could not be played, so it goes to the hand
    assert window.sent == [m.Answer((), 1)]
    # the settings are still open behind the question
    assert window.shows("When a safeguard of yours is broken")


def test_the_warning_about_safeguard_active_can_be_dismissed_for_good():
    window = MatchWindow(Table(Phase.MANA))
    open_settings(window)
    window.click("Ask only for Safeguard Active")
    window.click_at(window.app.dialog.hide_box.rect.center)
    window.answer("Turn it on")
    assert Notice.SAFEGUARD_ACTIVE_TELLS in window.app.notices

    window.click("Ask me every time")
    window.click("Ask only for Safeguard Active")

    assert window.app.dialog is None
    assert window.app.preferences.safeguard_asking is SafeguardAsking.SAFEGUARD_ACTIVE


def test_the_warning_is_not_shown_when_choosing_the_other_ways_of_being_asked():
    window = MatchWindow(Table(Phase.MANA))
    open_settings(window)

    window.click("Never ask me")
    assert window.app.dialog is None
    window.click("Ask me every time")

    assert window.app.dialog is None
    assert window.app.preferences.safeguard_asking is SafeguardAsking.ALWAYS


def test_setting_that_can_not_be_saved_says_so_and_still_works(tmp_path, caplog):
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}))
    window.app.preferences = Preferences(tmp_path / "no_such_folder" / "preferences.json")
    window.frames()
    open_settings(window)

    window.click("Auto-advance")

    assert window.app.dialog.text.startswith("Your choice could not be saved on this computer")
    assert not window.app.preferences.auto_advance


def test_advancing_waits_for_open_graveyards():
    window = MatchWindow(Table(Phase.MANA, {"graveyard": ["Flux"]}))
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    window.app.preferences.set_auto_advance(True)
    window.frames()
    assert window.sent == []

    window.click("Close")

    assert window.sent == [m.NextPhase()]


def test_advancing_waits_for_an_open_dialog():
    window = MatchWindow(Table(Phase.MANA))
    window.click("Surrender")
    window.app.preferences.set_auto_advance(True)
    window.frames()
    assert window.sent == []

    window.click("Cancel")

    assert window.sent == [m.NextPhase()]


def test_advancing_waits_for_the_animations():
    table = Table(Phase.ATTACK, theirs={"deck": []})
    window = MatchWindow(table, OPPONENT, auto_advance=True)
    window.watches_animations = True
    events = table.match.end_turn(ME)

    window.receive(m.MatchUpdate(tuple(event.seen_by(OPPONENT) for event in events), view_for(table.match, OPPONENT)))
    assert window.screen._stage.is_busy
    assert window.sent == []
    window.watches_animations = False
    window.frames()

    assert window.sent == [m.NextPhase()]


def test_end_turn_takes_no_click_at_first_when_the_phases_passed_by_themselves_under_the_mouse():
    table = Table(Phase.MANA, {"mana": []})
    window = MatchWindow(table, auto_advance=True)
    window.hover(layout.PASS_BUTTON.center)
    table.match.next_phase(ME)
    window.match_changed()
    table.match.next_phase(ME)
    window.match_changed()
    assert window.sent == [m.NextPhase(), m.NextPhase()]

    window.click_at(window.button("End turn").rect.center)

    assert window.sent == [m.NextPhase(), m.NextPhase()]


# the ribbon


def ribbon_texts(window):
    screen = Written()
    window.screen._draw_ribbon(Painter(screen))
    return screen.drawn


@pytest.mark.parametrize("phase", list(Phase))
def test_ribbon_is_not_there_while_there_is_nothing_to_say(phase):
    assert ribbon_texts(MatchWindow(Table(phase, {"hand": ["Flux"], "battle": ["Zrul"]}))) == []


def test_ribbon_is_there_while_the_player_is_asked():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)

    assert ribbon_texts(MatchWindow(table, OPPONENT))
    assert ribbon_texts(MatchWindow(table, ME))


def test_ribbon_gives_the_reason_of_a_refusal_for_five_seconds():
    table = Table(Phase.SUMMON, {"hand": ["Baraq"], "mana": ["June"]})
    window = MatchWindow(table)
    # the refused card flies back, and the seconds of the test are not to be skipped with it
    window.watches_animations = True

    window.drop_card(table.mine("Baraq"), Zone.BATTLE)

    assert window.shows("Baraq can't be played: needs 7 mana.")
    window.frames(240)
    assert window.shows("Baraq can't be played: needs 7 mana.")
    window.frames(20)
    assert not window.shows("can't be played")
    assert ribbon_texts(window) == []


# a broken safeguard that is looked at


def revealed_window(safeguard="Decadence of Life"):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [safeguard, "Hulor"]})
    table.attack_safeguards("Zrul", 1)
    return table, MatchWindow(table, OPPONENT)


def test_settings_are_drawn_over_everything_also_over_a_revealed_safeguard_and_a_held_card(monkeypatch):
    table, window = revealed_window()
    # turned face up
    window.screen._reveal_time = REVEAL_TIME
    window.screen._open_settings()
    order = []
    monkeypatch.setattr(match_screen.skin, "draw_settings", lambda *arguments: order.append("settings"))
    monkeypatch.setattr(match_screen, "_draw_lifted", lambda *arguments, **options: order.append("card"))
    monkeypatch.setattr(match_screen, "draw_tooltip", lambda *arguments: order.append("tooltip"))

    window.app.draw()

    assert "card" in order
    assert order.count("settings") == 1 and order[-1] == "settings"


def test_revealed_safeguard_lies_large_beside_the_ribbon_and_not_in_its_place():
    table, window = revealed_window()
    uid = window.screen.controls.view.decision.source

    large = window.screen.pointer.card_at(layout.REVEALED.center)

    assert (large.view.uid, large.view.card, large.rect) == (uid, BY_NAME["Decadence of Life"].id, layout.REVEALED)
    assert large.face is Face.FULL and large.rect.width >= 240
    # where it lay, there is nothing to pick up
    assert window.screen.pointer.card_at(window.card_position(uid)) in (None, large)
    screen = Written()
    window.screen._draw_ribbon(Painter(screen))
    assert all(rect.left >= layout.REVEALED.right for _, rect in screen.drawn if rect.height < 45)


def test_revealed_safeguard_grows_from_its_place_to_the_place_beside_the_ribbon():
    table, window = revealed_window()
    uid = window.screen.controls.view.decision.source
    slot = rect_of(window, uid)
    assert slot.width < layout.REVEALED.width

    window.screen._reveal_time = 0.0
    first = window.screen._reveal_flight()
    assert (first.rect.center, first.size) == (slot.center, slot.size)
    assert first.view.card == BY_NAME["Decadence of Life"].id and first.face is Face.FULL

    window.frames(8)
    middle = window.screen._reveal_flight()
    assert slot.center != middle.rect.center != layout.REVEALED.center
    assert slot.width < middle.size[0] < layout.REVEALED.width
    for axis in ("centerx", "centery"):
        ends = sorted((getattr(slot, axis), getattr(layout.REVEALED, axis)))
        assert ends[0] < getattr(middle.rect, axis) < ends[1]

    window.frames(40)
    last = window.screen._reveal_flight()
    assert (last.rect, last.size) == (layout.REVEALED, layout.REVEALED.size)


def what_the_reveal_draws(window, monkeypatch, seconds):
    """At this time of the reveal: whether the back or the face of the safeguard is drawn, and how wide."""
    drawn = []
    monkeypatch.setattr(
        Painter,
        "safeguard",
        lambda painter, number, center, size, *arguments, **options: drawn.append(("back", size[0])),
    )
    original = Painter.card

    def card(painter, printed, face, center, size, *arguments, **options):
        # not the larger one of the panel at the left
        if printed is not None and printed.name == "Decadence of Life" and size[0] <= layout.REVEALED.width:
            drawn.append(("face", size[0]))
        return original(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", card)
    window.screen._reveal_time = seconds
    window.app.draw()
    monkeypatch.undo()
    return drawn


def test_revealed_safeguard_turns_face_up_on_its_way(monkeypatch):
    table, window = revealed_window()
    uid = window.screen.controls.view.decision.source
    slot = rect_of(window, uid)

    start = what_the_reveal_draws(window, monkeypatch, 0.0)
    early = what_the_reveal_draws(window, monkeypatch, REVEAL_TIME * 0.3)
    late = what_the_reveal_draws(window, monkeypatch, REVEAL_TIME * 0.8)
    there = what_the_reveal_draws(window, monkeypatch, REVEAL_TIME)

    # the other safeguards lie in their slots, as wide as it was there
    assert not [kind for kind, _ in start if kind == "face"]
    assert not [kind for kind, _ in early if kind == "face"]
    assert [width for kind, width in early if kind == "back" and width != slot.width]
    # its face, still narrow as it turns, then whole
    assert [width for kind, width in late if kind == "face" and width < layout.REVEALED.width]
    assert ("face", layout.REVEALED.width) in there


def test_revealed_safeguard_is_dragged_to_the_battle_zone_or_the_hand():
    for zone, answer in ((Zone.BATTLE, lambda uid: (uid,)), (Zone.HAND, lambda uid: ())):
        table, window = revealed_window()
        uid = window.screen.controls.view.decision.source

        window.drag(layout.REVEALED.center, OWN_ZONES[zone].center)

        assert window.sent == [m.Answer(answer(uid), 1)]


def test_revealed_safeguard_is_moved_by_clicking_it_and_then_where_it_goes():
    table, window = revealed_window("Flux")

    window.click_at(layout.REVEALED.center)
    window.click_at(OWN_ZONES[Zone.HAND].center)

    assert window.sent == [m.Answer((), 1)]


def test_the_places_for_a_revealed_safeguard_light_up_and_only_those_that_it_can_go_to():
    for safeguard, zones in (("Decadence of Life", {Zone.BATTLE, Zone.HAND}), ("Flux", {Zone.HAND})):
        table, window = revealed_window(safeguard)

        assert set(board.zone_lights(window.screen.controls)) == zones


def test_cursor_over_a_revealed_safeguard_is_the_hand_and_it_is_carried_to_where_it_goes():
    table, window = revealed_window("Flux")

    assert cursor_at(window, layout.REVEALED.center) == Cursor.GRAB
    window.click_at(layout.REVEALED.center)
    assert cursor_at(window, OWN_ZONES[Zone.HAND].center) == Cursor.GRABBING
    assert cursor_at(window, OWN_ZONES[Zone.BATTLE].center) == Cursor.GRABBING_FORBIDDEN


# what a creature is now


def boosted_table():
    table = Table(mine={"battle": ["Zrul", "Flux"]}, theirs={"battle": ["Hulor"]})
    zrul = table.match.zones[ME]["battle"][0]
    zrul.modifiers.append(Modifier(source=zrul.uid, power=1500))
    hulor = table.match.zones[OPPONENT]["battle"][0]
    hulor.modifiers.append(Modifier(source=zrul.uid, prevents_blocking=True))
    return table


def drawn_board(window, monkeypatch):
    painter = Painter(Written())
    cards, images = [], []
    monkeypatch.setattr(painter, "card", lambda card, face, *a, **k: cards.append((card and card.name, k.get("power"))))
    image = painter.image
    monkeypatch.setattr(painter, "image", lambda name, *a, **k: images.append(name) or image(name, *a, **k))
    window.screen.board.draw(painter, window.screen.controls, None)
    return cards, images


def test_creatures_of_the_battle_zone_show_the_power_that_they_have_now(monkeypatch):
    window = MatchWindow(boosted_table())

    cards, _ = drawn_board(window, monkeypatch)

    assert ("Zrul", 4500) in cards and ("Flux", 4000) in cards and ("Hulor", 3000) in cards


def test_a_defender_that_can_not_block_shows_the_shield_crossed_in_place_of_its_own_icon(monkeypatch):
    table = boosted_table()
    window = MatchWindow(table)

    _, images = drawn_board(window, monkeypatch)

    # Hulor is the only Defender, and its mark is the crossed one; nothing else is added
    assert images.count("icons/icon_cannot_block.png") == 1
    assert images.count("icons/icon_defender.png") == 0
    assert images.count("icons/icon_cannot_attack.png") == 1


def test_a_creature_without_defender_that_can_not_block_shows_nothing_for_it(monkeypatch):
    table = Table(mine={"battle": ["Zrul"]})
    table.match.zones[ME]["battle"][0].modifiers.append(Modifier(source=1, prevents_blocking=True))
    window = MatchWindow(table)

    _, images = drawn_board(window, monkeypatch)

    assert "icons/icon_cannot_block.png" not in images and "icons/icon_defender.png" not in images


def test_what_an_aura_does_is_told_in_green_when_it_helps_and_in_red_when_it_harms(monkeypatch):
    table = boosted_table()
    window = MatchWindow(table)
    boosted = table.match.zones[ME]["battle"][0]
    boosted.modifiers.append(Modifier(source=boosted.uid, power=-500))
    window.match_changed()
    screen = window.screen

    hulor = screen._describe_auras(screen.controls.state(table.theirs("Hulor")))
    zrul = screen._describe_auras(screen.controls.state(table.mine("Zrul")))

    assert hulor == (Aura("It can't block until the end of the turn.", good=False),)
    # the card that gives it is named when it can be seen
    assert zrul == (
        Aura("+1500 power until the end of the turn, from Zrul.", good=True),
        Aura("-500 power until the end of the turn, from Zrul.", good=False),
    )
    assert screen._describe_auras(None) == ()
    # what is not an aura stays among the notes
    assert _describe_state(screen.board.view.own.battle[0]) == ()


def test_the_keywords_of_the_inspector_are_those_that_the_creature_has_now(monkeypatch):
    table = boosted_table()
    window = MatchWindow(table)
    painter = Painter(Written())
    drawn = []
    monkeypatch.setattr(painter, "image", lambda name, rect, *a, **k: drawn.append((name, k.get("color"))))
    monkeypatch.setattr(painter, "text", lambda text, *a, **k: drawn.append((text, k.get("color") or a[2:3])))
    monkeypatch.setattr(painter, "fill", lambda rect, color, *a: drawn.append(("strike", color)))
    window.hover(window.card_position(table.theirs("Hulor")))
    window.frames()

    window.screen._preview.draw(painter)

    # the Defender is cancelled: crossed shield in red, its name struck through, and no icon of a Defender
    assert ("icons/icon_cannot_block.png", style.DANGER) in drawn
    assert ("strike", style.DANGER) in drawn
    assert not [name for name, _ in drawn if name == "icons/icon_defender.png"]


def test_a_granted_keyword_is_green_and_a_cancelled_defender_is_a_red_crossed_shield_on_the_card(monkeypatch):
    zrul = BY_NAME["Zrul"]
    placed = layout.PlacedCard(
        view_for(Table(mine={"battle": ["Zrul"]}).match, ME).own.battle[0],
        Zone.BATTLE,
        pygame.Rect(0, 0, 140, 196),
        (140, 196),
        Face.COMPACT,
    )
    painter = Painter(Written())
    drawn = []
    monkeypatch.setattr(painter, "image", lambda name, rect, *a, **k: drawn.append((name, str(k.get("color")))))

    def marks(abilities, cannot_block):
        drawn.clear()
        state = CardState(placed.view.uid, 3000, abilities, 0, (), cannot_block, 3)
        board_module._draw_marks(painter, placed, zrul, "white", state)
        return [call for call in drawn if call[0] != "ui/icon_button.png"]

    assert marks((Ability.RUSH, Ability.DEFENDER), False) == [
        ("icons/icon_defender.png", str(pygame.Color(style.GOOD))),
        ("icons/icon_rush.png", str(pygame.Color(style.KEYWORD))),
    ]
    assert marks((Ability.RUSH, Ability.DEFENDER), True) == [
        ("icons/icon_cannot_block.png", str(pygame.Color(style.DANGER))),
        ("icons/icon_rush.png", str(pygame.Color(style.KEYWORD))),
    ]


def test_effects_that_last_are_listed_under_the_title_aura_with_no_empty_row_between_them(monkeypatch):
    painter = Painter(Written())
    drawn = []
    monkeypatch.setattr(
        painter,
        "paragraph",
        lambda text, rect, *a, **k: drawn.append(("paragraph", text, pygame.Rect(rect), a[1] if len(a) > 1 else None)),
    )
    monkeypatch.setattr(painter, "text", lambda text, *a, **k: drawn.append(("text", text, a[0])))
    monkeypatch.setattr(painter, "image", lambda name, rect, *a, **k: drawn.append(("image", name, pygame.Rect(rect))))
    auras = (
        Aura("It can't block until the end of the turn.", good=False),
        Aura("+1000 power until the end of the turn.", good=True),
    )
    inspector = match_panels.Inspector()
    inspector.show(BY_NAME["Glynrid"], (), None, auras)

    inspector.draw(painter)

    title = next(call for call in drawn if call[:2] == ("text", "Aura"))
    icon = next(call for call in drawn if call[:2] == ("image", f"icons/{AURA_ICON}.png"))
    lines = [call for call in drawn if call[0] == "paragraph" and call[1] in [aura.text for aura in auras]]
    first, second = [line[2] for line in lines]
    assert abs(icon[2].centery - title[2][1]) <= 4
    # each takes the rows of its own text, and there is only a little air between them
    assert first.top > title[2][1] and 0 <= second.top - first.bottom <= 2
    assert first.height == round(painter.paragraph_height(auras[0].text, 260, 17) + 2)
    # red for what harms, green for what helps
    assert [line[3] for line in lines] == [style.DANGER, style.GOOD]


def test_the_inspector_shows_the_power_of_a_creature_that_the_mouse_is_on():
    table = boosted_table()
    window = MatchWindow(table)

    window.hover(window.card_position(table.mine("Zrul", "battle")))

    assert window.screen._preview.power == 4500
    window.hover(window.card_position(table.mine("Flux", "battle")))
    assert window.screen._preview.power == 4000


def test_ribbon_is_hardly_transparent_whatever_it_says(monkeypatch):
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}))
    window.screen._ribbon_look = lambda: ("The attack goes on.", False, False)
    drawn = []
    painter = Painter(Written())
    nine_slice = painter.nine_slice
    monkeypatch.setattr(
        painter, "nine_slice", lambda *a, **k: drawn.append((a[0], k.get("opacity", 1.0))) or nine_slice(*a, **k)
    )

    window.screen._draw_ribbon(painter)

    assert drawn == [("banner_3slice", pytest.approx(0.95))]


# the cursor


def test_cursor_shows_what_a_click_would_do():
    table = Table(Phase.MANA, {"hand": ["Flux"]}, {"battle": ["Baraq"]})
    window = MatchWindow(table)

    def cursor_at(position):
        window.hover(position)
        return window.app.display.cursor

    assert cursor_at(window.card_position(table.mine("Flux"))) == Cursor.GRAB
    assert cursor_at(window.card_position(table.mine("June", "mana"))) == Cursor.POINT
    assert cursor_at(OWN_ZONES[Zone.GRAVEYARD].center) == Cursor.POINT
    assert cursor_at(window.button("Skip mana").rect.center) == Cursor.POINT
    assert cursor_at(window.screen.chat.field.rect.center) == Cursor.TEXT
    assert cursor_at(window.card_position(table.theirs("Baraq"))) == Cursor.INSPECT
    assert cursor_at(window.card_position(table.safeguards(1)[0])) == Cursor.DEFAULT
    assert cursor_at(OWN_ZONES[Zone.BATTLE].center) == Cursor.DEFAULT


def test_cursor_points_only_at_what_can_be_chosen_while_the_graveyards_are_open():
    table = Table(Phase.MANA, {"hand": ["Flux"], "graveyard": ["Baraq"]})
    window = MatchWindow(table)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    window.hover(window.card_position(table.mine("Baraq")))

    assert window.app.display.cursor == Cursor.INSPECT


# graveyards


def graveyard_window(player=ME):
    table = Table(mine={"graveyard": ["Baraq", "June"]}, theirs={"graveyard": ["Flux"]})
    return MatchWindow(table, player)


@pytest.mark.parametrize("player", [ME, OPPONENT])
@pytest.mark.parametrize("zones", [OWN_ZONES, OPPONENT_ZONES])
def test_both_graveyards_can_be_opened_at_any_time(player, zones):
    window = graveyard_window(player)
    assert not window.shows("Close")

    window.click_at(zones[Zone.GRAVEYARD].center)

    assert {placed.view.card for placed in window.screen._graveyards.cards} == {
        BY_NAME[name].id for name in ("Baraq", "June", "Flux")
    }
    window.hover(window.card_position(window.table.mine("Baraq")))
    assert window.screen._preview.card.name == "Baraq"


def test_graveyards_can_be_opened_while_the_match_is_paused():
    window = graveyard_window()
    window.receive(m.OpponentDisconnected(100))

    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    assert window.screen._graveyards


@pytest.mark.parametrize(
    "close",
    [
        lambda window: window.click("Close"),
        lambda window: window.press(pygame.K_ESCAPE),
        lambda window: window.click_at(OWN_ZONES[Zone.HAND].midbottom),
    ],
    ids=["button", "escape", "click outside"],
)
def test_closing_the_graveyards(close):
    window = graveyard_window()
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    close(window)

    assert window.screen._graveyards is None
    assert not window.shows("Close")


def test_open_graveyards_stay_open_and_up_to_date():
    window = graveyard_window()
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    table = window.table
    table.match._move(table.find(ME, "Zrul", "mana"), Zone.GRAVEYARD)

    window.match_changed()

    assert len(window.screen._graveyards.cards) == 4


def test_cards_behind_the_open_graveyards_can_not_be_clicked():
    table = Table(Phase.MANA, {"hand": ["Flux"] * 9, "graveyard": ["Baraq"]})
    window = MatchWindow(table)
    position = window.card_position(table.match.zones[ME][Zone.HAND][4].uid)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    window.click_at(position)

    assert (selected(window), window.screen.controls.moves.holding) == ([], None)


def test_choosing_from_the_graveyard_opens_it_and_closes_it_again():
    table = Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux", "Tsunami", "June"]})
    table.play("Lydia Von Stein")
    window = MatchWindow(table)
    assert window.screen._graveyards
    flux, june = table.mine("Flux"), table.mine("June", "graveyard")

    # it can be closed to look at the board, and opened again
    window.click("Close")
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    window.click_card(flux, table.mine("Tsunami"), june)
    window.click("Confirm")
    assert window.sent == [m.Answer((flux, june), 1)]


def test_graveyards_opened_for_a_choice_close_after_it():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux"]})
    table.play("Ejzif")
    window = MatchWindow(table)
    assert window.screen._graveyards
    table.choose(table.mine("Flux"))

    window.match_changed()

    assert window.screen._graveyards is None


def test_cards_of_a_graveyard_are_chosen_with_a_button_in_the_graveyard_that_counts_them():
    table = Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux", "June", "Volta"]})
    table.play("Lydia Von Stein")
    window = MatchWindow(table)
    confirm = window.button("Confirm")
    assert layout.TRAY.contains(confirm.rect)
    assert not confirm.is_enabled
    assert window.shows("Choose 2 creatures in your graveyard to return to your hand. (0 / 2)")

    window.click_card(table.mine("Flux"))
    assert window.shows("(1 / 2)")
    assert not confirm.is_enabled
    window.click_card(table.mine("June", "graveyard"))
    assert window.shows("(2 / 2)")
    assert window.sent == []
    window.click("Confirm")

    assert window.sent == [m.Answer((table.mine("Flux"), table.mine("June", "graveyard")), 1)]


def ejzif_window():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux", "Zrul"]})
    table.play("Ejzif")
    return table, MatchWindow(table)


def test_cards_of_a_graveyard_show_the_pointing_cursor_and_not_the_one_for_aiming():
    table, window = ejzif_window()

    assert cursor_at(window, window.card_position(table.mine("Flux", "graveyard"))) == Cursor.POINT


def test_no_arrow_runs_from_the_card_that_asks_while_the_cards_to_choose_are_in_a_graveyard():
    table, window = ejzif_window()
    screen = window.screen
    assert screen.overlays.choice_arrow(screen.board, (500, 500)) is None

    window.click("Close")

    assert screen.overlays.choice_arrow(screen.board, (500, 500)) is None


def test_an_arrow_runs_from_the_card_that_asks_while_the_cards_to_choose_are_on_the_board():
    table = Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta"]})
    table.play("Baraq")
    window = MatchWindow(table)

    assert window.screen.overlays.choice_arrow(window.screen.board, (500, 500)) is not None


def test_graveyards_that_were_closed_and_opened_again_close_when_the_choice_is_confirmed():
    table, window = ejzif_window()
    window.click("Close")
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    assert window.screen._graveyards

    window.click_card(table.mine("Flux", "graveyard"))
    window.click("Confirm")
    table.choose(table.mine("Flux", "graveyard"))
    window.match_changed()

    assert window.screen._graveyards is None


def test_cards_that_can_be_chosen_come_first_in_the_graveyard_without_changing_their_order():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Gulgurd", "Flux", "Baraq", "Zrul", "Hulor"]})
    table.play("Ejzif")
    window = MatchWindow(table)

    names = {card.uid: card.card.name for card in table.match.zones[ME]["graveyard"]}

    def order():
        placed = sorted(window.screen._graveyards.cards, key=lambda card: card.rect.left)
        return [names[card.view.uid] for card in placed if card.view.uid in names]

    # Gulgurd and Baraq cost too much
    assert order() == ["Flux", "Zrul", "Hulor", "Gulgurd", "Baraq"]
    window.click("Close")
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    assert order() == ["Flux", "Zrul", "Hulor", "Gulgurd", "Baraq"]


def test_graveyard_is_in_the_order_in_which_the_cards_came_once_the_choice_is_made():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Gulgurd", "Flux", "Baraq", "Zrul", "Hulor"]})
    table.play("Ejzif")
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "graveyard"))
    window.click("Confirm")
    table.choose(table.mine("Zrul", "graveyard"))
    window.match_changed()
    assert window.screen._graveyards is None

    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    names = {card.uid: card.card.name for card in table.match.zones[ME]["graveyard"]}
    placed = sorted(window.screen._graveyards.cards, key=lambda card: card.rect.left)
    shown = [names[card.view.uid] for card in placed if card.view.uid in names]
    assert shown == ["Gulgurd", "Flux", "Baraq", "Hulor"]
    assert shown == [card.card.name for card in table.match.zones[ME]["graveyard"]]
    # and the pile on the board has the last card to come on top
    assert window.screen.board.view.own.graveyard[-1].uid == table.mine("Hulor", "graveyard")


def test_graveyards_that_are_only_looked_at_keep_the_order_of_the_cards():
    table = Table(mine={"graveyard": ["Gulgurd", "Flux", "Zrul"]})
    window = MatchWindow(table)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    placed = sorted(window.screen._graveyards.cards, key=lambda card: card.rect.left)

    assert [window.screen.controls.card(card.view.uid).name for card in placed] == ["Gulgurd", "Flux", "Zrul"]


def test_the_button_for_the_chosen_cards_moves_to_the_right_column_while_the_graveyards_are_closed():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux"]})
    table.play("Ejzif")
    window = MatchWindow(table)
    assert layout.TRAY.contains(window.button("Confirm").rect)

    window.click("Close")

    assert not layout.TRAY.colliderect(window.button("Confirm").rect)


def test_effects_of_creatures_that_come_back_are_chosen_one_after_the_other():
    table = Table(
        mine={
            "hand": ["Ejzif"],
            "graveyard": ["Ejzif", "Murriephan, The Puny"],
            "mana": ["Ejzif", "Terrane", "June"],
        }
    )
    table.play("Ejzif")
    window = MatchWindow(table)

    steps = (
        ("graveyard", "Ejzif", "Choose a creature in your graveyard with cost 3 or less to move to your battle zone."),
        (
            "graveyard",
            "Murriephan, The Puny",
            "Choose a creature in your graveyard with cost 3 or less to move to your battle zone.",
        ),
        ("mana", "June", "Choose a card in your mana zone to return to your hand."),
    )
    for number, (zone, name, prompt) in enumerate(steps, start=1):
        assert window.shows(prompt)
        assert bool(window.screen._graveyards) == (zone == "graveyard")
        window.click_card(table.mine(name, zone))
        if zone == "graveyard":
            # what lies in a graveyard is looked through first, so the click only selects it
            assert window.sent == []
            window.click("Confirm")
        assert window.sent.pop() == m.Answer((table.mine(name, zone),), number)
        table.choose(table.mine(name, zone))
        window.match_changed()

    assert window.screen._graveyards is None
    assert table.names(ME, "battle") == ["Ejzif", "Ejzif", "Murriephan, The Puny"]
    assert table.names(ME, "hand") == ["June"]


def test_forty_cards_fit_into_a_graveyard():
    table = Table(mine={"graveyard": ["Flux"] * 40, "mana": []})
    window = MatchWindow(table)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    for card in table.match.zones[ME][Zone.GRAVEYARD]:
        assert window.card_position(card.uid)


# interruptions


def test_paused_match_has_no_buttons_but_chat_and_surrender():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Flux"]}))
    window.receive(m.OpponentDisconnected(100))
    window.click_card(window.table.mine("Flux"))
    assert (selected(window), window.screen.controls.moves.holding) == ([], None)
    assert not window.shows("Skip mana")
    window.click_at(window.screen.chat.field.rect.center)
    window.type("hello?")
    window.press(pygame.K_RETURN)
    assert window.sent == [m.SendChat("hello?")]

    window.receive(m.OpponentReconnected())

    assert window.shows("Skip mana")
    assert window.shows("Surrender")


def test_every_card_can_be_shown_on_the_board():
    names = [card.name for card in CARDS.values()]
    table = Table(mine={"hand": names, "battle": names, "mana": names, "graveyard": names})
    window = MatchWindow(table)
    window.frames()
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)


def test_double_click_on_to_attack_does_not_end_the_turn():
    table = Table(Phase.SUMMON)
    window = MatchWindow(table)
    position = window.button("To attack").rect.center
    window.click("To attack")
    table.match.next_phase(ME)
    window.match_changed()
    assert window.button("End turn").rect.center == position

    window.click_at(position)

    assert window.sent == [m.NextPhase()]
    for _ in range(40):
        window.frames(1)
    window.click_at(position)
    assert window.sent == [m.NextPhase(), m.EndTurn()]


def test_end_turn_works_at_once_when_the_phase_came_with_a_play_and_the_mouse_is_not_on_the_button():
    table = Table(Phase.SUMMON, {"hand": ["Zrul"]})
    window = MatchWindow(table)
    window.hover(window.card_position(table.match.zones[ME][Zone.HAND][0].uid))
    table.match.next_phase(ME)
    window.match_changed()
    position = window.button("End turn").rect.center

    window.click_at(position)

    assert window.sent == [m.EndTurn()]


def test_end_turn_works_at_once_when_the_phase_did_not_just_change():
    window = MatchWindow(Table(Phase.ATTACK))

    window.click("End turn")

    assert window.sent == [m.EndTurn()]


def test_button_that_passes_always_has_the_same_place():
    places = {}
    for phase, text in ((Phase.MANA, "Skip mana"), (Phase.SUMMON, "To attack"), (Phase.ATTACK, "End turn")):
        places[phase] = MatchWindow(Table(phase, {"hand": ["Jollish"]})).button(text).rect.center
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 3)
    places["block"] = MatchWindow(table, OPPONENT).button("Don't block").rect.center

    assert len(set(places.values())) == 1


def drawn_chat(window):
    """Each piece of text of the chat's lines as it is drawn, with its color, in the order it is drawn."""
    drawn = []
    text = window.app.painter.text
    # between the title and the field
    lines = layout.CHAT.inflate(0, 0)
    lines.top, lines.height = (
        layout.CHAT.top + MatchChat.HEADER,
        layout.CHAT.height - MatchChat.HEADER - MatchChat.FOOTER,
    )

    def recording(shown, position, size, color=style.TEXT, *arguments, **options):
        if lines.collidepoint(position):
            drawn.append((shown, color))
        return text(shown, position, size, color, *arguments, **options)

    window.app.painter.text = recording
    window.app.draw()
    window.app.painter.text = text
    return drawn


def test_each_player_writes_in_a_color_of_their_own_and_each_line_is_drawn_once():
    window = MatchWindow(Table())
    for line in [m.ChatLine("Alice", "hello there"), m.ChatLine("Bobby", "hi"), m.ChatLine("Alice", "good luck")] * 3:
        window.receive(m.RoomChat(line))

    drawn = drawn_chat(window)

    senders = [(shown, color) for shown, color in drawn if shown.endswith(":")]
    assert {color for shown, color in senders if shown == "Alice:"} == {style.CYAN}
    assert {color for shown, color in senders if shown == "Bobby:"} == {style.GOLD}
    # the rest of each line in the same color for everybody
    assert {color for shown, color in drawn if not shown.endswith(":")} == {style.SOFT_TEXT}
    # never a whole line drawn under its pieces
    assert not any(shown.startswith(("Alice: ", "Bobby: ")) for shown, _ in drawn)


def test_long_message_wraps_with_its_words_in_one_color():
    window = MatchWindow(Table())
    window.receive(m.RoomChat(m.ChatLine("Bobby", "a message that is far too long to fit on one line of the chat")))

    drawn = drawn_chat(window)

    words = [shown for shown, color in drawn if color == style.SOFT_TEXT]
    assert len(words) >= 2
    assert " ".join(word.strip() for word in words) == "a message that is far too long to fit on one line of the chat"


def chat_rows(window):
    """The rows of the chat as they are drawn, from the top: each the pieces of text that begin at one height."""
    drawn = []
    text = window.app.painter.text
    lines = layout.CHAT.inflate(0, 0)
    lines.top, lines.height = (
        layout.CHAT.top + MatchChat.HEADER,
        layout.CHAT.height - MatchChat.HEADER - MatchChat.FOOTER,
    )

    def recording(shown, position, size, color=style.TEXT, *arguments, **options):
        rect = text(shown, position, size, color, *arguments, **options)
        if lines.collidepoint(position):
            drawn.append((round(position[1]), shown, rect))
        return rect

    window.app.painter.text = recording
    window.app.draw()
    window.app.painter.text = text
    rows = {}
    for top, shown, rect in drawn:
        rows.setdefault(top, []).append((shown, rect))
    window.chat_tops = sorted(rows)
    return [rows[top] for top in sorted(rows)]


def words_of(row):
    return "".join(shown for shown, _ in row).strip()


def test_word_too_long_for_the_chat_is_broken_inside_it():
    window = MatchWindow(Table())
    word = "Supercalifragilisticexpialidocious" * 2
    window.receive(m.RoomChat(m.ChatLine("Bobby", word)))

    rows = chat_rows(window)

    assert "".join(words_of(row) for row in rows).replace("Bobby:", "").replace(" ", "") == word
    assert all(rect.right <= layout.CHAT.right - 10 for row in rows for _, rect in row)


def long_message(number):
    return " ".join(f"word{number}x{index}" for index in range(12))


def test_message_pushed_up_loses_its_top_rows_first_and_never_leaves_empty_rows():
    window = MatchWindow(Table())
    window.receive(m.RoomChat(m.ChatLine("Bobby", long_message(1))))
    first_row = None
    for number in range(2, 30):
        window.receive(m.RoomChat(m.ChatLine("Alice", f"short {number}")))
        rows = chat_rows(window)
        top = words_of(rows[0])
        shown = "".join(words_of(row) for row in rows)
        if "Bobby:" not in shown and "word1x" in shown:
            # only the end of the long message is left, right at the top
            first_row = first_row or number
            # less than a row is left above it
            assert (
                window.chat_tops[0] - (layout.CHAT.top + MatchChat.HEADER) < window.chat_tops[1] - window.chat_tops[0]
            )
            assert top.startswith("word1x")
    assert first_row


def test_scrolling_moves_by_rows_and_stops_at_the_first_row_of_the_oldest_message():
    window = MatchWindow(Table())
    window.receive(m.RoomChat(m.ChatLine("Bobby", long_message(1))))
    for number in range(2, 25):
        window.receive(m.RoomChat(m.ChatLine("Alice", f"short {number}")))
    newest = chat_rows(window)
    window.scroll(layout.CHAT.center, 1)
    once = chat_rows(window)
    # by a row or two, with every row filled
    assert words_of(once[-1]) != words_of(newest[-1])
    assert len(once) == len(newest)

    for _ in range(80):
        window.scroll(layout.CHAT.center, 1)
    oldest = chat_rows(window)
    window.scroll(layout.CHAT.center, 1)

    assert words_of(oldest[0]).startswith("Bobby:")
    assert len(oldest) == len(newest)
    assert [words_of(row) for row in chat_rows(window)] == [words_of(row) for row in oldest]


@pytest.mark.parametrize("which", [0, 1])
def test_click_on_a_message_copies_its_text(which, monkeypatch):
    copied = []
    monkeypatch.setattr(match_panels, "clipboard_copy", copied.append)
    window = MatchWindow(Table())
    messages = ["first message", "a second one that is long enough to take more than one row of the chat"]
    for text in messages:
        window.receive(m.RoomChat(m.ChatLine("Bobby", text)))
    rows = chat_rows(window)
    # the last row of the first message, or of the second
    row = [row for row in rows if "Bobby:" in words_of(row)][which]
    _, rect = row[-1]

    window.click_at(rect.center)

    assert copied == [messages[which]]
    assert window.shows("Copied")


# the text field of the chat


def gap_after(window, text, letters):
    """Where the gap after so many letters of the field's text is drawn."""
    field = window.screen.chat.field
    return field.rect.left + 10 + style.font(Typeface.BODY, 19).size(text[:letters])[0], field.rect.centery


def typed(window, text):
    field = window.screen.chat.field
    window.click_at(field.rect.center)
    window.type(text)
    assert field.get_text() == text
    # long enough that the next click is no double click
    window.frames(50)
    return field


@pytest.mark.parametrize("letters", [0, 3, 9, 14])
def test_click_in_the_text_puts_the_cursor_in_the_gap_that_was_clicked(letters):
    window = MatchWindow(Table())
    text = "fluffy waffles"
    field = typed(window, text)

    window.click_at(gap_after(window, text, letters))

    assert field.edit_position == letters


def test_text_is_inserted_where_the_cursor_was_put():
    window = MatchWindow(Table())
    field = typed(window, "good game")

    window.click_at(gap_after(window, "good game", 4))
    window.type(" old")

    assert field.get_text() == "good old game"


def test_dragging_over_the_text_selects_what_lies_between():
    window = MatchWindow(Table())
    text = "fluffy waffles"
    field = typed(window, text)

    window.drag(gap_after(window, text, 2), gap_after(window, text, 11))

    assert sorted(field.select_range) == [2, 11]


def test_double_click_selects_the_word_under_it():
    window = MatchWindow(Table())
    text = "fluffy waffles"
    field = typed(window, text)
    middle_of_waffles = gap_after(window, text, 10)

    window.click_at(middle_of_waffles)
    window.click_at(middle_of_waffles)

    assert sorted(field.select_range) == [7, 14]


def test_chat_can_be_folded_up():
    window = MatchWindow(Table())
    chat = window.screen.chat

    window.click_at(chat.fold_button.rect.center)
    assert not chat.field.visible
    window.receive(m.RoomChat(m.ChatLine("Bobby", "hello")))
    assert window.shows("Chat (1)")
    window.click_at(chat.fold_button.rect.center)

    assert chat.field.visible
    assert window.shows("Bobby: hello")


def test_players_and_counts_are_shown():
    window = MatchWindow(Table(mine={"hand": ["Flux"] * 3, "deck": ["June"] * 17}))

    for text in ("Alice", "Bobby", "3", "17", "Turn 1", "Mana", "Summon", "Attack"):
        assert text in window.texts()


def test_two_players_never_have_the_same_avatar_and_both_see_the_same_ones():
    names = ["PlayerOne", "PlayerTwo", "Alice", "Bobby", *(f"player_{number}" for number in range(60))]
    for first in names:
        for second in names:
            if first == second:
                continue
            one, two = avatars_for(first, second)
            assert one != two, (first, second)
            assert avatars_for(second, first) == (two, one)
            assert {one, two} <= set(AVATARS)


def test_cards_are_prepared_before_they_appear():
    table = Table()
    window = MatchWindow(table)
    painter = window.app.painter
    window.frames(400)
    made = []
    display = window.app.display
    display.texture = lambda surface, additive=False: made.append(surface.get_size())

    owned = {instance.card for zone in table.match.zones[ME].values() for instance in zone}
    assert len(owned) > 3
    for card in owned:
        for face, width in (
            (Face.COMPACT, 140),
            (Face.COMPACT, 94),
            (Face.MANA, 88),
            (Face.FULL, 156),
            (Face.FULL, 320),
            (Face.FULL, 124),
            (Face.FULL, 264),
            (Face.MANA, 48),
        ):
            painter.card(card, face, (500, 500), (width, round(width * 1.4)))

    assert made == []


def test_images_are_made_in_advance_of_the_cards_of_the_own_deck_and_no_others(monkeypatch):
    prepared = []
    monkeypatch.setattr(Painter, "prepare_card", lambda self, card, face, width: prepared.append(card.name))
    window = Window()
    window.connect()
    window.receive(m.LoggedIn(PROFILE, (m.DeckInfo(1, "Deck", ANY_DECK),), None))
    deck = tuple(BY_NAME[name].id for name in ("Rockoz", "Tsunami"))
    view = view_for(Table(mine={"hand": ["Flux"]}).match, ME)

    window.receive(m.MatchState("Bobby", view, (), None, "match_arena_1", deck))
    window.frames(5)

    assert list(dict.fromkeys(prepared)) == ["Flux", "Rockoz", "Tsunami"]


def test_safeguard_of_the_opponent_is_chosen_for_an_effect_by_clicking_it():
    table = Table(mine={"hand": ["Breach Ignition"]}, theirs={"safeguards": ["Jollish", "Zrul"]})
    table.play("Breach Ignition")
    window = MatchWindow(table)
    assert window.shows("Breach Ignition: Choose a safeguard of your opponent to put into their graveyard.")

    window.click_card(table.safeguards(2)[0])

    assert window.sent == [m.Answer(tuple(table.safeguards(2)), table.match.decision.number)]


# effects that choose several cards of the board: an arrow to each, sent with the last


def barrage_window():
    table = Table(mine={"hand": ["Meltdown Barrage"]}, theirs={"battle": ["Jollish", "Qroax", "Eliondrox"]})
    table.play("Meltdown Barrage")
    return table, MatchWindow(table)


def arrows_drawn(window, monkeypatch):
    """Where the arrows of the next frame start and end."""
    drawn = []
    monkeypatch.setattr(match_overlays, "draw_arrow", lambda painter, start, end, length: drawn.append((start, end)))
    window.app.draw()
    return drawn


def test_first_target_of_several_keeps_its_arrow_and_a_second_one_follows_the_mouse(monkeypatch):
    table, window = barrage_window()
    spell = rect_of(window, table.mine("Meltdown Barrage", "battle")).center
    jollish = rect_of(window, table.theirs("Jollish")).center

    window.click_card(table.theirs("Jollish"))
    window.hover((700, 300))

    assert window.sent == []
    assert window.shows("1 / 2")
    assert not window.shows("Confirm")
    assert arrows_drawn(window, monkeypatch) == [(spell, jollish), (spell, (700, 300))]


def test_effect_is_sent_with_the_click_on_its_last_target():
    table, window = barrage_window()

    window.click_card(table.theirs("Jollish"))
    # the same one again is not a second target
    window.click_card(table.theirs("Jollish"))
    assert window.sent == []
    window.click_card(table.theirs("Qroax"))

    [answer] = window.sent
    assert answer.chosen == (table.theirs("Jollish"), table.theirs("Qroax"))


@pytest.mark.parametrize("taking_back", ["right click", "escape"])
def test_pinned_arrow_of_an_effect_can_be_taken_back(taking_back):
    table, window = barrage_window()
    window.click_card(table.theirs("Jollish"))

    if taking_back == "escape":
        window.press(pygame.K_ESCAPE)
    else:
        window.click_at((700, 300), pygame.BUTTON_RIGHT)

    assert window.screen.controls.selected == []
    window.click_card(table.theirs("Qroax"), table.theirs("Eliondrox"))
    assert window.sent == []  # Eliondrox is too strong


def test_arrow_of_an_effect_can_be_dragged_from_the_card_to_its_target():
    table, window = barrage_window()
    spell = window.card_position(table.mine("Meltdown Barrage", "battle"))

    window.drag(spell, window.card_position(table.theirs("Jollish")))
    window.drag(spell, window.card_position(table.theirs("Qroax")))

    [answer] = window.sent
    assert set(answer.chosen) == {table.theirs("Jollish"), table.theirs("Qroax")}


def test_two_cards_of_the_opponents_mana_are_chosen_with_arrows():
    table = Table(mine={"hand": ["Trade-Wind Toll"]}, theirs={"mana": ["June", "Zrul", "Flux"]})
    table.play("Trade-Wind Toll")
    window = MatchWindow(table)
    june, flux = table.theirs("June", "mana"), table.theirs("Flux", "mana")

    window.click_card(june, flux)

    [answer] = window.sent
    assert answer.chosen == (june, flux)


@pytest.mark.parametrize("name", ["Eliondrox", "Zrul"])
def test_cursor_is_forbidden_over_a_card_that_an_effect_can_not_choose(name):
    table = Table(mine={"hand": ["Meltdown Barrage"], "battle": ["Zrul"]}, theirs={"battle": ["Jollish", "Eliondrox"]})
    table.play("Meltdown Barrage")
    window = MatchWindow(table)
    card = table.theirs(name) if name == "Eliondrox" else table.mine(name, "battle")

    assert cursor_at(window, window.card_position(card)) == Cursor.FORBIDDEN
    assert cursor_at(window, window.card_position(table.theirs("Jollish"))) == Cursor.TARGET


def test_cursor_is_forbidden_over_a_card_of_a_graveyard_that_can_not_be_chosen():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux", "Eliondrox"]})
    table.play("Ejzif")
    window = MatchWindow(table)

    assert cursor_at(window, window.card_position(table.mine("Eliondrox", "graveyard"))) == Cursor.FORBIDDEN


# while an attack is aimed, only what it can reach stays lit


def test_only_the_attacker_and_what_it_can_attack_stay_lit_while_the_arrow_is_held():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Zrul", "Flux"], "hand": ["Jollish"]},
        {"battle": [engaged("Volta"), "Qroax"]},
    )
    window = MatchWindow(table)
    controls = window.screen.controls
    zrul, volta, qroax = table.mine("Zrul", "battle"), table.theirs("Volta"), table.theirs("Qroax")
    safeguards = table.safeguards(1, 2, 3, 4, 5)
    others = [qroax, table.mine("Flux", "battle"), table.mine("Jollish", "hand")]
    others += [card.uid for card in table.match.zones[ME][Zone.MANA]]

    window.click_card(zrul)
    lit = highlights(controls)

    assert lit[zrul] == ATTACKER
    assert {lit[uid] for uid in (volta, *safeguards)} == {TARGET}
    assert not any(dims(controls, uid, lit.get(uid)) for uid in (zrul, volta, *safeguards))
    assert all(dims(controls, uid, lit.get(uid)) for uid in others)

    window.hover(window.card_position(volta))
    assert highlights(controls)[volta] == SELECTED
    assert highlights(controls)[safeguards[0]] == TARGET

    window.press(pygame.K_ESCAPE)
    assert TARGET not in highlights(controls).values()
    assert not any(dims(controls, uid, highlights(controls).get(uid)) for uid in others)


def test_what_an_effect_can_choose_is_lit_faintly_and_the_card_under_the_mouse_strongly():
    table, window = barrage_window()
    jollish, qroax = table.theirs("Jollish"), table.theirs("Qroax")
    window.hover(window.card_position(jollish))

    lit = highlights(window.screen.controls, jollish)

    assert (lit[jollish], lit[qroax]) == (SELECTED, TARGET)
    assert TARGET.strength < SELECTED.strength and not TARGET.edge


def test_cursor_is_forbidden_over_a_card_that_the_held_arrow_can_not_reach():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Zrul", "Flux"], "hand": ["Jollish"]},
        {"battle": [engaged("Volta"), "Qroax"]},
    )
    window = MatchWindow(table)
    zrul = window.card_position(table.mine("Zrul", "battle"))
    window.click_card(table.mine("Zrul", "battle"))

    for uid in (table.theirs("Qroax"), table.mine("Flux", "battle"), table.mine("Jollish", "hand")):
        assert cursor_at(window, window.card_position(uid)) == Cursor.FORBIDDEN
    assert cursor_at(window, window.card_position(table.theirs("Volta"))) == Cursor.ATTACK
    # the attacker itself, and where there is no card
    assert cursor_at(window, zrul) == Cursor.TARGET
    assert cursor_at(window, (700, 300)) == Cursor.TARGET


def test_cursor_stays_on_target_over_the_safeguard_that_already_has_an_arrow():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]})
    window = MatchWindow(table)
    first = window.card_position(table.safeguards(1)[0])
    window.click_card(table.mine("Rockoz", "battle"), table.safeguards(1)[0])

    assert cursor_at(window, first) == Cursor.TARGET


# the cursor over a card that can't be used now is the forbidden one, whatever is being decided


def test_cursor_is_forbidden_over_a_creature_that_can_not_block():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter", "Flux"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)

    assert cursor_at(window, window.card_position(table.theirs("Flux"))) == Cursor.FORBIDDEN
    assert cursor_at(window, window.card_position(table.theirs("Aegis Drifter"))) == Cursor.GRAB
    # the attacker is lit, as it is what the decision is about
    assert cursor_at(window, window.card_position(table.mine("Zrul", "battle"))) == Cursor.INSPECT


def test_cursor_is_forbidden_over_other_cards_while_a_defender_is_held():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter", "Flux"]})
    table.attack_safeguards("Zrul", 1)
    window = MatchWindow(table, OPPONENT)
    flux = window.card_position(table.theirs("Flux"))
    window.click_card(table.theirs("Aegis Drifter"))

    assert cursor_at(window, flux) == Cursor.GRABBING_FORBIDDEN
    assert cursor_at(window, (700, 300)) == Cursor.GRABBING
    assert cursor_at(window, guards(window)[0].center) == Cursor.BLOCK


def test_cursor_is_forbidden_over_a_card_that_is_not_one_of_the_broken_safeguards_to_order():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"battle": ["Flux"], "safeguards": ["Flux", "June", "Baraq"]})
    table.attack_safeguards("Rockoz", 1, 3)
    window = MatchWindow(table, OPPONENT)

    assert cursor_at(window, window.card_position(table.theirs("Flux", "battle"))) == Cursor.FORBIDDEN
    assert cursor_at(window, window.card_position(table.safeguards(1)[0])) == Cursor.POINT


def test_question_about_attacking_early_can_be_asked_again_from_the_settings():
    table = Table(Phase.MANA, {"battle": ["Zrul"], "hand": ["Hulor"]}, {"battle": [engaged("Volta")]})
    window = MatchWindow(table)
    zrul, volta = window.card_position(table.mine("Zrul", "battle")), window.card_position(table.theirs("Volta"))
    for notice in (Notice.ATTACK_FROM_MANA, Notice.ATTACK_FROM_SUMMON, Notice.SKIP_MANA):
        window.app.notices.hide(notice)
    open_settings(window)

    window.click("Ask before attacking early")

    assert Notice.ATTACK_FROM_MANA not in window.app.notices
    assert Notice.ATTACK_FROM_SUMMON not in window.app.notices
    # only those two
    assert Notice.SKIP_MANA in window.app.notices
    window.click("Close")
    window.drag(zrul, volta)
    assert window.app.dialog and window.sent == []


def test_question_about_attacking_early_can_be_turned_off_in_the_settings():
    table = Table(Phase.MANA, {"battle": ["Zrul"], "hand": ["Hulor"]}, {"battle": [engaged("Volta")]})
    window = MatchWindow(table)
    open_settings(window)

    window.click("Ask before attacking early")
    window.click("Close")
    window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(table.theirs("Volta")))

    assert window.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Volta"), advance=True)]


# a creature that has to attack


def drawn_at(window, card_name, monkeypatch, seconds):
    """Where the card is drawn in each frame of the time that passes."""
    centers = []
    original = Painter.card

    def record(painter, card, face, center, *arguments, **options):
        if card is not None and card.name == card_name:
            centers.append(tuple(center))
        return original(painter, card, face, center, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for _ in range(round(seconds / 0.02)):
        window.app.step(0.02)
        window.app.draw()
    monkeypatch.undo()
    return set(centers)


def test_end_turn_says_why_it_waits_for_a_reckless_creature():
    table = Table(Phase.ATTACK, {"battle": ["Cinder Charger"]})
    window = MatchWindow(table)

    window.click_at(layout.PASS_BUTTON.center)

    assert not window.sent
    assert window.screen.prompt == "Cinder Charger has to attack first."


def turned_by(window, card_name, monkeypatch, seconds):
    """By how many degrees the card is turned in each frame of the time that passes."""
    angles = []
    original = Painter.card

    def record(painter, card, face, center, size, angle=0.0, *arguments, **options):
        if card is not None and card.name == card_name:
            angles.append(round(angle, 2))
        return original(painter, card, face, center, size, angle, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for _ in range(round(seconds / 0.02)):
        window.app.step(0.02)
        window.app.draw()
    monkeypatch.undo()
    return angles


def test_reckless_creature_that_has_to_attack_rocks_in_place_and_others_keep_still(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Cinder Charger", "Flux"]})
    window = MatchWindow(table)

    rocking = turned_by(window, "Cinder Charger", monkeypatch, 3.0)
    assert min(rocking) < -2 and max(rocking) > 2 and max(map(abs, rocking)) <= match_screen.SHAKE_REACH
    assert set(turned_by(window, "Flux", monkeypatch, 3.0)) == {0.0}
    # it stays where it lies
    assert len(drawn_at(window, "Cinder Charger", monkeypatch, 3.0)) == 1


def test_reckless_creature_glows_red_while_it_rocks(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Cinder Charger"]})
    window = MatchWindow(table)
    glows = []
    original = Painter.halo

    def record(painter, center, size, color, *arguments, **options):
        glows.append(color)
        return original(painter, center, size, color, *arguments, **options)

    monkeypatch.setattr(Painter, "halo", record)
    for _ in range(30):
        window.app.step(0.02)
        window.app.draw()

    assert style.DANGER in glows


# circuits and auras

# five relays give a Circuit creature six marks
RELAYS = ["Monolith Relay", "Arc-Furnace Relay", "Synapse Relay", "Coven Hex-Relay", "Gale-Spur Artificer"]
MARKS = ["circuit", "defender", "unblockable", "rush", "bane", "bloodthirst"]


def marks_drawn(window, uid, monkeypatch):
    """The icons of the marks on a card of the next frame, in the order drawn, with their places on the card."""
    rect = next(placed.rect for placed in window.screen.board.cards if placed.view.uid == uid)
    drawn = []
    original = Painter.image

    def record(painter, path, area, *arguments, **options):
        center = pygame.Rect(area).center
        if path.startswith("icons/") and rect.collidepoint(center):
            drawn.append((path[len("icons/icon_") : -len(".png")], (center[0] - rect.left, center[1] - rect.top)))
        return original(painter, path, area, *arguments, **options)

    monkeypatch.setattr(Painter, "image", record)
    window.app.draw()
    monkeypatch.undo()
    return drawn, rect.size


def test_every_mark_is_shown_circuit_first_down_the_right_edge_and_then_the_left(monkeypatch):
    table = Table(mine={"battle": RELAYS})
    window = MatchWindow(table)

    drawn, (width, height) = marks_drawn(window, table.mine("Monolith Relay"), monkeypatch)

    assert [icon for icon, _ in drawn][0] == "circuit"
    assert sorted(icon for icon, _ in drawn) == sorted(MARKS)
    right, left = [at for _, at in drawn[:4]], [at for _, at in drawn[4:]]
    assert all(x > width / 2 for x, _ in right) and all(x < width / 2 for x, _ in left)
    assert [y for _, y in right] == sorted(y for _, y in right)
    assert all(0 < y < height for _, y in right + left)


def test_marks_turn_with_an_engaged_card_from_its_sides_to_its_bottom_and_top(monkeypatch):
    table = Table(mine={"battle": [engaged(name) for name in RELAYS[:1]] + RELAYS[1:]})
    window = MatchWindow(table)

    drawn, (width, height) = marks_drawn(window, table.mine("Monolith Relay"), monkeypatch)

    bottom, top = [at for _, at in drawn[:4]], [at for _, at in drawn[4:]]
    assert width > height
    assert all(y > height / 2 for _, y in bottom) and all(y < height / 2 for _, y in top)
    # what was at the upper end is now at the right
    assert [x for x, _ in bottom] == sorted((x for x, _ in bottom), reverse=True)


@pytest.mark.parametrize(("partner", "lit"), [("Ember Node", True), ("Zrul", False)])
def test_circuit_mark_is_lit_only_while_the_circuit_works(monkeypatch, partner, lit):
    table = Table(mine={"battle": ["Cryo-Lens Node", partner]})
    window = MatchWindow(table)
    lights = []
    original = Painter.disc

    def record(painter, center, *arguments, **options):
        lights.append(tuple(center))
        return original(painter, center, *arguments, **options)

    monkeypatch.setattr(Painter, "disc", record)
    drawn, _ = marks_drawn(window, table.mine("Cryo-Lens Node"), monkeypatch)

    assert [icon for icon, _ in drawn] == ["circuit"]
    assert bool(lights) is lit


def test_granted_bloodthirst_has_its_mark_and_shows_as_granted_in_the_panel():
    table = Table(mine={"battle": ["Arc-Furnace Relay", "Ember Node"]})
    window = MatchWindow(table)

    window.hover(window.card_position(table.mine("Ember Node")))

    panel = window.screen._preview
    [bloodthirst] = [shown for shown in panel._keywords if shown.keyword.name == "Bloodthirst +1500"]
    assert bloodthirst.granted and not bloodthirst.cancelled


def rail_drawn(window, monkeypatch):
    segments = []
    monkeypatch.setattr(board_module, "_draw_wire", lambda painter, start, end: segments.append((start, end)))
    window.app.draw()
    monkeypatch.undo()
    return segments


@pytest.mark.parametrize("mine", [True, False])
def test_rail_joins_the_working_circuit_creatures_outside_their_row(monkeypatch, mine):
    zones = {"battle": ["Cryo-Lens Node", "Zrul", "Ember Node"]}
    table = Table(mine=zones) if mine else Table(theirs=zones)
    window = MatchWindow(table)
    owner = ME if mine else OPPONENT
    rects = [
        next(p.rect for p in window.screen.board.cards if p.view.uid == table.find(owner, name, "battle").uid)
        for name in zones["battle"]
    ]

    segments = rail_drawn(window, monkeypatch)

    [along] = [(start, end) for start, end in segments if start[1] == end[1]]
    assert (along[0][0], along[1][0]) == (rects[0].centerx, rects[2].centerx)
    assert along[0][1] > rects[0].bottom if mine else along[0][1] < rects[0].top
    stubs = sorted(start[0] for start, end in segments if start[0] == end[0])
    assert stubs == [rects[0].centerx, rects[2].centerx]


def test_no_rail_without_a_working_circuit(monkeypatch):
    window = MatchWindow(Table(mine={"battle": ["Cryo-Lens Node", "Zrul"]}))

    assert rail_drawn(window, monkeypatch) == []


def test_a_cheaper_spell_shows_what_it_costs_now(monkeypatch):
    table = Table(mine={"battle": ["Hydro-Glyph Savant"], "hand": ["Deep Scan"]})
    window = MatchWindow(table)
    costs = []
    original = Painter.card

    def record(painter, card, *arguments, **options):
        if card is not None and card.name == "Deep Scan":
            costs.append(options.get("cost"))
        return original(painter, card, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.app.draw()

    assert costs and set(costs) == {2}


def test_panel_of_a_creature_with_many_keywords_prints_no_text_over_another(monkeypatch):
    table = Table(mine={"battle": RELAYS + ["Ember Node"]})
    window = MatchWindow(table)
    window.hover(window.card_position(table.mine("Ember Node")))
    titles, areas = [], []
    text, paragraph = Painter.text, Painter.paragraph

    def record_text(painter, words, position, size, *arguments, **options):
        if position[0] < layout.INSPECTOR_NOTES.right and words != "+":
            height = style.font(Typeface.BODY_BOLD, size).get_linesize()
            titles.append((words, pygame.Rect(position[0], position[1] - height // 2 + 2, 100, height - 4)))
        return text(painter, words, position, size, *arguments, **options)

    def record_paragraph(painter, words, area, *arguments, **options):
        if area.left < layout.INSPECTOR_NOTES.right:
            areas.append((words, pygame.Rect(area)))
        return paragraph(painter, words, area, *arguments, **options)

    monkeypatch.setattr(Painter, "text", record_text)
    monkeypatch.setattr(Painter, "paragraph", record_paragraph)
    window.app.screen._preview.draw(window.app.painter)

    named = {words for words, _ in titles}
    assert {"Circuit", "Defender", "Unblockable", "Rush", "Bane", "Bloodthirst +1500"} <= named
    printed = titles + areas
    pairs = itertools.combinations(printed, 2)
    over = [(a, first, b, second) for (a, first), (b, second) in pairs if first.colliderect(second)]
    assert not over
    assert all(layout.INSPECTOR_NOTES.contains(area) for _, area in areas)
    assert all(area.height >= style.font(Typeface.BODY, style.SMALL - 2).get_linesize() for _, area in areas)


# arrows that the player lets go of


def test_arrow_of_an_attack_stays_whole_while_the_server_is_asked(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Ejzif")]})
    window = MatchWindow(table)
    zrul, ejzif = rect_of(window, table.mine("Zrul", "battle")).center, rect_of(window, table.theirs("Ejzif")).center

    window.drag(zrul, ejzif)

    assert window.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Ejzif"))]
    assert (zrul, ejzif) in arrows_drawn(window, monkeypatch)


def test_arrows_of_an_effect_with_several_targets_stay_whole_while_the_server_is_asked(monkeypatch):
    table, window = barrage_window()
    spell = rect_of(window, table.mine("Meltdown Barrage", "battle")).center
    jollish, qroax = (rect_of(window, table.theirs(name)).center for name in ("Jollish", "Qroax"))

    window.click_card(table.theirs("Jollish"), table.theirs("Qroax"))

    assert window.sent
    assert {(spell, jollish), (spell, qroax)} <= set(arrows_drawn(window, monkeypatch))


def test_arrow_of_a_refused_attack_is_gone(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Ejzif")]})
    window = MatchWindow(table)
    window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(table.theirs("Ejzif")))

    window.receive(m.Rejected("AttackCreature", "That is not possible."))

    assert arrows_drawn(window, monkeypatch) == []


def test_with_reduced_motion_a_reckless_creature_only_glows(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Cinder Charger"]})
    window = MatchWindow(table)
    window.app.preferences.set_reduced_motion(True)

    assert set(turned_by(window, "Cinder Charger", monkeypatch, 3.0)) == {0.0}
    assert window.screen.controls.shake_glow or any(
        window.app.step(0.02) or window.screen.controls.shake_glow for _ in range(100)
    )


def test_the_portrait_goes_a_little_past_its_place_as_it_comes_in_and_settles_back_once():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": []})
    window = MatchWindow(table)
    overlays = window.screen.overlays
    window.drag(window.card_position(table.mine("Zrul", "battle")), layout.portrait(False).center)
    places = []
    while overlays.portrait[False] < 1.0:
        window.app.step(0.01)
        places.append(overlays.portrait_place(False))

    turns = sum(1 for a, b, c in zip(places, places[1:], places[2:]) if (b - a) * (c - b) < 0)
    assert 1.0 < max(places) < 1.1 and places[-1] == 1.0 and turns == 1


# answers to the player's own actions


def test_a_card_that_waits_for_the_servers_answer_pulses_where_it_was_let_go(monkeypatch):
    table = Table(Phase.SUMMON, {"hand": ["Qroax"], "mana": ["Zrul"] * 2})
    window = MatchWindow(table)
    window.app.notices.hide(Notice.AUTOMATIC_PAYMENT)
    window.drag(window.card_position(table.mine("Qroax")), OWN_ZONES[Zone.BATTLE].center)
    assert window.sent and window.screen.controls.waiting
    strengths = []
    monkeypatch.setattr(
        match_screen, "_draw_lifted", lambda painter, lifted, cards, glow, strength, *a, **o: strengths.append(strength)
    )

    for ticks in (0, 170, 340):
        monkeypatch.setattr(pygame.time, "get_ticks", lambda ticks=ticks: ticks)
        window.app.draw()

    assert len(set(strengths)) == 3


def test_a_button_flashes_once_it_is_let_go(monkeypatch):
    class Pressed:
        held = True

    button = Pressed()
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 1000)
    assert skin._released(button) == 0.0
    button.held = False
    assert skin._released(button) == 1.0
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 1000 + skin.PRESSED_FLASH // 2)
    assert 0.0 < skin._released(button) < 1.0
    monkeypatch.setattr(pygame.time, "get_ticks", lambda: 1000 + skin.PRESSED_FLASH)
    assert skin._released(button) == 0.0
