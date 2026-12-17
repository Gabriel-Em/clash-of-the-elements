from dataclasses import replace

import pytest
from table import BY_NAME, ME, OPPONENT, Table, card, engaged

from clash.cards import Action, Effect, Side, Trigger, Zone
from clash.client.match_events import apply_event, describe_event
from clash.rules import CardMoved, DecisionKind, GameOver, IllegalMove, Phase, view_for


def board(hand, mine=(), theirs=(), **my_zones):
    return Table(mine={"hand": [hand], "battle": list(mine)} | my_zones, theirs={"battle": list(theirs)})


# choosing cards


def test_nothing_else_can_be_done_while_a_choice_is_pending():
    table = Table(mine={"hand": ["Black Plague", "Jollish"]}, theirs={"battle": ["Flux"]})
    table.play("Black Plague")

    with pytest.raises(IllegalMove):
        table.play("Jollish")
    with pytest.raises(IllegalMove):
        table.match.next_phase(ME)
    with pytest.raises(IllegalMove):
        table.match.answer(OPPONENT, [table.theirs("Flux")])
    actions = table.match.actions(ME)
    assert not any((actions.play, actions.next_phase, actions.end_turn))


def test_effect_choice_is_mandatory_and_must_be_one_of_the_options():
    table = board("Baraq", mine=["Ejzif"], theirs=["Zrul", "Volta", "Flux"])
    table.play("Baraq")

    assert table.match.decision.kind is DecisionKind.CHOOSE_CARDS
    assert table.option_names() == ["Volta", "Zrul"]
    zrul, volta = table.theirs("Zrul"), table.theirs("Volta")
    for wrong in ([], [zrul, volta], [table.theirs("Flux")], [table.mine("Ejzif")], [99999]):
        with pytest.raises(IllegalMove):
            table.choose(*wrong)
    assert table.option_names() == ["Volta", "Zrul"]

    table.choose(zrul)
    assert table.names(OPPONENT, "graveyard") == ["Zrul"]


@pytest.mark.parametrize(
    "card", ["Baraq", "Cataclysm", "Cyclonius", "Decadence of Life", "Black Plague", "Ejzif", "Lydia Von Stein",
             "Elemental Burn", "Gulgurd", "June", "Tsunami"]
)
def test_card_is_played_without_a_choice_when_there_is_no_valid_card(card):
    table = board(card)

    table.play(card)

    assert table.match.decision is None
    # a spell leaves as soon as it has resolved
    assert table.names(ME, "battle" if BY_NAME[card].power else "graveyard") == [card]
    assert table.match.actions(ME).next_phase


def test_creature_above_the_power_limit_is_not_valid():
    table = board("Baraq", theirs=["Flux", "Rockoz"])

    table.play("Baraq")

    assert table.match.decision is None
    assert table.names(OPPONENT, "battle") == ["Flux", "Rockoz"]


def test_answer_without_a_pending_choice_is_rejected():
    with pytest.raises(IllegalMove):
        Table().match.answer(ME, [])


# adding safeguards


def fortifier(safeguards, deck, broken=()):
    """A table where the spell in hand turns the whole deck into safeguards."""
    table = Table(mine={"hand": ["Tsunami"], "safeguards": ["Hulor"] * safeguards, "deck": ["Flux"] * deck})
    effect = Effect(
        Trigger.PLAY, Action.MOVE, count=None, side=Side.OWN, zone=Zone.DECK, destination=Zone.SAFEGUARDS
    )
    table.find(ME, "Tsunami", "hand").card = replace(BY_NAME["Tsunami"], effects=(effect,))
    mine = table.match.zones[ME][Zone.SAFEGUARDS]
    mine[:] = [card for card in mine if card.safeguard_number not in broken]
    return table


@pytest.mark.parametrize(
    ("safeguards", "broken", "deck", "numbers"),
    [
        (5, (), 1, [1, 2, 3, 4, 5, 6]),
        (5, (), 4, [1, 2, 3, 4, 5, 6, 7, 8, 9]),
        (5, (), 30, list(range(1, 36))),
        (0, (), 1, [1]),
        (5, (2, 4), 1, [1, 3, 5, 2]),
        (5, (2, 4), 3, [1, 3, 5, 2, 4, 6]),
        (7, (6,), 1, [1, 2, 3, 4, 5, 7, 6]),
    ],
)
def test_added_safeguards_take_the_lowest_free_numbers(safeguards, broken, deck, numbers):
    table = fortifier(safeguards, deck, broken)

    table.play("Tsunami")

    assert [card.safeguard_number for card in table.match.zones[ME][Zone.SAFEGUARDS]] == numbers


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_added_safeguard_is_hidden_but_both_players_can_follow_its_place(player):
    table = fortifier(5, 1)
    before = view_for(table.match, player)
    in_deck = table.find(ME, "Flux", "deck").uid

    events = [event.seen_by(player) for event in table.play("Tsunami")]

    [added] = [e for e in events if isinstance(e, CardMoved) and e.destination is Zone.SAFEGUARDS]
    assert (added.uid, added.card, added.safeguard_number) == (None, None, 6)
    assert added.new_uid not in (None, in_deck)
    shown = before
    for event in events:
        shown = apply_event(shown, event)
    after = view_for(table.match, player)
    assert replace(shown, actions=after.actions) == after
    expected = "You add a card to your safeguards." if player == ME else "Your opponent adds a card to their safeguards."
    assert describe_event(added, before, {}) == expected


def test_sixth_safeguard_has_to_be_broken_before_the_player_can_be_attacked():
    table = fortifier(5, 1)
    table.play("Tsunami")
    table.match.next_phase(ME)
    table.match.end_turn(ME)
    attackers = [table._instance(OPPONENT, Zone.BATTLE, "Orkallion", None) for _ in range(7)]
    table.match.zones[OPPONENT][Zone.BATTLE] += attackers
    table.match.next_phase(OPPONENT)
    table.match.next_phase(OPPONENT)

    for number, attacker in zip((1, 2, 3, 4, 5, 6), attackers):
        with pytest.raises(IllegalMove):
            table.match.attack_player(OPPONENT, attacker.uid)
        table.match.attack_safeguards(OPPONENT, attacker.uid, table.safeguards(number, player=ME))
        table.choose()
    table.match.attack_player(OPPONENT, attackers[6].uid)

    assert table.match.result.winner == OPPONENT


# single cards


def test_baraq_destroys_before_the_opponent_can_block():
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Hulor", "Rockoz"]})

    table.attack_safeguards("Baraq", 1)
    assert (table.match.decision.player, table.option_names()) == (ME, ["Hulor"])
    table.choose(table.theirs("Hulor"))

    assert (table.match.decision.kind, table.option_names()) == (DecisionKind.BLOCK, ["Rockoz"])


def test_attack_ends_when_its_target_is_destroyed_by_the_attackers_effect():
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": [engaged("Volta"), "Rockoz"]})

    table.attack_creature("Baraq", "Volta")
    table.choose(table.theirs("Volta"))

    assert table.match.decision is None
    assert table.find(ME, "Baraq").engaged
    assert table.names(OPPONENT, "battle") == ["Rockoz"]


def test_cataclysm_resolves_its_effects_in_order():
    table = Table(
        mine={"hand": ["Cataclysm"]},
        theirs={"battle": ["Zrul", "Flux"], "mana": [engaged("June"), "Tsunami"]},
    )

    table.play("Cataclysm")
    assert table.option_names() == ["Flux", "Zrul"]
    table.choose(table.theirs("Flux"))
    assert table.option_names() == ["June"]  # a spell in the mana zone is not a creature
    table.choose(table.theirs("June"))
    assert table.option_names() == ["Zrul"]
    table.choose(table.theirs("Zrul"))

    assert table.names(OPPONENT, "hand") == ["Flux", "June"]
    assert not table.find(OPPONENT, "June").engaged
    assert table.names(OPPONENT, "graveyard") == ["Zrul"]
    assert table.names(OPPONENT, "mana") == ["Tsunami"]


def test_cataclysm_skips_only_the_effects_without_a_valid_card():
    table = Table(mine={"hand": ["Cataclysm"]}, theirs={"battle": ["Zrul"], "mana": ["Tsunami"]})

    table.play("Cataclysm")
    table.choose(table.theirs("Zrul"))

    assert table.match.decision is None
    assert table.names(OPPONENT, "hand") == ["Zrul"]


def test_cyclonius_can_return_any_mana_card():
    table = Table(mine={"hand": ["Cyclonius"]}, theirs={"mana": ["June", "Tsunami"]})

    table.play("Cyclonius")
    assert table.option_names() == ["June", "Tsunami"]
    table.choose(table.theirs("Tsunami"))

    assert table.names(OPPONENT, "hand") == ["Tsunami"]


def test_volta_destroys_small_creatures_on_both_sides_except_itself():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Volta", "Volta", "Jollish", "Cyclonius"]},
        {"battle": ["Qroax", "Cyclonius", "Araneidae"]},
    )

    table.attack_safeguards("Volta", 1)

    assert table.names(ME, "battle") == ["Volta", "Cyclonius"]
    assert table.names(OPPONENT, "battle") == ["Cyclonius"]
    assert sorted(table.names(ME, "graveyard")) == ["Jollish", "Volta"]
    assert sorted(table.names(OPPONENT, "graveyard")) == ["Araneidae", "Qroax"]
    assert table.match.decision.kind is DecisionKind.REVEAL_SAFEGUARD


def test_volta_removing_its_own_target_ends_the_attack():
    table = Table(Phase.ATTACK, {"battle": ["Volta"]}, {"battle": [engaged("Ejzif"), "Rockoz"]})

    table.attack_creature("Volta", "Ejzif")

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Volta"]
    assert table.names(OPPONENT, "battle") == ["Rockoz"]


def test_decadence_of_life_played_from_hand():
    table = board("Decadence of Life", theirs=[engaged("Rockoz")])

    table.play("Decadence of Life")
    table.choose(table.theirs("Rockoz"))

    assert table.names(OPPONENT, "mana") == ["Rockoz"]
    assert not table.find(OPPONENT, "Rockoz").engaged


def test_murriephan_returns_a_mana_card_even_one_used_to_pay_for_it():
    table = board("Murriephan, The Puny", mana=["Terrane", "Tsunami"])

    table.play("Murriephan, The Puny")
    assert table.option_names() == ["Terrane", "Tsunami"]
    table.choose(table.mine("Tsunami"))

    assert (table.names(ME, "mana"), table.names(ME, "hand")) == (["Terrane"], ["Tsunami"])
    assert not table.find(ME, "Tsunami").engaged


def test_terrane_sends_destroyed_creatures_of_both_players_to_mana():
    table = Table(
        mine={"hand": ["Terrane", "June"], "battle": ["Zrul"], "mana": ["June"] * 5 + ["Terrane"] * 5},
        theirs={"battle": ["Volta", "Rockoz"]},
    )
    table.play("Terrane")

    table.play("June")

    assert table.names(ME, "battle") == ["June"]
    assert table.names(ME, "mana")[10:] == ["Zrul", "Terrane"]
    assert table.names(OPPONENT, "mana") == ["Volta"]
    assert table.names(ME, "graveyard") == table.names(OPPONENT, "graveyard") == []


def test_terrane_does_not_affect_creatures_that_arrive_later():
    table = Table(mine={"hand": ["Terrane", "Jollish"]}, theirs={"battle": []})
    table.play("Terrane")
    table.play("Jollish")

    assert table.find(ME, "Terrane", "battle").mana_on_destroy
    assert not table.find(ME, "Jollish").mana_on_destroy


def test_creature_loses_terranes_ability_when_it_leaves_the_battle_zone():
    table = Table(mine={"hand": ["Terrane", "Tsunami"]}, theirs={"battle": ["Flux"]})
    table.play("Terrane")
    assert table.find(OPPONENT, "Flux").mana_on_destroy

    table.play("Tsunami")

    assert not table.find(OPPONENT, "Flux", "hand").mana_on_destroy


def test_terrane_works_in_battles():
    table = Table(mine={"hand": ["Terrane"], "battle": ["Orkallion"]}, theirs={"battle": [engaged("Zrul")]})
    table.play("Terrane")
    table.match.next_phase(ME)

    table.attack_creature("Orkallion", "Zrul")

    assert "Orkallion" in table.names(ME, "mana")
    assert table.names(OPPONENT, "mana") == ["Zrul"]


def test_black_plague_destroys_a_creature_of_any_power_but_not_a_spell():
    table = board("Black Plague", theirs=["Eliondrox", "Decadence of Life"])

    table.play("Black Plague")
    assert table.option_names() == ["Eliondrox"]
    table.choose(table.theirs("Eliondrox"))

    assert table.names(OPPONENT, "graveyard") == ["Eliondrox"]


def revive(creature, mine=(), theirs=None, **my_zones):
    """Plays Ejzif and brings the creature back. Returns the table, with the effect of the creature still going on."""
    graveyard = [creature, *my_zones.pop("graveyard", [])]
    table = Table(mine={"hand": ["Ejzif"], "battle": list(mine), "graveyard": graveyard} | my_zones, theirs=theirs)
    table.play("Ejzif")
    table.choose(table.mine(creature, "graveyard"))
    return table


def test_ejzif_puts_a_creature_but_never_a_spell_into_the_battle_zone():
    table = board("Ejzif", graveyard=["Tsunami", "Zrul", "Flux"])

    table.play("Ejzif")
    assert table.option_names() == ["Flux", "Zrul"]
    table.choose(table.mine("Flux"))

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Ejzif", "Flux"]
    assert table.names(ME, "graveyard") == ["Tsunami", "Zrul"]
    assert table.find(ME, "Flux", "battle").summoning_sick


def test_ejzif_brings_back_murriephan_which_returns_a_mana_card():
    table = revive("Murriephan, The Puny", mana=["Ejzif", "Terrane", "Tsunami"])

    assert (table.match.decision.player, table.option_names()) == (ME, ["Ejzif", "Terrane", "Tsunami"])
    assert table.match.decision.source == table.mine("Murriephan, The Puny", "battle")
    table.choose(table.mine("Tsunami", "mana"))

    assert table.match.decision is None
    assert table.names(ME, "hand") == ["Tsunami"]
    assert table.names(ME, "mana") == ["Ejzif", "Terrane"]
    assert table.names(ME, "battle") == ["Ejzif", "Murriephan, The Puny"]


def test_ejzif_brings_back_baraq_which_destroys_a_creature():
    table = revive("Baraq", theirs={"battle": ["Zrul", "Volta", "Flux"]})

    assert table.option_names() == ["Volta", "Zrul"]
    table.choose(table.theirs("Zrul"))

    assert table.names(OPPONENT, "graveyard") == ["Zrul"]


def test_ejzif_brings_back_cyclonius_which_returns_an_opposing_mana_card():
    table = revive("Cyclonius", theirs={"mana": ["June", "Tsunami"]})

    assert table.option_names() == ["June", "Tsunami"]
    table.choose(table.theirs("June"))

    assert table.names(OPPONENT, "hand") == ["June"]


def test_ejzif_brings_back_terrane_which_protects_every_creature():
    table = revive("Terrane", mine=["Zrul"], theirs={"battle": ["Volta"]})

    assert all(table.find(ME, name, "battle").mana_on_destroy for name in ("Zrul", "Ejzif", "Terrane"))
    assert table.find(OPPONENT, "Volta").mana_on_destroy


def test_ejzif_brings_back_another_ejzif_which_brings_back_a_third_creature():
    table = revive("Ejzif", graveyard=["Murriephan, The Puny", "Tsunami"], mana=["Ejzif", "Terrane", "June"])

    assert table.option_names() == ["Murriephan, The Puny"]
    table.choose(table.mine("Murriephan, The Puny"))
    assert table.option_names() == ["Ejzif", "June", "Terrane"]
    table.choose(table.mine("June", "mana"))

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Ejzif", "Ejzif", "Murriephan, The Puny"]
    assert table.names(ME, "hand") == ["June"]


def test_ejzif_brings_back_lydia_which_returns_two_creatures():
    table = revive("Lydia Von Stein", graveyard=["Flux", "Tsunami", "Baraq"])

    assert table.option_names() == ["Baraq", "Flux"]
    table.choose(table.mine("Flux"), table.mine("Baraq"))

    assert table.names(ME, "hand") == ["Flux", "Baraq"]


@pytest.mark.parametrize("creature", ["Gulgurd", "June"])
def test_ejzif_is_destroyed_by_the_creature_it_brings_back(creature):
    table = revive(creature, mine=["Flux"], theirs={"battle": ["Volta", "Rockoz"]})

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Flux", creature]
    assert table.names(ME, "graveyard") == ["Ejzif"]
    assert table.names(OPPONENT, "battle") == ["Rockoz"]


def test_ejzif_brings_back_glynrid_which_can_return_ejzif_and_draws():
    table = revive("Glynrid", deck=["Baraq", "Hulor"])

    assert table.option_names() == ["Ejzif", "Glynrid"]
    table.choose(table.mine("Ejzif", "battle"))

    assert table.names(ME, "battle") == ["Glynrid"]
    assert table.names(ME, "hand") == ["Ejzif", "Baraq"]


def test_ejzif_brings_back_jollish_which_draws():
    table = revive("Jollish", deck=["Baraq", "Hulor"])

    assert table.names(ME, "hand") == ["Baraq"]


def test_ejzif_brings_back_zrul_which_can_attack_at_once():
    table = revive("Zrul")
    table.match.next_phase(ME)

    assert [attack.attacker for attack in table.match.actions(ME).attacks] == [table.mine("Zrul", "battle")]
    table.attack_safeguards("Zrul", 1)


def test_lydia_returns_two_creatures():
    table = board("Lydia Von Stein", graveyard=["Flux", "Tsunami", "Zrul", "June"])
    table.play("Lydia Von Stein")
    flux, zrul = table.mine("Flux"), table.mine("Zrul", "graveyard")

    for wrong in ([flux], [flux, flux], [flux, table.mine("Tsunami")]):
        with pytest.raises(IllegalMove):
            table.choose(*wrong)
    table.choose(flux, zrul)

    assert table.names(ME, "hand") == ["Flux", "Zrul"]
    assert table.names(ME, "graveyard") == ["Tsunami", "June"]


def test_lydia_returns_the_only_creature():
    table = board("Lydia Von Stein", graveyard=["Flux", "Tsunami"])

    table.play("Lydia Von Stein")
    table.choose(table.mine("Flux"))

    assert table.names(ME, "hand") == ["Flux"]


def test_elemental_burn_power_limit_is_inclusive():
    table = board("Elemental Burn", theirs=["Rockoz", "Jugguro, The Protector"])

    table.play("Elemental Burn")

    assert table.option_names() == ["Rockoz"]  # 6000 and 7000


def test_gulgurd_and_june_destroy_other_creatures_up_to_3000():
    for name in ("Gulgurd", "June"):
        table = board(name, mine=["Zrul", "Flux", "Cataclysm"], theirs=["June", "Baraq", "Decadence of Life"])

        table.play(name)

        assert table.names(ME, "battle") == ["Flux", "Cataclysm", name]
        assert table.names(OPPONENT, "battle") == ["Baraq", "Decadence of Life"]


def test_glynrid_returns_a_creature_but_never_a_spell_and_then_draws():
    table = board("Glynrid", mine=["Tsunami", "Flux"], deck=["Baraq", "Hulor"])

    table.play("Glynrid")
    assert table.option_names() == ["Flux", "Glynrid"]
    assert len(table.names(ME, "hand")) == 0
    table.choose(table.mine("Flux"))

    assert table.names(ME, "hand") == ["Flux", "Baraq"]
    assert table.names(ME, "battle") == ["Tsunami", "Glynrid"]


def test_glynrid_alone_returns_itself_and_still_draws():
    table = board("Glynrid", deck=["Baraq"])

    table.play("Glynrid")
    table.choose(table.mine("Glynrid"))

    assert table.names(ME, "hand") == ["Glynrid", "Baraq"]


def test_jollish_draws_one_card():
    table = board("Jollish", deck=["Baraq", "Flux"])

    table.play("Jollish")

    assert (table.names(ME, "hand"), table.names(ME, "deck")) == (["Baraq"], ["Flux"])


@pytest.mark.parametrize("card", ["Jollish", "Glynrid"])
def test_card_effect_does_not_draw_from_an_empty_deck(card):
    table = board(card, deck=[])

    table.play(card)
    if table.match.decision:
        table.choose(table.mine(card))

    assert table.names(ME, "hand") == ([] if card == "Jollish" else [card])
    assert table.match.result is None
    table.match.next_phase(ME)


def test_tsunami_returns_every_opposing_creature_but_no_spells():
    table = board("Tsunami", mine=["Flux"], theirs=[engaged("Zrul"), "Decadence of Life", "Rockoz"])

    table.play("Tsunami")

    assert table.names(OPPONENT, "hand") == ["Zrul", "Rockoz"]
    assert table.names(OPPONENT, "battle") == ["Decadence of Life"]
    assert table.names(ME, "battle") == ["Flux"]
    assert table.names(ME, "graveyard") == ["Tsunami"]
    assert not any(card.engaged for card in table.match.zones[OPPONENT][Zone.HAND])


# destroyed together, and what happens then

DRAW_WHEN_DESTROYED = card("Grave Imp", power=1000, effects=[{"trigger": "destroyed", "action": "draw", "count": 1}])
DESTROY_WHEN_DESTROYED = card(
    "Spite Imp", power=1000,
    effects=[{"trigger": "destroyed", "action": "destroy", "count": 1, "side": "opponent", "zone": "battle", "card_type": "creature"}],
)
CIRCUIT_IMP = card("Circuit Imp", power=1000, abilities=["circuit"], effects=[{"trigger": "destroyed", "action": "draw", "count": 1}])


def moves(events, source, destination):
    return [event for event in events if isinstance(event, CardMoved) and (event.source, event.destination) == (source, destination)]


def test_creatures_destroyed_together_all_leave_before_any_of_their_triggers():
    table = board("June", mine=[DRAW_WHEN_DESTROYED, DRAW_WHEN_DESTROYED], theirs=[DRAW_WHEN_DESTROYED])

    events = table.play("June")

    left = [index for index, event in enumerate(events) if event in moves(events, "battle", "graveyard")]
    drawn = [index for index, event in enumerate(events) if event in moves(events, "deck", "hand")]
    assert len(left) == 3 and len(drawn) == 3
    assert max(left) < min(drawn)


def test_triggers_of_cards_destroyed_together_resolve_for_the_active_player_first_and_from_left_to_right():
    table = board("June", mine=[DESTROY_WHEN_DESTROYED, DRAW_WHEN_DESTROYED], theirs=[DRAW_WHEN_DESTROYED, "Baraq"])

    events = table.play("June")

    # the left one's choice comes first, so neither draw has happened yet
    assert table.match.decision.source == table.mine("Spite Imp", "graveyard")
    assert moves(events, "deck", "hand") == []
    events = table.choose(table.theirs("Baraq"))
    assert [event.owner for event in moves(events, "deck", "hand")] == [ME, OPPONENT]


def test_trigger_of_a_circuit_creature_checks_circuit_just_before_it_leaves():
    together = board("June", mine=[CIRCUIT_IMP, CIRCUIT_IMP])
    alone = board("June", mine=[CIRCUIT_IMP])

    assert len(moves(together.play("June"), "deck", "hand")) == 2
    assert moves(alone.play("June"), "deck", "hand") == []


def test_creature_that_goes_to_mana_instead_of_the_graveyard_still_counts_as_destroyed():
    table = board("Gulgurd", mine=[(DRAW_WHEN_DESTROYED, {"mana_on_destroy": True})])

    events = table.play("Gulgurd")

    assert "Grave Imp" in table.names(ME, "mana")
    assert len(moves(events, "deck", "hand")) == 1


def test_spell_goes_to_the_graveyard_as_soon_as_it_has_resolved():
    table = board("Black Plague", theirs=["Zrul"])
    table.play("Black Plague")

    table.choose(table.theirs("Zrul"))

    assert table.names(ME, "battle") == []
    assert table.names(ME, "graveyard") == ["Black Plague"]


def test_spell_without_a_target_still_goes_to_the_graveyard():
    table = board("Tsunami")

    table.play("Tsunami")

    assert table.names(ME, "graveyard") == ["Tsunami"]


# engaging and readying

ENGAGE_ONE = card("Snarer", power=1000, effects=[{"trigger": "play", "action": "engage", "count": 1, "side": "opponent", "zone": "battle", "card_type": "creature"}])
READY_ONE = card("Waker", power=1000, effects=[{"trigger": "play", "action": "ready", "count": 1, "side": "own", "zone": "battle", "card_type": "creature"}])
ENGAGE_ALL_SMALL = card(
    "Gust", power=None, cost=2,
    effects=[{"trigger": "play", "action": "engage", "count": "all", "side": "opponent", "zone": "battle", "card_type": "creature", "max_power": 2500}],
)


def test_only_ready_creatures_can_be_engaged():
    table = board(ENGAGE_ONE, theirs=["Zrul", engaged("Flux")])
    table.play("Snarer")

    assert table.option_names() == ["Zrul"]
    table.choose(table.theirs("Zrul"))
    assert table.find(OPPONENT, "Zrul").engaged


def test_only_engaged_creatures_can_be_readied():
    table = board(READY_ONE, mine=[engaged("Zrul"), "Flux"])
    table.play("Waker")

    assert table.option_names() == ["Zrul"]
    table.choose(table.mine("Zrul"))
    assert not table.find(ME, "Zrul").engaged


def test_engaging_every_creature_up_to_a_power_needs_no_choice():
    table = board(ENGAGE_ALL_SMALL, theirs=["Cyclonius", "Zrul", "Volta"])

    table.play("Gust")

    assert [instance.engaged for instance in table.match.zones[OPPONENT][Zone.BATTLE]] == [True, False, True]


# conditions

FIZZLE = card("Fizzle", power=None, cost=1, effects=[{"trigger": "play", "action": "draw", "count": 1}])


def drawing_attacker(name, **condition):
    return card(name, power=2500, effects=[{"trigger": "attack", "action": "draw", "count": 1} | condition])


def draws_when_attacking(table, name):
    before = len(table.names(ME, "hand"))
    table.attack_safeguards(name, 1)
    if table.match.decision:
        table.choose()
    return len(table.names(ME, "hand")) - before


@pytest.mark.parametrize(("mana", "drawn"), [(5, 0), (6, 1)])
def test_condition_on_the_number_of_mana(mana, drawn):
    table = Table(Phase.ATTACK, {"battle": [drawing_attacker("Crusher", condition="mana", minimum_mana=6)], "mana": ["Zrul"] * mana})

    assert draws_when_attacking(table, "Crusher") == drawn


@pytest.mark.parametrize(("spell", "drawn"), [(False, 0), (True, 1)])
def test_condition_on_a_spell_played_this_turn(spell, drawn):
    table = Table(mine={"battle": [drawing_attacker("Weaver", condition="spell_played")], "hand": [FIZZLE]})
    if spell:
        table.play("Fizzle")
    table.match.next_phase(ME)

    assert draws_when_attacking(table, "Weaver") == drawn


def test_spell_played_in_an_earlier_turn_doesnt_count():
    table = Table(mine={"battle": [drawing_attacker("Weaver", condition="spell_played")], "hand": [FIZZLE]})
    table.play("Fizzle")
    table.match.next_phase(ME)
    table.match.end_turn(ME)
    table.match.next_phase(OPPONENT)
    table.match.next_phase(OPPONENT)
    table.match.end_turn(OPPONENT)
    table.match.next_phase(ME)
    table.match.next_phase(ME)

    assert draws_when_attacking(table, "Weaver") == 0


@pytest.mark.parametrize(("enemy", "drawn"), [("Zrul", 0), (engaged("Zrul"), 1)])
def test_condition_on_an_engaged_enemy(enemy, drawn):
    table = Table(Phase.ATTACK, {"battle": [drawing_attacker("Swarm", condition="enemy_engaged")]}, {"battle": [enemy]})

    assert draws_when_attacking(table, "Swarm") == drawn


# what can be chosen

def test_creature_with_lower_power_than_the_source():
    vane = card("Vane", power=5000, effects=[{"trigger": "play", "action": "ready", "count": 1, "side": "own", "zone": "battle", "card_type": "creature", "lower_power": True}])
    table = board(vane, mine=[engaged("Zrul"), engaged("Jugguro, The Protector"), engaged(card("Twin", power=5000))])

    table.play("Vane")

    assert table.option_names() == ["Zrul"]


def test_creature_with_a_cost_up_to_a_limit():
    reviver = card("Reviver", power=500, effects=[{"trigger": "play", "action": "move", "count": 1, "side": "own", "zone": "graveyard", "destination": "battle", "card_type": "creature", "max_cost": 3}])
    table = board(reviver, graveyard=["Zrul", "Ejzif", "Glynrid", "Tsunami"])

    table.play("Reviver")

    assert table.option_names() == ["Ejzif", "Zrul"]


def test_engaged_creature_only():
    stalker = card("Stalker", power=2500, effects=[{"trigger": "play", "action": "destroy", "count": 1, "side": "opponent", "zone": "battle", "card_type": "creature", "state": "engaged"}])
    table = board(stalker, theirs=["Zrul", engaged("Flux")])

    table.play("Stalker")

    assert table.option_names() == ["Flux"]


def test_up_to_lets_the_player_choose_fewer_or_none():
    gatherer = card("Gatherer", power=2000, effects=[{"trigger": "play", "action": "move", "count": 2, "side": "own", "zone": "graveyard", "destination": "hand", "card_type": "creature", "up_to": True}])
    table = board(gatherer, graveyard=["Zrul", "Flux", "Hulor"])
    table.play("Gatherer")

    assert (table.match.decision.minimum, table.match.decision.maximum) == (0, 2)
    table.choose()
    assert table.names(ME, "graveyard") == ["Zrul", "Flux", "Hulor"]


# the deck

def top_of_deck(destination, count=1):
    return card("Digger", power=1000, effects=[{"trigger": "play", "action": "move", "count": count, "side": "own", "zone": "deck", "destination": destination}])


def test_top_card_of_the_deck_goes_into_the_mana_zone_ready():
    table = board(top_of_deck("mana"), deck=["Flux", "Zrul"])

    table.play("Digger")

    assert table.names(ME, "deck") == ["Zrul"]
    flux = table.find(ME, "Flux", "mana")
    assert not flux.engaged


def test_top_cards_of_the_deck_go_into_the_graveyard_until_the_deck_is_empty():
    table = board(top_of_deck("graveyard", count=3), deck=["Flux", "Zrul"])

    table.play("Digger")

    assert table.names(ME, "graveyard") == ["Flux", "Zrul"]
    assert table.names(ME, "deck") == []


def test_top_card_of_the_deck_becomes_a_face_down_safeguard_with_the_lowest_free_number():
    table = board(top_of_deck("safeguards"), deck=["Flux"])
    table.match.zones[ME][Zone.SAFEGUARDS].pop(1)

    table.play("Digger")

    added = table.find(ME, "Flux", "safeguards")
    assert added.safeguard_number == 2
    assert view_for(table.match, OPPONENT).opponent.safeguards[-1].card is None


def test_clauses_resolve_in_order_so_a_card_just_put_into_the_graveyard_can_be_returned():
    dredge = card(
        "Dredge", power=None, cost=2,
        effects=[
            {"trigger": "play", "action": "move", "count": 3, "side": "own", "zone": "deck", "destination": "graveyard"},
            {"trigger": "play", "action": "move", "count": 1, "side": "own", "zone": "graveyard", "destination": "hand", "card_type": "creature"},
        ],
    )
    table = board(dredge, deck=["Zrul", "Tsunami", "Hulor", "Flux"])
    table.play("Dredge")

    assert table.option_names() == ["Hulor", "Zrul"]


SEEKER = card("Seeker", element="Water", power=1500, effects=[{"trigger": "play", "action": "search", "count": 1, "side": "own", "zone": "deck", "card_type": "spell"}])


def test_search_offers_the_matching_cards_of_the_deck_and_may_find_nothing():
    table = board(SEEKER, deck=["Zrul", "Tsunami", "Hulor", "Black Plague"])
    table.play("Seeker")

    decision = table.match.decision
    assert (decision.kind, decision.minimum, decision.maximum) == (DecisionKind.SEARCH, 0, 1)
    assert table.option_names() == ["Black Plague", "Tsunami"]
    table.choose()
    assert sorted(table.names(ME, "deck")) == ["Black Plague", "Hulor", "Tsunami", "Zrul"]


def test_found_card_is_revealed_and_the_deck_shuffled_with_new_numbers():
    from clash.rules import Revealed, Shuffled
    table = board(SEEKER, deck=["Zrul", "Tsunami", "Hulor", "Black Plague"])
    table.play("Seeker")
    before = {instance.uid for instance in table.match.zones[ME][Zone.DECK]}

    events = table.choose(table.find(ME, "Tsunami", "deck").uid)

    assert "Tsunami" in table.names(ME, "hand")
    revealed = [event for event in events if isinstance(event, Revealed)]
    assert [(event.owner, event.card) for event in revealed] == [(ME, BY_NAME["Tsunami"].id)]
    assert revealed[0].seen_by(OPPONENT) == revealed[0]
    assert [event.player for event in events if isinstance(event, Shuffled)] == [ME]
    after = {instance.uid for instance in table.match.zones[ME][Zone.DECK]}
    assert len(after) == 3 and not after & before


def test_cards_at_random_are_chosen_by_the_match_and_an_empty_hand_is_skipped():
    discard = card("Whisper", power=None, cost=2, effects=[{"trigger": "play", "action": "move", "count": 1, "side": "opponent", "zone": "hand", "destination": "graveyard", "at_random": True}])
    full = Table(mine={"hand": [discard]}, theirs={"hand": ["Zrul", "Flux", "Hulor"]})
    empty = Table(mine={"hand": [discard]})

    full.play("Whisper")
    empty.play("Whisper")

    assert full.match.decision is None
    assert len(full.names(OPPONENT, "hand")) == 2
    assert len(full.names(OPPONENT, "graveyard")) == 1
    assert empty.names(OPPONENT, "graveyard") == []


# safeguards

def test_safeguard_put_into_the_graveyard_by_an_effect_is_chosen_by_its_controller_and_not_revealed():
    breach = card("Breach", power=None, cost=2, effects=[{"trigger": "play", "action": "move", "count": 1, "side": "opponent", "zone": "safeguards", "destination": "graveyard"}])
    table = Table(mine={"hand": [breach]}, theirs={"safeguards": ["Decadence of Life", "Hulor"]})
    table.play("Breach")

    assert table.match.decision.player == ME
    table.choose(table.find(OPPONENT, "Decadence of Life", "safeguards").uid)
    assert table.match.decision is None
    assert table.names(OPPONENT, "graveyard") == ["Decadence of Life"]


SONAR = card("Sonar", element="Water", power=1500, effects=[{"trigger": "play", "action": "look", "count": 2, "side": "both", "zone": "safeguards"}])


def test_safeguards_of_either_player_can_be_looked_at():
    table = Table(mine={"hand": [SONAR], "safeguards": ["Hulor"]}, theirs={"safeguards": ["Zrul", "Flux"]})
    table.play("Sonar")

    decision = table.match.decision
    assert (decision.kind, decision.minimum, decision.maximum) == (DecisionKind.LOOK, 2, 2)
    assert len(decision.options) == 3


def test_only_the_looker_learns_a_safeguard_and_keeps_knowing_it_while_both_see_which_one():
    from clash.rules import LookedAt
    table = Table(mine={"hand": [SONAR]}, theirs={"safeguards": ["Zrul", "Flux", "Hulor"]})
    table.play("Sonar")
    zrul, flux = (table.find(OPPONENT, name, "safeguards").uid for name in ("Zrul", "Flux"))

    events = table.choose(zrul, flux)

    [looked] = [event for event in events if isinstance(event, LookedAt)]
    assert (looked.player, looked.uids, looked.cards) == (ME, (zrul, flux), (BY_NAME["Zrul"].id, BY_NAME["Flux"].id))
    assert (looked.seen_by(OPPONENT).uids, looked.seen_by(OPPONENT).cards) == ((zrul, flux), ())
    table.match.next_phase(ME)
    table.match.end_turn(ME)
    known = {view.uid: view.card for view in view_for(table.match, ME).opponent.safeguards}
    assert known == {zrul: BY_NAME["Zrul"].id, flux: BY_NAME["Flux"].id, table.find(OPPONENT, "Hulor", "safeguards").uid: None}
    assert all(view.card is None for view in view_for(table.match, OPPONENT).own.safeguards)


# following the new effects on the client


def follow(table, player, play):
    """Plays, then answers each decision with its first options, and checks the events against the views."""
    before = view_for(table.match, player)
    events = list(play())
    while table.match.decision:
        decision = table.match.decision
        events += table.choose(*decision.options[: decision.maximum])
    shown = before
    texts = []
    for event in (event.seen_by(player) for event in events):
        texts.append(describe_event(event, shown, {card.id: card for card in (*BY_NAME.values(), WAKER, SONAR, SEEKER)}))
        shown = apply_event(shown, event)
    after = view_for(table.match, player)
    assert replace(shown, actions=after.actions, decision=after.decision) == after
    return [text for text in texts if text]


WAKER = card("Waker", power=1000, effects=[{"trigger": "play", "action": "ready", "count": 1, "side": "own", "zone": "battle", "card_type": "creature"}])


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_creature_readied_by_an_effect_is_followed_without_losing_summoning_sickness(player):
    table = Table(mine={"hand": [WAKER, "Jollish"], "battle": [engaged("Zrul")]})
    table.play("Jollish")

    follow(table, player, lambda: table.play("Waker"))

    assert not table.find(ME, "Zrul").engaged
    view = view_for(table.match, player)
    side = view.own if player == ME else view.opponent
    # Zrul, then the two creatures summoned this turn
    assert [card.summoning_sick for card in side.battle] == [False, True, True]


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_looked_at_safeguard_is_followed_by_both_players(player):
    table = Table(mine={"hand": [SONAR], "safeguards": []}, theirs={"safeguards": ["Zrul", "Flux"]})

    texts = follow(table, player, lambda: table.play("Sonar"))

    expected = "You look at your opponent's safeguards 1 and 2." if player == ME else "Your opponent looks at your safeguards 1 and 2."
    assert expected in texts


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_search_and_shuffle_are_followed_by_both_players(player):
    table = Table(mine={"hand": [SEEKER], "deck": ["Zrul", "Tsunami"]})

    texts = follow(table, player, lambda: table.play("Seeker"))

    reveal = "You reveal Tsunami." if player == ME else "Your opponent reveals Tsunami."
    shuffle = "You shuffle your deck." if player == ME else "Your opponent shuffles their deck."
    assert reveal in texts and shuffle in texts
