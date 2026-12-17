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
    effects=[{"trigger": "destroyed", "action": "destroy", "count": 1, "side": "opponent", "zone": "battle", "creatures_only": True}],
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
