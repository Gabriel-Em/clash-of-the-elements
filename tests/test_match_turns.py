import random
from dataclasses import replace

import pytest
from table import ANY_DECK, BY_NAME, CARDS, ME, OPPONENT, Table, card, engaged, sick

from clash.cards import Action, Effect, Side, Trigger, Zone
from clash.rules import AttackDeclared, IllegalMove, Match, Phase, PhaseChanged, view_for


def new_match(seed=1, first_player=None):
    return Match((ANY_DECK, ANY_DECK), CARDS, random.Random(seed), first_player=first_player)


def sizes(match, player):
    return {str(zone): len(cards) for zone, cards in match.zones[player].items() if cards}


# setup


def test_each_player_starts_with_five_safeguards_and_five_cards():
    match = new_match()

    for player in (ME, OPPONENT):
        assert sizes(match, player) == {"deck": 30, "hand": 5, "safeguards": 5}
        assert [card.safeguard_number for card in match.zones[player][Zone.SAFEGUARDS]] == [1, 2, 3, 4, 5]


def test_decks_are_shuffled_and_keep_all_their_cards():
    match = new_match()
    order = [card.card.id for zone in match.zones[ME].values() for card in zone]

    assert sorted(order) == [card_id for card_id in range(1, 11) for _ in range(4)]
    assert order != sorted(order)
    assert order != [card.card.id for zone in new_match(seed=2).zones[ME].values() for card in zone]


def test_either_player_can_be_chosen_to_go_first():
    assert {new_match(seed).active_player for seed in range(20)} == {ME, OPPONENT}


def test_first_turn_starts_in_the_mana_phase_without_drawing():
    match = new_match(first_player=OPPONENT)

    assert (match.active_player, match.phase, match.turn) == (OPPONENT, Phase.MANA, 1)
    assert len(match.zones[OPPONENT][Zone.HAND]) == 5


def test_second_player_draws_on_their_first_turn():
    match = new_match(first_player=ME)
    top_card = match.zones[OPPONENT][Zone.DECK][0]
    match.next_phase(ME)
    match.next_phase(ME)

    match.end_turn(ME)

    assert (match.active_player, match.phase, match.turn) == (OPPONENT, Phase.MANA, 2)
    assert match.zones[OPPONENT][Zone.HAND][-1] is top_card
    assert len(match.zones[OPPONENT][Zone.HAND]) == 6
    assert len(match.zones[ME][Zone.HAND]) == 5


# mana phase


def test_playing_mana_moves_on_to_the_summon_phase():
    table = Table(Phase.MANA, {"hand": ["Baraq", "Tsunami"], "mana": []})

    table.match.play_mana(ME, table.mine("Tsunami"))

    assert table.names(ME, "mana") == ["Tsunami"]
    assert table.names(ME, "hand") == ["Baraq"]
    assert not table.find(ME, "Tsunami").engaged
    assert table.match.phase is Phase.SUMMON


def test_only_one_card_can_become_mana_each_turn():
    table = Table(Phase.MANA, {"hand": ["Baraq", "Tsunami"]})
    table.match.play_mana(ME, table.mine("Tsunami", "hand"))

    with pytest.raises(IllegalMove):
        table.match.play_mana(ME, table.mine("Baraq", "hand"))


def test_only_cards_in_hand_can_become_mana():
    table = Table(Phase.MANA, {"battle": ["Baraq"]}, {"hand": ["Flux"]})

    for uid in (table.mine("Baraq"), table.theirs("Flux"), 99999):
        with pytest.raises(IllegalMove):
            table.match.play_mana(ME, uid)


# phases


def test_phases_follow_each_other_and_never_go_back():
    match = new_match(first_player=ME)

    with pytest.raises(IllegalMove):
        match.end_turn(ME)
    match.next_phase(ME)
    assert match.phase is Phase.SUMMON
    with pytest.raises(IllegalMove):
        match.end_turn(ME)
    match.next_phase(ME)
    assert match.phase is Phase.ATTACK
    with pytest.raises(IllegalMove):
        match.next_phase(ME)


def test_cards_cannot_be_played_outside_the_summon_phase():
    for phase in (Phase.MANA, Phase.ATTACK):
        table = Table(phase, {"hand": ["Jollish"]})
        with pytest.raises(IllegalMove):
            table.play("Jollish")


def test_creatures_cannot_attack_outside_the_attack_phase():
    for phase in (Phase.MANA, Phase.SUMMON):
        table = Table(phase, {"battle": ["Flux"]})
        with pytest.raises(IllegalMove):
            table.attack_safeguards("Flux", 1)


def test_the_other_player_cannot_act():
    table = Table(Phase.MANA, theirs={"hand": ["Flux"]})

    with pytest.raises(IllegalMove):
        table.match.play_mana(OPPONENT, table.theirs("Flux"))
    with pytest.raises(IllegalMove):
        table.match.next_phase(OPPONENT)


# start of turn


def test_start_of_turn_readies_only_the_new_active_players_cards():
    table = Table(
        Phase.ATTACK,
        {"battle": [engaged("Flux"), sick("Zrul")], "mana": [engaged("Volta")]},
        {"battle": [engaged("Baraq"), sick("June")], "mana": [engaged("Tsunami")]},
    )

    table.match.end_turn(ME)

    assert not table.find(OPPONENT, "Baraq").engaged
    assert not table.find(OPPONENT, "June").summoning_sick
    assert not table.find(OPPONENT, "Tsunami").engaged
    assert table.find(ME, "Flux").engaged
    assert table.find(ME, "Zrul").summoning_sick
    assert table.find(ME, "Volta").engaged


def test_empty_deck_skips_the_draw_and_the_match_goes_on():
    table = Table(Phase.ATTACK, theirs={"deck": [], "hand": ["Flux"]})

    table.match.end_turn(ME)

    assert table.names(OPPONENT, "hand") == ["Flux"]
    assert table.match.result is None
    table.match.play_mana(OPPONENT, table.theirs("Flux"))


# paying for cards


def test_playing_a_creature_engages_the_chosen_mana():
    table = Table(mine={"hand": ["Orkallion"], "mana": ["June", "Zrul", "Volta", "Volta", "Zrul"]})
    mana = [card.uid for card in table.match.zones[ME][Zone.MANA]]

    table.match.play_card(ME, table.mine("Orkallion"), [mana[0], mana[1], mana[2], mana[4]])

    assert table.names(ME, "battle") == ["Orkallion"]
    assert table.find(ME, "Orkallion").summoning_sick
    assert [card.engaged for card in table.match.zones[ME][Zone.MANA]] == [True, True, True, False, True]


@pytest.mark.parametrize(
    ("mana", "chosen"),
    [
        (["June", "June", "June"], [0, 1, 2]),
        (["June", "Zrul", "Zrul", "Zrul", "Zrul"], [0, 1, 2, 3, 4]),
        (["Zrul", "Zrul", "Zrul", "Zrul", "June"], [0, 1, 2, 3]),
        (["June", "Zrul", "Zrul", "Zrul"], [0, 1, 2, 2]),
        ([engaged("June"), "Zrul", "Zrul", "Zrul"], [0, 1, 2, 3]),
        (["June", "Zrul", "Zrul", "Zrul"], []),
    ],
    ids=["too little", "too much", "wrong element", "same card twice", "already engaged", "nothing"],
)
def test_wrong_payment_is_rejected(mana, chosen):
    # Orkallion is a Water card of cost 4
    table = Table(mine={"hand": ["Orkallion"], "mana": mana})
    uids = [table.match.zones[ME][Zone.MANA][index].uid for index in chosen]

    with pytest.raises(IllegalMove):
        table.match.play_card(ME, table.mine("Orkallion"), uids)

    assert table.names(ME, "hand") == ["Orkallion"]


def test_opponents_mana_cannot_pay():
    table = Table(mine={"hand": ["Jollish"]}, theirs={"mana": ["June"]})

    with pytest.raises(IllegalMove):
        table.match.play_card(ME, table.mine("Jollish"), [table.theirs("June")])


def test_several_cards_can_be_played_in_one_turn():
    table = Table(mine={"hand": ["Orkallion", "Hulor"]})

    table.play("Orkallion")
    table.play("Hulor")

    assert table.names(ME, "battle") == ["Orkallion", "Hulor"]
    assert sum(card.engaged for card in table.match.zones[ME][Zone.MANA]) == 6


# what a player can do


def test_actions_list_exactly_the_affordable_cards():
    table = Table(mine={"hand": ["Orkallion", "Hulor", "Jollish", "Baraq"], "mana": ["June", "Volta", engaged("Zrul")]})

    actions = table.match.actions(ME)

    # Hulor needs ready Fire mana, Orkallion and Baraq need more mana
    assert actions.play == (table.mine("Jollish"),)
    assert actions.ready_mana == (table.mine("June"), table.mine("Volta"))
    assert (actions.play_as_mana, actions.attacks) == ((), ())
    assert (actions.next_phase, actions.end_turn) == (True, False)


def test_actions_list_exactly_the_possible_attacks():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Flux", "Rockoz", "Jugguro, The Protector", "Hulor", sick("Baraq"), engaged("June"), "Tsunami"]},
        {"battle": [engaged("Zrul"), "Volta"], "safeguards": ["Hulor"]},
    )
    target = (table.theirs("Zrul"),)

    attacks = {a.attacker: (a.creatures, a.safeguards, a.player) for a in table.match.actions(ME).attacks}

    assert attacks == {
        table.mine("Flux"): (target, 1, False),
        table.mine("Rockoz"): (target, 1, False),
        table.mine("Jugguro, The Protector"): (target, 0, False),
    }
    assert table.match.actions(ME).end_turn


def test_player_without_the_turn_has_no_actions():
    actions = new_match(first_player=ME).actions(OPPONENT)

    assert not any((actions.play_as_mana, actions.play, actions.attacks, actions.next_phase, actions.end_turn))


# surrender


@pytest.mark.parametrize("loser", [ME, OPPONENT])
def test_either_player_can_surrender_at_any_time(loser):
    match = new_match(first_player=ME)

    match.surrender(loser)

    assert match.result.winner == 1 - loser
    assert match.result.reason == "surrender"


def test_surrendering_during_a_choice_ends_the_match():
    table = Table(mine={"hand": ["Black Plague"]}, theirs={"battle": ["Flux"]})
    table.play("Black Plague")

    table.match.surrender(OPPONENT)

    assert table.match.result.winner == ME
    assert table.match.decision is None


def test_nothing_can_be_done_after_the_match_ended():
    match = new_match(first_player=ME)
    match.surrender(ME)

    for command in (match.next_phase, match.surrender, match.time_out):
        with pytest.raises(IllegalMove):
            command(ME)
    with pytest.raises(IllegalMove):
        match.answer(ME, [])
    assert not match.actions(ME).next_phase
    assert match.result.winner == OPPONENT


# draw


def last_cards(mine=None, theirs=None, phase=Phase.MANA):
    """Both decks are empty."""
    return Table(phase, {"deck": []} | (mine or {}), {"deck": []} | (theirs or {}))


def pass_turns(match, turns):
    """Nobody does anything. Returns what happened at the end of the last turn."""
    events = []
    for _ in range(turns):
        assert match.result is None
        while match.phase is not Phase.ATTACK:
            match.next_phase(match.active_player)
        events = match.end_turn(match.active_player)
    return events


def assert_draw_after_exactly(match, turns):
    pass_turns(match, turns - 1)
    assert match.result is None
    pass_turns(match, 1)
    assert (match.result.winner, match.result.reason) == (None, "draw")


def test_ten_turns_without_progress_and_without_decks_are_a_draw():
    assert_draw_after_exactly(last_cards().match, 10)


def test_no_turn_starts_after_a_draw():
    match = last_cards().match

    events = pass_turns(match, 10)

    assert [type(event).__name__ for event in events] == ["GameOver"]
    assert match.turn == 10


@pytest.mark.parametrize(
    "cards",
    [
        {},
        {"battle": ["Ejzif"]},
        {"battle": [sick("Ejzif")]},
        {"battle": ["Hulor"]},
        {"hand": ["Ejzif"]},
        {"hand": ["Hulor"]},
        {"hand": ["Cataclysm"]},
    ],
    ids=["nothing", "attacker", "sick attacker", "no attacker", "attacker in hand", "Defender in hand", "Cataclysm"],
)
@pytest.mark.parametrize("owner", [ME, OPPONENT])
def test_draw_does_not_depend_on_who_could_still_attack(cards, owner):
    table = last_cards(*((cards, None) if owner == ME else (None, cards)))

    assert_draw_after_exactly(table.match, 10)


# counted from the start of turn 1, which is ME's; the players draw at the start of their own turns
@pytest.mark.parametrize(("mine", "theirs", "turns"), [(0, 1, 11), (0, 3, 15), (1, 0, 12), (2, 2, 14)])
def test_turns_count_only_once_both_decks_are_empty(mine, theirs, turns):
    table = Table(Phase.MANA, {"deck": ["Hulor"] * mine}, {"deck": ["Hulor"] * theirs})

    assert_draw_after_exactly(table.match, turns)


def test_battle_starts_the_count_again():
    table = last_cards({"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    pass_turns(table.match, 8)
    table.match.next_phase(ME)
    table.match.next_phase(ME)
    table.attack_safeguards("Zrul", 1)
    table.choose(table.theirs("Hulor"))

    table.match.end_turn(ME)

    assert_draw_after_exactly(table.match, 10)


@pytest.mark.parametrize(
    ("attacker", "safeguard", "play"),
    [("Zrul", "Flux", False), ("Eliondrox", "Flux", False), ("Zrul", "Decadence of Life", True)],
    ids=["to hand", "crushed", "played for free"],
)
def test_safeguard_leaving_starts_the_count_again(attacker, safeguard, play):
    table = last_cards({"battle": [attacker]}, {"safeguards": [safeguard]})
    pass_turns(table.match, 8)
    table.match.next_phase(ME)
    table.match.next_phase(ME)
    table.attack_safeguards(attacker, 1)
    if table.match.decision:
        table.choose(*(table.match.decision.options if play else ()))
    if table.match.decision:
        table.choose(table.mine(attacker, "battle"))

    table.match.end_turn(ME)

    assert_draw_after_exactly(table.match, 10)


def test_safeguard_removed_by_an_effect_starts_the_count_again():
    table = last_cards({"hand": ["Tsunami"]}, {"safeguards": ["Flux"]})
    effect = Effect(
        Trigger.PLAY, Action.MOVE, count=None, side=Side.OPPONENT, zone=Zone.SAFEGUARDS, destination=Zone.GRAVEYARD
    )
    table.find(ME, "Tsunami", "hand").card = replace(BY_NAME["Tsunami"], effects=(effect,))
    pass_turns(table.match, 8)
    table.match.next_phase(ME)
    table.play("Tsunami")
    table.match.next_phase(ME)

    table.match.end_turn(ME)

    assert_draw_after_exactly(table.match, 10)


def test_playing_cards_does_not_start_the_count_again():
    table = last_cards({"hand": ["Zrul", "Flux"]})
    pass_turns(table.match, 8)
    table.match.play_mana(ME, table.mine("Flux", "hand"))
    table.play("Zrul")
    table.match.next_phase(ME)
    table.match.end_turn(ME)

    assert_draw_after_exactly(table.match, 1)


def test_attack_without_a_battle_does_not_start_the_count_again():
    table = last_cards({"battle": ["Baraq"]}, {"battle": ["Ejzif"]})
    pass_turns(table.match, 8)
    table.find(OPPONENT, "Ejzif", "battle").engaged = True
    table.match.next_phase(ME)
    table.match.next_phase(ME)
    table.attack_creature("Baraq", "Ejzif")
    table.choose(table.theirs("Ejzif", "battle"))
    table.match.end_turn(ME)

    assert_draw_after_exactly(table.match, 1)


def test_match_can_still_be_won_in_the_tenth_turn():
    table = last_cards(theirs={"battle": ["Flux"]}, mine={"safeguards": []})
    pass_turns(table.match, 9)
    table.match.next_phase(OPPONENT)
    table.match.next_phase(OPPONENT)

    table.match.attack_player(OPPONENT, table.theirs("Flux", "battle"))

    assert (table.match.result.winner, table.match.result.reason) == (OPPONENT, "attack")


def test_winning_attack_is_not_a_draw():
    table = last_cards({"battle": ["Flux"]}, {"safeguards": []}, Phase.ATTACK)

    table.attack_player("Flux")

    assert table.match.result.winner == ME


# when time runs out


@pytest.mark.parametrize("phase", list(Phase))
def test_turn_that_runs_out_ends_without_doing_anything(phase):
    table = Table(phase, {"hand": ["Jollish"], "battle": ["Zrul"]}, {"deck": ["Flux"]})

    table.match.time_out(ME)

    assert (table.match.active_player, table.match.phase) == (OPPONENT, Phase.MANA)
    assert (table.names(ME, "hand"), table.names(ME, "battle")) == (["Jollish"], ["Zrul"])
    assert table.names(OPPONENT, "hand") == ["Flux"]
    assert len(table.names(OPPONENT, "safeguards")) == 5


def test_timeouts_count_towards_a_draw():
    match = last_cards().match

    for _ in range(10):
        match.time_out(match.active_player)

    assert match.result.reason == "draw"


def test_block_that_runs_out_is_not_a_block_even_if_it_loses():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"], "safeguards": []})
    table.attack_player("Zrul")

    table.match.time_out(OPPONENT)

    assert (table.match.result.winner, table.match.result.reason) == (ME, "attack")


def test_revealed_safeguard_goes_to_the_hand_when_time_runs_out():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life"]})
    table.attack_safeguards("Zrul", 1)

    table.match.time_out(OPPONENT)

    assert table.names(OPPONENT, "hand") == ["Decadence of Life"]


def test_broken_safeguards_are_ordered_by_their_numbers_when_time_runs_out():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]})
    table.attack_safeguards("Rockoz", 4, 2)
    # chosen in the other order
    table.match.decision = replace(table.match.decision, options=tuple(table.safeguards(4) + table.safeguards(2)))

    table.match.time_out(OPPONENT)

    assert table.match.decision.source == table.safeguards(2)[0]


def test_target_is_random_and_valid_when_time_runs_out():
    chosen = set()
    for seed in range(40):
        table = Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta", "June", "Flux"]})
        table.match._rng.seed(seed)
        table.play("Baraq")

        table.match.time_out(ME)

        [destroyed] = table.names(OPPONENT, "graveyard")
        chosen.add(destroyed)
        # the turn still has to be ended
        assert (table.match.active_player, table.match.decision) == (ME, None)
    # Flux is too strong to be chosen
    assert chosen == {"Zrul", "Volta", "June"}


def test_as_many_targets_as_needed_are_chosen_when_time_runs_out():
    collector = card(
        "Collector",
        power=1000,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 2,
                "side": "own",
                "zone": "graveyard",
                "destination": "hand",
                "card_type": "creature",
            }
        ],
    )
    table = Table(mine={"hand": [collector], "graveyard": ["Flux", "Tsunami", "June", "Zrul"]})
    table.play("Collector")

    table.match.time_out(ME)

    returned = table.names(ME, "hand")
    assert len(set(returned)) == 2
    assert set(returned) <= {"Flux", "June", "Zrul"}


def test_lydia_still_returns_creatures_when_time_runs_out():
    table = Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux", "June"]})
    table.play("Lydia Von Stein")

    table.match.time_out(ME)

    assert sorted(table.names(ME, "hand")) == ["Flux", "June"]


def test_only_the_player_who_is_to_act_can_run_out_of_time():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    with pytest.raises(IllegalMove):
        table.match.time_out(OPPONENT)

    table.attack_safeguards("Zrul", 1)

    with pytest.raises(IllegalMove):
        table.match.time_out(ME)


# moves that go on to their phase


def test_playing_from_the_mana_phase_skips_it_in_the_same_command():
    table = Table(Phase.MANA, {"hand": ["Jollish"], "mana": ["June"]})

    events = table.match.play_card(ME, table.mine("Jollish", "hand"), [table.mine("June", "mana")], advance=True)

    assert events[0] == PhaseChanged(Phase.SUMMON)
    assert (table.match.phase, table.names(ME, "battle")) == (Phase.SUMMON, ["Jollish"])
    assert table.match.actions(ME).play_as_mana == ()


@pytest.mark.parametrize(
    ("phase", "advance"),
    [(Phase.MANA, False), (Phase.ATTACK, False), (Phase.ATTACK, True)],
)
def test_card_is_only_played_in_the_summon_phase_or_by_skipping_mana(phase, advance):
    table = Table(phase, {"hand": ["Jollish"], "mana": ["June"]})

    with pytest.raises(IllegalMove):
        table.match.play_card(ME, table.mine("Jollish", "hand"), [table.mine("June", "mana")], advance=advance)

    assert (table.match.phase, table.names(ME, "hand")) == (phase, ["Jollish"])


@pytest.mark.parametrize(
    "paid", [[], ["Zrul"], ["June", "Zrul"], ["Flux"]], ids=["nothing", "element", "too much", "engaged"]
)
def test_refused_play_that_would_skip_mana_leaves_the_phase_as_it_was(paid):
    table = Table(Phase.MANA, {"hand": ["Jollish"], "mana": ["June", "Zrul", engaged("Flux")]})
    before = view_for(table.match, ME)

    with pytest.raises(IllegalMove):
        table.match.play_card(
            ME, table.mine("Jollish", "hand"), [table.mine(name, "mana") for name in paid], advance=True
        )

    assert view_for(table.match, ME) == before
    # nothing is left over for the next command to report
    assert table.match.next_phase(ME) == [PhaseChanged(Phase.SUMMON)]


def test_skipping_mana_in_the_summon_phase_just_plays():
    table = Table(Phase.SUMMON, {"hand": ["Jollish"], "mana": ["June"]})

    events = table.match.play_card(ME, table.mine("Jollish", "hand"), [table.mine("June", "mana")], advance=True)

    assert not [event for event in events if isinstance(event, PhaseChanged)]
    assert table.names(ME, "battle") == ["Jollish"]


ATTACKS = {
    "creature": lambda t, uid, advance: t.match.attack_creature(ME, uid, t.theirs("Volta", "battle"), advance),
    "safeguards": lambda t, uid, advance: t.match.attack_safeguards(ME, uid, t.safeguards(1), advance),
    "player": lambda t, uid, advance: t.match.attack_player(ME, uid, advance),
}


@pytest.mark.parametrize("kind", ATTACKS)
@pytest.mark.parametrize(
    ("phase", "passed"),
    [(Phase.MANA, [Phase.SUMMON, Phase.ATTACK]), (Phase.SUMMON, [Phase.ATTACK]), (Phase.ATTACK, [])],
)
def test_attack_can_pass_the_phases_before_it_in_the_same_command(kind, phase, passed):
    zones = {"battle": [engaged("Volta")]} | ({"safeguards": []} if kind == "player" else {})
    table = Table(phase, {"battle": ["Zrul"]}, zones)

    events = ATTACKS[kind](table, table.mine("Zrul", "battle"), True)

    assert events[: len(passed)] == [PhaseChanged(each) for each in passed]
    assert isinstance(events[len(passed)], AttackDeclared)
    assert table.match.phase is Phase.ATTACK


@pytest.mark.parametrize("kind", ATTACKS)
@pytest.mark.parametrize("phase", [Phase.MANA, Phase.SUMMON])
def test_attack_waits_for_its_phase_unless_it_advances(kind, phase):
    zones = {"battle": [engaged("Volta")]} | ({"safeguards": []} if kind == "player" else {})
    table = Table(phase, {"battle": ["Zrul"]}, zones)

    with pytest.raises(IllegalMove):
        ATTACKS[kind](table, table.mine("Zrul", "battle"), False)

    assert table.match.phase is phase


@pytest.mark.parametrize(
    "attack",
    [
        lambda t: t.match.attack_creature(ME, t.mine("Zrul", "battle"), t.theirs("Flux", "battle"), True),
        lambda t: t.match.attack_safeguards(ME, t.mine("Zrul", "battle"), t.safeguards(1, 2), True),
        lambda t: t.match.attack_player(ME, t.mine("Zrul", "battle"), True),
        lambda t: t.match.attack_safeguards(ME, t.mine("June", "battle"), t.safeguards(1), True),
        lambda t: t.match.attack_safeguards(ME, t.theirs("Flux", "battle"), t.safeguards(1), True),
    ],
    ids=["ready creature", "two safeguards", "player with safeguards", "summoned this turn", "not mine"],
)
def test_refused_attack_that_would_advance_leaves_the_phase_as_it_was(attack):
    table = Table(Phase.MANA, {"battle": ["Zrul", sick("June")]}, {"battle": ["Flux"]})
    before = view_for(table.match, ME)

    with pytest.raises(IllegalMove):
        attack(table)

    assert view_for(table.match, ME) == before
    assert table.match.next_phase(ME) == [PhaseChanged(Phase.SUMMON)]


def test_decisions_are_numbered():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]})
    table.attack_safeguards("Rockoz", 1, 2)
    numbers = [table.match.decision.number]

    for _ in range(2):
        table.match.time_out(OPPONENT)
        numbers.append(table.match.decision.number)

    assert numbers == [1, 2, 3]


# reckless creatures

CHARGER = card("Charger", power=3000, abilities=["reckless"])


def test_turn_cant_end_while_a_reckless_creature_can_attack():
    table = Table(Phase.ATTACK, {"battle": [CHARGER, "Flux"]})

    assert not table.match.actions(ME).end_turn
    with pytest.raises(IllegalMove):
        table.match.end_turn(ME)
    table.attack_safeguards("Charger", 1)
    table.choose()
    assert table.match.actions(ME).end_turn


@pytest.mark.parametrize("charger", [engaged(CHARGER), sick(CHARGER)])
def test_reckless_creature_that_cant_attack_doesnt_hold_up_the_turn(charger):
    table = Table(Phase.ATTACK, {"battle": [charger]})

    assert table.match.actions(ME).end_turn
    table.match.end_turn(ME)


def test_reckless_creature_without_anything_to_attack_doesnt_hold_up_the_turn():
    warden = card("Warden Charger", power=3000, abilities=["reckless", "warden"])
    table = Table(Phase.ATTACK, {"battle": [warden]})

    table.match.end_turn(ME)


@pytest.mark.parametrize("phase", [Phase.MANA, Phase.SUMMON, Phase.ATTACK])
def test_reckless_creature_attacks_a_random_legal_target_when_time_runs_out(phase):
    table = Table(phase, {"battle": [CHARGER]}, {"battle": [engaged("Zrul")], "safeguards": []})

    events = table.match.time_out(ME)

    attacks = [event for event in events if isinstance(event, AttackDeclared)]
    assert len(attacks) == 1 and attacks[0].attacker == table.find(ME, "Charger").uid
    assert table.match.active_player == OPPONENT or table.match.result


def test_turn_that_ran_out_waits_for_the_decisions_of_a_reckless_attack_and_then_ends():
    table = Table(Phase.ATTACK, {"battle": [CHARGER]}, {"battle": ["Hulor"]})

    table.match.time_out(ME)
    # whether to block, then what to do with the broken safeguard
    for _ in range(2):
        assert table.match.decision.player == OPPONENT
        table.choose()

    assert table.match.active_player == OPPONENT


# decks in a fixed order


def test_deck_in_a_fixed_order_is_dealt_from_the_top_without_shuffling():
    order = [card.id for card in CARDS.values()] + [1] * 14
    match = Match((order, ANY_DECK), CARDS, random.Random(1), first_player=ME)

    names = {
        zone: [instance.card.name for instance in match.zones[ME][zone]]
        for zone in (Zone.SAFEGUARDS, Zone.HAND, Zone.DECK)
    }
    listed = [CARDS[card_id].name for card_id in order]
    assert (names[Zone.SAFEGUARDS], names[Zone.HAND], names[Zone.DECK]) == (listed[:5], listed[5:10], listed[10:])
