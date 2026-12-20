"""What the mouse is doing with the cards, as transitions between states."""

import random
import subprocess
import sys
from pathlib import Path

import pytest

from clash.client.interaction import (
    Choosing,
    Chosen,
    Clicked,
    Dropped,
    Gesture,
    Grip,
    Interaction,
    Missed,
    State,
    Targets,
)

CARD, OTHER, MANA_CARD, ATTACKER = 1, 2, 3, 4
CREATURE, FIRST, SECOND, THIRD = 20, 31, 32, 33
MANA, BATTLE = "mana", "battle"
HOME = (500, 900)
AWAY = (500, 600)
ELSEWHERE = (800, 300)


def carrying():
    interaction = Interaction()
    carry = Gesture(Grip.CARRY, (Targets(frozenset({MANA, BATTLE})),))
    interaction.offer({CARD: carry, OTHER: carry}, clickable={MANA_CARD})
    return interaction


def aiming(breaks=2):
    interaction = Interaction()
    attack = Gesture(Grip.AIM, (Targets(frozenset({CREATURE})), Targets(frozenset({FIRST, SECOND, THIRD}), breaks)))
    interaction.offer({ATTACKER: attack})
    return interaction


def click(interaction, card, spot, position):
    pressed = interaction.press(card, spot, position)
    return pressed or interaction.release(spot, position)


def drag(interaction, card, spot, start=HOME, end=AWAY):
    assert interaction.press(card, None, start) is None
    interaction.move(end)
    return interaction.release(spot, end)


def is_at_rest(interaction, state=State.IDLE):
    return (interaction.state, interaction.source, interaction.pinned) == (state, None, ())


# picking up


def test_nothing_is_held_at_first():
    assert is_at_rest(Interaction())


def test_pressing_a_card_only_presses_it():
    interaction = carrying()

    assert interaction.press(CARD, None, HOME) is None

    assert (interaction.state, interaction.source) == (State.PRESSED, CARD)


@pytest.mark.parametrize(
    ("distance", "state"), [(0, State.PRESSED), (7, State.PRESSED), (8, State.DRAGGING), (300, State.DRAGGING)]
)
def test_press_becomes_a_drag_8_away(distance, state):
    interaction = carrying()
    interaction.press(CARD, None, HOME)

    interaction.move((HOME[0] + distance, HOME[1]))

    assert interaction.state is state


def test_dragging_what_aims_is_aiming():
    interaction = aiming()
    interaction.press(ATTACKER, None, HOME)

    interaction.move(AWAY)

    assert interaction.state is State.AIMING


@pytest.mark.parametrize("card", [None, 99, MANA])
def test_what_has_no_gesture_is_not_picked_up(card):
    interaction = carrying()

    assert interaction.press(card, None, HOME) is None

    assert is_at_rest(interaction)


def test_what_only_takes_clicks_is_clicked_on_the_press():
    interaction = carrying()

    assert interaction.press(MANA_CARD, None, HOME) == Clicked(MANA_CARD)

    assert is_at_rest(interaction)


# dragging


@pytest.mark.parametrize("target", [MANA, BATTLE])
def test_card_dragged_onto_a_target_is_dropped_there(target):
    interaction = carrying()

    assert drag(interaction, CARD, target) == Dropped(CARD, (target,))

    assert is_at_rest(interaction)


def test_card_dragged_onto_something_else_snaps_back_and_says_where_it_was_let_go():
    interaction = carrying()

    assert drag(interaction, CARD, CREATURE) == Missed(CARD, CREATURE)

    assert is_at_rest(interaction)


def test_card_let_go_over_nothing_snaps_back():
    interaction = carrying()

    assert drag(interaction, CARD, None) is None

    assert is_at_rest(interaction)


@pytest.mark.parametrize(("distance", "dropped"), [(39, False), (40, True)])
def test_drop_has_to_be_meant_by_moving_40(distance, dropped):
    interaction = carrying()

    result = drag(interaction, CARD, MANA, end=(HOME[0] + distance, HOME[1]))

    assert (result == Dropped(CARD, (MANA,))) is dropped
    # otherwise it was a click, which picks the card up
    assert interaction.held_by_click is not dropped


def test_card_dragged_away_and_back_is_put_back_and_not_held():
    interaction = carrying()
    interaction.press(CARD, None, HOME)
    interaction.move(AWAY)

    assert interaction.release(None, HOME) is None

    assert is_at_rest(interaction)


def test_release_without_a_press_does_nothing():
    interaction = carrying()

    assert interaction.release(BATTLE, AWAY) is None

    assert is_at_rest(interaction)


# click, then click


def test_click_picks_a_card_up():
    interaction = carrying()

    assert click(interaction, CARD, None, HOME) is None

    assert (interaction.state, interaction.source, interaction.held_by_click) == (State.DRAGGING, CARD, True)


def test_second_click_on_a_target_drops_the_card_there():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, None, BATTLE, AWAY) == Dropped(CARD, (BATTLE,))

    assert is_at_rest(interaction)


def test_double_click_where_a_target_lies_under_the_card_drops_nothing():
    interaction = carrying()
    # a raised card of the hand lies over the mana zone
    click(interaction, CARD, MANA, HOME)

    assert click(interaction, None, MANA, (HOME[0] + 2, HOME[1])) is None

    assert is_at_rest(interaction)


def test_second_click_on_the_card_itself_puts_it_back():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, CARD, None, HOME) is None

    assert is_at_rest(interaction)


@pytest.mark.parametrize("position", [(HOME[0] + 12, HOME[1]), AWAY])
def test_click_on_another_card_puts_the_held_one_back_and_picks_up_nothing(position):
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, OTHER, None, position) is None

    assert is_at_rest(interaction)


def test_after_putting_back_another_card_is_picked_up_by_the_next_click():
    interaction = carrying()
    click(interaction, CARD, None, HOME)
    click(interaction, OTHER, None, AWAY)

    click(interaction, OTHER, None, AWAY)

    assert (interaction.state, interaction.source, interaction.held_by_click) == (State.DRAGGING, OTHER, True)


def test_click_on_another_attacker_while_aiming_puts_the_arrow_away():
    interaction = Interaction()
    attack = Gesture(Grip.AIM, (Targets(frozenset({CREATURE})),))
    interaction.offer({ATTACKER: attack, OTHER: attack})
    click(interaction, ATTACKER, None, HOME)

    assert click(interaction, OTHER, None, AWAY) is None

    assert is_at_rest(interaction)


def test_card_stays_held_while_something_is_clicked_that_takes_clicks():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, MANA_CARD, None, AWAY) == Clicked(MANA_CARD)

    assert (interaction.state, interaction.source) == (State.DRAGGING, CARD)


def test_target_comes_before_what_takes_clicks():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, MANA_CARD, MANA, AWAY) == Dropped(CARD, (MANA,))


def test_second_click_on_nothing_puts_the_card_back():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    assert click(interaction, None, None, AWAY) is None

    assert is_at_rest(interaction)


# aiming


@pytest.mark.parametrize("way", [drag, None], ids=["drag", "clicks"])
def test_single_target_is_taken_at_once(way):
    interaction = aiming()
    if way:
        result = way(interaction, ATTACKER, CREATURE)
    else:
        click(interaction, ATTACKER, None, HOME)
        result = click(interaction, CREATURE, CREATURE, AWAY)

    assert result == Dropped(ATTACKER, (CREATURE,))
    assert is_at_rest(interaction)


def test_first_of_two_targets_is_pinned_and_the_arrow_goes_on_without_the_button_held():
    interaction = aiming()

    assert drag(interaction, ATTACKER, FIRST) is None

    assert (interaction.state, interaction.pinned, interaction.held_by_click) == (State.AIMING, (FIRST,), True)
    assert interaction.open_targets == {SECOND, THIRD}


def test_second_target_completes_the_attack_in_the_order_that_was_aimed():
    interaction = aiming()
    drag(interaction, ATTACKER, THIRD)

    assert click(interaction, FIRST, FIRST, ELSEWHERE) == Dropped(ATTACKER, (THIRD, FIRST))

    assert is_at_rest(interaction)


def test_two_targets_can_be_clicked_one_after_the_other():
    interaction = aiming()
    click(interaction, ATTACKER, None, HOME)

    assert click(interaction, FIRST, FIRST, AWAY) is None
    assert click(interaction, SECOND, SECOND, ELSEWHERE) == Dropped(ATTACKER, (FIRST, SECOND))


@pytest.mark.parametrize(
    "spot", [None, 99, FIRST, CREATURE], ids=["nothing", "no target", "the pinned one", "the other kind"]
)
def test_miss_of_the_second_target_keeps_the_first(spot):
    interaction = aiming()
    drag(interaction, ATTACKER, FIRST)

    result = click(interaction, spot, spot, ELSEWHERE)

    assert result == (None if spot is None else Missed(ATTACKER, spot))
    assert (interaction.state, interaction.pinned) == (State.AIMING, (FIRST,))


def test_one_target_is_enough_where_only_one_is_asked_for():
    assert drag(aiming(breaks=1), ATTACKER, SECOND) == Dropped(ATTACKER, (SECOND,))


def test_every_target_is_open_until_one_is_pinned():
    interaction = aiming()
    interaction.press(ATTACKER, None, HOME)

    assert interaction.open_targets == {CREATURE, FIRST, SECOND, THIRD}


def test_nothing_is_open_while_nothing_is_held():
    assert aiming().open_targets == set()


# taking back


def test_going_back_unpins_and_then_lets_go():
    interaction = aiming()
    drag(interaction, ATTACKER, FIRST)

    interaction.back()
    assert (interaction.state, interaction.pinned) == (State.AIMING, ())
    interaction.back()

    assert is_at_rest(interaction)


def test_canceling_lets_go_of_everything():
    interaction = aiming()
    drag(interaction, ATTACKER, FIRST)

    interaction.cancel()

    assert is_at_rest(interaction)


def test_button_that_comes_up_after_canceling_drops_nothing():
    interaction = carrying()
    interaction.press(CARD, None, HOME)
    interaction.move(AWAY)
    interaction.back()

    assert interaction.release(BATTLE, AWAY) is None

    assert is_at_rest(interaction)


# choosing


def choosing(minimum, maximum, options=(FIRST, SECOND, THIRD)):
    interaction = carrying()
    interaction.offer(choosing=Choosing(options, minimum, maximum))
    return interaction


def test_single_choice_is_made_by_one_click():
    interaction = choosing(1, 1)
    assert interaction.state is State.CHOOSING

    assert interaction.press(SECOND, None, HOME) == Chosen((SECOND,))


def test_several_are_chosen_in_the_order_of_the_clicks_and_then_confirmed():
    interaction = choosing(2, 2)
    assert interaction.press(THIRD, None, HOME) is None
    assert interaction.confirm() is None

    interaction.press(FIRST, None, HOME)

    assert interaction.picked == (THIRD, FIRST)
    assert interaction.confirm() == Chosen((THIRD, FIRST))


def test_click_on_a_chosen_one_takes_it_back():
    interaction = choosing(2, 2)
    interaction.press(THIRD, None, HOME)

    interaction.press(THIRD, None, HOME)

    assert interaction.picked == ()


def test_no_more_are_picked_than_are_asked_for():
    interaction = choosing(2, 2)
    for option in (FIRST, SECOND, THIRD):
        interaction.press(option, None, HOME)

    assert interaction.picked == (FIRST, SECOND)


@pytest.mark.parametrize("card", [None, 99, CARD, MANA_CARD])
def test_only_options_can_be_picked_while_choosing(card):
    interaction = choosing(2, 2)

    assert interaction.press(card, None, HOME) is None

    assert (interaction.state, interaction.picked, interaction.source) == (State.CHOOSING, (), None)


def test_none_can_be_confirmed_where_none_are_asked_for():
    assert choosing(0, 1).confirm() == Chosen(())


def test_choice_that_arrives_lets_go_of_the_held_card():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    interaction.offer(choosing=Choosing((FIRST,), 1, 1))

    assert is_at_rest(interaction, State.CHOOSING)


def test_same_choice_offered_again_keeps_what_is_picked():
    interaction = choosing(2, 2)
    interaction.press(FIRST, None, HOME)

    interaction.offer(choosing=Choosing((FIRST, SECOND, THIRD), 2, 2))

    assert interaction.picked == (FIRST,)


def test_choice_that_is_over_leaves_nothing_picked():
    interaction = choosing(2, 2)
    interaction.press(FIRST, None, HOME)

    interaction.offer()

    assert is_at_rest(interaction)
    assert interaction.picked == () and interaction.confirm() is None


def test_canceling_does_not_end_a_choice():
    interaction = choosing(1, 1)

    interaction.cancel()

    assert interaction.state is State.CHOOSING


# waiting


def test_waiting_takes_nothing():
    interaction = carrying()
    interaction.wait()

    assert interaction.press(MANA_CARD, None, HOME) is None
    assert interaction.press(CARD, None, HOME) is None
    assert interaction.release(BATTLE, AWAY) is None
    interaction.cancel()
    interaction.offer({})

    assert is_at_rest(interaction, State.WAITING)


def test_waiting_lets_go_of_the_held_card():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    interaction.wait()

    assert is_at_rest(interaction, State.WAITING)


@pytest.mark.parametrize(("make", "state"), [(carrying, State.IDLE), (lambda: choosing(1, 1), State.CHOOSING)])
def test_waiting_is_over_where_it_began(make, state):
    interaction = make()
    interaction.wait()

    interaction.resume()

    assert interaction.state is state


def test_resuming_without_waiting_changes_nothing():
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    interaction.resume()

    assert (interaction.state, interaction.source) == (State.DRAGGING, CARD)


# an update during a gesture


def test_same_gestures_offered_again_keep_the_card_held():
    interaction = carrying()
    click(interaction, CARD, None, HOME)
    carry = Gesture(Grip.CARRY, (Targets(frozenset({MANA, BATTLE})),))

    interaction.offer({CARD: carry}, clickable={MANA_CARD})

    assert interaction.source == CARD


@pytest.mark.parametrize(
    "gestures", [{}, {CARD: Gesture(Grip.CARRY, (Targets(frozenset({BATTLE})),))}], ids=["gone", "other targets"]
)
def test_card_whose_gesture_changes_is_let_go(gestures):
    interaction = carrying()
    click(interaction, CARD, None, HOME)

    interaction.offer(gestures)

    assert is_at_rest(interaction)


# what always holds


@pytest.mark.parametrize("count", [0, -1])
def test_targets_need_to_ask_for_at_least_one(count):
    with pytest.raises(ValueError):
        Targets(frozenset({CREATURE}), count)


def test_whatever_the_mouse_does_only_what_is_allowed_comes_out():
    rng = random.Random(5)
    carry = Gesture(Grip.CARRY, (Targets(frozenset({MANA, BATTLE})),))
    attack = Gesture(Grip.AIM, (Targets(frozenset({CREATURE})), Targets(frozenset({FIRST, SECOND, THIRD}), 2)))
    allowed = {CARD: carry, ATTACKER: attack}
    things = [None, CARD, MANA_CARD, ATTACKER, CREATURE, FIRST, SECOND, THIRD, MANA, BATTLE, 99]
    seen = set()
    interaction = Interaction()
    interaction.offer(allowed, clickable={MANA_CARD})

    for _ in range(50_000):
        card, spot = rng.choice(things), rng.choice(things)
        position = rng.choice((HOME, (HOME[0] + 20, HOME[1]), AWAY, ELSEWHERE))
        action = rng.choice(("press", "press", "release", "release", "move", "back", "cancel"))
        result = None
        if action == "press":
            result = interaction.press(card, spot, position)
        elif action == "release":
            result = interaction.release(spot, position)
        elif action == "move":
            interaction.move(position)
        else:
            getattr(interaction, action)()

        held = interaction.state in (State.PRESSED, State.DRAGGING, State.AIMING)
        assert held == (interaction.source is not None)
        assert held or (not interaction.pinned and not interaction.held_by_click)
        assert len(interaction.pinned) <= 1
        if isinstance(result, Dropped):
            groups = allowed[result.card].targets
            assert any(len(result.on) == group.count and set(result.on) <= group.options for group in groups)
            assert len(set(result.on)) == len(result.on)
            assert not held
        seen.add((interaction.state, type(result).__name__))

    assert {state for state, _ in seen} == {State.IDLE, State.PRESSED, State.DRAGGING, State.AIMING}
    assert {kind for _, kind in seen} == {"NoneType", "Clicked", "Dropped", "Missed"}


def test_it_works_without_pygame():
    code = "import sys; sys.modules['pygame'] = None; from clash.client import interaction; print('imported')"

    run = subprocess.run(
        [sys.executable, "-B", "-c", code], cwd=Path(__file__).parent.parent, capture_output=True, text=True
    )

    assert run.stdout.splitlines()[-1:] == ["imported"], run.stderr
