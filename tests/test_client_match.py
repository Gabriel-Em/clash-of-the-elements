import itertools

import pygame
import pytest
from table import ANY_DECK, BY_NAME, CARDS, ME, OPPONENT, Table, engaged, sick
from window import NoScreen, Window

from clash.cards import Element, Zone
from clash.client import layout
from clash.client.board import CLICKABLE, SELECTED, Board, dims, glowing_zone, highlights
from clash.client.card_faces import Face
from clash.client.cursors import Cursor
from clash.client.layout import OPPONENT_ZONES, OWN_PLATE, OWN_ZONES, SCREEN, spread
from clash.client.hidden_notices import HiddenNotices, Notice
from clash.client.match_controls import MatchControls
from clash.client.match_events import apply_event
from clash.client.match_panels import AVATARS, Plate, avatars_for, mana_by_element
from clash.client.painter import PANEL_BORDER, Painter
from clash.client.screens.match import MatchScreen
from clash.protocol import messages as m
from clash.rules import LookedAt, Phase, view_for

PROFILE = m.Profile("alice", "Alice", "alice@example.com", 0, 0)
AREA = pygame.Rect(100, 50, 400, 100)


class MatchWindow(Window):
    def __init__(self, table, player=ME):
        super().__init__()
        self.table, self.player = table, player
        self.connect()
        self.receive(m.LoggedIn(PROFILE, (m.DeckInfo(1, "Deck", ANY_DECK),), None))
        self.receive(m.MatchState("Bobby", view_for(table.match, player), (), None))
        assert isinstance(self.app.screen, MatchScreen)

    @property
    def screen(self):
        return self.app.screen

    def click_card(self, *uids, button=pygame.BUTTON_LEFT):
        for uid in uids:
            self.click_at(self.card_position(uid), button)

    def match_changed(self):
        self.receive(m.MatchUpdate((), view_for(self.table.match, self.player)))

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
    window.click_card(table.mine("Zrul", "battle"))
    window.click("Attack safeguards")
    window.click_card(*table.safeguards(6))
    window.click("Attack")

    assert window.sent == [m.AttackSafeguards(table.mine("Zrul", "battle"), tuple(table.safeguards(6)))]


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


def test_mana_of_each_element_is_named_under_the_mouse_and_inside_the_plate():
    plate = Plate(OWN_PLATE)

    assert [element for element, _ in plate.elements] == list(Element)
    for element, area in plate.elements:
        assert plate.tooltip_at(area.center) == f"{element} mana"
        # clear of the corners of the panel and of the portrait
        assert OWN_PLATE.left + 112 < area.left and area.right <= OWN_PLATE.right - PANEL_BORDER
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

    board.draw(Painter(screen), MatchControls(CARDS, board.view, lambda request: None, lambda *question: None), card.view.uid)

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


def test_number_of_a_crowded_safeguard_that_was_looked_at_covers_nothing_that_is_printed_on_it():
    table = Table(theirs={"safeguards": ["Decadence of Life"] + ["Hulor"] * 11})
    uid = table.safeguards(1)[0]
    looked_at = LookedAt(ME, (uid,), (BY_NAME["Decadence of Life"].id,))
    view = apply_event(view_for(table.match, ME), looked_at)
    board = Board(view)
    known = next(placed for placed in board.cards if placed.view.uid == uid)

    [badge] = numbers_drawn_on(board, view, known)

    assert badge.collidelist(PRINTED_CORNERS) == -1


@pytest.mark.parametrize(("count", "top"), [(0, (0, 0)), (1, (-3, -2)), (10, (-3, -2)), (11, (-6, -4)), (21, (-9, -6)), (40, (-9, -6))])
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
        "count of the graveyard": pygame.Rect(OWN_ZONES[Zone.GRAVEYARD].centerx - 5, OWN_ZONES[Zone.GRAVEYARD].bottom - 26, 10, 14),
        "opponent's hand": layout.opponent_hand(3)[1][0].clip(SCREEN),
        "creature and its marks": orkallion,
    }

    for name, place in places.items():
        brightness = [bright for center, bright in drawn if place.collidepoint(center) or (name == "opponent's hand" and center[1] < 40)]
        assert brightness, name
        # the dimmed color of cards is #56606e
        assert max(brightness) <= 0x6e, name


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


def test_playing_mana():
    window = MatchWindow(Table(Phase.MANA, {"hand": ["Baraq", "Flux"]}))
    window.click_card(window.table.mine("Flux"))
    window.click("Play as mana")

    assert window.sent == [m.PlayMana(window.table.mine("Flux"))]


def test_playing_and_paying_for_a_card():
    table = Table(mine={"hand": ["Orkallion"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Orkallion"))
    window.click("Play card")
    assert window.shows("Choose 4 mana to pay for Orkallion.")
    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]
    # the first three and the first Water mana are selected; exchange the second for the sixth
    assert selected(window) == [mana[0], mana[1], mana[2], mana[8]]
    window.click_card(mana[1], mana[5])
    window.click("Pay")

    assert window.sent == [m.PlayCard(table.mine("Orkallion"), (mana[0], mana[2], mana[8], mana[5]))]


def spell_without_target():
    window = MatchWindow(Table(mine={"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    window.click_card(window.table.mine("Elemental Burn"))
    window.click("Play card")
    return window


def test_spell_without_a_target_asks_first():
    window = spell_without_target()
    assert window.shows("Elemental Burn has nothing to target right now")
    assert window.screen.controls.choice is None

    window.click("Cancel")
    assert window.screen.controls.choice is None
    window.click("Play card")
    window.click("Play anyway")

    assert window.shows("Choose 4 mana to pay for Elemental Burn.")
    assert Notice.SPELL_WITHOUT_TARGETS not in window.app.notices


def test_question_about_a_spell_without_a_target_can_be_hidden_from_then_on():
    window = spell_without_target()
    window.click_at(window.app.dialog.hide_box.rect.center)
    window.click("Play anyway")
    assert Notice.SPELL_WITHOUT_TARGETS in window.app.notices
    window.click("Cancel")

    window.click_card(window.table.mine("Elemental Burn"))
    window.click("Play card")

    assert not window.shows("nothing to target")
    assert window.shows("Choose 4 mana to pay for Elemental Burn.")


@pytest.mark.parametrize("place", ["no_such_folder/hidden_notices.json", "a_folder"])
@pytest.mark.parametrize(("answer", "pays"), [("Play anyway", True), ("Cancel", False)])
def test_hidden_question_that_can_not_be_saved_says_so_and_lasts_while_the_client_runs(
    tmp_path, caplog, place, answer, pays
):
    (tmp_path / "a_folder").mkdir()
    window = spell_without_target()
    window.app.notices = HiddenNotices(tmp_path / place)
    window.click_at(window.app.dialog.hide_box.rect.center)

    window.click(answer)

    assert window.app.dialog.text.startswith("Your choice could not be saved on this computer")
    assert "hidden notice" in caplog.text
    window.click("OK")
    assert bool(window.screen.controls.choice) is pays
    if pays:
        window.click("Cancel")
        window.click_card(window.table.mine("Elemental Burn"))
    window.click("Play card")
    # not asked again, and nothing more to tell
    assert window.app.dialog is None
    assert window.shows("Choose 4 mana to pay for Elemental Burn.")


def test_while_paying_the_mana_zone_glows_and_of_the_mana_only_the_chosen():
    table = Table(mine={"hand": ["Orkallion"], "mana": ["June", "Zrul", "Zrul", "Zrul", "Zrul", "Flux"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Orkallion"))
    assert glowing_zone(window.screen.controls) is None
    window.click("Play card")
    controls = window.screen.controls
    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]

    assert glowing_zone(controls) is Zone.MANA
    lit = highlights(controls)
    assert {uid: lit[uid] for uid in mana if uid in lit} == {uid: SELECTED for uid in controls.selected}
    # the others can still be chosen, so they don't step back
    assert not any(dims(controls, uid, None) for uid in mana)

    window.click("Cancel")
    assert glowing_zone(controls) is None


def test_other_choices_light_up_what_can_be_chosen():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Rockoz"))
    window.click("Attack safeguards")
    controls = window.screen.controls

    assert glowing_zone(controls) is None
    assert {highlights(controls)[uid] for uid in table.safeguards(1, 2, 3, 4, 5)} == {CLICKABLE}
    # what can't be chosen steps back
    own_safeguard = table.safeguards(1, player=ME)[0]
    assert dims(controls, own_safeguard, highlights(controls).get(own_safeguard))


def test_attacking_safeguards():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Zrul"]})
    window = MatchWindow(table)
    window.click_card(table.mine("Rockoz"))
    window.click("Attack safeguards")
    window.click_card(*table.safeguards(2, 5))
    window.click("Attack")

    assert window.sent == [m.AttackSafeguards(table.mine("Rockoz"), tuple(table.safeguards(2, 5)))]


def test_attacking_a_creature():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Zrul"]}, {"battle": ["Flux", engaged("Ejzif")]})
    window = MatchWindow(table)
    window.click_card(table.mine("Zrul", "battle"))
    window.click("Attack a creature")
    window.click_card(table.theirs("Flux"))
    # the only creature that can be attacked is already selected
    assert selected(window) == [table.theirs("Ejzif")]
    window.click("Attack")

    assert window.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Ejzif"))]


def test_buttons_disappear_until_the_server_has_answered():
    window = MatchWindow(Table(Phase.ATTACK))
    window.click("End turn")
    assert not any(window.shows(text) for text in ("End turn", "Attack safeguards"))
    window.table.match.end_turn(ME)

    window.match_changed()

    assert window.shows("It is your opponent's turn.")
    assert not window.shows("End turn")


def test_refused_move_can_be_tried_again():
    window = MatchWindow(Table(Phase.ATTACK))
    window.click("End turn")
    window.receive(m.Rejected("EndTurn", "That is not possible."))
    assert window.shows("That is not possible.")
    window.press(pygame.K_RETURN)

    window.click("End turn")

    assert window.sent == [m.EndTurn(), m.EndTurn()]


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
    window.click("Confirm")

    assert window.sent == [m.Answer((table.theirs("Baraq"),), 1)]


def test_blocking():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor", "Jugguro, The Protector"]})
    table.attack_safeguards("Zrul", 3)
    window = MatchWindow(table, OPPONENT)
    assert window.shows("Your opponent attacks your safeguard 3 with Zrul.")

    window.click_card(table.theirs("Hulor"), table.theirs("Jugguro, The Protector"))
    window.click("Block")

    assert window.sent == [m.Answer((table.theirs("Jugguro, The Protector"),), 1)]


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
    window.hover(window.card_position(table.safeguards(1)[0]))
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
    assert selected(window) == []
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
    row = sorted((rect for _, rect in screen.drawn if top <= rect.centery <= bottom and rect.height < 40), key=lambda rect: rect.left)
    assert len(row) == 10
    for number, icon in zip(row[1::2], row[2::2]):
        assert number.right < icon.left
    for icon, number in zip(row[0::2], row[1::2]):
        assert icon.right <= number.left + 1
    assert row[-1].right <= (OWN_PLATE.right - PANEL_BORDER) * painter.scale + 1
    assert row[0].left >= (OWN_PLATE.left + 112) * painter.scale
    # a tooltip still finds each
    for element, area in plate.elements:
        assert plate.tooltip_at(area.center) == f"{element} mana"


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
        (texture, rect) for texture, rect in reversed(screen.drawn)
        if rect.collidepoint(middle) and rect.width < 40 * painter.scale
    )
    ink = digits.get_bounding_rect()
    assert -0.01 <= rect.top + (ink.top + ink.bottom) / 2 - middle[1] <= 1.01


# the cursor


def test_cursor_shows_what_a_click_would_do():
    table = Table(Phase.MANA, {"hand": ["Flux"]}, {"battle": ["Baraq"]})
    window = MatchWindow(table)

    def cursor_at(position):
        window.hover(position)
        return window.app.display.cursor

    assert cursor_at(window.card_position(table.mine("Flux"))) == Cursor.POINT
    assert cursor_at(OWN_ZONES[Zone.GRAVEYARD].center) == Cursor.POINT
    assert cursor_at(window.button("Next phase").rect.center) == Cursor.POINT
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

    assert selected(window) == []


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
        ("graveyard", "Murriephan, The Puny", "Choose a creature in your graveyard with cost 3 or less to move to your battle zone."),
        ("mana", "June", "Choose a card in your mana zone to return to your hand."),
    )
    for number, (zone, name, prompt) in enumerate(steps, start=1):
        assert window.shows(prompt)
        assert bool(window.screen._graveyards) == (zone == "graveyard")
        window.click_card(table.mine(name, zone))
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
    assert selected(window) == []
    assert not window.shows("Next phase")
    window.click_at(window.screen.chat.field.rect.center)
    window.type("hello?")
    window.press(pygame.K_RETURN)
    assert window.sent == [m.SendChat("hello?")]

    window.receive(m.OpponentReconnected())

    assert window.shows("Next phase")
    assert window.shows("Surrender")


def test_every_card_can_be_shown_on_the_board():
    names = [card.name for card in CARDS.values()]
    table = Table(mine={"hand": names, "battle": names, "mana": names, "graveyard": names})
    window = MatchWindow(table)
    window.frames()
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)


def test_double_click_on_next_phase_does_not_end_the_turn():
    table = Table(Phase.SUMMON)
    window = MatchWindow(table)
    position = window.button("Next phase").rect.center
    window.click("Next phase")
    table.match.next_phase(ME)
    window.match_changed()
    assert window.button("End turn").rect.center == position

    window.click_at(position)

    assert window.sent == [m.NextPhase()]
    for _ in range(40):
        window.frames(1)
    window.click_at(position)
    assert window.sent == [m.NextPhase(), m.EndTurn()]


def test_end_turn_works_at_once_when_the_phase_did_not_just_change():
    window = MatchWindow(Table(Phase.ATTACK))

    window.click("End turn")

    assert window.sent == [m.EndTurn()]


def test_button_that_passes_always_has_the_same_place():
    places = {}
    for phase, text in ((Phase.MANA, "Next phase"), (Phase.SUMMON, "Next phase"), (Phase.ATTACK, "End turn")):
        places[phase] = MatchWindow(Table(phase, {"hand": ["Jollish"]})).button(text).rect.center
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 3)
    places["block"] = MatchWindow(table, OPPONENT).button("Don't block").rect.center

    assert len(set(places.values())) == 1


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
    window = MatchWindow(Table())
    painter = window.app.painter
    window.frames(400)
    made = []
    display = window.app.display
    display.texture = lambda surface, additive=False: made.append(surface.get_size())

    for card in CARDS.values():
        for face, width in ((Face.COMPACT, 140), (Face.COMPACT, 94), (Face.MANA, 88), (Face.FULL, 156), (Face.FULL, 320), (Face.FULL, 124), (Face.FULL, 264), (Face.MANA, 48)):
            painter.card(card, face, (500, 500), (width, round(width * 1.4)))

    assert made == []
