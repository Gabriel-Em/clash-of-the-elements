import math
import random
from dataclasses import replace
from typing import get_args

import pygame
import pytest
from table import ANY_DECK, BY_NAME, CARDS, ME, OPPONENT, PLENTY_OF_MANA, Table, card, engaged
from test_client_match import MatchWindow, guards, ribbon_texts
from test_random_matches import play_random_match
from window import NoScreen

from clash.cards import Zone
from clash.client import animation, layout, match_overlays, style
from clash.client import board as board_module
from clash.client.animation import (
    BANNER_MARGIN,
    Arrow,
    Banner,
    Glide,
    Stage,
    Step,
    banner_layout,
    deal_steps,
    draw_arrow,
    is_untouched,
    steps_for,
)
from clash.client.board import Board, InPlace
from clash.client.card_faces import Face
from clash.client.cursors import Cursor
from clash.client.layout import OPPONENT_ZONES, OWN_ZONES
from clash.client.match_controls import MatchControls
from clash.client.match_events import apply_event, describe_event
from clash.client.painter import Painter
from clash.client.particles import Particles
from clash.client.preferences import SafeguardAsking, Speed
from clash.client.rails import GROW_TIME, Rails
from clash.client.screens.result import ResultScreen
from clash.client.style import Typeface
from clash.client.timeline import Part, Timeline, smooth
from clash.protocol import messages as m
from clash.protocol import pacing
from clash.rules import CardMoved, EndReason, Match, Phase, view_for
from clash.rules import events as rule_events
from clash.rules.match import Modifier


def seen(events, player):
    return tuple(event.seen_by(player) for event in events)


class AnimatedWindow(MatchWindow):
    """Time passes only when the test says so."""

    watches_animations = True

    def happens(self, events):
        self.receive(m.MatchUpdate(seen(events, self.player), view_for(self.table.match, self.player)))

    def wait(self, seconds):
        self.app.step(seconds)
        self.app.draw()

    @property
    def stage(self):
        return self.screen._stage


# steps


def test_every_animation_of_random_matches_can_be_drawn_and_ends_at_the_right_position():
    painter = Painter(NoScreen())
    kinds = set()
    stages = {}

    def watch(match, events):
        for player in (ME, OPPONENT):
            view = view_for(match, player)
            stage, controls = stages[player]
            controls.start_animations()
            steps = steps_for(stage.view, seen(events, player), CARDS)
            kinds.update(type(step).__name__ for step in steps)
            stage.add(steps)
            while stage.is_busy:
                stage.draw(painter, lambda board, in_place: board.draw(painter, controls, None, in_place=in_place))
                stage.advance(0.23)
            # what auras and effects make of the cards only comes with views, never from events
            assert (
                replace(
                    stage.view, actions=view.actions, decision=view.decision, result=view.result, states=view.states
                )
                == view
            )
            stage.view = view
            controls.set_view(view)

    def start(match):
        for player in (ME, OPPONENT):
            view = view_for(match, player)
            stages[player] = Stage(view), MatchControls(CARDS, view, lambda request: None, lambda *question: None)

    for seed in range(4):
        stages.clear()
        play_random_match(seed, started=start, watch=watch)

    assert kinds >= {"Glide", "Arrow", "Battle", "Banner"}


def test_creatures_that_return_together_move_together():
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Zrul", "Flux", "June"]})
    before = view_for(table.match, ME)

    steps = [step for step in steps_for(before, table.play("Tsunami"), CARDS) if isinstance(step, Glide)]

    # paying with six mana, playing the card, one step for all three creatures, and the spell leaving
    assert len(steps) == 9
    assert len(steps[7]._moves) == 3


def test_mana_is_engaged_one_card_after_the_other_from_left_to_right():
    table = Table(mine={"hand": ["Gulgurd"], "mana": ["June", "Zrul", "Flux", "June", "Zrul", "Flux", "Volta"]})
    before = view_for(table.match, ME)
    june, zrul, flux, june_2, zrul_2, flux_2, volta = [card.uid for card in before.own.mana]

    events = table.match.play_card(ME, table.mine("Gulgurd"), [zrul_2, volta, june, zrul, flux_2, flux])
    steps = steps_for(before, events, CARDS)

    engaged_cards = [[card.uid for card in step.after.own.mana if card.engaged] for step in steps]
    # on the board, mana lies by element: Air, then Fire, then Water. The view keeps the order of the zone
    assert engaged_cards == [
        [flux],
        [flux, flux_2],
        [flux, flux_2, volta],
        [zrul, flux, flux_2, volta],
        [zrul, flux, zrul_2, flux_2, volta],
        [june, zrul, flux, zrul_2, flux_2, volta],
        # Gulgurd enters the battle zone
        [june, zrul, flux, zrul_2, flux_2, volta],
    ]
    assert all(step.duration > 0 for step in steps)
    assert june_2 not in engaged_cards[-1]


def test_hidden_cards_stay_hidden_while_they_move():
    table = Table(Phase.ATTACK, theirs={"deck": ["Baraq"]})
    before = view_for(table.match, ME)
    events = seen(table.match.end_turn(ME), ME)
    stage = Stage(before)
    stage.add(steps_for(before, events, CARDS))

    poses = []
    while stage.is_busy:
        step = stage._steps[0]
        if isinstance(step, Glide):
            poses += [pose for motion in step._travels for pose in motion]
        stage.advance(step.duration)

    assert len(poses) == 2
    assert all(pose.card is None for pose in poses)


def test_card_turns_over_when_it_is_drawn_or_played_from_a_hidden_hand():
    table = Table(Phase.ATTACK, theirs={"deck": ["Baraq"], "hand": ["Flux"]})
    for player, events, expected in (
        (OPPONENT, table.match.end_turn(ME), 1),
        (ME, table.match.play_mana(OPPONENT, table.theirs("Flux")), 4),
    ):
        # the view before does not matter for this, as long as the card is where it starts
        view = view_for(Table(Phase.ATTACK, theirs={"deck": ["Baraq"], "hand": ["Flux"]}).match, player)
        stage = Stage(view)
        stage.add(step for step in steps_for(view, seen(events, player), CARDS) if isinstance(step, Glide))
        while stage.is_busy and not getattr(stage._steps[0], "_moves", None):
            stage.advance(stage._steps[0].duration)
        start, end = stage._steps[0]._travels[0]
        assert (start.card, end.card) == (None, expected)


class DrawnCards(Painter):
    """Remembers the names of the cards that it draws face up, in the order it draws them."""

    def __init__(self):
        super().__init__(NoScreen())
        self.drawn = []

    def card(self, card, face, center, size, angle=0.0, *arguments, **options):
        if card:
            self.drawn.append(card.name)
        super().card(card, face, center, size, angle, *arguments, **options)


def drawn_halfway_through_the_first_move(view, events):
    """The names of the cards as they are drawn halfway through the first step that moves or turns cards."""
    stage = Stage(view)
    controls = MatchControls(CARDS, view, lambda request: None, lambda *question: None)
    stage.add(steps_for(view, seen(events, ME), CARDS))
    while not (isinstance(stage._steps[0], Glide) and stage._steps[0].duration):
        stage.advance(stage._steps[0].duration)
    stage.advance(stage._steps[0].duration / 2)
    painter = DrawnCards()
    stage.draw(painter, lambda board, in_place: board.draw(painter, controls, None, in_place=in_place))
    return painter.drawn, stage._steps[0].after


def mana_in_layout_order(view):
    return [
        CARDS[placed.view.card].name
        for placed in Board(view).cards
        if placed.zone is Zone.MANA and placed.view.uid in {c.uid for c in view.own.mana}
    ]


def test_mana_that_makes_room_keeps_its_depth_and_the_card_put_into_mana_flies_over_everything():
    # the Fire card comes between the Earth and the Water one, so the Water one moves right
    table = Table(Phase.MANA, {"mana": ["Volta", "Terrane", "June"], "hand": ["Zrul", "Flux"]})
    view = view_for(table.match, ME)

    drawn, after = drawn_halfway_through_the_first_move(view, table.match.play_mana(ME, table.mine("Zrul")))

    assert mana_in_layout_order(after) == ["Volta", "Terrane", "Zrul", "June"]
    assert drawn[:3] == ["Volta", "Terrane", "June"]
    # until it lies in its place, also over the hand; while it condenses, both its faces are drawn
    first = drawn.index("Zrul")
    assert set(drawn[first:]) == {"Zrul"} and 1 <= drawn.count("Zrul") <= 2


def test_mana_that_turns_to_pay_keeps_its_depth_while_it_turns():
    table = Table(Phase.SUMMON, {"mana": ["Volta", "Terrane", "Zrul", "June"], "hand": ["Hulor"]})
    view = view_for(table.match, ME)
    payment = (table.mine("Volta", "mana"), table.mine("Zrul", "mana"))

    drawn, after = drawn_halfway_through_the_first_move(view, table.match.play_card(ME, table.mine("Hulor"), payment))

    assert mana_in_layout_order(after) == ["Volta", "Terrane", "Zrul", "June"]
    assert drawn[:4] == ["Volta", "Terrane", "Zrul", "June"]


@pytest.mark.parametrize(
    ("count", "top"),
    [(1, (-3, -2)), (2, (-3, -2)), (10, (-3, -2)), (11, (-6, -4)), (20, (-6, -4)), (21, (-9, -6)), (40, (-9, -6))],
)
@pytest.mark.parametrize("drawer", [ME, OPPONENT])
def test_drawn_card_leaves_from_the_top_of_the_pile_as_it_was(count, top, drawer):
    table = Table(mine={"deck": ["Hulor"] * count}, theirs={"deck": ["Hulor"] * count})
    before = view_for(table.match, ME)
    move = CardMoved(None, None, drawer, Zone.DECK, Zone.HAND, None)
    glide = Glide(before, 0.5, moves=[move])

    glide.start(Board(before), Board(apply_event(before, move)))

    deck = (OWN_ZONES if drawer == ME else OPPONENT_ZONES)[Zone.DECK]
    assert tuple(glide._travels[0][0].center) == (deck.centerx + top[0], deck.centery + top[1])


def test_cards_are_dealt_from_the_top_of_both_piles():
    start, steps = deal_steps(view_for(fresh_match(), ME))

    steps[0].start(Board(start), Board(steps[0].after))

    starts = {tuple(begins.center) for begins, _ in steps[0]._travels}
    # a deck of 40 has three layers above the card that lies in line with the row
    assert starts == {
        (zones[Zone.DECK].centerx - 9, zones[Zone.DECK].centery - 6) for zones in (OWN_ZONES, OPPONENT_ZONES)
    }


def test_cards_without_numbers_each_have_their_own_animation():
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Zrul", "Flux", "June"]})
    before = view_for(table.match, ME)
    stage = Stage(before)
    stage.add(steps_for(before, seen(table.play("Tsunami"), ME), CARDS))

    # up to the step of the creatures, which the spell leaving follows
    while len(stage._steps) > 2:
        stage.advance(stage._steps[0].duration)

    travels = stage._steps[0]._travels
    assert [start.card for start, _ in travels] == [21, 4, 24]
    assert [end.card for _, end in travels] == [None, None, None]
    assert len({tuple(start.center) for start, _ in travels}) == 3


@pytest.mark.slow
@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_server_allows_exactly_as_much_time_as_the_animations_take(player):
    def watch(match, events):
        before = stage[0]
        steps = steps_for(before, seen(events, player), CARDS)
        assert pacing.animation_seconds(events, CARDS) == pytest.approx(sum(step.duration for step in steps))
        stage[0] = view_for(match, player)

    for seed in range(40):
        stage = [None]
        play_random_match(seed, started=lambda match: stage.__setitem__(0, view_for(match, player)), watch=watch)


def test_server_allows_exactly_as_much_time_as_dealing_takes():
    _, steps = deal_steps(view_for(fresh_match(), ME))

    assert pacing.deal_seconds() == pytest.approx(sum(step.duration for step in steps))


# the stage


def view():
    return view_for(Table().match, ME)


def test_steps_are_shown_one_after_the_other():
    first, second, third = (replace(view(), turn=turn) for turn in (2, 3, 4))
    log = []
    stage = Stage(view())
    stage.add([Step(first, 1.0, "one", lambda: log.append(1)), Step(second, 0.5, None, lambda: log.append(2))])
    assert (stage.view.turn, stage.text, stage.final_view.turn) == (1, "one", 3)

    stage.advance(0.9)
    assert (stage.view.turn, log) == (1, [])
    stage.advance(0.2)
    assert (stage.view.turn, stage.text, log) == (2, "one", [1])
    stage.add([Step(third, 0.5, "three")])
    stage.advance(0.5)
    assert (stage.view.turn, stage.text, log) == (3, "three", [1, 2])
    stage.advance(0.5)
    assert (stage.view.turn, stage.text, stage.is_busy) == (4, None, False)


def test_many_waiting_steps_are_played_faster():
    stage = Stage(view())
    stage.add([Step(view(), 1.0) for _ in range(60)])

    seconds = 0
    while stage.is_busy:
        stage.advance(1 / 60)
        seconds += 1 / 60

    assert seconds < 25


# the beginning


def fresh_match():
    return Match((ANY_DECK, ANY_DECK), CARDS, random.Random(1), first_player=ME)


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_cards_are_dealt_until_the_match_looks_as_the_server_says(player):
    final = view_for(fresh_match(), player)

    start, steps = deal_steps(final)

    assert (start.own.deck_count, start.opponent.deck_count) == (40, 40)
    assert (start.own.hand, start.own.safeguards) == ((), ())
    assert (start.own.hand_count, start.opponent.hand_count) == (0, 0)
    assert steps[-1].after == final
    assert all(
        side.deck_count + side.hand_count + len(side.safeguards) == 40
        for step in steps
        for side in (step.after.own, step.after.opponent)
    )


def test_only_a_new_match_is_dealt():
    match = fresh_match()
    assert is_untouched(view_for(match, ME))

    match.next_phase(ME)

    assert not is_untouched(view_for(match, ME))


def test_nothing_can_be_done_until_the_cards_are_dealt():
    table = Table()
    table.match = fresh_match()
    window = AnimatedWindow(table)
    assert window.stage.is_busy
    assert not window.shows("Skip mana")

    window.wait(10)
    window.frames()

    assert window.shows("Skip mana")
    assert window.screen.controls.moves.usable


# the match screen


def test_cards_can_not_be_clicked_while_something_moves():
    table = Table(mine={"hand": ["Jollish", "Hulor"], "deck": ["Flux"]})
    window = AnimatedWindow(table)
    window.click_card(table.mine("Jollish"))
    window.happens(table.play("Jollish"))
    assert window.stage.is_busy
    controls = window.screen.controls
    assert (controls.clickable, controls.moves.usable, controls.moves.holding, controls.buttons) == ((), (), None, [])

    window.wait(10)

    assert not window.stage.is_busy
    assert table.mine("Hulor") in window.screen.controls.moves.usable


def test_what_happens_is_told_while_it_is_shown():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux", "June"]})
    window = AnimatedWindow(table, OPPONENT)

    window.happens(table.attack_safeguards("Zrul", 2))
    assert window.shows("Your opponent attacks your safeguard 2 with Zrul.")
    assert not window.shows("Take it to your hand")
    window.wait(10)
    window.frames()

    assert window.shows("Your safeguard 2 was June.")
    assert window.shows("Take it to your hand")


def test_next_update_waits_until_the_first_one_has_been_shown():
    table = Table(Phase.MANA, {"hand": ["Flux"], "mana": []})
    window = AnimatedWindow(table, OPPONENT)

    window.happens(table.match.play_mana(ME, table.mine("Flux")))
    window.happens(table.match.next_phase(ME))
    assert window.stage.view.phase is Phase.MANA
    window.wait(10)

    assert window.stage.view == window.screen.controls.view == view_for(table.match, OPPONENT)


def test_the_ribbon_stays_while_an_answer_that_the_game_gives_is_on_its_way():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux", "June"]})
    window = AnimatedWindow(table, OPPONENT)
    window.app.preferences.set_safeguard_asking(SafeguardAsking.NEVER)
    window.happens(table.attack_safeguards("Zrul", 1))

    window.wait(10)

    # the server has not replied, so nothing has changed that would take the ribbon away
    assert window.sent == [m.Answer((), 1)]
    assert ribbon_texts(window)
    window.happens(table.match.answer(OPPONENT, []))
    window.wait(10)
    assert ribbon_texts(window) == []


def test_spell_played_free_from_a_safeguard_flies_to_the_graveyard_from_where_it_lies_not_where_it_was_let_go():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Overdrive Pulse", "Hulor"], "battle": ["Flux"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.attack_safeguards("Zrul", 1))
    window.wait(10)
    uid = window.screen.controls.view.decision.source
    window.drag(layout.REVEALED.center, OWN_ZONES[Zone.BATTLE].center)
    assert window.sent == [m.Answer((uid,), 1)]

    window.happens(table.match.answer(OPPONENT, (uid,)))

    stage = window.stage
    moves = [
        step
        for step in [stage.current, *list(stage._steps)[1:]]
        if isinstance(step, Glide) and any(uid in (move.uid, move.new_uid) for move in step._moves)
    ]
    assert [move._lifted is not None for move in moves] == [True, False]


@pytest.mark.parametrize(
    ("name", "mana", "enemy", "power"),
    [
        ("Ironbark Crusher", 6, "Hulor", 6000),
        ("Thistledown Swarm", 5, engaged("Hulor"), 3000),
    ],
)
def test_attacker_with_a_bonus_for_the_attack_shows_the_power_it_has_for_all_of_the_attack(name, mana, enemy, power):
    table = Table(Phase.ATTACK, {"battle": [name], "mana": ["Zrul"] * mana}, {"battle": [enemy]})
    view = view_for(table.match, ME)
    attacker = table.mine(name)

    steps = steps_for(view, seen(table.attack_safeguards(name, 1), ME), CARDS)

    assert {step.powers[attacker] for step in steps if attacker in step.powers} == {power}


def test_every_creature_that_gets_power_for_the_turn_shows_it_from_the_moment_it_gets_it():
    table = Table(mine={"hand": ["Overdrive Pulse"], "battle": ["Zrul", "Flux"]})
    view = view_for(table.match, ME)

    steps = steps_for(view, seen(table.play("Overdrive Pulse"), ME), CARDS)

    shown = {uid: power for step in steps for uid, power in step.powers.items()}
    assert shown == {table.mine("Zrul"): 4500, table.mine("Flux"): 5500}


def arrows_of_the_next_frame(window, monkeypatch):
    drawn = []
    # the screen draws the arrows that wait, and the steps the ones that are played
    for module in (match_overlays, animation):
        monkeypatch.setattr(module, "draw_arrow", lambda painter, start, end, length: drawn.append((start, end)))
    window.app.draw()
    return drawn


def center_of(window, uid):
    return next(placed.rect.center for placed in window.screen.board.cards if placed.view.uid == uid)


def test_attack_stays_drawn_while_the_attacker_asks_for_a_choice_of_its_effect(monkeypatch):
    table = Table(
        Phase.ATTACK,
        {"battle": ["Iron-Vane Weathercock", engaged("Zrul")]},
        {"battle": ["Hulor"]},
    )
    window = AnimatedWindow(table, ME)
    vane = table.mine("Iron-Vane Weathercock")
    [safeguard] = table.safeguards(1)

    window.happens(table.attack_safeguards("Iron-Vane Weathercock", 1))
    window.wait(10)

    assert window.screen.controls.choice
    assert (center_of(window, vane), center_of(window, safeguard)) in arrows_of_the_next_frame(window, monkeypatch)


def test_attack_is_drawn_in_every_frame_from_the_declaration_until_it_is_settled_with_the_effect_arrow_beside_it(
    monkeypatch,
):
    table = Table(Phase.ATTACK, {"battle": ["Iron-Vane Weathercock", engaged("Zrul")]}, {"battle": ["Hulor"]})
    window = AnimatedWindow(table, ME)
    vane, zrul = table.mine("Iron-Vane Weathercock"), table.mine("Zrul")
    [safeguard] = table.safeguards(1)
    frames = []

    def runs_between(start, end, arrows):
        """Whether an arrow runs from near the first card to near the second, wherever they lie at the moment."""
        a, b = pygame.Vector2(center_of(window, start)), pygame.Vector2(center_of(window, end))
        return any(pygame.Vector2(s).distance_to(a) < 70 and pygame.Vector2(e).distance_to(b) < 70 for s, e in arrows)

    def play(seconds):
        for _ in range(round(seconds / 0.05)):
            window.wait(0.05)
            frames.append(arrows_of_the_next_frame(window, monkeypatch))
            yield frames[-1]

    window.happens(table.attack_safeguards("Iron-Vane Weathercock", 1))
    assert all(runs_between(vane, safeguard, frame) for frame in play(2))

    window.happens(table.choose(zrul))
    after_the_choice = list(play(0.3))
    # while the effect takes the engaged creature, the attack is still there, and so is the arrow of the effect
    assert all(runs_between(vane, safeguard, frame) for frame in after_the_choice)
    assert any(runs_between(vane, zrul, frame) for frame in after_the_choice)

    # the opponent decides what to do with the safeguard, and the attack is still there until they have
    assert runs_between(vane, safeguard, list(play(3))[-1])
    window.happens(table.choose())
    assert list(play(3))[-1] == []


def test_attack_is_no_longer_drawn_once_the_opponent_has_decided_about_the_broken_safeguard(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Iron-Vane Weathercock", engaged("Zrul")]}, {"battle": ["Hulor"]})
    window = AnimatedWindow(table, ME)
    vane = table.mine("Iron-Vane Weathercock")
    [safeguard] = table.safeguards(1)
    window.happens(table.attack_safeguards("Iron-Vane Weathercock", 1))
    window.wait(10)
    window.happens(table.choose(table.mine("Zrul")))
    window.wait(10)
    attack = (center_of(window, vane), center_of(window, safeguard))
    assert attack in arrows_of_the_next_frame(window, monkeypatch)

    window.happens(table.choose())
    window.wait(10)

    assert attack not in arrows_of_the_next_frame(window, monkeypatch)


def test_revealed_safeguard_is_first_seen_where_it_lies_and_only_ever_grows_from_there():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life", "Hulor"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.attack_safeguards("Zrul", 1))
    shown = []

    # long enough for the attack to be shown, which takes more than the safeguard needs to grow
    for _ in range(80):
        window.wait(0.05)
        if flight := window.screen._reveal_flight():
            shown.append(flight)

    assert shown
    assert shown[0].size[0] < layout.REVEALED.width
    widths = [card.size[0] for card in shown]
    assert widths == sorted(widths)
    assert widths[-1] == layout.REVEALED.width


def test_revealed_safeguard_let_go_in_the_hand_flies_there_from_where_it_was_let_go():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux", "June"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.attack_safeguards("Zrul", 1))
    window.wait(10)
    uid = window.screen.controls.view.decision.source
    let_go = OWN_ZONES[Zone.HAND].center

    window.drag(layout.REVEALED.center, let_go)
    assert window.sent == [m.Answer((), 1)]
    # while the server decides, it stays where it was let go
    window.wait(0.1)
    assert window.screen._dropped.rect.center == let_go
    window.happens(table.match.answer(OPPONENT, []))
    steps = [step for step in window.stage._steps if isinstance(step, Glide)]
    for _ in range(20):
        window.wait(0.1)

    assert steps
    assert window.screen._dropped is None
    assert [card.card for card in window.stage.view.own.hand][-1] == BY_NAME["Flux"].id
    assert uid not in [card.uid for card in window.stage.view.own.safeguards]


def test_input_stays_locked_between_two_updates():
    table = Table(Phase.ATTACK, {"battle": ["Tsunami"]}, {"hand": ["Flux", "June"], "deck": ["Zrul"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.match.end_turn(ME))
    total = sum(step.duration for step in window.stage._steps)
    window.happens(table.match.play_mana(OPPONENT, table.theirs("Flux")))

    # the first update is over, and the second one has just begun
    window.wait(total + 0.1)

    assert window.stage.is_busy
    assert window.screen.controls.buttons == []
    window.wait(10)
    assert window.screen.controls.buttons


def test_counters_follow_what_is_shown():
    table = Table(Phase.ATTACK, theirs={"deck": ["Baraq", "June"]})
    window = AnimatedWindow(table, OPPONENT)

    window.happens(table.match.end_turn(ME))
    assert window.stage.view.own.deck_count == 2
    window.wait(10)

    assert window.stage.view.own.deck_count == 1


def test_result_waits_for_the_last_attack():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": []})
    window = AnimatedWindow(table)
    window.happens(table.attack_player("Zrul"))
    window.receive(m.MatchEnded(m.Outcome.VICTORY, EndReason.ATTACK))
    assert window.stage.is_busy
    window.click("Surrender")
    window.click("Surrender")
    assert window.sent == []

    window.wait(0.5)
    assert not isinstance(window.app.screen, ResultScreen)
    for _ in range(40):
        window.wait(0.1)

    assert isinstance(window.app.screen, ResultScreen)


def test_choice_that_arrives_with_an_animation_can_be_made_after_it():
    table = Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux"]})
    window = AnimatedWindow(table)
    window.happens(table.play("Lydia Von Stein"))
    assert window.screen._graveyards is None

    window.wait(10)

    assert window.screen._graveyards
    assert window.screen.controls.clickable == (table.mine("Flux"),)


def test_graveyards_opened_for_a_choice_do_not_cover_what_it_does():
    table = Table(mine={"hand": ["Ejzif"], "graveyard": ["Ejzif", "Murriephan, The Puny"]})
    table.play("Ejzif")
    window = AnimatedWindow(table)
    window.wait(5)
    assert window.screen._graveyards

    window.happens(table.choose(table.mine("Ejzif", "graveyard")))
    assert window.stage.is_busy
    assert window.screen._graveyards is None

    # the next creature has to be chosen there too
    window.wait(5)
    assert window.screen._graveyards


def test_open_graveyard_follows_the_animation():
    table = Table(mine={"hand": ["Black Plague"], "graveyard": ["Flux"]}, theirs={"battle": ["June"]})
    table.play("Black Plague")
    window = AnimatedWindow(table)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)
    assert len(window.screen._graveyards.cards) == 1

    window.happens(table.choose(table.theirs("June")))
    window.wait(10)
    window.frames()

    # the destroyed creature and the spell that destroyed it
    assert len(window.screen._graveyards.cards) == 3


def test_open_graveyard_changes_before_the_last_step():
    table = Table(Phase.ATTACK, {"battle": ["Flux"], "graveyard": ["Hulor"]}, {"battle": [engaged("Zrul")]})
    window = AnimatedWindow(table)
    window.click_at(OWN_ZONES[Zone.GRAVEYARD].center)

    # the destroyed creature shatters and reaches the graveyard while Flux is still on its way back to the hand
    window.happens(table.attack_creature("Flux", "Zrul"))
    window.wait(
        pacing.ATTACK_TIME + pacing.ROTATE_TIME + pacing.BATTLE_TIME + pacing.SHATTER_TIME + pacing.MOVE_TIME + 0.05
    )

    assert window.stage.is_busy
    assert len(window.screen._graveyards.cards) == 2


def test_pause_during_an_animation():
    table = Table(Phase.ATTACK, theirs={"deck": ["Flux"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.match.end_turn(ME))
    window.receive(m.OpponentDisconnected(100))
    window.wait(10)
    window.frames()
    assert window.shows("The match is paused.")
    assert window.screen.controls.buttons == []

    window.receive(m.OpponentReconnected())

    assert window.shows("Skip mana")


# texts


def texts(table, events, player, before):
    result = []
    for step in steps_for(before, seen(events, player), CARDS):
        result.append(step.text)
    return [text for text in result if text]


def test_turn_is_described_from_both_sides():
    for player, expected in (
        (ME, ["You play Zrul."]),
        (OPPONENT, ["Your opponent plays Zrul."]),
    ):
        table = Table(mine={"hand": ["Zrul"], "mana": PLENTY_OF_MANA})
        before = view_for(table.match, player)
        assert texts(table, table.play("Zrul"), player, before) == expected


def test_battle_with_a_blocker_is_described():
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]}, {"battle": [engaged("Ejzif"), "Hulor"]})
    table.attack_creature("Qroax", "Ejzif")
    before = view_for(table.match, OPPONENT)

    assert texts(table, table.choose(table.theirs("Hulor")), OPPONENT, before) == [
        "Hulor blocks Qroax.",
        "3000 against 3000 power.",
        "Hulor goes to the graveyard. Qroax goes to the graveyard.",
    ]


def test_hidden_cards_are_not_named():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["June"], "deck": ["Baraq"]})
    table.attack_safeguards("Zrul", 1)
    before = view_for(table.match, ME)

    assert texts(table, table.choose(), ME, before) == ["Your opponent takes the broken safeguard to their hand."]
    drawn = [describe_event(e, view_for(table.match, ME), CARDS) for e in seen(table.match.end_turn(ME), ME)]
    assert "Your opponent draws a card." in drawn


@pytest.mark.parametrize(
    ("source", "destination", "text"),
    [
        (Zone.BATTLE, Zone.HAND, "Flux goes to your hand."),
        (Zone.BATTLE, Zone.MANA, "Flux goes to your mana zone."),
        (Zone.GRAVEYARD, Zone.BATTLE, "Flux goes to your battle zone."),
        (Zone.MANA, Zone.HAND, "Flux goes to your hand."),
        (Zone.SAFEGUARDS, Zone.GRAVEYARD, "Flux goes from your safeguards to the graveyard."),
        (Zone.SAFEGUARDS, Zone.BATTLE, "You play Flux from a broken safeguard."),
    ],
)
def test_moves_are_described(source, destination, text):
    table = Table(mine={source: ["Flux"]})
    before = view_for(table.match, ME)
    table.match._move(table.match.zones[ME][source][0], destination)

    assert describe_event(table.match._complete()[0], before, CARDS) == text


# arrows


class LightRecorder:
    def __init__(self):
        self.lights = []

    def light(self, name, center, size, angle=0.0, opacity=1.0, color="white"):
        self.lights.append((name, tuple(center), tuple(size), angle))


def test_the_bright_head_of_an_arrow_lies_under_its_tip():
    recorder = LightRecorder()

    draw_arrow(recorder, (100, 300), (700, 300), 1.0)

    name, center, size, angle = recorder.lights[-1]
    assert name == "trail"
    # the image's brightest point lies at 0.756 of its width, measured from the file, along the angle it is turned to
    along = (0.756 - 0.5) * size[0]
    head = center[0] + along * math.cos(math.radians(angle)), center[1] + along * math.sin(math.radians(angle))
    assert head == pytest.approx((700, 300), abs=1)


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_an_arrow_runs_from_the_spell_to_the_card_that_it_chooses_before_the_card_moves(viewer):
    table = Table(mine={"hand": ["Cataclysm"]}, theirs={"mana": ["June", "Flux"]})
    before = view_for(table.match, viewer)
    june = table.theirs("June", "mana")
    events = table.play("Cataclysm") + table.choose(june)

    steps = steps_for(before, seen(events, viewer), CARDS)

    kinds = [type(step) for step in steps]
    [arrow] = [step for step in steps if isinstance(step, Arrow)]
    assert arrow._targets == (june,)
    assert arrow.duration == pacing.ATTACK_TIME
    # the spell is in the battle zone and June is still in the mana zone when the arrow runs
    shown = arrow.after
    assert BY_NAME["Cataclysm"].id in [card.card for card in shown.own.battle + shown.opponent.battle]
    assert june in {card.uid for card in shown.own.mana + shown.opponent.mana}
    # and it is the move to the hand, not the arrow, that comes last
    assert kinds.index(Arrow) < max(index for index, kind in enumerate(kinds) if kind is Glide)


def test_an_arrow_points_at_the_top_of_the_graveyard_for_a_card_that_lies_below_it():
    table = Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Zrul", "Flux", "Hulor"]})
    before = view_for(table.match, ME)
    zrul = table.mine("Zrul", "graveyard")
    events = table.play("Lydia Von Stein") + table.choose(zrul, table.mine("Flux", "graveyard"))

    steps = steps_for(before, seen(events, ME), CARDS)

    [arrow] = [step for step in steps if isinstance(step, Arrow)]
    arrow.start(Board(arrow.after), Board(arrow.after))
    top = next(card for card in Board(arrow.after).cards if card.view.uid == arrow.after.own.graveyard[-1].uid)
    assert [(card.view.uid, card.rect.center) for card in arrow._target_cards] == [(top.view.uid, top.rect.center)] * 2


def test_a_target_that_the_player_cannot_follow_draws_no_arrow():
    table = Table(mine={"hand": ["Cataclysm"]}, theirs={"mana": ["June"]})
    before = view_for(table.match, ME)
    events = table.play("Cataclysm") + table.choose(table.theirs("June", "mana"))
    hidden = [
        replace(event, uids=(), owners=()) if type(event).__name__ == "EffectTargeted" else event for event in events
    ]

    steps = steps_for(before, hidden, CARDS)

    assert not any(isinstance(step, Arrow) for step in steps)


class Marks:
    """What is drawn, in order, with whatever else the test says in between."""

    def __init__(self):
        self.calls = []

    def light(self, *arguments, **options):
        self.calls.append("light")

    def halo(self, *arguments, **options):
        self.calls.append("halo")


def test_the_arrow_of_an_attack_is_drawn_under_what_the_screen_puts_over_the_cards():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux", "June"]})
    before = view_for(table.match, ME)
    [arrow] = [step for step in steps_for(before, table.attack_safeguards("Zrul", 1), CARDS) if isinstance(step, Arrow)]
    arrow.start(Board(before), Board(arrow.after))
    marks = Marks()

    def draw_board(board, in_place):
        marks.calls.append("cards")
        in_place.over_cards()
        marks.calls.append("ribbon")

    arrow.draw(marks, 1.0, draw_board)

    assert marks.calls[0] == "cards" and marks.calls[-1] == "ribbon"
    assert "light" in marks.calls and "halo" in marks.calls


def test_whatever_waits_to_be_drawn_over_the_cards_is_drawn_after_them():
    table = Table(mine={"battle": ["Zrul"]})
    controls = MatchControls(CARDS, view_for(table.match, ME), lambda request: None, lambda *question: None)
    drawn = []

    Board(view_for(table.match, ME)).draw(
        Painter(NoScreen()), controls, None, in_place=InPlace(over_cards=lambda: drawn.append(1))
    )

    assert drawn == [1]


# banners


@pytest.mark.parametrize("title", ["You go first", "Your opponent goes first", "Your turn", "Opponent's turn"])
def test_banner_is_wide_enough_for_its_whole_title_and_stays_on_the_board(title):
    width, size = banner_layout(title.upper())

    assert style.font(Typeface.DISPLAY_HEAVY, size).size(title.upper())[0] <= width - 2 * BANNER_MARGIN
    assert width <= layout.BOARD_WIDTH
    assert size >= style.HEADING


def test_who_goes_first_is_shown_for_longer_than_whose_turn_it_is():
    match = fresh_match()
    _, steps = deal_steps(view_for(match, ME))
    first = steps[-1]

    assert isinstance(first, Banner)
    assert first.duration >= 2.0
    assert first.duration > pacing.BANNER_TIME


# every kind of event is handled wherever events are


def event_samples(table):
    """One event of every kind, about the cards of the table."""
    zrul, volta, flux = table.mine("Zrul", "battle"), table.theirs("Volta"), table.mine("Flux", "hand")
    decision = rule_events.Decision(ME, rule_events.DecisionKind.CHOOSE_CARDS, (volta,), 1, 1, zrul)
    samples = (
        rule_events.TurnStarted(OPPONENT, 2),
        rule_events.PhaseChanged(Phase.ATTACK),
        CardMoved(flux, flux, ME, Zone.HAND, Zone.BATTLE, BY_NAME["Flux"].id),
        rule_events.CardsEngaged((zrul,)),
        rule_events.CardsReadied((zrul,)),
        rule_events.EngagedByEffect((volta,)),
        rule_events.ReadiedByEffect((volta,)),
        rule_events.PowerChanged((zrul,), 500, (3500,)),
        rule_events.BlockingPrevented((volta,)),
        rule_events.TurnEffectsEnded((zrul,)),
        rule_events.Revealed(ME, BY_NAME["Flux"].id),
        rule_events.Shuffled(ME),
        rule_events.StatesChanged(view_for(table.match, ME).states[:1]),
        rule_events.LookedAt(ME, tuple(table.safeguards(1)), (BY_NAME["Hulor"].id,)),
        rule_events.AttackDeclared(zrul, rule_events.AttackTarget.CREATURE, (volta,), 3000),
        rule_events.EffectTargeted(zrul, Zone.BATTLE, (volta,), (OPPONENT,)),
        rule_events.Blocked(zrul, volta, 1000),
        rule_events.BattleFought(zrul, volta, 3000, 1000),
        rule_events.ManaOnDestroyGranted((zrul,)),
        rule_events.DecisionNeeded(decision),
        rule_events.GameOver(rule_events.Result(ME, EndReason.ATTACK)),
        rule_events.CardDeparted(table.mine("Qroax", "graveyard"), ME),
    )
    return {type(sample): sample for sample in samples}


def sample_table():
    return Table(Phase.ATTACK, {"battle": ["Zrul"], "hand": ["Flux"], "graveyard": ["Qroax"]}, {"battle": ["Volta"]})


def handle(event, table):
    """By everything that does something that depends on the kind of event."""
    view = view_for(table.match, ME)
    pacing.animation_seconds((event,), CARDS)
    apply_event(view, event)
    describe_event(event, view, CARDS)
    steps_for(view, (event,), CARDS)


def test_every_kind_of_event_is_sent_to_the_clients_and_handled():
    kinds = {
        kind
        for kind in vars(rule_events).values()
        if isinstance(kind, type) and issubclass(kind, rule_events.Event) and kind is not rule_events.Event
    }
    table = sample_table()
    samples = event_samples(table)

    assert set(get_args(m.MatchEvent)) == kinds
    assert set(samples) == kinds
    for event in samples.values():
        handle(event, table)


@pytest.mark.parametrize("handler", ["pacing", "applying", "describing", "animating"])
def test_event_that_nothing_is_said_about_is_not_passed_over(handler):
    class Unheard(rule_events.Event):
        pass

    view = view_for(sample_table().match, ME)
    handlers = {
        "pacing": lambda event: pacing.animation_seconds((event,), CARDS),
        "applying": lambda event: apply_event(view, event),
        "describing": lambda event: describe_event(event, view, CARDS),
        "animating": lambda event: steps_for(view, (event,), CARDS),
    }

    with pytest.raises(TypeError, match="Unheard"):
        handlers[handler](Unheard())


# Spark Skitterer loses to it, and Zrul takes it with him
@pytest.mark.parametrize("attacker, survives", [("Spark Skitterer", True), ("Zrul", False)])
def test_blocker_shows_its_power_with_fortify_while_the_block_is_shown(monkeypatch, attacker, survives):
    table = Table(Phase.ATTACK, {"battle": [attacker]}, {"battle": ["Aegis Drifter"]})
    window = AnimatedWindow(table)
    drifter = table.theirs("Aegis Drifter")
    events = table.attack_safeguards(attacker, 1)
    events += table.choose(drifter)
    shown = []
    draw = Painter.card

    def record(painter, printed, *arguments, **options):
        if printed and printed.name == "Aegis Drifter":
            shown.append(options.get("power"))
        draw(painter, printed, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.happens(events)
    while window.stage.is_busy:
        window.wait(0.05)
    window.wait(0.05)

    # 1500 as printed until it blocks, then 3000, also while it turns
    first = shown.index(3000)
    block = shown[first:]
    assert block.count(3000) > 20
    if survives:
        assert block[-1] in (None, 1500)
        assert set(block[: block.count(3000)]) == {3000}


@pytest.mark.parametrize(
    "crushed, text", [(True, "Flux is crushed."), (False, "Flux goes from their safeguards to the graveyard.")]
)
def test_safeguard_is_only_said_to_be_crushed_by_a_creature_with_crush(crushed, text):
    event = CardMoved(1, 1, OPPONENT, Zone.SAFEGUARDS, Zone.GRAVEYARD, BY_NAME["Flux"].id, crushed=crushed)

    assert describe_event(event, view_for(Table().match, ME), CARDS) == text


def powers_shown(window, events, name, monkeypatch):
    """The power that the card is drawn with, in every frame until the events have been shown."""
    shown = []
    draw = Painter.card

    def record(painter, printed, *arguments, **options):
        if printed and printed.name == name:
            shown.append(options.get("power"))
        draw(painter, printed, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.happens(events)
    while window.stage.is_busy:
        window.wait(0.05)
    window.wait(0.05)
    return shown


# Qroax has 2000 and attacks with 3000: it loses to the Giant, and survives against Jollish
@pytest.mark.parametrize("victim, survives", [("Eliondrox", False), ("Jollish", True)])
def test_attacker_shows_its_power_with_bloodthirst_while_the_attack_is_shown(monkeypatch, victim, survives):
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]}, {"battle": [engaged(victim)]})
    window = AnimatedWindow(table)

    shown = powers_shown(window, table.attack_creature("Qroax", victim), "Qroax", monkeypatch)

    assert shown.count(3000) > 20
    if survives:
        assert shown[-1] in (None, 2000)


def buffed(table, player, name, amount=1000):
    creature = table.find(player, name, "battle")
    creature.modifiers.append(Modifier(creature.uid, power=amount))


def record_powers(monkeypatch, name):
    """The powers that the card is drawn with on the board, without the large one that is being inspected."""
    shown = []
    draw = Painter.card

    def record(painter, printed, face, center, size, *arguments, **options):
        if printed and printed.name == name and size[0] != layout.INSPECTED_CARD.width:
            shown.append(options.get("power"))
        draw(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    return shown


def test_creature_with_a_bonus_keeps_showing_it_while_it_turns(monkeypatch):
    # no card of the table's mana, which is drawn without a power
    table = Table(Phase.ATTACK, {"battle": ["Magma Stalker"]}, {"battle": [engaged("Volta")]})
    buffed(table, ME, "Magma Stalker")
    window = AnimatedWindow(table)
    events = table.attack_creature("Magma Stalker", "Volta")
    shown = record_powers(monkeypatch, "Magma Stalker")

    window.happens(events[:2])
    while window.stage.is_busy:
        window.wait(0.02)

    # 4500 as printed
    assert shown and set(shown) == {5500}


def test_defender_with_a_bonus_keeps_showing_it_while_it_is_held(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter"]})
    buffed(table, OPPONENT, "Aegis Drifter")
    table.attack_safeguards("Zrul", 1)
    window = AnimatedWindow(table, OPPONENT)
    window.click_card(table.theirs("Aegis Drifter"))
    shown = record_powers(monkeypatch, "Aegis Drifter")

    window.hover((700, 300))

    # 1500 as printed
    assert shown and set(shown) == {2500}


def test_defender_with_a_bonus_keeps_showing_it_while_it_flies_back(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter"]})
    buffed(table, OPPONENT, "Aegis Drifter")
    table.attack_safeguards("Zrul", 1)
    window = AnimatedWindow(table, OPPONENT)
    drifter = table.theirs("Aegis Drifter")
    window.click_card(drifter)
    window.click_at(window.screen.overlays.guards(window.screen.board)[0].center)
    events = table.choose(drifter)
    shown = record_powers(monkeypatch, "Aegis Drifter")

    window.happens(events)
    window.wait(0.1)

    # on the way back it already has what it blocks with, Fortify and bonus
    assert shown and set(shown) == {4000}


# the number on a card follows the arrow and the held Defender, as the forecast does


def drawn_now(window, shown, position):
    """The powers that the card is drawn with once the mouse is there."""
    window.hover(position)
    shown.clear()
    window.wait(0.02)
    return set(shown)


def rect_center(window, uid):
    return next(placed.rect.center for placed in window.screen.board.cards if placed.view.uid == uid)


@pytest.mark.parametrize("target", ["creature", "safeguard", "opponent"])
def test_attacker_shows_bloodthirst_while_the_arrow_is_over_what_it_can_attack(monkeypatch, target):
    theirs = {"battle": [engaged("Jollish")]} | ({"safeguards": []} if target == "opponent" else {})
    table = Table(Phase.ATTACK, {"battle": ["Spark Skitterer"]}, theirs)
    window = AnimatedWindow(table)
    window.click_card(table.mine("Spark Skitterer", "battle"))
    window.wait(1)
    positions = {
        "creature": lambda: rect_center(window, table.theirs("Jollish")),
        "safeguard": lambda: rect_center(window, table.safeguards(1)[0]),
        "opponent": lambda: layout.OPPONENT_PORTRAIT.center,
    }
    shown = record_powers(monkeypatch, "Spark Skitterer")

    # 1500 as printed, and 500 more while it attacks
    assert drawn_now(window, shown, positions[target]()) == {2000}
    assert drawn_now(window, shown, (700, 560)) <= {None, 1500}


def test_defender_shows_fortify_while_it_is_held_over_the_guard(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter"]})
    table.attack_safeguards("Zrul", 1)
    window = AnimatedWindow(table, OPPONENT)
    window.click_card(table.theirs("Aegis Drifter"))
    guard = window.screen.overlays.guards(window.screen.board)[0].center
    shown = record_powers(monkeypatch, "Aegis Drifter")

    assert drawn_now(window, shown, guard) == {3000}
    assert drawn_now(window, shown, (700, 560)) <= {None, 1500}

    # let go on the guard, it keeps the number while the server decides
    window.click_at(guard)
    assert drawn_now(window, shown, (700, 560)) == {3000}

    # and on the way back
    events = table.choose(table.theirs("Aegis Drifter"))
    shown.clear()
    window.happens(events)
    window.wait(0.1)
    assert set(shown) == {3000}


def test_attacker_keeps_its_number_while_the_attack_is_asked_about_and_loses_it_when_taken_back(monkeypatch):
    mine = {"battle": ["Qroax"], "hand": ["Hulor"], "mana": ["Zrul"] * 2}
    table = Table(Phase.SUMMON, mine, {"battle": [engaged("Jollish")]})
    window = AnimatedWindow(table)
    window.click_card(table.mine("Qroax", "battle"), table.theirs("Jollish"))
    assert window.app.dialog
    shown = record_powers(monkeypatch, "Qroax")

    window.wait(0.5)
    assert set(shown) == {3000}

    window.answer("Cancel")
    assert drawn_now(window, shown, (700, 560)) <= {None, 2000}


@pytest.mark.parametrize("zone", ["battle", "hand"])
def test_enlarged_card_is_always_the_printed_one(monkeypatch, zone):
    table = Table(Phase.ATTACK, {"battle": ["Magma Stalker"], "hand": ["Magma Stalker"]})
    buffed(table, ME, "Magma Stalker")
    window = AnimatedWindow(table)
    position = rect_center(window, table.mine("Magma Stalker", zone))
    enlarged = []
    draw = Painter.card

    def record(painter, printed, face, center, size, *arguments, **options):
        if size[0] == layout.ENLARGED_WIDTH:
            enlarged.append((printed.name, options.get("power")))
        draw(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.hover(position)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_RIGHT, pos=position))
    window.wait(0.02)
    window.wait(0.02)

    assert set(enlarged) == {("Magma Stalker", None)}


# the panel at the left is about the card on the board, as it is there now


def record_panel(monkeypatch):
    """The name and power that the large card at the left is drawn with."""
    shown = []
    draw = Painter.card

    def record(painter, printed, face, center, size, *arguments, **options):
        if size[0] == layout.INSPECTED_CARD.width:
            shown.append((printed.name, options.get("power")))
        draw(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    return shown


def panel_now(window, shown):
    shown.clear()
    window.wait(0.02)
    [drawn] = shown
    return drawn


def test_panel_shows_the_plain_card_once_its_creature_has_left_the_board(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]}, {"battle": [engaged("Eliondrox")]})
    buffed(table, ME, "Qroax")
    window = AnimatedWindow(table)
    window.hover(rect_center(window, table.mine("Qroax", "battle")))
    shown = record_panel(monkeypatch)
    assert panel_now(window, shown) == ("Qroax", 3000)
    assert window.shows("Aura")

    window.happens(table.attack_creature("Qroax", "Eliondrox"))
    while window.stage.is_busy:
        window.wait(0.05)

    # the mouse has not moved
    assert panel_now(window, shown) == ("Qroax", None)
    assert not window.shows("Aura")


def test_panel_follows_what_changes_about_its_card_while_the_mouse_is_elsewhere(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]})
    window = AnimatedWindow(table)
    window.hover(rect_center(window, table.mine("Qroax", "battle")))
    window.hover((700, 560))
    shown = record_panel(monkeypatch)

    buffed(table, ME, "Qroax")
    window.match_changed()

    assert panel_now(window, shown) == ("Qroax", 3000)
    assert window.shows("Aura")


def test_panel_shows_the_number_that_the_card_shows_while_the_arrow_is_over_a_target(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]}, {"battle": [engaged("Jollish")]})
    window = AnimatedWindow(table)
    target = rect_center(window, table.theirs("Jollish"))
    window.click_card(table.mine("Qroax", "battle"))
    shown = record_panel(monkeypatch)

    window.hover(target)
    assert panel_now(window, shown) == ("Qroax", 3000)
    window.hover((700, 560))
    assert panel_now(window, shown) == ("Qroax", 2000)


@pytest.mark.parametrize("destination", ["mana", "graveyard"])
@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_cards_taken_from_the_top_of_a_deck_fly_from_it_with_no_arrow(viewer, destination):
    effect = {"trigger": "play", "action": "move", "count": 2, "side": "own", "zone": "deck"}
    effect["destination"] = destination
    miner = card("Miner", effects=[effect])
    table = Table(mine={"hand": [miner]})
    before = view_for(table.match, viewer)

    events = table.play("Miner")
    steps = steps_for(before, seen(events, viewer), CARDS | {miner.id: miner})

    assert not [step for step in steps if isinstance(step, Arrow)]
    after = view_for(table.match, viewer)
    side = steps[-1].after.own if viewer == ME else steps[-1].after.opponent
    assert side == (after.own if viewer == ME else after.opponent)


# destroyed cards that stay in their places until what they do about it is done


def gargoyle_dies(viewer):
    """My Reliquary Gargoyle, between two creatures, attacks Jugguro and dies, and then chooses."""
    table = Table(
        Phase.ATTACK,
        {"battle": ["Zrul", "Reliquary Gargoyle", "Flux"]},
        {"battle": [engaged("Jugguro, The Protector"), "Qroax"]},
    )
    window = AnimatedWindow(table, viewer)
    gargoyle = table.mine("Reliquary Gargoyle")
    window.wait(10)
    places = {placed.view.uid: placed.rect.center for placed in window.screen.board.cards}
    window.happens(table.attack_creature("Reliquary Gargoyle", "Jugguro, The Protector"))
    window.wait(10)
    assert table.names(ME, "graveyard") == ["Reliquary Gargoyle"]
    return table, window, gargoyle, places


def placed_cards(window, uid):
    return [placed for placed in window.screen.board.cards if placed.view.uid == uid]


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_destroyed_card_stays_where_it_was_until_it_has_chosen(viewer):
    table, window, gargoyle, places = gargoyle_dies(viewer)

    [placed] = placed_cards(window, gargoyle)
    assert (placed.zone, placed.rect.center) == (Zone.BATTLE, places[gargoyle])
    assert window.stage.view == replace(
        view_for(table.match, viewer), actions=window.stage.view.actions, states=window.stage.view.states
    )

    window.happens(table.choose(table.theirs("Qroax")))
    window.wait(10)

    [placed] = placed_cards(window, gargoyle)
    assert placed.zone is Zone.GRAVEYARD


def test_board_of_a_rejoined_match_shows_the_destroyed_card_in_its_place():
    table, window, gargoyle, places = gargoyle_dies(ME)

    rejoined = AnimatedWindow(table, ME)

    [placed] = placed_cards(rejoined, gargoyle)
    assert (placed.zone, placed.rect.center) == (Zone.BATTLE, places[gargoyle])


def test_arrow_of_the_choice_and_of_what_it_hits_start_at_the_destroyed_card(monkeypatch):
    table, window, gargoyle, places = gargoyle_dies(ME)
    qroax = table.theirs("Qroax")
    window.hover((700, 300))
    assert (places[gargoyle], (700, 300)) in arrows_of_the_next_frame(window, monkeypatch)

    window.happens(table.choose(qroax))

    assert isinstance(window.stage.current, Arrow)
    assert (places[gargoyle], places[qroax]) in arrows_of_the_next_frame(window, monkeypatch)


def test_destroyed_card_flies_from_its_place_to_the_graveyard_after_its_effect_has_acted():
    table, window, gargoyle, places = gargoyle_dies(ME)

    steps = steps_for(window.stage.view, seen(table.choose(table.theirs("Qroax")), ME), CARDS)

    arrow, *_, departure = [step for step in steps if step.duration]
    assert isinstance(arrow, Arrow)
    departure.start(Board(steps[-2].after), Board(departure.after))
    [(start, end)] = departure._travels
    pile = next(placed for placed in Board(departure.after).cards if placed.view.uid == gargoyle)
    assert tuple(start.center) == places[gargoyle]
    assert tuple(end.center) == pile.rect.center


def test_destroyed_card_in_its_place_is_chosen_from_the_graveyard_and_not_from_the_board():
    # destroyed together: Rockoz may revive Clothesline Phantom, which still lies beside it, waiting for its own turn
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Clothesline Phantom"], "graveyard": ["Jollish"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    rockoz, phantom = table.mine("Rockoz"), table.mine("Clothesline Phantom")
    place = center_of(window, phantom)
    table.match._destroy(list(table.match.zones[ME][Zone.BATTLE]))

    window.happens(table.match._run(table.match._resolve_pending()))
    window.wait(10)

    pile = [placed.view.uid for placed in window.screen.board.cards if placed.zone is Zone.GRAVEYARD]
    # neither counts in the pile while it is still in its place
    assert pile == [table.mine("Jollish", "graveyard")]
    assert {rockoz, phantom} <= {placed.view.uid for placed in window.screen.board.cards if placed.zone is Zone.BATTLE}
    assert phantom in window.screen.controls.clickable
    window.click_at(window.screen._close_button.rect.center)
    window.hover(place)
    assert window.screen.cursor() is Cursor.FORBIDDEN
    window.click_at(place)
    assert not window.screen.controls.selected
    assert window.screen.prompt == "Clothesline Phantom is destroyed. Choose it in the graveyard."


# cards from the top of a deck that both players get to see


def drawn_while_it_plays(window, monkeypatch, seconds=4.0):
    """For each frame, the face-up cards that are drawn and where."""
    frames = []
    original = Painter.card

    def record(painter, card, face, center, size, *arguments, **options):
        if card is not None:
            frames[-1].append((card.name, pygame.Vector2(center), size))
        return original(painter, card, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for _ in range(round(seconds / 0.02)):
        frames.append([])
        window.wait(0.02)
    monkeypatch.undo()
    return frames


def in_the_middle(frame, names):
    """Where the named cards are, of those that are shown large in the middle of the board."""
    return {
        name: center
        for name, center, size in frame
        if name in names and abs(center.y - layout.RIBBON.centery) < 20 and size[0] >= layout.HAND_WIDTH
    }


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
@pytest.mark.parametrize(
    ("name", "top", "zone"),
    [("Grave Hound", ["Zrul", "Flux"], Zone.GRAVEYARD), ("Runestone Conduit", ["Flux"], Zone.MANA)],
)
def test_cards_from_the_top_of_a_deck_are_shown_together_in_the_middle_on_the_way(monkeypatch, viewer, name, top, zone):
    table = Table(mine={"hand": [name], "deck": [*top, "Hulor"]})
    window = AnimatedWindow(table, viewer)
    window.wait(10)

    window.happens(table.play(name))
    frames = drawn_while_it_plays(window, monkeypatch)

    shown = [places for frame in frames if (places := in_the_middle(frame, top)) and len(places) == len(top)]
    # long enough to be read
    assert len(shown) * 0.02 >= 0.8
    # the top card of the deck at the left
    assert sorted(top, key=lambda card: shown[len(shown) // 2][card].x) == top
    side = window.stage.view.own if viewer == ME else window.stage.view.opponent
    assert [card.card for card in getattr(side, zone)][-len(top) :] == [BY_NAME[card].id for card in top]
    assert not window.stage.is_busy


def test_drawn_card_goes_to_the_hand_without_being_shown_in_the_middle(monkeypatch):
    table = Table(mine={"hand": ["Jollish"], "deck": ["Flux", "Hulor"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    window.happens(table.play("Jollish"))
    frames = drawn_while_it_plays(window, monkeypatch)

    assert not [frame for frame in frames if in_the_middle(frame, ["Flux"])]


# the mark of a destroyed card, and why it can't be chosen

SKULL = "icons/icon_discard.png"


def skulls(window, monkeypatch):
    """Where skulls are drawn in the battle zones on the next frame."""
    drawn = []
    original = Painter.image

    def record(painter, path, rect, *arguments, **options):
        battle = (OWN_ZONES[Zone.BATTLE], OPPONENT_ZONES[Zone.BATTLE])
        if path == SKULL and any(zone.collidepoint(pygame.Rect(rect).center) for zone in battle):
            drawn.append(pygame.Rect(rect).center)
        return original(painter, path, rect, *arguments, **options)

    monkeypatch.setattr(Painter, "image", record)
    window.app.draw()
    monkeypatch.undo()
    return drawn


def gargoyles_die(viewer=ME):
    """Both Gargoyles die in one battle, and mine chooses first."""
    table = Table(
        Phase.ATTACK,
        {"battle": ["Zrul", "Reliquary Gargoyle"]},
        {"battle": [engaged("Reliquary Gargoyle"), "Qroax"]},
    )
    window = AnimatedWindow(table, viewer)
    window.wait(10)
    window.happens(table.attack_creature("Reliquary Gargoyle", "Reliquary Gargoyle"))
    window.wait(10)
    return table, window, table.mine("Reliquary Gargoyle", "graveyard"), table.theirs("Reliquary Gargoyle", "graveyard")


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_destroyed_cards_that_wait_carry_a_skull_and_others_do_not(monkeypatch, viewer):
    table, window, mine, theirs = gargoyles_die(viewer)

    assert sorted(skulls(window, monkeypatch)) == sorted([center_of(window, mine), center_of(window, theirs)])


def test_destroyed_card_keeps_its_skull_while_the_row_closes_up(monkeypatch):
    table, window, mine, theirs = gargoyles_die()

    # theirs waits on while the creature beside it leaves and mine flies off
    window.happens(table.choose(table.theirs("Qroax")))

    for _ in range(100):
        window.wait(0.05)
        if not window.stage.is_busy:
            break
        assert skulls(window, monkeypatch)


def test_trying_to_choose_a_destroyed_card_says_why_it_can_not_be():
    table, window, mine, theirs = gargoyles_die()

    window.click_card(theirs)

    assert not window.sent
    assert window.screen.prompt == "Reliquary Gargoyle is destroyed and can't be chosen."


def test_letting_the_arrow_go_on_a_destroyed_card_says_why_it_can_not_be():
    table, window, mine, theirs = gargoyles_die()

    window.drag(center_of(window, mine), center_of(window, theirs))

    assert not window.sent
    assert window.screen.prompt == "Reliquary Gargoyle is destroyed and can't be chosen."


def test_clicking_the_card_that_is_choosing_says_nothing_about_it():
    table, window, mine, theirs = gargoyles_die()
    asked = window.screen.prompt

    window.click_card(mine)

    assert window.screen.prompt == asked


def test_the_mouse_over_a_face_down_card_during_a_choice_is_taken_in_stride():
    table, window, mine, theirs = gargoyles_die()
    [safeguard] = table.safeguards(1)

    window.hover(center_of(window, safeguard))

    assert window.screen.cursor() is Cursor.FORBIDDEN


# cards that are shown on their way, and safeguards that have been looked at


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_cards_found_by_a_search_are_shown_in_the_middle_and_go_to_the_hand(monkeypatch, viewer):
    table = Table(mine={"hand": ["Archive Uplink"], "deck": ["Zrul", "Tsunami", "Hulor"]})
    window = AnimatedWindow(table, viewer)
    window.wait(10)
    window.happens(table.play("Archive Uplink"))
    window.wait(10)

    window.happens(table.choose(table.mine("Zrul", "deck"), table.mine("Tsunami", "deck")))
    frames = drawn_while_it_plays(window, monkeypatch)

    assert [frame for frame in frames if len(in_the_middle(frame, ["Zrul", "Tsunami"])) == 2]
    side = window.stage.view.own if viewer == ME else window.stage.view.opponent
    assert side.hand_count == 2
    assert [card.card for card in side.hand] == ([BY_NAME["Zrul"].id, BY_NAME["Tsunami"].id] if viewer == ME else [])


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_card_discarded_at_random_is_shown_in_the_middle_on_its_way(monkeypatch, viewer):
    table = Table(mine={"hand": ["Hollow Whisper"], "deck": []}, theirs={"hand": ["Qroax"]})
    window = AnimatedWindow(table, viewer)
    window.wait(10)

    window.happens(table.play("Hollow Whisper"))
    frames = drawn_while_it_plays(window, monkeypatch)

    assert [frame for frame in frames if in_the_middle(frame, ["Qroax"])]


def looked(viewer):
    """My Sonar Seeker looks at one of their safeguards and one of mine."""
    table = Table(mine={"hand": ["Sonar Seeker"], "safeguards": ["Flux"]}, theirs={"safeguards": ["Qroax", "Hulor"]})
    window = AnimatedWindow(table, viewer)
    window.wait(10)
    window.happens(table.play("Sonar Seeker"))
    window.wait(10)
    [mine], [theirs] = table.safeguards(1, player=ME), table.safeguards(1)
    return table, window, mine, theirs


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_safeguards_that_are_looked_at_are_shown_in_the_middle_and_stay_face_down(monkeypatch, viewer):
    table, window, mine, theirs = looked(viewer)

    window.happens(table.choose(mine, theirs))
    frames = drawn_while_it_plays(window, monkeypatch, 5.0)

    assert [frame for frame in frames if len(in_the_middle(frame, ["Flux", "Qroax"])) == 2]
    # afterwards they lie on their backs
    assert not {"Flux", "Qroax"} & {name for name, _, _ in frames[-1]}


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_safeguard_that_was_looked_at_is_marked_and_read_by_hovering_it(monkeypatch, viewer):
    table, window, mine, theirs = looked(viewer)
    window.happens(table.choose(mine, theirs))
    window.wait(10)
    eyes = []
    original = Painter.image

    def record(painter, path, rect, *arguments, **options):
        if path == "icons/icon_looked_at.png":
            eyes.append(pygame.Rect(rect).centerx)
        return original(painter, path, rect, *arguments, **options)

    monkeypatch.setattr(Painter, "image", record)
    window.app.draw()
    monkeypatch.undo()

    window.hover((0, 0))
    assert sorted(eyes) == pytest.approx(sorted([center_of(window, mine)[0], center_of(window, theirs)[0]]), abs=1)
    window.hover(center_of(window, theirs))
    assert window.screen._inspected == (theirs, BY_NAME["Qroax"].id)


def test_safeguards_to_look_at_are_chosen_on_the_board_with_the_eye_cursor():
    table, window, mine, theirs = looked(ME)

    window.hover(center_of(window, theirs))
    assert window.screen.cursor() is Cursor.LOOK
    window.click_card(theirs, mine)

    assert window.sent == [m.Answer((theirs, mine), table.match.decision.number)]


# searching


def searching(name, deck):
    table = Table(mine={"hand": [name], "deck": deck})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play(name))
    window.wait(10)
    return table, window


def tray_names(window):
    return [BY_NAME_OF[placed.view.card] for placed in window.screen._graveyards.cards]


BY_NAME_OF = {card.id: card.name for card in CARDS.values()}


def click_in_tray(window, name):
    placed = next(p for p in window.screen._graveyards.cards if BY_NAME_OF[p.view.card] == name)
    window.click_at((placed.rect.left + 10, placed.rect.centery))


def test_search_opens_the_whole_deck_with_what_can_be_taken_first():
    table, window = searching("Tidegrid Archivist", ["Zrul", "Tsunami", "Jollish", "Black Plague"])

    assert tray_names(window) == ["Black Plague", "Tsunami", "Jollish", "Zrul"]
    click_in_tray(window, "Jollish")
    assert not window.screen.controls.selected
    click_in_tray(window, "Tsunami")
    window.click("Confirm")

    assert window.sent == [m.Answer((table.mine("Tsunami", "deck"),), table.match.decision.number)]


def test_one_creature_and_one_spell_are_picked_and_another_of_a_kind_takes_the_place_of_the_first():
    table, window = searching("Archive Uplink", ["Zrul", "Tsunami", "Jollish", "Black Plague"])

    click_in_tray(window, "Zrul")
    window.click("Confirm")
    assert not window.sent
    click_in_tray(window, "Tsunami")
    click_in_tray(window, "Jollish")
    window.click("Confirm")

    chosen = {table.mine("Tsunami", "deck"), table.mine("Jollish", "deck")}
    assert set(window.sent[-1].chosen) == chosen


def test_search_with_nothing_to_take_is_ended_with_a_button():
    table, window = searching("Tidegrid Archivist", ["Zrul"])

    window.click("Find nothing")

    assert window.sent == [m.Answer((), table.match.decision.number)]


def test_closed_search_is_opened_again_from_the_deck():
    table, window = searching("Tidegrid Archivist", ["Zrul", "Tsunami"])
    window.click("Close")
    assert window.screen._graveyards is None

    window.click_at(OWN_ZONES[Zone.DECK].center)

    assert tray_names(window) == ["Tsunami", "Zrul"]


def test_power_from_an_aura_shows_as_soon_as_its_source_has_arrived(monkeypatch):
    table = Table(mine={"hand": ["Stormwake Albatross"], "battle": ["Flux"]}, theirs={"battle": ["Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    numbers = []
    original = Painter.card

    def record(painter, card, *arguments, **options):
        if card is not None and card.name == "Flux":
            numbers.append(options.get("power"))
        return original(painter, card, *arguments, **options)

    window.happens(table.play("Stormwake Albatross"))
    monkeypatch.setattr(Painter, "card", record)
    # past the eight mana that pay and the flight and arrival of the Albatross, while the enemy still turns
    window.wait(8 * pacing.PAY_TIME + pacing.MOVE_TIME + pacing.ARRIVAL_TIMES[Zone.BATTLE] + 0.05)

    assert window.stage.is_busy
    assert numbers[-1] == 5000


# the marks of a card stay with it while it moves


def circuit_marks_in_every_frame(window, monkeypatch, seconds):
    """For each frame of the time that passes, how many Circuit marks are drawn in the battle zones."""
    battle = OWN_ZONES[Zone.BATTLE].union(OPPONENT_ZONES[Zone.BATTLE])
    counts = []
    original = Painter.image

    def record(painter, path, rect, *arguments, **options):
        if path == "icons/icon_circuit.png" and battle.colliderect(rect):
            counts[-1] += 1
        return original(painter, path, rect, *arguments, **options)

    monkeypatch.setattr(Painter, "image", record)
    for _ in range(round(seconds / 0.05)):
        counts.append(0)
        window.wait(0.05)
    monkeypatch.undo()
    return counts


@pytest.mark.parametrize("command", ["a creature arrives and the row makes room", "a creature turns to attack"])
def test_marks_stay_on_cards_that_slide_and_turn(monkeypatch, command):
    table = Table(mine={"hand": ["Zrul"], "battle": ["Cryo-Lens Node", "Ember Node"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    if command.startswith("a creature arrives"):
        window.happens(table.play("Zrul"))
    else:
        table.match.next_phase(ME)
        window.happens(table.attack_safeguards("Cryo-Lens Node", 1))
    counts = circuit_marks_in_every_frame(window, monkeypatch, 3.0)

    assert set(counts) == {2}


def test_held_defender_keeps_its_marks(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Aegis Drifter", "Cryo-Lens Node", "Monolith Relay"]})
    window = AnimatedWindow(table, OPPONENT)
    window.happens(table.attack_safeguards("Zrul", 1))
    window.wait(10)
    node = table.theirs("Cryo-Lens Node")

    start = center_of(window, node)
    pygame.mouse.set_pos(start)
    window.frames(1)
    pygame.event.post(pygame.Event(pygame.MOUSEBUTTONDOWN, button=pygame.BUTTON_LEFT, pos=start))
    window.frames(1)
    pygame.mouse.set_pos((900, 450))
    pygame.event.post(pygame.Event(pygame.MOUSEMOTION, pos=(900, 450), rel=(1, 1), buttons=(1, 0, 0)))
    window.frames(1)
    counts = circuit_marks_in_every_frame(window, monkeypatch, 0.2)

    assert window.screen.controls.moves.holding == node
    assert set(counts) == {2}


# the timeline that animations run on, and the cues they give


def two_parts():
    return Timeline(Part("fly", 0.4, "took_off"), Part("rest", 1.0), Part("land", 0.5, "landed"))


@pytest.mark.parametrize(
    ("elapsed", "part", "progress"),
    [(0.0, "fly", 0.0), (0.2, "fly", 0.5), (0.4, "rest", 0.0), (0.9, "rest", 0.5), (1.65, "land", 0.5),
     (1.9, "land", 1.0), (5.0, "land", 1.0)],
)  # fmt: skip
def test_timeline_says_which_part_runs_and_how_far_it_is(elapsed, part, progress):
    assert two_parts().duration == pytest.approx(1.9)
    assert two_parts().at(elapsed) == (part, pytest.approx(progress))


def test_each_cue_is_given_once_when_its_part_begins():
    timeline = two_parts()

    # before the animation has begun, then in steps of any size
    given = [timeline.cues(-1.0, 0.0), timeline.cues(0.0, 0.3), timeline.cues(0.3, 1.4), timeline.cues(1.4, 3.0)]

    assert given == [["took_off"], [], ["landed"], []]


def test_the_stage_hands_out_the_cues_of_what_it_shows():
    table = Table(mine={"hand": ["Zrul"]})
    stage = Stage(view_for(table.match, ME))
    stage.add(steps_for(stage.view, seen(table.play("Zrul"), ME), CARDS))
    cues = stage.take_cues()

    while stage.is_busy:
        stage.advance(0.05)
        cues += stage.take_cues()

    assert cues.count("card_moved") == 1 and cues.count("card_landed") == 1
    assert cues.index("card_moved") < cues.index("card_landed")


# particles


def test_particles_never_outnumber_their_budget_and_die_when_their_time_is_up():
    particles = Particles(30, random.Random(1))
    particles.burst((100, 100), 25, "#ffffff", seconds=1.0)
    particles.burst((200, 200), 25, "#ffffff", seconds=1.0)
    assert len(particles) == 30

    particles.update(0.4)
    assert len(particles) == 30
    particles.update(0.7)
    assert len(particles) == 0


def test_particles_fly_apart_and_the_same_seed_gives_the_same_burst():
    first, second = Particles(10, random.Random(3)), Particles(10, random.Random(3))
    for particles in (first, second):
        particles.burst((100, 100), 10, "#ffffff", seconds=1.0, speed=200)
        particles.update(0.5)

    assert first.positions() == second.positions()
    assert len(set(first.positions())) == 10
    assert all(math.dist(position, (100, 100)) > 0 for position in first.positions())


# the switches for motion and speed


def test_fast_animations_finish_sooner_and_reduced_motion_keeps_cards_from_flying(monkeypatch):
    def travel(**preference):
        table = Table(mine={"hand": ["Flux"]})
        window = AnimatedWindow(table, ME)
        window.wait(10)
        for name, value in preference.items():
            setattr(window.app.preferences, name, value)
        window.happens(table.play("Flux"))
        places, seconds = set(), 0.0
        original = Painter.card

        def record(painter, card, face, center, *arguments, **options):
            if card is not None and card.name == "Flux" and abs(center[1] - 540) < 400:
                places.add(tuple(round(value) for value in center))
            return original(painter, card, face, center, *arguments, **options)

        monkeypatch.setattr(Painter, "card", record)
        while window.stage.is_busy:
            window.wait(0.02)
            seconds += 0.02
        monkeypatch.undo()
        return places, seconds

    normal, took = travel()
    calm, _ = travel(reduced_motion=True)
    _, fast = travel(animation_speed=Speed.FAST)

    # a calm card is only ever where it starts and where it ends
    assert len(calm) <= 3 < len(normal)
    assert fast < took * 0.75


# what has to look right while things move


def frames_of(window, monkeypatch, record_into, seconds=4.0, step=0.02):
    """Lets the time pass and returns, for each frame, what `record_into` collected."""
    frames = []
    for _ in range(round(seconds / step)):
        record_into.clear()
        window.wait(step)
        frames.append(list(record_into))
    return frames


def record_cards(monkeypatch):
    drawn = []
    original = Painter.card

    def record(painter, card, face, center, *arguments, **options):
        drawn.append((card.name if card else None, face, pygame.Vector2(center)))
        return original(painter, card, face, center, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    return drawn


def test_card_that_changes_its_row_of_mana_flies_over_the_others(monkeypatch):
    # eleven mana lie in two rows, and one more of an early element pushes a card into the second
    table = Table(mine={"mana": [*PLENTY_OF_MANA, "Zrul"], "hand": ["Flux"]})
    table.match.phase = Phase.MANA
    window = AnimatedWindow(table, ME)
    window.wait(10)
    rows = sorted({placed.rect.centery for placed in window.screen.board.cards if placed.zone is Zone.MANA})[-2:]
    drawn = record_cards(monkeypatch)

    window.happens(table.match.play_mana(ME, table.mine("Flux", "hand")))
    frames = frames_of(window, monkeypatch, drawn, 0.4)

    between = 0
    for frame in frames:
        mana = [center for _, face, center in frame if face is Face.MANA and center.y > 700]
        moving = [index for index, center in enumerate(mana) if rows[0] + 8 < center.y < rows[1] - 8]
        if moving:
            between += 1
            settled = [index for index, center in enumerate(mana) if center.y in rows]
            assert min(moving) > max(settled)
    assert between > 3


@pytest.mark.parametrize(("viewer", "drawn_there"), [(ME, True), (OPPONENT, False)])
def test_arrow_to_a_broken_safeguard_goes_once_its_owner_looks_at_it(monkeypatch, viewer, drawn_there):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]})
    window = AnimatedWindow(table, viewer)
    window.wait(10)
    zrul = table.mine("Zrul")
    [safeguard] = table.safeguards(1)
    place = center_of(window, safeguard)

    window.happens(table.attack_safeguards("Zrul", 1))
    window.wait(10)

    arrows = arrows_of_the_next_frame(window, monkeypatch)
    assert ((center_of(window, zrul), place) in arrows) is drawn_there


@pytest.mark.parametrize("target", ["safeguard", "creature", "player"])
def test_line_of_an_attack_stays_while_the_attacker_turns(monkeypatch, target):
    theirs = {"safeguard": {}, "creature": {"battle": [engaged("Qroax")]}, "player": {"safeguards": []}}[target]
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, theirs)
    window = AnimatedWindow(table, ME)
    window.wait(10)
    attacks = {
        "safeguard": lambda: table.attack_safeguards("Zrul", 1),
        "creature": lambda: table.attack_creature("Zrul", "Qroax"),
        "player": lambda: table.attack_player("Zrul"),
    }
    window.happens(attacks[target]())
    # past the arrow that is drawn as the attack is declared, while the attacker turns
    window.wait(pacing.ATTACK_TIME + pacing.ROTATE_TIME / 2)

    assert isinstance(window.stage.current, Glide)
    assert arrows_of_the_next_frame(window, monkeypatch)


def test_portrait_and_line_stay_when_the_attack_has_won_the_match(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": []})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    window.happens(table.attack_player("Zrul"))
    window.wait(10)

    assert window.screen.overlays.portrait[False] == 1.0
    assert arrows_of_the_next_frame(window, monkeypatch)


def graveyard_counts(monkeypatch):
    counts = []
    original = Painter.number

    def record(painter, text, position, *arguments, **options):
        if OWN_ZONES[Zone.GRAVEYARD].collidepoint(position):
            counts.append(text)
        return original(painter, text, position, *arguments, **options)

    monkeypatch.setattr(Painter, "number", record)
    return counts


@pytest.mark.parametrize(("lying", "before", "after"), [([], [], ["2"]), (["Qroax"], ["1"], ["3"])])
def test_graveyard_counts_cards_only_once_they_are_seen_to_arrive(monkeypatch, lying, before, after):
    table = Table(mine={"hand": ["Grave Hound"], "deck": ["Zrul", "Flux", "Hulor"], "graveyard": lying})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    counts = graveyard_counts(monkeypatch)

    window.happens(table.play("Grave Hound"))
    while window.stage.is_busy:
        counts.clear()
        window.wait(0.02)
        # until the last card has landed
        if window.stage.is_busy:
            assert counts == before
    counts.clear()
    window.wait(0.02)

    assert counts == after


def backs_in_hand(frame):
    """Where card backs are drawn where the opponent's hand hangs."""
    return [center for name, _, center in frame if name is None and center.y < OPPONENT_ZONES[Zone.MANA].top]


def test_cards_that_return_to_the_opponents_hand_are_not_in_it_before_they_arrive(monkeypatch):
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Zrul", "Flux", "Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    drawn = record_cards(monkeypatch)

    window.happens(table.play("Tsunami"))
    frames = frames_of(window, monkeypatch, drawn, 5.0)

    assert max(len(backs_in_hand(frame)) for frame in frames) == 3
    assert len(backs_in_hand(frames[-1])) == 3


def test_discarded_card_leaves_from_its_place_in_the_hand_and_the_rest_close_up(monkeypatch):
    table = Table(mine={"hand": ["Hollow Whisper"], "deck": []}, theirs={"hand": ["Qroax", "Flux"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    before = [pygame.Vector2(rect.center) for rect, _ in layout.opponent_hand(2)]
    [after] = [pygame.Vector2(rect.center) for rect, _ in layout.opponent_hand(1)]
    drawn = record_cards(monkeypatch)

    window.happens(table.play("Hollow Whisper"))
    frames = frames_of(window, monkeypatch, drawn, 5.0)

    # until it is picked both lie where they lay, and no frame shows one card jumping to the middle
    places = [backs_in_hand(frame) for frame in frames]
    assert places[0] == before and places[-1] == [after]
    stays = [backs[0] for backs in places if backs]
    assert all(here.distance_to(there) < 25 for here, there in zip(stays, stays[1:]))


def test_rail_grows_from_the_first_creature_to_the_one_that_joins(monkeypatch):
    table = Table(mine={"hand": ["Monolith Relay"], "battle": ["Ember Node", "Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    wires = []
    monkeypatch.setattr(board_module, "_draw_wire", lambda painter, start, end: wires.append(math.dist(start, end)))

    window.happens(table.play("Monolith Relay"))
    lengths = [sum(frame) for frame in frames_of(window, monkeypatch, wires, 5.0)]

    grown = [length for length in lengths if length]
    assert grown[0] < grown[-1] / 3
    assert len(set(round(length) for length in grown)) > 8
    assert all(shorter <= longer + 1 for shorter, longer in zip(grown[-10:], grown[-9:]))


def test_rail_that_is_there_when_the_match_is_opened_is_drawn_whole(monkeypatch):
    window = AnimatedWindow(Table(mine={"battle": ["Ember Node", "Cryo-Lens Node"]}), ME)
    wires = []
    monkeypatch.setattr(board_module, "_draw_wire", lambda painter, start, end: wires.append(math.dist(start, end)))

    window.app.draw()
    first = sum(wires)
    wires.clear()
    window.wait(2)

    assert first == pytest.approx(sum(wires))


# cards that arrive in the battle or mana zone


def faces_while_it_arrives(monkeypatch, window, name, events, widest=layout.HAND_WIDTH * 1.3):
    """For each frame, the part of the card's step that is shown, and the faces that the card is drawn with, up to the
    widest, which leaves out the larger one of the panel at the left."""
    frames = []
    original = Painter.card

    def record(painter, card, face, center, size, *arguments, **options):
        if card is not None and card.name == name and frames and size[0] <= widest:
            frames[-1][1].append(face)
        return original(painter, card, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.happens(events)
    while window.stage.is_busy:
        window.app.step(0.02)
        step = window.stage.current
        part = step.timeline.at(window.stage._elapsed)[0] if isinstance(step, Glide) and step._moves else None
        frames.append((part if window.stage.is_busy else "after", []))
        window.app.draw()
    return frames


def test_a_summoned_creature_flies_as_a_full_card_and_becomes_compact_once_it_has_arrived(monkeypatch):
    table = Table(mine={"hand": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    frames = faces_while_it_arrives(monkeypatch, window, "Qroax", table.play("Qroax"))

    flying = {face for part, faces in frames if part == "play" for face in faces}
    arriving = {face for part, faces in frames if part == "arrive" for face in faces}
    assert flying == {Face.FULL}
    assert arriving == {Face.FULL, Face.COMPACT}
    assert frames[-1] == ("after", [Face.COMPACT])


def test_a_card_clicked_into_mana_rises_over_the_mana_condenses_there_and_goes_in_as_a_mana_card(monkeypatch):
    table = Table(Phase.MANA, {"hand": ["Flux", "Qroax"], "mana": []})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.match.play_mana(ME, table.mine("Flux", "hand")))
    play = step_with_moves(window, animation.ManaPlay, Zone.HAND)
    [(_, spot, _, _)] = play._condensing

    frames = faces_while_it_arrives(monkeypatch, window, "Flux", ())

    assert [part.name for part in play.timeline.parts] == ["out", "condense", "in"]
    assert play.duration == pytest.approx(pacing.MOVE_TIME + pacing.MANA_PLAY_TIME)
    assert spot.center == OWN_ZONES[Zone.MANA].center
    assert {face for part, faces in frames if part == "out" for face in faces} == {Face.FULL}
    assert {face for part, faces in frames if part == "condense" for face in faces} == {Face.FULL, Face.MANA}
    assert {face for part, faces in frames if part == "in" for face in faces} == {Face.MANA}
    assert frames[-1] == ("after", [Face.MANA])


def test_the_opponents_card_played_into_mana_comes_out_face_up_and_stops_in_front_of_their_mana(monkeypatch):
    table = Table(Phase.MANA, {"hand": ["Flux", "Qroax"], "mana": []})
    window = AnimatedWindow(table, OPPONENT)
    window.wait(10)
    window.happens(table.match.play_mana(ME, table.mine("Flux", "hand")))
    play = step_with_moves(window, animation.ManaPlay, Zone.HAND)

    assert [part.name for part in play.timeline.parts] == ["out", "condense", "in"]
    assert play.duration == pytest.approx(pacing.MOVE_TIME + pacing.MANA_PLAY_TIME)
    [(_, shown, _, end)] = play._condensing
    mana = OPPONENT_ZONES[Zone.MANA]
    # in front of their mana, large enough to be read, and then small in its place
    assert shown.center.y > mana.bottom and shown.size[0] == layout.HAND_WIDTH and shown.face is Face.FULL
    assert end.size[0] < shown.size[0]
    frames = faces_while_it_arrives(monkeypatch, window, "Flux", ())
    assert {face for part, faces in frames if part == "condense" for face in faces} == {Face.FULL, Face.MANA}


def test_the_opponents_creature_turns_face_up_on_its_way_and_arrives_as_a_full_card(monkeypatch):
    table = Table(mine={"hand": ["Qroax"]})
    window = AnimatedWindow(table, OPPONENT)
    window.wait(10)

    frames = faces_while_it_arrives(monkeypatch, window, "Qroax", table.play("Qroax"))

    assert {face for part, faces in frames if part == "play" for face in faces} == {Face.FULL}
    assert {face for part, faces in frames if part == "arrive" for face in faces} >= {Face.COMPACT}


def test_with_reduced_motion_an_arriving_card_only_fades_into_the_new_one(monkeypatch):
    table = Table(mine={"hand": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.app.preferences.set_reduced_motion(True)
    lights = []
    monkeypatch.setattr(Painter, "light", lambda painter, name, *arguments, **options: lights.append(name))

    frames = faces_while_it_arrives(monkeypatch, window, "Qroax", table.play("Qroax"))

    assert {face for part, faces in frames if part == "arrive" for face in faces} == {Face.FULL, Face.COMPACT}
    assert not {"pillar", "shockwave", "ember", "dust"} & set(lights)


@pytest.mark.parametrize(
    ("source", "destination", "arrives"),
    [
        (Zone.HAND, Zone.BATTLE, True),
        # a card played into mana condenses before it goes instead
        (Zone.HAND, Zone.MANA, False),
        (Zone.GRAVEYARD, Zone.BATTLE, True),
        (Zone.SAFEGUARDS, Zone.BATTLE, True),
        # from the top of a deck it is shown, and then condenses
        (Zone.DECK, Zone.MANA, False),
        (Zone.GRAVEYARD, Zone.MANA, True),
        (Zone.BATTLE, Zone.MANA, False),
        (Zone.MANA, Zone.HAND, False),
        (Zone.BATTLE, Zone.GRAVEYARD, False),
        (Zone.HAND, Zone.GRAVEYARD, False),
    ],
)
def test_only_a_card_that_comes_into_the_battle_or_mana_zone_from_elsewhere_arrives(source, destination, arrives):
    move = CardMoved(1, 2, ME, source, destination, BY_NAME["Qroax"].id)

    assert pacing.arrives(move, CARDS) is arrives
    assert (pacing.arrival_seconds([move], CARDS) > 0) is arrives


def test_a_spell_passes_through_the_battle_zone_without_arriving():
    move = CardMoved(1, 2, ME, Zone.HAND, Zone.BATTLE, BY_NAME["Tsunami"].id)

    assert not pacing.arrives(move, CARDS)
    assert pacing.arrives(replace(move, source=Zone.GRAVEYARD, destination=Zone.MANA), CARDS)


def test_an_arrival_gives_its_cue_between_the_flight_and_the_landing():
    table = Table(mine={"hand": ["Qroax"]})
    stage = Stage(view_for(table.match, ME))
    stage.add(steps_for(stage.view, seen(table.play("Qroax"), ME), CARDS))
    cues = stage.take_cues()

    while stage.is_busy:
        stage.advance(0.05)
        cues += stage.take_cues()

    assert cues.index("card_moved") < cues.index("card_changes") < cues.index("card_landed")


def test_a_card_from_the_top_of_the_deck_is_shown_then_condenses_into_its_mana_card_and_goes_in(monkeypatch):
    table = Table(mine={"hand": ["Runestone Conduit"], "deck": ["Flux", "Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    # as large as it is shown in the middle
    frames = faces_while_it_arrives(monkeypatch, window, "Flux", table.play("Runestone Conduit"), layout.RAISED_WIDTH)

    assert {face for part, faces in frames if part == "condense" for face in faces} == {Face.FULL, Face.MANA}
    assert {face for part, faces in frames if part == "land" for face in faces} == {Face.MANA}
    assert not [faces for part, faces in frames if part == "arrive" and faces]
    assert frames[-1] == ("after", [Face.MANA])


def test_mana_stays_where_it_is_while_a_card_from_the_deck_is_read_and_makes_room_as_it_condenses(monkeypatch):
    table = Table(mine={"hand": ["Runestone Conduit"], "deck": ["Flux", "Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Runestone Conduit"))
    show = step_with_moves(window, animation.Show, Zone.DECK)
    fly, hold, condense = (part.seconds for part in show.timeline.parts[:3])

    def mana_places(at):
        return {center for name, center, _ in draws_at(monkeypatch, window, at) if name != "Flux"}

    assert mana_places(fly + hold * 0.5) == mana_places(fly + hold * 0.99)
    assert mana_places(fly + hold + condense * 0.5) != mana_places(fly + hold * 0.99)


# a mana card that has to change its row makes room for one put into mana
ROWS_OF_MANA = ["Zrul"] * 3 + ["June"] * 3 + ["Terrane"] * 3 + ["Ejzif"] * 3 + ["Volta"] * 3


def mana_glide(calm=False):
    """A window showing Flux on its way into a mana zone where a card changes rows, and the step that shows it."""
    table = Table(Phase.MANA, {"hand": ["Flux", "Qroax"], "mana": ROWS_OF_MANA})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.app.preferences.set_reduced_motion(calm)
    window.happens(table.match.play_mana(ME, table.mine("Flux", "hand")))
    while not (isinstance(window.stage.current, Glide) and window.stage.current._moves):
        window.app.step(0.01)
    return window, window.stage.current


def draws_at(monkeypatch, window, elapsed):
    """The cards drawn in a frame at this time of the running step: name, center and opacity, in the order drawn."""
    drawn = []
    original = Painter.card

    def record(painter, card, face, center, size, angle=0.0, opacity=1.0, *arguments, **options):
        if card is not None:
            drawn.append((card.name, tuple(center), opacity))
        return original(painter, card, face, center, size, angle, opacity, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    window.stage._elapsed = elapsed
    window.app.draw()
    monkeypatch.undo()
    return drawn


def test_with_reduced_motion_only_what_changes_its_zone_or_row_fades_and_the_rest_slides(monkeypatch):
    window, glide = mana_glide(calm=True)
    assert glide._over, "a mana card changes its row"
    out, condensing, flight = (part.seconds for part in glide.timeline.parts)

    # the mana makes room while the card that was played condenses
    drawn = draws_at(monkeypatch, window, out + condensing * 0.25)
    flying = draws_at(monkeypatch, window, out + condensing + flight * 0.25)

    # the card that changes its row, and nothing else but the card played, which fades into its mana card
    faded = [name for name, _, opacity in drawn if opacity < 1]
    assert len([name for name in faded if name != "Flux"]) == len(glide._over)
    assert "Qroax" not in faded
    # the others that make room are on their way, fully seen
    halfway = {
        tuple(start.center.lerp(end.center, smooth(0.25)))
        for uid, (start, end) in glide._shifts.items()
        if uid not in glide._over and start.center != end.center
    }
    assert halfway and halfway <= {center for _, center, opacity in drawn if opacity == 1}
    # it doesn't fly, but fades out where it was and in where it goes
    assert pytest.approx(0.5) in [opacity for name, _, opacity in flying if name == "Flux"]


def test_a_card_played_into_mana_goes_on_moving_as_it_slips_under_the_mana_on_its_right(monkeypatch):
    window, glide = mana_glide()
    *_, flight = glide.timeline.parts
    start = glide.duration - flight.seconds
    [(_, _, _, end)] = glide._condensing
    drawn = draws_at(monkeypatch, window, start + flight.seconds * 0.85)

    late = [center for name, center, _ in drawn if name == "Flux"]

    # still on its way, not already in its place
    assert late and all(center != tuple(end.center) for center in late)


def test_a_card_played_into_mana_lies_at_its_depth_under_the_cards_on_its_right_once_it_is_there(monkeypatch):
    window, glide = mana_glide()

    # nearly there, and still moving
    drawn = draws_at(monkeypatch, window, glide.duration - 0.05)

    names = [name for name, _, _ in drawn]
    flux = names.index("Flux")
    # the mana to its right, and the hand, are drawn over it
    assert {"Volta", "Zrul", "Qroax"} & set(names[flux + 1 :])


def test_a_summoned_creature_dips_below_its_size_once_as_it_settles(monkeypatch):
    table = Table(mine={"hand": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Qroax"))
    while not (isinstance(window.stage.current, Glide) and window.stage.current._moves):
        window.app.step(0.01)
    glide = window.stage.current
    flight, arrival = (part.seconds for part in glide.timeline.parts)
    widths = []
    original = Painter.card

    def record(painter, card, face, center, size, *arguments, **options):
        if card is not None and card.name == "Qroax" and face is Face.COMPACT:
            widths.append(size[0])
        return original(painter, card, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for frame in range(101):
        window.stage._elapsed = flight + arrival * frame / 100
        window.app.draw()

    rest = widths[-1]
    signs = [width > rest + 0.01 for width in widths if abs(width - rest) > 0.01]
    changes = sum(1 for first, second in zip(signs, signs[1:]) if first != second)
    assert min(widths) < rest and changes == 1


def test_a_revived_creature_leaves_the_graveyard_as_the_full_card_it_lies_there_as_and_arrives_as_one(monkeypatch):
    table = Table(mine={"hand": ["Soul Reclamation"], "graveyard": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    table.play("Soul Reclamation")

    frames = faces_while_it_arrives(monkeypatch, window, "Qroax", table.choose(table.mine("Qroax", "graveyard")))

    arrived = next(number for number, (part, _) in enumerate(frames) if part == "arrive")
    assert {face for part, faces in frames[:arrived] if part == "play" for face in faces} == {Face.FULL}
    assert {face for part, faces in frames if part == "arrive" for face in faces} == {Face.FULL, Face.COMPACT}


# arrows that the player drew are not drawn again


def arrow_lengths(monkeypatch, window):
    """Of the arrows that the steps draw in the next frame."""
    lengths = []
    original = animation.draw_arrow

    def record(painter, start, end, length):
        lengths.append(length)
        return original(painter, start, end, length)

    monkeypatch.setattr(animation, "draw_arrow", record)
    window.wait(0.02)
    monkeypatch.undo()
    return lengths


@pytest.mark.parametrize(("player", "whole"), [(ME, True), (OPPONENT, False)])
def test_an_attack_is_whole_from_its_first_frame_for_the_player_who_drew_it_and_grows_for_the_other(
    monkeypatch, player, whole
):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Ejzif")]})
    window = AnimatedWindow(table, player)
    window.wait(10)
    if player == ME:
        window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(table.theirs("Ejzif")))

    window.happens(table.attack_creature("Zrul", "Ejzif"))

    lengths = arrow_lengths(monkeypatch, window)
    assert lengths and all(length == 1.0 for length in lengths) is whole


def test_a_block_is_whole_from_its_first_frame_for_the_player_who_made_it(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    window = AnimatedWindow(table, OPPONENT)
    window.wait(10)
    hulor = table.theirs("Hulor")
    window.drag(window.card_position(hulor), guards(window)[0].center)
    window.happens(table.choose(hulor))
    # the Defender flies back to where it blocks from first
    while not isinstance(window.stage.current, Arrow):
        window.wait(0.02)

    assert all(length == 1.0 for length in arrow_lengths(monkeypatch, window))


# cards that leave a deck, and shuffles


def step_with_moves(window, kind=Glide, source=Zone.DECK):
    """Waits until the stage shows a step of this kind that moves a card from this zone."""
    for _ in range(2000):
        step = window.stage.current
        if isinstance(step, kind) and any(move.source is source for move in step._moves):
            return step
        window.app.step(0.005)
    raise AssertionError("no such step")


def test_a_drawn_card_turns_face_up_early_and_flies_in_a_bow_towards_the_middle(monkeypatch):
    table = Table(mine={"hand": ["Deep Scan"], "deck": ["Qroax", "Qroax", "Hulor"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Deep Scan"))
    glide = step_with_moves(window)

    early = draws_at(monkeypatch, window, glide.duration * 0.35)
    middle = draws_at(monkeypatch, window, glide.duration * 0.5)

    # face up already about a third of the time into its way, which starts slowly
    assert "Qroax" in [name for name, _, _ in early]
    drawn = [center for name, center, _ in middle if name == "Qroax"]
    # each above its straight line, which is towards the middle of the board from the own deck
    for start, end in glide._travels:
        straight = start.center.lerp(end.center, smooth(0.5))
        assert [x for x, y in drawn if abs(x - straight.x) < 1 and y < straight.y - 5]


def test_a_shuffled_deck_splits_and_comes_back_together_on_the_screen_of_both_players(monkeypatch):
    for player in (ME, OPPONENT):
        table = Table(mine={"hand": ["Overgrowth Call"], "deck": ["Zrul", "Flux", "Hulor", "Qroax"] * 3})
        table.play("Overgrowth Call")
        window = AnimatedWindow(table, player)
        window.wait(10)
        window.happens(table.choose(*table.match.decision.options[:1]))
        while not isinstance(window.stage.current, animation.Shuffle):
            window.app.step(0.005)
        shuffle = window.stage.current
        deck = (OWN_ZONES if player == ME else OPPONENT_ZONES)[Zone.DECK]
        backs = []
        original = Painter.card

        def record(painter, card, face, center, *arguments, **options):
            if card is None:
                backs.append(center)
            return original(painter, card, face, center, *arguments, **options)

        monkeypatch.setattr(Painter, "card", record)
        window.stage._elapsed = shuffle.duration * 0.4
        window.app.draw()
        monkeypatch.undo()

        assert shuffle.duration == pacing.SHUFFLE_TIME
        # the two halves lie to both sides of the pile
        beside = [x for x, y in backs if deck.top - 20 < y < deck.bottom + 20 and abs(x - deck.centerx) > 20]
        assert min(beside) < deck.centerx < max(beside)


# creatures that leave the battle zone


@pytest.mark.parametrize(
    ("source", "destination", "name", "lingers", "departs"),
    [
        (Zone.BATTLE, Zone.GRAVEYARD, "Qroax", False, True),
        (Zone.BATTLE, Zone.MANA, "Qroax", False, True),
        (Zone.BATTLE, Zone.HAND, "Qroax", False, True),
        # a card that the player can't see any more is a creature returned to the opponent's hand
        (Zone.BATTLE, Zone.HAND, None, False, True),
        # a spell only passes through
        (Zone.BATTLE, Zone.GRAVEYARD, "Tsunami", False, False),
        # a destroyed creature that stays where it is until its effect is done leaves later
        (Zone.BATTLE, Zone.GRAVEYARD, "Qroax", True, False),
        (Zone.HAND, Zone.GRAVEYARD, "Qroax", False, False),
    ],
)
def test_only_a_creature_that_leaves_the_battle_zone_turns_before_it_goes(source, destination, name, lingers, departs):
    card = BY_NAME[name].id if name else None
    move = CardMoved(1, 2, ME, source, destination, card, fallen_power=1000 if lingers else None)

    assert move.lingers is lingers
    assert pacing.departs(move, CARDS) is departs


def leaving_frames(monkeypatch, window, name, events):
    """For each frame: the part of the step, the faces the card is drawn with, and the effects drawn."""
    frames = []
    card, light = Painter.card, Painter.light

    def record_card(painter, printed, face, center, size, *arguments, **options):
        if printed is not None and printed.name == name and frames and size[0] <= layout.HAND_WIDTH * 1.3:
            frames[-1][1].append(face)
        return card(painter, printed, face, center, size, *arguments, **options)

    def record_light(painter, image, *arguments, **options):
        if frames:
            frames[-1][2].append(image)
        return light(painter, image, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record_card)
    monkeypatch.setattr(Painter, "light", record_light)
    window.happens(events)
    while window.stage.is_busy:
        window.app.step(0.02)
        step = window.stage.current
        part = step.timeline.at(window.stage._elapsed)[0] if isinstance(step, Glide) and step._moves else None
        frames.append((part, [], []))
        window.app.draw()
    monkeypatch.undo()
    return frames


def test_a_destroyed_creature_cracks_and_shatters_into_its_full_card_before_it_flies_to_the_graveyard(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]})
    window = AnimatedWindow(table, ME)
    window.wait(10)

    frames = leaving_frames(monkeypatch, window, "Qroax", table.attack_creature("Zrul", "Qroax"))

    leaving = [frame for frame in frames if frame[0] == "leave"]
    assert leaving
    assert {face for _, faces, _ in leaving for face in faces} == {Face.COMPACT, Face.FULL}
    lights = {image for _, _, images in leaving for image in images}
    assert {"cracks", "smoke"} <= lights and lights & set(animation.SHARDS)
    # it flies as the full card
    assert {face for part, faces, _ in frames if part == "play" for face in faces} == {Face.FULL}


def test_a_creature_returned_to_the_hand_is_called_back_into_its_full_card_before_it_flies(monkeypatch):
    table = Table(mine={"hand": ["Spiral Surge"]}, theirs={"battle": ["Qroax"]})
    table.play("Spiral Surge")
    window = AnimatedWindow(table, ME)
    window.wait(10)

    frames = leaving_frames(monkeypatch, window, "Qroax", table.choose(table.theirs("Qroax")))

    leaving = [frame for frame in frames if frame[0] == "leave"]
    assert {face for _, faces, _ in leaving for face in faces} == {Face.COMPACT, Face.FULL}
    lights = {image for _, _, images in leaving for image in images}
    assert animation.ELEMENT_PARTICLES[BY_NAME["Qroax"].element] in lights and "cracks" not in lights


def test_with_reduced_motion_a_leaving_creature_only_fades_into_its_new_card(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.app.preferences.set_reduced_motion(True)

    frames = leaving_frames(monkeypatch, window, "Qroax", table.attack_creature("Zrul", "Qroax"))

    leaving = [frame for frame in frames if frame[0] == "leave"]
    assert {face for _, faces, _ in leaving for face in faces} == {Face.COMPACT, Face.FULL}
    assert not {image for _, _, images in leaving for image in images} & {"cracks", "smoke", *animation.SHARDS}


# light that runs along an arrow


def charges_and_hits(monkeypatch, window, seconds):
    """For each frame of an arrow's step: how far the pulse is along it, or None, and whether a flash is drawn."""
    frames = []
    charge, light = animation.draw_charge, Painter.light

    def record_charge(painter, start, end, at, *arguments, **options):
        frames[-1][0] = at
        return charge(painter, start, end, at, *arguments, **options)

    def record_light(painter, image, *arguments, **options):
        if image == "impact" and frames:
            frames[-1][1] = True
        return light(painter, image, *arguments, **options)

    monkeypatch.setattr(animation, "draw_charge", record_charge)
    monkeypatch.setattr(Painter, "light", record_light)
    for _ in range(round(seconds / 0.02)):
        if not isinstance(window.stage.current, Arrow):
            break
        frames.append([None, False])
        window.wait(0.02)
    monkeypatch.undo()
    return frames


def test_light_runs_along_an_attack_that_the_player_drew_and_flashes_where_it_lands(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.drag(window.card_position(table.mine("Zrul", "battle")), window.card_position(table.safeguards(1)[0]))

    window.happens(table.attack_safeguards("Zrul", 1))
    frames = charges_and_hits(monkeypatch, window, pacing.ATTACK_TIME)

    pulses = [at for at, _ in frames if at is not None]
    # whole at once, so the light sets off at once
    assert frames[0][0] is not None and pulses == sorted(pulses) and pulses[-1] > 0.7
    last_pulse = max(index for index, (at, _) in enumerate(frames) if at is not None)
    assert any(hit for _, hit in frames[last_pulse:])
    assert not any(hit for _, hit in frames[: last_pulse - 1])


def test_an_arrow_that_the_opponent_drew_only_grows_and_flashes_where_it_lands(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]})
    window = AnimatedWindow(table, OPPONENT)
    window.wait(10)
    lengths = []
    original = animation.draw_arrow
    monkeypatch.setattr(
        animation, "draw_arrow", lambda *arguments: lengths.append(arguments[3]) or original(*arguments)
    )

    window.happens(table.attack_safeguards("Zrul", 1))
    frames = charges_and_hits(monkeypatch, window, pacing.ATTACK_TIME)

    # no light runs along it
    assert all(at is None for at, _ in frames)
    assert lengths[0] < 1.0 and lengths == sorted(lengths) and lengths[-1] == 1.0
    assert any(hit for _, hit in frames)


def test_light_keeps_running_along_an_attack_while_the_opponent_decides_whether_to_block(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    waiting, deciding, calm = MatchWindow(table, ME), MatchWindow(table, OPPONENT), MatchWindow(table, ME)
    calm.app.preferences.set_reduced_motion(True)

    def charges_drawn(window):
        charges = []
        monkeypatch.setattr(match_overlays, "draw_charge", lambda *arguments, **options: charges.append(arguments[3]))
        window.app.draw()
        monkeypatch.undo()
        return len(charges)

    assert charges_drawn(waiting) == 1
    assert charges_drawn(deciding) == 0
    assert charges_drawn(calm) == 0


def test_creatures_returned_together_are_reached_by_a_ripple_from_the_card_that_returns_them(monkeypatch):
    # June returns all other creatures of 3000 power or less, in the way of every card without one of its own
    table = Table(mine={"hand": ["June"]}, theirs={"battle": ["Qroax", "Spark Skitterer", "Hulor"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("June"))
    glide = step_with_moves(window, source=Zone.BATTLE)
    june = next(
        placed
        for placed in window.screen.board.cards
        if placed.view.card == BY_NAME["June"].id and placed.zone is Zone.BATTLE
    )
    places = {poses[0].card: poses[0] for poses in glide._departures.values()}
    by_distance = sorted(places, key=lambda card: places[card].center.distance_to(june.rect.center))
    reached = {poses[0].card: poses[3] for poses in glide._departures.values()}
    drawn, shadows, lights = {}, [], []
    card = Painter.card

    def record(painter, printed, face, center, size, *arguments, **options):
        if printed is not None and printed.id in places and face is Face.COMPACT:
            drawn[printed.id] = center, size
        return card(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    monkeypatch.setattr(Painter, "shadow", lambda painter, *arguments, **options: shadows.append(arguments))
    monkeypatch.setattr(Painter, "light", lambda painter, image, *arguments, **options: lights.append(image))
    # the nearest has lifted off, the farthest not yet
    window.stage._elapsed = glide.timeline.parts[0].seconds * (reached[by_distance[-1]] - 0.01)
    window.app.draw()

    nearest, farthest = by_distance[0], by_distance[-1]
    assert reached[nearest] < reached[farthest]
    assert drawn[nearest][0][1] < places[nearest].center.y - 1 and drawn[nearest][1][0] > places[nearest].size[0]
    assert drawn[farthest][0][1] == places[farthest].center.y
    assert shadows and "shockwave" in lights


def test_a_creature_put_into_mana_without_being_destroyed_lifts_off_and_particles_are_drawn_into_it(monkeypatch):
    table = Table(mine={"hand": ["Decadence of Life"]}, theirs={"battle": ["Qroax"]})
    table.play("Decadence of Life")
    window = AnimatedWindow(table, ME)
    window.wait(10)

    frames = leaving_frames(monkeypatch, window, "Qroax", table.choose(table.theirs("Qroax")))

    glides = [frame for frame in frames if frame[0] == "leave"]
    assert {face for _, faces, _ in glides for face in faces} == {Face.COMPACT, Face.MANA}
    images = {image for _, _, images in glides for image in images}
    assert animation.ELEMENT_PARTICLES[BY_NAME["Qroax"].element] in images
    assert not images & {"cracks", *animation.SHARDS}
    assert len(glides) * 0.02 == pytest.approx(pacing.INTO_MANA_TIME, abs=0.05)


def test_a_destroyed_creature_that_goes_to_mana_shatters_into_its_mana_card(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]})
    table.match.zones[OPPONENT][Zone.BATTLE][0].mana_on_destroy = True
    window = AnimatedWindow(table, ME)
    window.wait(10)

    frames = leaving_frames(monkeypatch, window, "Qroax", table.attack_creature("Zrul", "Qroax"))

    leaving = [frame for frame in frames if frame[0] == "leave"]
    assert {face for _, faces, _ in leaving for face in faces} == {Face.COMPACT, Face.MANA}
    assert "cracks" in {image for _, _, images in leaving for image in images}


def test_a_lone_creature_called_back_turns_over_into_its_full_card_over_its_whole_time(monkeypatch):
    table = Table(mine={"hand": ["Spiral Surge"]}, theirs={"battle": ["Qroax"]})
    table.play("Spiral Surge")
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.choose(table.theirs("Qroax")))
    glide = step_with_moves(window, source=Zone.BATTLE)
    [(lying, going, *_)] = glide._departures.values()
    drawn = []
    original = Painter.card

    def record(painter, printed, face, center, size, angle=0.0, opacity=1.0, *arguments, **options):
        if printed is not None and printed.name == "Qroax" and size[0] <= layout.HAND_WIDTH * 1.3:
            drawn[-1].append((face, round(size[0]), center[1], opacity))
        return original(painter, printed, face, center, size, angle, opacity, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for share in (0.55, 0.65, 0.9):
        drawn.append([])
        window.stage._elapsed = glide.timeline.parts[0].seconds * share
        window.app.draw()

    (before,), (after,), (late,) = drawn
    # one face at a time, never both: compact as it turns away, full as it comes round, narrow near the edge
    assert before[0] is Face.COMPACT and after[0] is Face.FULL
    assert all(opacity == 1.0 for _, _, _, opacity in (before, after, late))
    assert before[1] < going.size[0] and after[1] < going.size[0]
    # still turning near the end of its time, and no longer rising
    assert late[1] < going.size[0] and late[2] == after[2]


def test_a_destroyed_creature_leaves_a_ghost_that_becomes_solid_on_its_way(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.attack_creature("Zrul", "Qroax"))
    glide = step_with_moves(window, source=Zone.BATTLE)
    leave, flight = (part.seconds for part in glide.timeline.parts[:2])
    colors = []
    original = Painter.card

    def record(painter, printed, face, center, size, angle=0.0, opacity=1.0, color="white", *arguments, **options):
        if printed is not None and printed.name == "Qroax" and face is Face.FULL and size[0] < layout.HAND_WIDTH * 1.3:
            colors.append((pygame.Color(color).r, round(opacity, 2)))
        return original(painter, printed, face, center, size, angle, opacity, color, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    for at in (leave * 0.9, leave + flight * 0.3, leave + flight * 0.9):
        window.stage._elapsed = at
        window.app.draw()

    (broken_red, broken), (early_red, early), (late_red, late) = colors
    assert broken < early < late == 1.0
    assert broken_red < early_red < late_red == 255


def test_tsunami_sweeps_the_creatures_up_in_a_wave_from_left_to_right(monkeypatch):
    # none of them among the mana
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Spark Skitterer", "Flux", "Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Tsunami"))
    glide = step_with_moves(window, source=Zone.BATTLE)
    assert {kind for _, _, kind, _, _ in glide._departures.values()} == {animation.Departure.WAVE}
    places = {poses[0].card: poses[0] for poses in glide._departures.values()}
    by_place = sorted(places, key=lambda card: places[card].center.x)
    drawn, lights = {}, []
    card = Painter.card

    def record(painter, printed, face, center, size, *arguments, **options):
        if printed is not None and printed.id in places:
            drawn.setdefault(printed.id, center)
        return card(painter, printed, face, center, size, *arguments, **options)

    monkeypatch.setattr(Painter, "card", record)
    monkeypatch.setattr(Painter, "light", lambda painter, image, *arguments, **options: lights.append(image))
    # the crest has passed the first and not yet reached the last
    reached = {poses[0].card: poses[3] for poses in glide._departures.values()}
    window.stage._elapsed = glide.timeline.parts[0].seconds * (reached[by_place[-1]] - 0.01)
    window.app.draw()

    first, last = by_place[0], by_place[-1]
    assert drawn[first][1] < places[first].center.y - 5
    assert drawn[last][1] == places[last].center.y
    assert {"wind", "trail", "splash"} <= set(lights)


# the moments of a turn


def lights_and_cards_at(monkeypatch, window, elapsed):
    """In a frame at this time of the running step: the effects drawn, and the cards drawn by name, with where, how
    wide and in which colour."""
    lights, drawn = [], []
    light, card = Painter.light, Painter.card

    def record_light(painter, image, center, *arguments, **options):
        lights.append((image, tuple(center)))
        return light(painter, image, center, *arguments, **options)

    def record_card(painter, printed, face, center, size, angle=0.0, opacity=1.0, color="white", *arguments, **options):
        if printed is not None:
            drawn.append((printed.name, tuple(center), size[0], pygame.Color(color)))
        return card(painter, printed, face, center, size, angle, opacity, color, *arguments, **options)

    monkeypatch.setattr(Painter, "light", record_light)
    monkeypatch.setattr(Painter, "card", record_card)
    window.stage._elapsed = elapsed
    window.app.draw()
    monkeypatch.undo()
    return lights, drawn


def running(window, kind):
    for _ in range(3000):
        if isinstance(window.stage.current, kind):
            return window.stage.current
        window.app.step(0.005)
    raise AssertionError(f"no {kind.__name__}")


def time_of(step, part, share):
    start = 0.0
    for each in step.timeline.parts:
        if each.name == part:
            return start + each.seconds * share
        start += each.seconds
    raise AssertionError(part)


def test_a_spell_is_shown_large_with_rays_and_streams_its_energy_to_what_it_affects(monkeypatch):
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Qroax", "Flux"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    returned = {table.theirs("Qroax"), table.theirs("Flux")}
    window.happens(table.play("Tsunami"))
    cast = running(window, animation.Cast)

    assert [part.name for part in cast.timeline.parts] == ["rise", "shown", "release", "settle"]
    assert cast.duration == pytest.approx(pacing.MOVE_TIME + pacing.CAST_TIME)
    assert set(cast._aims) == returned
    lights, drawn = lights_and_cards_at(monkeypatch, window, time_of(cast, "shown", 0.5))
    assert "rays" in [image for image, _ in lights]
    assert ("Tsunami", tuple(layout.RIBBON.center), animation.CAST_WIDTH) in [card[:3] for card in drawn]
    lights, _ = lights_and_cards_at(monkeypatch, window, time_of(cast, "release", 0.5))
    assert animation.ELEMENT_PARTICLES[BY_NAME["Tsunami"].element] in [image for image, _ in lights]


def test_a_spell_whose_targets_are_chosen_later_bursts_all_round_and_then_lies_emptied(monkeypatch):
    table = Table(mine={"hand": ["Flare Trap"]}, theirs={"battle": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Flare Trap"))
    cast = running(window, animation.Cast)
    assert cast._aims == ()

    _, drawn = lights_and_cards_at(monkeypatch, window, cast.duration + 0.01)
    window.wait(5)
    _, drawn = lights_and_cards_at(monkeypatch, window, 0.0)

    [(_, _, _, color)] = [card for card in drawn if card[0] == "Flare Trap" and card[2] < layout.HAND_WIDTH]
    assert color == pygame.Color(board_module.EMPTIED_SPELL)


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_the_shield_of_a_broken_safeguard_breaks_before_its_owner_is_asked_about_it(monkeypatch, player):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]})
    window = AnimatedWindow(table, player)
    window.wait(10)
    [safeguard] = table.safeguards(1)
    slot = rect_of_card(window, safeguard)

    window.happens(table.attack_safeguards("Zrul", 1))
    crack = running(window, animation.Break)
    assert crack.duration == pacing.BREAK_TIME
    lights, _ = lights_and_cards_at(monkeypatch, window, crack.duration * 0.8)

    assert ("shield_break", slot.center) in lights


def rect_of_card(window, uid):
    return next(placed.rect for placed in window.screen.board.cards if placed.view.uid == uid)


def test_a_creature_played_from_a_broken_safeguard_is_sprung_with_rays_and_runes(monkeypatch):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Sonar Seeker", "Hulor"]})
    table.attack_safeguards("Zrul", 1)
    window = AnimatedWindow(table, OPPONENT)
    window.wait(10)
    decision = table.match.decision

    window.happens(table.match.answer(decision.player, list(decision.options)))
    glide = step_with_moves(window, source=Zone.SAFEGUARDS)
    lights, drawn = lights_and_cards_at(monkeypatch, window, time_of(glide, "lead", 0.6))

    assert [part.name for part in glide.timeline.parts][0] == "lead"
    assert {"rays", "aura"} <= {image for image, _ in lights}
    # the owner sees it where it was shown beside the banner
    assert ("Sonar Seeker", tuple(layout.REVEALED.center)) in [card[:2] for card in drawn]


def test_a_revived_creature_rises_out_of_its_graveyard_with_wisps(monkeypatch):
    table = Table(mine={"hand": ["Soul Reclamation"], "graveyard": ["Qroax"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    table.play("Soul Reclamation")
    pile = OWN_ZONES[Zone.GRAVEYARD]

    window.happens(table.choose(table.mine("Qroax", "graveyard")))
    glide = step_with_moves(window, source=Zone.GRAVEYARD)
    lights, drawn = lights_and_cards_at(monkeypatch, window, time_of(glide, "lead", 0.7))

    assert "wisp" in {image for image, _ in lights}
    [(_, center, width, _)] = [card for card in drawn if card[0] == "Qroax" and card[2] < layout.HAND_WIDTH * 1.3]
    assert center[1] < pile.centery - 20 and width > layout.BACK_ROW_WIDTH


@pytest.mark.parametrize("calm", [False, True])
def test_two_creatures_clash_in_the_middle_and_spring_back(monkeypatch, calm):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.app.preferences.set_reduced_motion(calm)
    places = {
        name: rect_of_card(window, table.find(player, name, "battle").uid).center
        for name, player in (("Zrul", ME), ("Qroax", OPPONENT))
    }

    window.happens(table.attack_creature("Zrul", "Qroax"))
    battle = running(window, animation.Battle)
    meeting = pygame.Vector2(places["Zrul"]).lerp(places["Qroax"], 0.5)
    lights, drawn = lights_and_cards_at(monkeypatch, window, battle.duration * 0.3)
    _, after = lights_and_cards_at(monkeypatch, window, battle.duration * 0.9)

    centers = {name: center for name, center, width, _ in drawn if width < layout.HAND_WIDTH}
    for name, place in places.items():
        nearer = pygame.Vector2(centers[name]).distance_to(meeting) < pygame.Vector2(place).distance_to(meeting) - 20
        assert nearer is not calm
    assert ("slash" in {image for image, _ in lights}) is not calm
    back = {name: center for name, center, width, _ in after if width < layout.HAND_WIDTH}
    assert all(back[name] == pytest.approx(place) for name, place in places.items())


# what changes many cards


def test_power_given_to_creatures_shows_rising_chevrons_and_counts_one_after_the_other(monkeypatch):
    table = Table(mine={"hand": ["Overdrive Pulse"], "battle": ["Qroax", "Spark Skitterer", "Hulor"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Overdrive Pulse"))
    surge = running(window, animation.Surge)
    assert surge.duration == pytest.approx(pacing.power_seconds(3))
    first, *_, last = surge._changed

    lights, _ = lights_and_cards_at(monkeypatch, window, pacing.POWER_TIME * 0.5)
    counting = dict(surge.powers)

    def counted(change):
        placed, had, has = change
        return (counting[placed.view.uid] - had) / (has - had)

    # chevrons show, and the first has counted further than the last, which has only begun
    assert "chevron" in {image for image, _ in lights}
    assert 0.0 < counted(first) <= 1.0 and counted(last) < counted(first)
    window.wait(5)
    now = {state.uid: state.power for state in window.stage.view.states}
    assert all(now[placed.view.uid] == has for placed, _, has in surge._changed)


def test_an_effect_that_engages_creatures_sweeps_across_them_and_each_turns_as_it_is_reached(monkeypatch):
    table = Table(mine={"hand": ["Belfry Squall"]}, theirs={"battle": ["Qroax", "Spark Skitterer", "Hulor"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Belfry Squall"))
    sweep = running(window, animation.Sweep)
    assert sweep.duration == pacing.SWEEP_TIME
    poses = sorted(sweep._turns.values(), key=lambda poses: poses[0].center.x)

    lights, _ = lights_and_cards_at(monkeypatch, window, sweep.duration * 0.45)

    turned = [sweep._turned(start, 0.45) for start, _ in poses]
    assert turned[0] > turned[-1]
    assert "wind" in {image for image, _ in lights}


def test_mana_returned_to_a_hand_lifts_off_and_turns_over_into_its_full_card(monkeypatch):
    table = Table(mine={"hand": ["Terra Reclamation"], "deck": ["Zrul", "Flux"]})
    table.play("Terra Reclamation")
    window = AnimatedWindow(table, ME)
    window.wait(10)
    chosen = table.match.decision.options[:2]

    frames = leaving_frames(monkeypatch, window, "Volta", table.choose(*chosen))

    leaving = [frame for frame in frames if frame[0] == "leave"]
    assert leaving
    assert {face for _, faces, _ in leaving for face in faces} >= {Face.FULL}


# the line of the Circuits


def test_the_line_of_a_circuit_flashes_a_mark_as_it_reaches_it_and_flickers_out_when_it_breaks():
    rails = Rails()
    rails.grown(True, 1)
    rails.tick(GROW_TIME + 0.05)
    assert rails.flash(True, 1) > 0.5
    rails.tick(1.0)
    assert rails.flash(True, 1) == 0.0

    rails.remember(True, 1, ((10, 10), (10, 40)))
    rails.forget(True, ())

    [(path, out)] = rails.fading(True)
    assert path == ((10, 10), (10, 40)) and out == 0.0
    rails.tick(1.0)
    assert rails.fading(True) == []


def test_a_growing_circuit_line_throws_sparks_at_its_end(monkeypatch):
    table = Table(mine={"hand": ["Monolith Relay"], "battle": ["Ember Node", "Zrul"]})
    window = AnimatedWindow(table, ME)
    window.wait(10)
    window.happens(table.play("Monolith Relay"))
    window.wait(10)
    lights = []
    original = Painter.light
    monkeypatch.setattr(
        Painter, "light", lambda painter, image, *a, **o: lights.append(image) or original(painter, image, *a, **o)
    )
    # the line grows from the start again, from when it is first drawn
    window.screen.controls.rails = Rails()
    window.app.draw()
    lights.clear()
    window.app.step(GROW_TIME / 2)
    window.app.draw()

    assert "spark" in lights
