"""Where everything lies in a match, up to the fullest boards there can be."""

import itertools

import pygame
import pytest
from table import CARDS, ME, OPPONENT, Table, engaged

from clash.cards import Zone
from clash.client import layout
from clash.client.card_faces import Face
from clash.rules import view_for

SCREEN = pygame.Rect(0, 0, 1920, 1080)
PANELS = {
    "opponent's plate": layout.OPPONENT_PLATE,
    "own plate": layout.OWN_PLATE,
    "inspected card": layout.INSPECTED_CARD,
    "inspector's notes": layout.INSPECTOR_NOTES,
    "turn": layout.TURN_PANEL,
    "ribbon": layout.RIBBON,
    "chat": layout.CHAT,
    "surrender": layout.SURRENDER,
    "pass": layout.PASS_BUTTON,
    "settings": layout.SETTINGS,
    **{f"action {index}": rect for index, rect in enumerate(layout.ACTION_BUTTONS)},
}


def zones():
    for side, rects in (("own", layout.OWN_ZONES), ("opponent's", layout.OPPONENT_ZONES)):
        for zone, rect in rects.items():
            yield f"{side} {zone}", rect


def crowded():
    battle = [engaged("Zrul"), "Baraq", "June", engaged("Flux")] * 3
    mana = [engaged("June"), "Zrul", "Flux", "Terrane", engaged("Ejzif")] * 5
    graveyard = ["Volta"] * 40
    safeguards = ["Hulor"] * 9
    table = Table(
        mine={"hand": ["Flux"] * 20, "battle": battle, "mana": mana, "graveyard": graveyard, "safeguards": safeguards},
        theirs={
            "hand": ["June"] * 20,
            "battle": battle,
            "mana": mana,
            "graveyard": graveyard,
            "safeguards": safeguards,
        },
    )
    return table, view_for(table.match, ME)


def can_be_reached(placed, cards):
    """Whether some point of the card is neither covered nor off the screen."""
    visible = placed.rect.clip(SCREEN)
    for x, y in itertools.product(range(visible.left, visible.right, 3), range(visible.top, visible.bottom, 6)):
        if layout.topmost(cards, (x, y)) is placed:
            return True
    return False


def test_design_is_1920_by_1080():
    assert tuple(layout.SCREEN) == tuple(SCREEN)


def test_panels_and_zones_never_overlap_and_stay_on_the_screen():
    everything = [*zones(), *PANELS.items()]
    # the ribbon only appears for a while, and may then cover the battle zones that reach up to the middle line
    may_overlap = {frozenset({"own battle", "ribbon"}), frozenset({"opponent's battle", "ribbon"})}

    for name, rect in everything:
        assert SCREEN.contains(rect), name
    for (first, a), (second, b) in itertools.combinations(everything, 2):
        if frozenset({first, second}) not in may_overlap:
            assert not a.colliderect(b), f"{first} and {second}"


@pytest.mark.parametrize("own, middle", [(True, 601), (False, 343)])
@pytest.mark.parametrize("battle", [["Zrul"], ["Zrul", engaged("Baraq")], ["Zrul"] * 12])
def test_battle_cards_lie_halfway_between_the_middle_line_and_the_back_row(own, middle, battle):
    # the line is at 472, the own back row begins at 730 and the opponent's ends at 214
    table = Table(**{"mine" if own else "theirs": {"battle": battle}})
    view = view_for(table.match, ME)
    cards = layout.place_side(view.own if own else view.opponent, own, CARDS)

    placed = [card for card in cards if card.zone is Zone.BATTLE]
    assert len(placed) == len(battle)
    assert {card.rect.centery for card in placed} == {middle}


def test_rope_runs_along_the_middle_line():
    assert layout.ROPE.centery == 472
    assert layout.ROPE.left == layout.RIBBON.left and layout.ROPE.width == layout.RIBBON.width


# a card held by the mouse


@pytest.mark.parametrize("point", [(966, 600), (966, 300), (966, 900)])
def test_held_card_is_straight_in_front_of_the_hand(point):
    assert layout.held_tilt(point) == 0


def test_held_card_leans_away_from_the_middle_of_the_hand():
    # clockwise is positive: on the left the card leans left
    assert layout.held_tilt((356, 601)) == pytest.approx(-27.36, abs=0.01)
    assert layout.held_tilt((1266, 500)) == pytest.approx(13.19, abs=0.01)


def test_held_card_leans_the_same_way_on_both_sides():
    for offset, y in itertools.product((40, 250, 610, 900), (100, 601, 1000)):
        assert layout.held_tilt((966 + offset, y)) == pytest.approx(-layout.held_tilt((966 - offset, y)))


def test_held_card_leans_more_the_further_it_is_to_a_side():
    tilts = [layout.held_tilt((x, 700)) for x in range(0, 1921, 40)]

    assert tilts == sorted(tilts)
    assert len(set(tilts)) > 20


@pytest.mark.parametrize("point, tilt", [((0, 1080), -30), ((1920, 1080), 30), ((100, 400), -30), ((-500, 900), -30)])
def test_held_card_leans_at_most_30_degrees(point, tilt):
    assert layout.held_tilt(point) == tilt


def test_inspected_card_is_wide_enough_to_be_read():
    assert layout.INSPECTED_CARD.width >= 300


@pytest.mark.parametrize("side", ["own", "opponent"])
def test_fullest_board_stays_in_its_zones(side):
    table, view = crowded()
    cards = layout.place_side(getattr(view, side), side == "own", CARDS)
    zone_rects = layout.OWN_ZONES if side == "own" else layout.OPPONENT_ZONES

    for zone in (Zone.MANA, Zone.SAFEGUARDS, Zone.BATTLE, Zone.GRAVEYARD):
        placed = [card for card in cards if card.zone is zone]
        assert len(placed) == {Zone.MANA: 25, Zone.SAFEGUARDS: 9, Zone.BATTLE: 12, Zone.GRAVEYARD: 1}[zone]
        assert all(zone_rects[zone].contains(card.rect) for card in placed), zone


@pytest.mark.parametrize("side", ["own", "opponent"])
def test_every_card_of_the_fullest_board_can_be_reached(side):
    table, view = crowded()
    cards = layout.place_side(getattr(view, side), side == "own", CARDS)

    for placed in cards:
        assert can_be_reached(placed, cards), (placed.zone, placed.rect)


def test_every_card_of_the_fullest_hand_can_be_reached():
    table, view = crowded()
    hand = layout.place_hand(view.own.hand)

    assert len(hand) == 20
    for placed in hand:
        assert placed.rect.clip(SCREEN).height > 60
        assert can_be_reached(placed, hand)


@pytest.mark.parametrize("count", [1, 2, 7, 8, 14, 25, 40])
def test_any_amount_of_mana_fits_and_can_be_reached(count):
    table = Table(mine={"mana": [engaged("June") if index % 3 == 0 else "Zrul" for index in range(count)]})
    cards = [card for card in layout.place_side(view_for(table.match, ME).own, True, CARDS) if card.zone is Zone.MANA]

    assert len(cards) == count
    for placed in cards:
        assert layout.OWN_ZONES[Zone.MANA].contains(placed.rect)
        assert can_be_reached(placed, cards)


def test_mana_is_grouped_by_element_in_the_order_it_was_played():
    names = ["June", engaged("Zrul"), "Flux", "Zrul", engaged("Volta"), "Ejzif", "Terrane", "Baraq"]
    table = Table(mine={"mana": names})

    ordered = layout.mana_order(view_for(table.match, ME).own.mana, CARDS)

    assert [(CARDS[card.card].name, card.engaged) for card in ordered] == [
        ("Flux", False),
        ("Volta", True),
        ("Baraq", False),
        ("Terrane", False),
        ("Ejzif", False),
        ("Zrul", True),
        ("Zrul", False),
        ("June", False),
    ]


def test_engaging_mana_moves_none_of_it():
    table = Table(mine={"mana": ["Zrul", "Flux", "Zrul", "Zrul", "June"]})
    before = layout.place_side(view_for(table.match, ME).own, True, CARDS)

    table.match.zones[ME]["mana"][0].engaged = True
    after = layout.place_side(view_for(table.match, ME).own, True, CARDS)

    # only turned, at the place it had
    assert [placed.view.uid for placed in after] == [placed.view.uid for placed in before]


def test_battle_cards_shrink_before_they_overlap():
    few, more = (
        [
            c
            for c in layout.place_side(view_for(Table(mine={"battle": ["Zrul"] * n}).match, ME).own, True, CARDS)
            if c.zone is Zone.BATTLE
        ]
        for n in (3, 9)
    )

    assert more[0].size[0] < few[0].size[0]
    assert all(left.rect.right <= right.rect.left for left, right in zip(more, more[1:]))


def test_faces_follow_the_zones():
    table = Table(mine={"hand": ["Flux"], "battle": ["Zrul"], "mana": ["June"], "graveyard": ["Volta"]})
    own = view_for(table.match, ME).own
    cards = layout.place_side(own, True, CARDS) + layout.place_hand(own.hand)

    faces = {card.zone: card.face for card in cards if card.zone is not Zone.SAFEGUARDS}
    assert faces == {
        Zone.HAND: Face.FULL,
        Zone.BATTLE: Face.COMPACT,
        Zone.MANA: Face.MANA,
        Zone.GRAVEYARD: Face.COMPACT,
    }


def test_what_lies_along_the_middle_of_the_board_shares_its_middle():
    table = Table(mine={"safeguards": ["Hulor"] * 5})
    safeguards = [
        card.rect
        for card in layout.place_side(view_for(table.match, ME).own, True, CARDS)
        if card.zone is Zone.SAFEGUARDS
    ]

    for zones in (layout.OWN_ZONES, layout.OPPONENT_ZONES):
        assert zones[Zone.BATTLE].centerx == 966
        assert zones[Zone.SAFEGUARDS].centerx == 966
    assert (safeguards[0].left + safeguards[-1].right) / 2 == pytest.approx(966, abs=1)
    assert [right.left - left.right for left, right in zip(safeguards, safeguards[1:])] == [20] * 4


@pytest.mark.parametrize("count", [1, 2, 5, 10, 20])
def test_opponents_hand_shares_the_middle_of_the_board(count):
    backs = layout.opponent_hand(count)

    assert (backs[0][0].left + backs[-1][0].right) / 2 == pytest.approx(966, abs=2)


def test_six_safeguards_do_not_overlap_and_nine_still_show_their_numbers():
    def placed(count):
        table = Table(mine={"safeguards": ["Hulor"] * count})
        return [
            card
            for card in layout.place_side(view_for(table.match, ME).own, True, CARDS)
            if card.zone is Zone.SAFEGUARDS
        ]

    six = placed(6)
    assert all(left.rect.right <= right.rect.left for left, right in zip(six, six[1:]))
    assert not any(card.crowded for card in placed(9))


@pytest.mark.parametrize("side", ["own", "opponent"])
def test_deck_lies_halfway_between_the_safeguards_and_the_graveyard(side):
    table = Table(mine={"safeguards": ["Hulor"] * 5}, theirs={"safeguards": ["Hulor"] * 5})
    cards = layout.place_side(getattr(view_for(table.match, ME), side), side == "own", CARDS)
    zones = layout.OWN_ZONES if side == "own" else layout.OPPONENT_ZONES
    safeguards_end = max(card.rect.right for card in cards if card.zone is Zone.SAFEGUARDS)
    # a full pile reaches 9 further to the left than its bottom card, which is 94 wide
    pile_left, pile_right = zones[Zone.DECK].centerx - 47 - 9, zones[Zone.DECK].centerx + 47

    assert abs((pile_left - safeguards_end) - (zones[Zone.GRAVEYARD].left - pile_right)) <= 1


def test_right_column_has_one_middle():
    buttons = [layout.PASS_BUTTON, *layout.ACTION_BUTTONS]

    assert [rect.centerx for rect in [layout.TURN_PANEL, layout.CHAT, *buttons]] == [1745] * 5


def test_tilted_card_is_hit_where_it_is_drawn():
    view = view_for(Table(mine={"battle": ["Zrul"]}).match, ME).own.battle[0]
    placed = layout.PlacedCard(view, Zone.HAND, pygame.Rect(0, 0, 100, 200), (100, 200), Face.FULL, angle=10)

    assert placed.contains((50, 100))
    # clockwise: the top goes to the right, so this corner of the upright rectangle is empty
    assert not placed.contains((2, 2))
    assert placed.contains((98, 14))


@pytest.mark.parametrize("count", [0, 1, 5, 20, 40])
def test_opponents_hand_is_a_row_of_backs_at_the_top(count):
    backs = layout.opponent_hand(count)

    assert len(backs) == count
    for rect, _ in backs:
        assert rect.bottom <= layout.OPPONENT_ZONES[Zone.MANA].top
        assert layout.OPPONENT_PLATE.right <= rect.left and rect.right <= layout.TURN_PANEL.left


def test_graveyards_of_40_cards_fit_into_the_tray():
    table, view = crowded()
    for top in (layout.OPPONENT_TRAY_TOP, layout.OWN_TRAY_TOP):
        cards = layout.place_tray(view.own.graveyard, top)

        assert len(cards) == 40
        assert all(layout.TRAY.contains(card.rect) for card in cards)
        assert all(can_be_reached(card, cards) for card in cards)


def test_opponent_has_no_hand_to_place():
    table, view = crowded()

    assert not [card for card in layout.place_side(view.opponent, False, CARDS) if card.zone is Zone.HAND]
    assert len(table.match.zones[OPPONENT][Zone.HAND]) == 20


@pytest.mark.parametrize("count", [1, 5, 10])
def test_cards_in_the_opponents_hand_show_by_half(count):
    for rect, _ in layout.opponent_hand(count):
        # the middle ones hang lower than the ends of the fan
        assert 0.4 <= rect.bottom / rect.height <= 0.6


def test_cards_in_the_own_hand_show_almost_in_full_and_not_more():
    table = Table(mine={"hand": ["Zrul"] * 7})
    hand = layout.place_hand(view_for(table.match, ME).own.hand)

    for placed in hand:
        assert 0.85 <= (SCREEN.bottom - placed.rect.top) / placed.rect.height < 1


# the portrait that a direct attack meets


@pytest.mark.parametrize("own", [False, True], ids=["opponent's", "own"])
def test_portrait_holds_the_points_of_its_circle_and_no_others(own):
    portrait = layout.OWN_PORTRAIT if own else layout.OPPONENT_PORTRAIT
    radius = portrait.width // 2

    assert portrait.collidepoint(portrait.center)
    assert portrait.collidepoint(portrait.centerx + radius - 2, portrait.centery)
    assert portrait.collidepoint((portrait.centerx, portrait.centery - radius + 2))
    # the corners of the square around it are not part of it
    assert not portrait.collidepoint((portrait.left + 3, portrait.top + 3))
    assert not portrait.collidepoint((portrait.right - 3, portrait.bottom - 3))
    assert not portrait.collidepoint((portrait.centerx + radius + 3, portrait.centery))


@pytest.mark.parametrize("own", [False, True], ids=["opponent's", "own"])
def test_portrait_comes_in_from_the_edge_of_the_screen_to_where_it_rests(own):
    rest = layout.OWN_PORTRAIT if own else layout.OPPONENT_PORTRAIT

    assert layout.portrait(own, 1.0) == rest
    assert not layout.portrait(own, 0.0).colliderect(layout.SCREEN)
    heights = [layout.portrait(own, step / 10).centery for step in range(11)]
    assert heights == sorted(heights, reverse=own)
    assert layout.SCREEN.contains(rest)
    assert layout.portrait(own, 0.5).centerx == rest.centerx


def test_portraits_lie_in_the_middle_of_the_room_that_a_player_without_safeguards_and_hand_leaves():
    # the opponent's in their back row, where the safeguards would be
    row = layout.OPPONENT_ZONES[Zone.MANA]
    assert row.top < layout.OPPONENT_PORTRAIT.centery < row.bottom
    # the player's in the middle of what lies between their battle zone and the bottom of the screen
    battle = layout.OWN_ZONES[Zone.BATTLE]
    middle = (battle.bottom + layout.SCREEN.bottom) / 2
    assert abs(layout.OWN_PORTRAIT.centery - middle) <= 1
    assert layout.OWN_PORTRAIT.top >= battle.bottom - 40 and layout.SCREEN.contains(layout.OWN_PORTRAIT)
    # nothing of the hand stays in the part of the screen where the own portrait is
    hand_top = layout.OWN_ZONES[Zone.HAND].top
    assert hand_top + layout.HAND_SLIDE >= layout.SCREEN.bottom
    # the guard is a circle a little larger than the portrait, on it
    assert layout.guards_on([]) == [layout.OWN_GUARD]
    assert layout.OWN_GUARD.center == layout.OWN_PORTRAIT.center
    assert layout.OWN_GUARD.width == layout.OWN_PORTRAIT.width + 2 * layout.GUARD_MARGIN
