from dataclasses import replace

import pytest
from table import BY_NAME, ME, OPPONENT, Table, card, engaged

from clash.cards import Action, Condition, Effect, Side, Trigger, Zone
from clash.client.match_events import apply_event, describe_event
from clash.rules import (
    CardDeparted,
    CardMoved,
    DecisionKind,
    DecisionNeeded,
    EffectTargeted,
    IllegalMove,
    Phase,
    effects,
    view_for,
)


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


def test_the_chosen_card_is_named_before_the_effect_acts_on_it():
    table = Table(mine={"hand": ["Cataclysm"]}, theirs={"mana": ["June", "Flux"]})
    played = table.play("Cataclysm")
    spell = next(event.new_uid for event in played if isinstance(event, CardMoved))
    june = table.theirs("June", "mana")

    events = table.choose(june)

    kinds = [type(event) for event in events]
    assert events[0] == EffectTargeted(spell, Zone.MANA, (june,), (OPPONENT,))
    assert kinds.index(EffectTargeted) < kinds.index(CardMoved)


def test_nothing_is_named_when_there_is_nothing_to_choose():
    table = board("Cataclysm")

    events = table.play("Cataclysm")

    assert not any(isinstance(event, EffectTargeted) for event in events)


def test_cards_that_an_effect_acts_on_without_choosing_them_are_not_named():
    table = Table(mine={"hand": ["Tsunami"]}, theirs={"battle": ["Zrul", "Flux"]})

    events = table.play("Tsunami")

    assert not any(isinstance(event, EffectTargeted) for event in events)


@pytest.mark.parametrize(
    ("zone", "owner", "seen_by", "followed"),
    [
        (Zone.BATTLE, OPPONENT, ME, True),
        (Zone.GRAVEYARD, ME, OPPONENT, True),
        (Zone.SAFEGUARDS, OPPONENT, ME, True),
        (Zone.HAND, ME, ME, True),
        (Zone.HAND, ME, OPPONENT, False),
        (Zone.DECK, ME, ME, False),
    ],
)
def test_a_player_is_only_told_of_targets_that_they_can_follow(zone, owner, seen_by, followed):
    event = EffectTargeted(7, zone, (11,), (owner,))

    assert event.seen_by(seen_by).uids == ((11,) if followed else ())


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
    assert replace(shown, actions=after.actions, states=after.states) == after
    own, theirs = "You add a card to your safeguards.", "Your opponent adds a card to their safeguards."
    expected = own if player == ME else theirs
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
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Hulor", "Jugguro, The Protector"]})

    table.attack_safeguards("Baraq", 1)
    assert (table.match.decision.player, table.option_names()) == (ME, ["Hulor"])
    table.choose(table.theirs("Hulor"))

    assert (table.match.decision.kind, table.option_names()) == (DecisionKind.BLOCK, ["Jugguro, The Protector"])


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
    assert table.option_names() == ["June", "Tsunami"]  # any card of the mana zone
    table.choose(table.theirs("June"))
    assert table.option_names() == ["Zrul"]
    table.choose(table.theirs("Zrul"))

    assert table.names(OPPONENT, "hand") == ["Flux", "June"]
    assert not table.find(OPPONENT, "June").engaged
    assert table.names(OPPONENT, "graveyard") == ["Zrul"]
    assert table.names(OPPONENT, "mana") == ["Tsunami"]


def test_cataclysm_skips_only_the_effects_without_a_valid_card():
    table = Table(mine={"hand": ["Cataclysm"]}, theirs={"battle": ["Zrul"], "mana": []})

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


def test_volta_engages_enemy_creatures_up_to_2500_when_it_attacks():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Volta", "Jollish"]},
        {"battle": ["Qroax", "Cyclonius", "Zrul", "Araneidae"]},
    )

    table.attack_safeguards("Volta", 1)

    assert [card.engaged for card in table.match.zones[OPPONENT][Zone.BATTLE]] == [True, True, False, True]
    assert not table.find(ME, "Jollish").engaged
    assert table.match.decision.kind is DecisionKind.REVEAL_SAFEGUARD


def test_creature_engaged_by_volta_can_then_be_attacked():
    table = Table(Phase.ATTACK, {"battle": ["Volta", "Zrul"]}, {"battle": ["Cyclonius"]})
    table.attack_safeguards("Volta", 1)
    table.choose()

    table.attack_creature("Zrul", "Cyclonius")

    assert table.names(OPPONENT, "graveyard") == ["Cyclonius"]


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


def test_terrane_sends_only_its_owners_destroyed_creatures_to_mana():
    table = Table(
        mine={"hand": ["Terrane", "Gulgurd"], "battle": ["Zrul"], "mana": ["Zrul"] * 6 + ["Terrane"] * 5},
        theirs={"battle": ["Volta", "Rockoz"]},
    )
    table.play("Terrane")

    table.play("Gulgurd")

    assert table.names(ME, "battle") == ["Gulgurd"]
    assert table.names(ME, "mana")[11:] == ["Zrul", "Terrane"]
    assert table.names(ME, "graveyard") == []
    assert table.names(OPPONENT, "graveyard") == ["Volta"]
    assert not table.find(OPPONENT, "Rockoz").mana_on_destroy


def test_terrane_does_not_affect_creatures_that_arrive_later():
    table = Table(mine={"hand": ["Terrane", "Jollish"]}, theirs={"battle": []})
    table.play("Terrane")
    table.play("Jollish")

    assert table.find(ME, "Terrane", "battle").mana_on_destroy
    assert not table.find(ME, "Jollish").mana_on_destroy


def test_creature_loses_terranes_ability_when_it_leaves_the_battle_zone():
    table = Table(mine={"hand": ["Terrane", "Glynrid"], "battle": ["Flux"], "mana": ["Terrane"] * 5 + ["June"] * 4})
    table.play("Terrane")
    assert table.find(ME, "Flux").mana_on_destroy

    table.play("Glynrid")
    table.choose(table.mine("Flux"))

    assert not table.find(ME, "Flux", "hand").mana_on_destroy


def test_terrane_works_in_battles():
    table = Table(mine={"hand": ["Terrane"], "battle": ["Orkallion"]}, theirs={"battle": [engaged("Zrul")]})
    table.play("Terrane")
    table.match.next_phase(ME)

    table.attack_creature("Orkallion", "Zrul")

    assert "Orkallion" in table.names(ME, "mana")
    assert table.names(OPPONENT, "graveyard") == ["Zrul"]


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


def test_ejzif_brings_back_only_creatures_that_cost_3_or_less():
    table = board("Ejzif", graveyard=["Baraq", "Terrane", "Lydia Von Stein", "Glynrid", "Zrul", "Flux", "Ejzif"])

    table.play("Ejzif")

    assert table.option_names() == ["Ejzif", "Flux", "Zrul"]


def test_ejzif_brings_back_cyclonius_which_returns_an_opposing_mana_card():
    table = revive("Cyclonius", theirs={"mana": ["June", "Tsunami"]})

    assert table.option_names() == ["June", "Tsunami"]
    table.choose(table.theirs("June"))

    assert table.names(OPPONENT, "hand") == ["June"]


def test_ejzif_brings_back_another_ejzif_which_brings_back_a_third_creature():
    table = revive("Ejzif", graveyard=["Murriephan, The Puny", "Tsunami"], mana=["Ejzif", "Terrane", "June"])

    assert table.option_names() == ["Murriephan, The Puny"]
    table.choose(table.mine("Murriephan, The Puny"))
    assert table.option_names() == ["Ejzif", "June", "Terrane"]
    table.choose(table.mine("June", "mana"))

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Ejzif", "Ejzif", "Murriephan, The Puny"]
    assert table.names(ME, "hand") == ["June"]


def test_ejzif_brings_back_jollish_which_draws():
    table = revive("Jollish", deck=["Baraq", "Hulor"])

    assert table.names(ME, "hand") == ["Baraq"]


def test_ejzif_brings_back_zrul_which_can_attack_at_once():
    table = revive("Zrul")
    table.match.next_phase(ME)

    assert [attack.attacker for attack in table.match.actions(ME).attacks] == [table.mine("Zrul", "battle")]
    table.attack_safeguards("Zrul", 1)


def test_lydia_has_to_return_two_creatures_when_there_are_as_many():
    table = board("Lydia Von Stein", graveyard=["Flux", "Tsunami", "Zrul", "June"])
    table.play("Lydia Von Stein")
    flux, zrul = table.mine("Flux"), table.mine("Zrul", "graveyard")

    assert (table.match.decision.minimum, table.match.decision.maximum) == (2, 2)
    for wrong in ([], [flux], [flux, flux], [flux, table.mine("Tsunami")], [flux, zrul, table.mine("June")]):
        with pytest.raises(IllegalMove):
            table.choose(*wrong)
    table.choose(flux, zrul)

    assert table.names(ME, "hand") == ["Flux", "Zrul"]
    assert table.names(ME, "graveyard") == ["Tsunami", "June"]


def test_lydia_returns_the_only_creature():
    table = board("Lydia Von Stein", graveyard=["Flux", "Tsunami"])

    table.play("Lydia Von Stein")
    assert (table.match.decision.minimum, table.match.decision.maximum) == (1, 1)
    with pytest.raises(IllegalMove):
        table.choose()
    table.choose(table.mine("Flux"))

    assert table.names(ME, "hand") == ["Flux"]


@pytest.mark.parametrize("graveyard", [[], ["Tsunami"]], ids=["empty", "only a spell"])
def test_lydia_asks_for_nothing_without_a_creature_to_return(graveyard):
    table = board("Lydia Von Stein", graveyard=graveyard)

    table.play("Lydia Von Stein")

    assert table.match.decision is None
    assert table.match.actions(ME).next_phase


def test_elemental_burn_power_limit_is_inclusive():
    table = board("Elemental Burn", theirs=[card("Pillar", power=5000), card("Tower", power=5500)])

    table.play("Elemental Burn")

    assert table.option_names() == ["Pillar"]


def test_gulgurd_destroys_other_creatures_up_to_3000():
    table = board("Gulgurd", mine=["Zrul", "Flux", "Cataclysm"], theirs=["June", "Baraq", "Decadence of Life"])

    table.play("Gulgurd")

    assert table.names(ME, "battle") == ["Flux", "Cataclysm", "Gulgurd"]
    assert table.names(OPPONENT, "battle") == ["Baraq", "Decadence of Life"]
    assert (table.names(ME, "graveyard"), table.names(OPPONENT, "graveyard")) == (["Zrul"], ["June"])


def test_june_returns_other_creatures_up_to_3000_to_their_owners_hands():
    table = board("June", mine=["Zrul", "Flux", "Cataclysm"], theirs=["June", "Baraq", "Decadence of Life"])

    table.play("June")

    assert table.names(ME, "battle") == ["Flux", "Cataclysm", "June"]
    assert table.names(OPPONENT, "battle") == ["Baraq", "Decadence of Life"]
    assert (table.names(ME, "hand"), table.names(OPPONENT, "hand")) == (["Zrul"], ["June"])
    assert table.names(ME, "graveyard") == table.names(OPPONENT, "graveyard") == []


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
DESTROY_AS_EFFECT = [
    {
        "trigger": "destroyed",
        "action": "destroy",
        "count": 1,
        "side": "opponent",
        "zone": "battle",
        "card_type": "creature",
    }
]
DESTROY_WHEN_DESTROYED = card("Spite Imp", power=1000, effects=DESTROY_AS_EFFECT)
CIRCUIT_IMP = card(
    "Circuit Imp", power=1000, abilities=["circuit"], effects=[{"trigger": "destroyed", "action": "draw", "count": 1}]
)


def moves(events, source, destination):
    return [
        event
        for event in events
        if isinstance(event, CardMoved) and (event.source, event.destination) == (source, destination)
    ]


def test_creatures_destroyed_together_all_leave_before_any_of_their_triggers():
    table = board("Gulgurd", mine=[DRAW_WHEN_DESTROYED, DRAW_WHEN_DESTROYED], theirs=[DRAW_WHEN_DESTROYED])

    events = table.play("Gulgurd")

    left = [index for index, event in enumerate(events) if event in moves(events, "battle", "graveyard")]
    drawn = [index for index, event in enumerate(events) if event in moves(events, "deck", "hand")]
    assert len(left) == 3 and len(drawn) == 3
    assert max(left) < min(drawn)


def test_triggers_of_cards_destroyed_together_resolve_for_the_active_player_first_and_from_left_to_right():
    table = board("Gulgurd", mine=[DESTROY_WHEN_DESTROYED, DRAW_WHEN_DESTROYED], theirs=[DRAW_WHEN_DESTROYED, "Baraq"])

    events = table.play("Gulgurd")

    # the left one's choice comes first, so neither draw has happened yet
    assert table.match.decision.source == table.mine("Spite Imp", "graveyard")
    assert moves(events, "deck", "hand") == []
    events = table.choose(table.theirs("Baraq"))
    assert [event.owner for event in moves(events, "deck", "hand")] == [ME, OPPONENT]


def test_trigger_of_a_circuit_creature_checks_circuit_just_before_it_leaves():
    together = board("Gulgurd", mine=[CIRCUIT_IMP, CIRCUIT_IMP])
    alone = board("Gulgurd", mine=[CIRCUIT_IMP])

    assert len(moves(together.play("Gulgurd"), "deck", "hand")) == 2
    assert moves(alone.play("Gulgurd"), "deck", "hand") == []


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

ENGAGE_ONE = card(
    "Snarer",
    power=1000,
    effects=[
        {
            "trigger": "play",
            "action": "engage",
            "count": 1,
            "side": "opponent",
            "zone": "battle",
            "card_type": "creature",
        }
    ],
)
READY_ONE = card(
    "Waker",
    power=1000,
    effects=[
        {"trigger": "play", "action": "ready", "count": 1, "side": "own", "zone": "battle", "card_type": "creature"}
    ],
)
ENGAGE_ALL_SMALL = card(
    "Gust",
    power=None,
    cost=2,
    effects=[
        {
            "trigger": "play",
            "action": "engage",
            "count": "all",
            "side": "opponent",
            "zone": "battle",
            "card_type": "creature",
            "max_power": 2500,
        }
    ],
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
    table = Table(
        Phase.ATTACK,
        {"battle": [drawing_attacker("Crusher", condition="mana", minimum_mana=6)], "mana": ["Zrul"] * mana},
    )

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
    vane = card(
        "Vane",
        power=5000,
        effects=[
            {
                "trigger": "play",
                "action": "ready",
                "count": 1,
                "side": "own",
                "zone": "battle",
                "card_type": "creature",
                "lower_power": True,
            }
        ],
    )
    table = board(vane, mine=[engaged("Zrul"), engaged("Jugguro, The Protector"), engaged(card("Twin", power=5000))])

    table.play("Vane")

    assert table.option_names() == ["Zrul"]


def test_creature_with_a_cost_up_to_a_limit():
    reviver = card(
        "Reviver",
        power=500,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 1,
                "side": "own",
                "zone": "graveyard",
                "destination": "battle",
                "card_type": "creature",
                "max_cost": 3,
            }
        ],
    )
    table = board(reviver, graveyard=["Zrul", "Ejzif", "Glynrid", "Tsunami"])

    table.play("Reviver")

    assert table.option_names() == ["Ejzif", "Zrul"]


def test_engaged_creature_only():
    stalker = card(
        "Stalker",
        power=2500,
        effects=[
            {
                "trigger": "play",
                "action": "destroy",
                "count": 1,
                "side": "opponent",
                "zone": "battle",
                "card_type": "creature",
                "state": "engaged",
            }
        ],
    )
    table = board(stalker, theirs=["Zrul", engaged("Flux")])

    table.play("Stalker")

    assert table.option_names() == ["Flux"]


# the deck


def top_of_deck(destination, count=1):
    return card(
        "Digger",
        power=1000,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": count,
                "side": "own",
                "zone": "deck",
                "destination": destination,
            }
        ],
    )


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
        "Dredge",
        power=None,
        cost=2,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 3,
                "side": "own",
                "zone": "deck",
                "destination": "graveyard",
            },
            {
                "trigger": "play",
                "action": "move",
                "count": 1,
                "side": "own",
                "zone": "graveyard",
                "destination": "hand",
                "card_type": "creature",
            },
        ],
    )
    table = board(dredge, deck=["Zrul", "Tsunami", "Hulor", "Flux"])
    table.play("Dredge")

    assert table.option_names() == ["Hulor", "Zrul"]


SEEKER = card(
    "Seeker",
    element="Water",
    power=1500,
    effects=[{"trigger": "play", "action": "search", "count": 1, "side": "own", "zone": "deck", "card_type": "spell"}],
)


def test_a_search_has_to_take_one_of_the_matching_cards_of_the_deck():
    table = board(SEEKER, deck=["Zrul", "Tsunami", "Hulor", "Black Plague"])
    table.play("Seeker")

    decision = table.match.decision
    assert (decision.kind, decision.minimum, decision.maximum) == (DecisionKind.SEARCH, 1, 1)
    assert table.option_names() == ["Black Plague", "Tsunami"]
    with pytest.raises(IllegalMove):
        table.choose()


def test_search_shows_its_owner_the_whole_deck_in_an_order_that_tells_nothing_of_the_deck_s():
    orders = []
    for deck in (["Zrul", "Tsunami", "Jollish", "Black Plague"], ["Black Plague", "Jollish", "Tsunami", "Zrul"]):
        table = board(SEEKER, deck=deck)
        table.play("Seeker")
        decision = table.match.decision
        orders.append((decision.cards, decision.others))

    ids = [BY_NAME[name].id for name in ("Black Plague", "Tsunami", "Jollish", "Zrul")]
    assert orders[0] == orders[1] == ((ids[0], ids[1]), (ids[2], ids[3]))
    hidden = table.match.decision.seen_by(OPPONENT)
    assert (hidden.cards, hidden.others, hidden.options) == ((), (), ())


def test_search_with_nothing_to_find_only_shows_the_deck():
    table = board(SEEKER, deck=["Zrul", "Hulor"])
    table.play("Seeker")

    assert (table.match.decision.minimum, table.match.decision.maximum) == (0, 0)
    table.choose()
    assert sorted(table.names(ME, "deck")) == ["Hulor", "Zrul"]


def test_archive_uplink_takes_a_creature_and_a_spell_at_once_and_shuffles_once():
    table = board("Archive Uplink", deck=["Zrul", "Tsunami", "Hulor", "Black Plague"])
    table.play("Archive Uplink")
    zrul, hulor, tsunami, plague = (table.mine(name, "deck") for name in ("Zrul", "Hulor", "Tsunami", "Black Plague"))
    assert (table.match.decision.minimum, table.match.decision.maximum) == (2, 2)
    for wrong in ([zrul, hulor], [tsunami, plague], [zrul]):
        with pytest.raises(IllegalMove):
            table.choose(*wrong)

    events = table.choose(zrul, tsunami)

    assert table.names(ME, "hand") == ["Zrul", "Tsunami"]
    assert [type(event).__name__ for event in events].count("Shuffled") == 1


@pytest.mark.parametrize(("deck", "taken"), [(["Zrul", "Hulor"], 1), (["Tsunami"], 1), ([], 0)])
def test_archive_uplink_takes_what_there_is_when_one_kind_is_missing(deck, taken):
    table = board("Archive Uplink", deck=deck)
    table.play("Archive Uplink")

    assert (table.match.decision.minimum, table.match.decision.maximum) == (taken, taken)


@pytest.mark.parametrize(("name", "found"), [("Overgrowth Call", "Zrul"), ("Tidegrid Archivist", "Tsunami")])
def test_search_cards_find_their_kind_and_both_players_see_what_was_found(name, found):
    table = board(name, deck=["Zrul", "Tsunami"])
    table.play(name)
    assert table.option_names() == [found]

    events = table.choose(table.mine(found, "deck"))

    [move] = moves(events, "deck", "hand")
    assert move.shown
    assert move.seen_by(OPPONENT).card == BY_NAME[found].id


def test_a_search_that_runs_out_of_time_takes_a_card_of_each_kind():
    table = board("Archive Uplink", deck=["Zrul", "Hulor", "Tsunami", "Black Plague"])
    table.play("Archive Uplink")

    table.match.time_out(ME)

    hand = [BY_NAME[name].type for name in table.names(ME, "hand")]
    assert sorted(hand) == ["creature", "spell"]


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
    discard = card(
        "Whisper",
        power=None,
        cost=2,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 1,
                "side": "opponent",
                "zone": "hand",
                "destination": "graveyard",
                "at_random": True,
            }
        ],
    )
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
    breach = card(
        "Breach",
        power=None,
        cost=2,
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 1,
                "side": "opponent",
                "zone": "safeguards",
                "destination": "graveyard",
            }
        ],
    )
    table = Table(mine={"hand": [breach]}, theirs={"safeguards": ["Decadence of Life", "Hulor"]})
    table.play("Breach")

    assert table.match.decision.player == ME
    table.choose(table.find(OPPONENT, "Decadence of Life", "safeguards").uid)
    assert table.match.decision is None
    assert table.names(OPPONENT, "graveyard") == ["Decadence of Life"]


SONAR = card(
    "Sonar",
    element="Water",
    power=1500,
    effects=[{"trigger": "play", "action": "look", "count": 2, "side": "both", "zone": "safeguards"}],
)


def test_safeguards_of_either_player_can_be_looked_at():
    table = Table(mine={"hand": [SONAR], "safeguards": ["Hulor"]}, theirs={"safeguards": ["Zrul", "Flux"]})
    table.play("Sonar")

    decision = table.match.decision
    assert (decision.kind, decision.minimum, decision.maximum) == (DecisionKind.LOOK, 2, 2)
    assert len(decision.options) == 3


def test_a_safeguard_that_is_looked_at_is_known_to_both_players_from_then_on():
    from clash.rules import LookedAt

    table = Table(mine={"hand": [SONAR]}, theirs={"safeguards": ["Zrul", "Flux", "Hulor"]})
    table.play("Sonar")
    zrul, flux = (table.find(OPPONENT, name, "safeguards").uid for name in ("Zrul", "Flux"))

    events = table.choose(zrul, flux)

    [looked] = [event for event in events if isinstance(event, LookedAt)]
    assert (looked.player, looked.uids, looked.cards) == (ME, (zrul, flux), (BY_NAME["Zrul"].id, BY_NAME["Flux"].id))
    assert looked.seen_by(OPPONENT) == looked
    table.match.next_phase(ME)
    table.match.end_turn(ME)
    expected = {zrul: BY_NAME["Zrul"].id, flux: BY_NAME["Flux"].id}
    expected[table.find(OPPONENT, "Hulor", "safeguards").uid] = None
    for viewer, side in ((ME, "opponent"), (OPPONENT, "own")):
        safeguards = getattr(view_for(table.match, viewer), side).safeguards
        assert {view.uid: view.card for view in safeguards} == expected


@pytest.mark.parametrize("unseen", [2, 1, 0])
def test_a_safeguard_that_has_been_looked_at_can_not_be_looked_at_again(unseen):
    theirs = ["Zrul", "Flux", "Hulor"]
    table = Table(mine={"hand": [SONAR, SONAR], "safeguards": []}, theirs={"safeguards": theirs})
    seen = [card.uid for card in table.match.zones[OPPONENT][Zone.SAFEGUARDS]][: 3 - unseen]
    for known in table.match._known:
        known.update(seen)

    table.play("Sonar")

    if unseen:
        decision = table.match.decision
        assert (decision.minimum, len(decision.options)) == (unseen, unseen)
        assert not set(decision.options) & set(seen)
    else:
        assert table.match.decision is None


# cards that discard, add safeguards and look


@pytest.mark.parametrize("name", ["Hollow Whisper", "Dread-Wing Drake"])
def test_a_discard_at_random_is_shown_to_both_players(name):
    table = Table(
        Phase.SUMMON if name == "Hollow Whisper" else Phase.ATTACK,
        {"hand": ["Hollow Whisper"], "battle": ["Dread-Wing Drake"]},
        {"hand": ["Zrul", "Zrul"]},
    )

    events = table.play(name) if name == "Hollow Whisper" else table.attack_safeguards(name, 1)

    [move] = moves(events, "hand", "graveyard")[:1]
    assert move.owner == OPPONENT and move.shown
    assert move.seen_by(ME).card == BY_NAME["Zrul"].id
    assert not [event for event in events if isinstance(event, EffectTargeted) and event.zone is Zone.HAND]
    assert table.names(OPPONENT, "hand") == ["Zrul"]


def test_hollow_whisper_also_fills_the_graveyard_and_works_against_an_empty_hand():
    table = board("Hollow Whisper", deck=["Flux", "Qroax", "Hulor"])

    table.play("Hollow Whisper")

    assert table.names(ME, "graveyard") == ["Flux", "Qroax", "Hollow Whisper"]


def test_blight_fang_stalker_makes_the_opponent_discard_when_it_wins():
    prey = engaged(card("Prey", power=1000))
    table = Table(Phase.ATTACK, {"battle": ["Blight-Fang Stalker"]}, {"battle": [prey], "hand": ["Zrul"]})

    table.attack_creature("Blight-Fang Stalker", "Prey")

    assert table.names(OPPONENT, "hand") == []


@pytest.mark.parametrize("deck", [["Flux", "Hulor"], []])
def test_canopy_bastion_adds_the_top_card_to_the_safeguards_unseen(deck):
    table = board("Canopy Bastion", deck=deck)

    events = table.play("Canopy Bastion")

    safeguards = table.match.zones[ME][Zone.SAFEGUARDS]
    assert len(safeguards) == 5 + bool(deck)
    if deck:
        assert (safeguards[-1].card.name, safeguards[-1].safeguard_number) == ("Flux", 6)
        [added] = moves(events, "deck", "safeguards")
        assert not added.shown
        assert added.seen_by(ME).card is None and added.seen_by(OPPONENT).card is None


def test_tectonic_verdict_takes_a_creature_into_mana_and_gives_mana_and_a_safeguard():
    table = Table(
        mine={"hand": ["Tectonic Verdict"], "deck": ["Flux", "Qroax", "Hulor"]}, theirs={"battle": ["Rockoz"]}
    )
    table.play("Tectonic Verdict")

    table.choose(table.theirs("Rockoz"))

    assert table.names(OPPONENT, "mana") == ["Rockoz"]
    assert table.names(ME, "mana")[-1] == "Flux"
    assert table.names(ME, "safeguards")[-1] == "Qroax"


@pytest.mark.parametrize("name", ["Sonar Seeker", "Pelagic Arbiter"])
def test_cards_that_look_ask_for_two_safeguards_of_either_player(name):
    table = Table(mine={"hand": [name]}, theirs={"battle": ["Hulor"]})
    table.play(name)

    decision = table.match.decision
    assert (decision.kind, decision.minimum, len(decision.options)) == (DecisionKind.LOOK, 2, 10)
    table.choose(*decision.options[:2])

    if name == "Pelagic Arbiter":
        table.choose(table.theirs("Hulor"))
        assert table.names(OPPONENT, "hand") == ["Hulor"]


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
        texts.append(
            describe_event(event, shown, {card.id: card for card in (*BY_NAME.values(), WAKER, SONAR, SEEKER)})
        )
        shown = apply_event(shown, event)
    after = view_for(table.match, player)
    assert replace(shown, actions=after.actions, decision=after.decision, states=after.states) == after
    return [text for text in texts if text]


WAKER = card(
    "Waker",
    power=1000,
    effects=[
        {"trigger": "play", "action": "ready", "count": 1, "side": "own", "zone": "battle", "card_type": "creature"}
    ],
)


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

    expected = (
        "You look at your opponent's safeguards 1 and 2."
        if player == ME
        else "Your opponent looks at your safeguards 1 and 2."
    )
    assert expected in texts


@pytest.mark.parametrize("player", [ME, OPPONENT])
def test_search_and_shuffle_are_followed_by_both_players(player):
    table = Table(mine={"hand": [SEEKER], "deck": ["Zrul", "Tsunami"]})

    texts = follow(table, player, lambda: table.play("Seeker"))

    reveal = "You reveal Tsunami." if player == ME else "Your opponent reveals Tsunami."
    shuffle = "You shuffle your deck." if player == ME else "Your opponent shuffles their deck."
    assert reveal in texts and shuffle in texts


@pytest.mark.parametrize(("partner", "drawn"), [((), 0), ((CIRCUIT_IMP,), 1)])
def test_summon_trigger_of_a_circuit_creature_checks_circuit_when_it_is_summoned(partner, drawn):
    lens = card(
        "Lens",
        element="Water",
        power=2000,
        abilities=["circuit"],
        effects=[{"trigger": "play", "action": "draw", "count": 1}],
    )
    table = board(lens, mine=list(partner))

    table.play("Lens")

    assert len(table.names(ME, "hand")) == drawn


# every kind of effect is handled

ENEMY_CREATURE = {"side": Side.OPPONENT, "zone": Zone.BATTLE, "count": 1}
ONE_OF_EACH_ACTION = {
    Action.DESTROY: ENEMY_CREATURE,
    Action.MOVE: ENEMY_CREATURE | {"destination": Zone.HAND},
    Action.DRAW: {"count": 1},
    Action.GRANT_MANA_ON_DESTROY: ENEMY_CREATURE,
    Action.MODIFY_POWER: ENEMY_CREATURE | {"amount": 500},
    Action.PREVENT_BLOCKING: ENEMY_CREATURE,
    Action.ENGAGE: ENEMY_CREATURE,
    Action.READY: ENEMY_CREATURE,
    Action.SEARCH: {"side": Side.OWN, "zone": Zone.DECK, "count": 1},
    Action.LOOK: {"side": Side.OPPONENT, "zone": Zone.SAFEGUARDS, "count": 1},
}


def resolved(effect):
    """Resolves the effect on a table with a creature to act on, choosing as little as it can."""
    table = Table(mine={"battle": ["Zrul"]}, theirs={"battle": ["Flux", engaged("Volta")]})
    source = table.find(ME, "Zrul", "battle")
    flow = effects.resolve(table.match, effect, source, source.object_number)
    decision = next(flow, None)
    while decision:
        chosen = [
            i for zones in table.match.zones for zone in zones.values() for i in zone if i.uid in decision.options
        ]
        try:
            decision = flow.send(chosen[: decision.minimum])
        except StopIteration:
            decision = None
    return table


def test_every_action_can_be_resolved():
    assert set(ONE_OF_EACH_ACTION) == set(Action)
    for action, rest in ONE_OF_EACH_ACTION.items():
        resolved(Effect(Trigger.PLAY, action, **rest))


def test_every_condition_is_checked():
    for condition in Condition:
        minimum = {"minimum_mana": 99} if condition is Condition.MANA else {}
        table = resolved(Effect(Trigger.PLAY, Action.DESTROY, condition=condition, **ENEMY_CREATURE, **minimum))
        # none of the conditions holds on that table but the one about an engaged enemy
        destroyed = bool(table.match.zones[OPPONENT][Zone.GRAVEYARD])
        assert destroyed == (condition is Condition.ENEMY_ENGAGED), condition


@pytest.mark.parametrize("unknown", ["action", "condition"])
def test_effect_that_the_engine_does_not_know_fails(unknown):
    known = {"action": Action.DESTROY, "condition": None} | {unknown: "unheard_of"}

    with pytest.raises(TypeError, match="unheard_of"):
        resolved(Effect(Trigger.PLAY, **known, **ENEMY_CREATURE))


# removal by power, with the limit of each card

REMOVAL = [("Flare Trap", 3000), ("Grave Snare", 4000)]


@pytest.mark.parametrize("spell, limit", REMOVAL)
def test_removal_destroys_an_enemy_creature_up_to_its_limit(spell, limit):
    at, over = card("At", power=limit), card("Over", power=limit + 500)
    table = Table(mine={"hand": [spell], "battle": ["Jollish"]}, theirs={"battle": [at, over, "Jollish"]})

    table.play(spell)

    assert table.option_names() == ["At", "Jollish"]
    table.choose(table.theirs("At"))
    assert table.names(OPPONENT, "battle") == ["Over", "Jollish"]
    assert table.names(ME, "battle") == ["Jollish"]


@pytest.mark.parametrize("others, chosen", [(0, 0), (1, 1), (2, 2), (3, 2)])
def test_meltdown_barrage_destroys_two_enemy_creatures_or_all_there_are(others, chosen):
    weak = [card(f"Weak {number}", power=3000) for number in range(others)]
    table = Table(mine={"hand": ["Meltdown Barrage"]}, theirs={"battle": [*weak, card("Strong", power=3500)]})

    table.play("Meltdown Barrage")
    if chosen:
        assert (table.match.decision.minimum, table.match.decision.maximum) == (chosen, chosen)
        table.choose(*table.match.decision.options[:chosen])

    assert not table.match.decision
    assert len(table.names(OPPONENT, "graveyard")) == chosen
    assert "Strong" in table.names(OPPONENT, "battle")


def test_breach_ignition_destroys_a_creature_and_puts_a_safeguard_of_the_opponent_into_their_graveyard():
    at, over = card("At", power=4000), card("Over", power=4500)
    safeguards = ["Jollish", "Flare Trap", "Zrul"]
    table = Table(mine={"hand": ["Breach Ignition"]}, theirs={"battle": [at, over], "safeguards": safeguards})

    table.play("Breach Ignition")
    assert table.option_names() == ["At"]
    table.choose(table.theirs("At"))
    # the player of the spell chooses, without seeing the cards
    assert table.match.decision.player == ME
    assert sorted(table.match.decision.options) == sorted(table.safeguards(1, 2, 3))
    events = table.choose(*table.safeguards(2))

    # Safeguard Active doesn't apply to a safeguard that an effect puts into the graveyard
    assert table.match.decision is None
    assert table.names(OPPONENT, "graveyard") == ["At", "Flare Trap"]
    assert table.names(OPPONENT, "safeguards") == ["Jollish", "Zrul"]
    assert not any(isinstance(event, DecisionNeeded) for event in events)


def test_breach_ignition_reaches_a_safeguard_also_without_a_creature_to_destroy():
    table = Table(mine={"hand": ["Breach Ignition"]}, theirs={"safeguards": ["Jollish"]})

    assert not table.match.actions(ME).without_targets
    table.play("Breach Ignition")
    table.choose(*table.safeguards(1))

    assert table.names(OPPONENT, "graveyard") == ["Jollish"]


# drawing, returning and reviving


@pytest.mark.parametrize("name", ["Deep Scan", "Leviathan Nexus"])
@pytest.mark.parametrize("deck, drawn", [(5, 2), (1, 1), (0, 0)])
def test_two_cards_are_drawn_or_what_is_left(name, deck, drawn):
    table = Table(mine={"hand": [name], "deck": ["Jollish"] * deck})

    table.play(name)

    assert table.names(ME, "hand") == ["Jollish"] * drawn


def test_spiral_surge_returns_any_enemy_creature_to_its_owners_hand():
    table = Table(mine={"hand": ["Spiral Surge"], "battle": ["Jollish"]}, theirs={"battle": ["Eliondrox", "Flux"]})

    table.play("Spiral Surge")
    assert table.option_names() == ["Eliondrox", "Flux"]
    table.choose(table.theirs("Eliondrox"))

    assert table.names(OPPONENT, "hand") == ["Eliondrox"]
    assert table.names(ME, "battle") == ["Jollish"]


def test_updraft_snatch_returns_enemy_mana_and_draws():
    table = Table(mine={"hand": ["Updraft Snatch"], "deck": ["Zrul"]}, theirs={"mana": ["June", "Flux"]})

    table.play("Updraft Snatch")
    table.choose(table.theirs("June", "mana"))

    assert table.names(OPPONENT, "mana") == ["Flux"]
    assert table.names(OPPONENT, "hand") == ["June"]
    assert table.names(ME, "hand") == ["Zrul"]


def test_updraft_snatch_draws_also_when_the_opponent_has_no_mana():
    table = Table(mine={"hand": ["Updraft Snatch"], "deck": ["Zrul"]})

    table.play("Updraft Snatch")

    assert table.names(ME, "hand") == ["Zrul"]


@pytest.mark.parametrize("mana, returned", [(3, 2), (1, 1), (0, 0)])
def test_trade_wind_toll_returns_two_cards_of_enemy_mana_or_all_there_are(mana, returned):
    table = Table(mine={"hand": ["Trade-Wind Toll"]}, theirs={"mana": ["June"] * mana})

    table.play("Trade-Wind Toll")
    if returned:
        table.choose(*table.match.decision.options[:returned])

    assert table.names(OPPONENT, "hand") == ["June"] * returned
    assert len(table.names(OPPONENT, "mana")) == mana - returned


def test_bone_weaver_matron_revives_a_creature_with_cost_4_or_less():
    # Glynrid costs 4 and June 5
    graveyard = ["Glynrid", "June", "Deep Scan"]
    table = Table(mine={"hand": ["Bone-Weaver Matron"], "graveyard": graveyard})

    table.play("Bone-Weaver Matron")

    assert table.option_names() == ["Glynrid"]


def test_soul_reclamation_revives_any_creature():
    table = Table(mine={"hand": ["Soul Reclamation"], "graveyard": ["Eliondrox", "Jollish", "Deep Scan"]})

    table.play("Soul Reclamation")
    assert table.option_names() == ["Eliondrox", "Jollish"]
    table.choose(table.mine("Eliondrox", "graveyard"))

    assert table.names(ME, "battle") == ["Eliondrox"]
    assert table.find(ME, "Eliondrox").summoning_sick


@pytest.mark.parametrize("name", ["Flare Trap", "Spiral Surge", "Grave Snare"])
def test_spell_with_safeguard_active_is_played_for_free_from_a_broken_safeguard(name):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [name], "mana": []})

    table.attack_safeguards("Zrul", 1)
    table.choose(*table.match.decision.options)
    table.choose(table.mine("Zrul", "battle"))

    assert table.names(OPPONENT, "graveyard") == [name]
    assert "Zrul" not in table.names(ME, "battle")


# the cards that engage and ready creatures and change power for a turn


def power_of(table, player, name):
    return table.match.power(table.find(player, name))


def engaged_names(table, player):
    return [instance.card.name for instance in table.match.zones[player][Zone.BATTLE] if instance.engaged]


def end_the_turn(table):
    table.match.next_phase(ME)
    table.match.end_turn(ME)


FOE_2000, FOE_3500, FOE_4000, FOE_4500 = (card(f"Foe {power}", power=power) for power in (2000, 3500, 4000, 4500))


def test_overdrive_pulse_gives_the_creatures_that_you_have_1500_power_until_the_end_of_the_turn():
    table = Table(mine={"hand": ["Overdrive Pulse"], "battle": ["Zrul", "Flux"]}, theirs={"battle": [FOE_2000]})

    table.play("Overdrive Pulse")

    assert (power_of(table, ME, "Zrul"), power_of(table, ME, "Flux")) == (4500, 5500)
    assert power_of(table, OPPONENT, "Foe 2000") == 2000
    assert table.names(ME, "graveyard") == ["Overdrive Pulse"]
    end_the_turn(table)
    assert (power_of(table, ME, "Zrul"), power_of(table, ME, "Flux")) == (3000, 4000)


def test_overdrive_pulse_does_not_reach_a_creature_that_comes_later():
    table = Table(mine={"hand": ["Overdrive Pulse", "Jollish"], "battle": ["Zrul"]})

    table.play("Overdrive Pulse")
    table.play("Jollish")

    assert (power_of(table, ME, "Zrul"), power_of(table, ME, "Jollish")) == (4500, 1000)


def test_overdrive_pulse_played_from_a_safeguard_lasts_until_the_end_of_the_opponents_turn():
    table = Table(
        Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Overdrive Pulse"], "battle": ["Flux"], "mana": []}
    )

    table.attack_safeguards("Zrul", 1)
    table.choose(*table.match.decision.options)

    assert power_of(table, OPPONENT, "Flux") == 5500
    assert power_of(table, ME, "Zrul") == 3000


def test_cryo_veil_keeps_the_chosen_enemy_creature_from_blocking_and_draws_a_card():
    wall = card("Wall", power=3000, abilities=["defender"])
    other = card("Other Wall", power=3000, abilities=["defender"])
    table = Table(mine={"hand": ["Cryo-Veil"], "battle": ["Zrul"]}, theirs={"battle": [wall, other]})
    hand = len(table.names(ME, "hand"))

    table.play("Cryo-Veil")
    assert table.option_names() == ["Other Wall", "Wall"]
    table.choose(table.theirs("Wall"))

    assert len(table.names(ME, "hand")) == hand - 1 + 1
    table.match.next_phase(ME)
    table.attack_safeguards("Zrul", 1)
    assert table.option_names() == ["Other Wall"]


def test_cryo_veil_still_draws_when_there_is_no_enemy_creature():
    table = Table(mine={"hand": ["Cryo-Veil"], "battle": ["Zrul"]})
    hand = len(table.names(ME, "hand"))

    table.play("Cryo-Veil")

    assert table.match.decision is None
    assert len(table.names(ME, "hand")) == hand


def test_cryo_veil_cannot_choose_one_of_your_own_creatures():
    table = Table(mine={"hand": ["Cryo-Veil"], "battle": ["Zrul"]}, theirs={"battle": ["Flux"]})

    table.play("Cryo-Veil")

    assert table.option_names() == ["Flux"]


@pytest.mark.parametrize(("spell", "drawn"), [(False, 0), (True, 1)])
def test_current_weaver_draws_when_it_attacks_only_after_a_spell_this_turn(spell, drawn):
    table = Table(mine={"battle": ["Current Weaver"], "hand": ["Deep Scan"]})
    if spell:
        table.play("Deep Scan")
    table.match.next_phase(ME)
    before = len(table.names(ME, "hand"))

    table.attack_safeguards("Current Weaver", 1)
    if table.match.decision:
        table.choose()

    assert len(table.names(ME, "hand")) - before == drawn


@pytest.mark.parametrize(("mana", "power"), [(5, 4000), (6, 6000), (7, 6000)])
def test_ironbark_crusher_gets_2000_power_when_it_attacks_with_6_or_more_mana(mana, power):
    table = Table(Phase.ATTACK, {"battle": ["Ironbark Crusher"], "mana": ["Zrul"] * mana})

    table.attack_safeguards("Ironbark Crusher", 1)

    assert power_of(table, ME, "Ironbark Crusher") == power


def test_ironbark_crusher_keeps_its_bonus_only_until_the_end_of_the_turn():
    table = Table(Phase.ATTACK, {"battle": ["Ironbark Crusher"], "mana": ["Zrul"] * 6})
    table.attack_safeguards("Ironbark Crusher", 1)
    if table.match.decision:
        table.choose()

    table.match.end_turn(ME)

    assert power_of(table, ME, "Ironbark Crusher") == 4000


@pytest.mark.parametrize(("enemy", "power"), [("Foe 2000", 1500), (engaged("Foe 2000"), 3000)])
def test_thistledown_swarm_gets_1500_power_when_it_attacks_while_an_enemy_creature_is_engaged(enemy, power):
    table = Table(Phase.ATTACK, {"battle": ["Thistledown Swarm"]}, {"battle": [enemy_card(enemy)]})

    table.attack_safeguards("Thistledown Swarm", 1)

    assert power_of(table, ME, "Thistledown Swarm") == power


def enemy_card(entry):
    """The creature of the test, ready or engaged."""
    return (FOE_2000, {"engaged": True}) if isinstance(entry, tuple) else FOE_2000


def test_crosswind_snare_engages_two_enemy_creatures_of_the_players_choice():
    table = Table(
        mine={"hand": ["Crosswind Snare"]},
        theirs={"battle": [FOE_2000, FOE_3500, FOE_4500, engaged(card("Tired", power=1000))]},
    )

    table.play("Crosswind Snare")
    assert table.option_names() == ["Foe 2000", "Foe 3500", "Foe 4500"]
    table.choose(table.theirs("Foe 2000"), table.theirs("Foe 4500"))

    assert engaged_names(table, OPPONENT) == ["Foe 2000", "Foe 4500", "Tired"]


def test_crosswind_snare_engages_the_only_ready_creature_when_there_is_just_one():
    table = Table(mine={"hand": ["Crosswind Snare"]}, theirs={"battle": [FOE_2000]})

    table.play("Crosswind Snare")
    if table.match.decision:
        table.choose(*table.match.decision.options)

    assert engaged_names(table, OPPONENT) == ["Foe 2000"]


def test_belfry_squall_engages_enemy_creatures_up_to_4000_and_readies_all_of_yours():
    table = Table(
        mine={"hand": ["Belfry Squall"], "battle": [engaged("Zrul"), "Flux", engaged("Hulor")]},
        theirs={"battle": [FOE_2000, FOE_4000, FOE_4500]},
    )

    table.play("Belfry Squall")

    assert table.match.decision is None
    assert engaged_names(table, OPPONENT) == ["Foe 2000", "Foe 4000"]
    assert engaged_names(table, ME) == []


def test_belfry_squall_without_enemy_creatures_still_readies_yours():
    table = Table(mine={"hand": ["Belfry Squall"], "battle": [engaged("Zrul")]})

    table.play("Belfry Squall")

    assert engaged_names(table, ME) == []


def test_spindle_wind_duelist_engages_an_enemy_creature_when_summoned():
    table = Table(mine={"hand": ["Spindle-Wind Duelist"]}, theirs={"battle": [FOE_2000, FOE_3500, engaged(FOE_4000)]})

    table.play("Spindle-Wind Duelist")
    assert table.option_names() == ["Foe 2000", "Foe 3500"]
    table.choose(table.theirs("Foe 3500"))

    assert engaged_names(table, OPPONENT) == ["Foe 3500", "Foe 4000"]


def test_spindle_wind_duelist_returns_to_the_hand_after_it_attacks():
    table = Table(Phase.ATTACK, {"battle": ["Spindle-Wind Duelist"]})

    table.attack_safeguards("Spindle-Wind Duelist", 1)
    if table.match.decision:
        table.choose()

    assert table.names(ME, "hand").count("Spindle-Wind Duelist") == 1
    assert "Spindle-Wind Duelist" not in table.names(ME, "battle")


def test_twin_gale_binder_engages_two_enemy_creatures_when_summoned():
    table = Table(mine={"hand": ["Twin-Gale Binder"]}, theirs={"battle": [FOE_2000, FOE_3500, FOE_4500]})

    table.play("Twin-Gale Binder")
    assert table.option_names() == ["Foe 2000", "Foe 3500", "Foe 4500"]
    table.choose(table.theirs("Foe 3500"), table.theirs("Foe 4500"))

    assert engaged_names(table, OPPONENT) == ["Foe 3500", "Foe 4500"]


def test_twin_gale_binder_played_from_a_safeguard_engages_two_creatures_of_the_attacker():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Zrul", "Flux", "Hulor"]},
        {"safeguards": ["Twin-Gale Binder"], "mana": []},
    )

    table.attack_safeguards("Zrul", 1)
    table.choose(*table.match.decision.options)
    assert table.option_names() == ["Flux", "Hulor"]
    table.choose(table.mine("Flux"), table.mine("Hulor"))

    assert engaged_names(table, ME) == ["Zrul", "Flux", "Hulor"]


def test_iron_vane_weathercock_readies_one_engaged_creature_of_yours_with_lower_power_when_it_attacks():
    table = Table(
        Phase.ATTACK,
        {
            "battle": [
                "Iron-Vane Weathercock",
                engaged("Zrul"),
                engaged("Flux"),
                engaged(card("Equal", power=5000)),
                engaged(card("Higher", power=5500)),
                "Hulor",
            ]
        },
    )

    table.attack_safeguards("Iron-Vane Weathercock", 1)
    assert table.option_names() == ["Flux", "Zrul"]
    table.choose(table.mine("Flux"))

    assert engaged_names(table, ME) == ["Iron-Vane Weathercock", "Zrul", "Equal", "Higher"]


def test_iron_vane_weathercock_readies_nothing_when_no_engaged_creature_has_lower_power():
    table = Table(Phase.ATTACK, {"battle": ["Iron-Vane Weathercock", engaged(card("Higher", power=5500))]})

    table.attack_safeguards("Iron-Vane Weathercock", 1)

    assert table.match.decision is None or table.option_names() == []
    assert engaged_names(table, ME) == ["Iron-Vane Weathercock", "Higher"]


# a destroyed creature stays in its place until what it does about that is done

# 9000 power: whatever attacks it dies
ROCK = card("Rock", power=9000)


def departures(events):
    return [event.uid for event in events if isinstance(event, CardDeparted)]


def fallen(table, player, viewer=ME):
    """The destroyed cards of a player that are still in their places, as the viewer sees them."""
    view = view_for(table.match, viewer)
    return (view.own if player == viewer else view.opponent).fallen


def dies_attacking(mine, theirs=(), **zones):
    """The first of my creatures attacks an engaged rock and dies."""
    table = Table(Phase.ATTACK, {"battle": list(mine)} | zones, {"battle": [engaged(ROCK), *theirs]})
    events = table.match.attack_creature(ME, table.match.zones[ME][Zone.BATTLE][0].uid, table.theirs("Rock"))
    return table, events


@pytest.mark.parametrize("viewer", [ME, OPPONENT])
def test_destroyed_creature_stays_in_its_place_while_its_owner_chooses(viewer):
    table, events = dies_attacking([DESTROY_WHEN_DESTROYED, "Zrul"])
    spite = table.mine("Spite Imp", "graveyard")

    [move] = moves(events, "battle", "graveyard")
    assert move.lingers and not departures(events)
    [kept] = fallen(table, ME, viewer)
    assert (kept.uid, kept.index, kept.engaged, kept.power) == (spite, 0, True, 1000)
    # it is dead: nothing can choose it
    assert table.option_names() == ["Rock"]


def test_destroyed_creature_leaves_once_its_effect_has_acted():
    table, _ = dies_attacking([DESTROY_WHEN_DESTROYED])
    spite = table.mine("Spite Imp", "graveyard")

    events = table.choose(table.theirs("Rock"))

    kinds = [type(event) for event in events if isinstance(event, EffectTargeted | CardMoved | CardDeparted)]
    assert kinds == [EffectTargeted, CardMoved, CardDeparted]
    assert departures(events) == [spite]
    assert fallen(table, ME) == ()


def test_destroyed_creatures_act_and_leave_one_by_one_in_the_order_in_which_they_were_destroyed():
    other_spite = card("Other Spite", power=1000, effects=DESTROY_AS_EFFECT)
    my_spite = card("My Spite", power=1000, effects=DESTROY_AS_EFFECT)
    table = Table(
        Phase.ATTACK,
        {"battle": [my_spite, "Zrul", "Qroax"]},
        {"battle": [engaged(DESTROY_WHEN_DESTROYED), other_spite]},
    )
    table.attack_creature("My Spite", "Spite Imp")
    mine, theirs = table.mine("My Spite", "graveyard"), table.theirs("Spite Imp", "graveyard")
    assert [kept.uid for kept in (*fallen(table, ME), *fallen(table, OPPONENT))] == [mine, theirs]

    # mine destroys their other one, and is done
    events = table.choose(table.theirs("Other Spite"))
    other = table.theirs("Other Spite", "graveyard")
    assert departures(events) == [mine]
    # theirs that died in the battle was destroyed before the one that mine has just destroyed
    assert (table.match.decision.player, table.match.decision.source) == (OPPONENT, theirs)

    events = table.choose(table.mine("Zrul"))
    assert departures(events) == [theirs]
    assert (table.match.decision.player, table.match.decision.source) == (OPPONENT, other)

    events = table.choose(table.mine("Qroax"))
    assert departures(events) == [other]


def test_gargoyle_that_died_in_the_battle_chooses_before_the_stalker_that_the_other_one_destroys():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Reliquary Gargoyle", engaged("Zrul"), engaged("Qroax")]},
        {"battle": [engaged("Reliquary Gargoyle"), engaged("Ash-Cowl Stalker"), "Zrul"]},
    )
    table.attack_creature("Reliquary Gargoyle", "Reliquary Gargoyle")

    table.choose(table.theirs("Ash-Cowl Stalker"))

    decision = table.match.decision
    assert (decision.player, decision.source) == (OPPONENT, table.theirs("Reliquary Gargoyle", "graveyard"))


def test_destroyed_creature_whose_effect_finds_nothing_leaves_at_once():
    twin = engaged(card("Twin", power=1000))
    table = Table(Phase.ATTACK, {"battle": [DESTROY_WHEN_DESTROYED]}, {"battle": [twin]})

    events = table.attack_creature("Spite Imp", "Twin")

    assert departures(events) == [table.mine("Spite Imp", "graveyard")]
    assert table.match.decision is None


# what comes from the top of the deck lies over the card that caused it, as it arrives after it
@pytest.mark.parametrize("name", ["Crypt Gnat", DRAW_WHEN_DESTROYED])
def test_destroyed_creature_whose_effect_takes_from_the_deck_leaves_before_it_does(name):
    mine = {"battle": [name], "deck": ["Zrul", "Flux", "Hulor"]}
    table = Table(Phase.ATTACK, mine, {"battle": [engaged(ROCK)]})

    events = table.match.attack_creature(ME, table.match.zones[ME][Zone.BATTLE][0].uid, table.theirs("Rock"))

    [left] = moves(events, "battle", "graveyard")
    assert not left.lingers and not departures(events)
    assert fallen(table, ME) == ()


def test_destroyed_creature_that_leaves_later_lies_on_top_of_what_went_there_meanwhile():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Rockoz"], "graveyard": ["Jollish"]},
        {"battle": [engaged("Jugguro, The Protector")]},
    )
    table.attack_creature("Rockoz", "Jugguro, The Protector")
    table.match._move(table.find(ME, "Hulor", "deck"), Zone.GRAVEYARD)

    events = table.choose(table.mine("Jollish", "graveyard"))
    spectator = view_for(table.match, OPPONENT)

    assert departures(events)
    assert table.names(ME, "graveyard") == ["Hulor", "Rockoz"]
    assert [shown.card for shown in spectator.opponent.graveyard] == [BY_NAME["Hulor"].id, BY_NAME["Rockoz"].id]


def test_creature_without_an_effect_on_its_destruction_leaves_at_once():
    table, events = dies_attacking(["Zrul"])

    [move] = moves(events, "battle", "graveyard")
    assert not move.lingers and not departures(events)
    assert fallen(table, ME) == ()


@pytest.mark.parametrize(("leaving", "index"), [("Left", 0), ("Right", 1)])
def test_destroyed_creature_keeps_its_place_between_those_that_stay(leaving, index):
    left, right = card("Left", power=500), card("Right", power=500)
    breaker = card("Breaker", power=1000, effects=DESTROY_AS_EFFECT)
    table = Table(Phase.ATTACK, {"battle": [left, breaker, right]}, {"battle": [engaged(ROCK)]})
    table.attack_creature("Breaker", "Rock")
    assert fallen(table, ME)[0].index == 1

    instance = table.find(ME, leaving, "battle")
    table.match._move(instance, Zone.GRAVEYARD)

    assert fallen(table, ME)[0].index == index


def test_revive_is_done_once_the_creature_is_back_and_before_what_it_does_when_summoned():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Eliondrox"]},
        {"battle": [engaged("Rockoz")], "graveyard": ["Murriephan, The Puny"], "mana": ["Volta", "Volta"]},
    )
    table.attack_creature("Eliondrox", "Rockoz")
    rockoz = table.theirs("Rockoz", "graveyard")
    assert [kept.uid for kept in fallen(table, OPPONENT)] == [rockoz]

    events = table.choose(table.theirs("Murriephan, The Puny", "graveyard"))

    # Murriephan asks which mana to return
    assert table.match.decision.kind is DecisionKind.CHOOSE_CARDS
    assert departures(events) == [rockoz]
    assert fallen(table, OPPONENT) == ()


def test_destroyed_creature_that_is_brought_back_before_its_effect_does_not_leave_twice():
    reviver = card(
        "Reviver",
        power=1000,
        effects=[
            {"trigger": "destroyed", "action": "move", "count": 1, "side": "own", "zone": "graveyard",
             "destination": "battle", "card_type": "creature"}
        ],
    )  # fmt: skip
    waiting = card("Waiting", power=1000, effects=DESTROY_AS_EFFECT)
    table = Table(Phase.ATTACK, {"battle": [reviver, waiting]}, {"battle": [engaged(ROCK)]})
    table.match._destroy(list(table.match.zones[ME][Zone.BATTLE]))
    events = table.match._run(table.match._resolve_pending())

    events = table.choose(table.mine("Waiting", "graveyard"))

    waiting_uid = table.mine("Waiting", "battle")
    assert waiting_uid not in departures(events)
    # its own effect still happens
    assert table.option_names() == ["Rock"]
    assert fallen(table, ME) == ()


def test_creature_destroyed_into_mana_stays_in_its_place_as_well():
    spite = card("Mana Spite", power=1000, effects=DESTROY_AS_EFFECT)
    table, events = dies_attacking([(spite, {"mana_on_destroy": True})])

    [move] = moves(events, "battle", "mana")
    assert move.lingers
    assert [kept.uid for kept in fallen(table, ME)] == [move.new_uid]


def test_nothing_stays_in_its_place_after_a_surrender():
    table, _ = dies_attacking([DESTROY_WHEN_DESTROYED])

    table.match.surrender(OPPONENT)

    assert fallen(table, ME) == ()


# cards from the top of the deck


def stacked(*names):
    """A deck with these cards on top, the first one first."""
    return list(names)


@pytest.mark.parametrize(("deck", "milled"), [(["Zrul", "Flux", "Hulor"], ["Zrul", "Flux"]), (["Zrul"], ["Zrul"])])
def test_grave_hound_puts_the_top_two_cards_into_the_graveyard(deck, milled):
    table = board("Grave Hound", deck=deck)

    table.play("Grave Hound")

    assert table.match.decision is None
    assert table.names(ME, "graveyard") == milled
    assert table.names(ME, "deck") == deck[2:]


def test_crypt_gnat_puts_the_top_two_cards_into_the_graveyard_when_it_is_destroyed():
    mine = {"battle": ["Crypt Gnat"], "deck": ["Zrul", "Flux", "Hulor"]}
    table = Table(Phase.ATTACK, mine, {"battle": [engaged(ROCK)]})

    table.attack_creature("Crypt Gnat", "Rock")

    assert table.names(ME, "graveyard") == ["Crypt Gnat", "Zrul", "Flux"]
    assert table.names(ME, "deck") == ["Hulor"]


@pytest.mark.parametrize("name", ["Runestone Conduit", "Leyline Surge"])
def test_the_top_card_of_the_deck_goes_to_the_mana_zone_ready(name):
    table = board(name, deck=["Flux", "Hulor"])

    table.play(name)

    mana = table.match.zones[ME][Zone.MANA]
    assert (mana[-1].card.name, mana[-1].engaged) == ("Flux", False)
    assert table.names(ME, "deck") == ["Hulor"]


@pytest.mark.parametrize("name", ["Runestone Conduit", "Leyline Surge", "Grave Hound"])
def test_nothing_is_taken_from_an_empty_deck(name):
    table = board(name, deck=[])

    table.play(name)

    assert len(table.names(ME, "mana")) == 10
    assert table.match.decision is None


def test_leyline_surge_is_played_for_free_from_a_broken_safeguard():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Leyline Surge"], "deck": ["Flux", "Hulor"]})
    table.attack_safeguards("Zrul", 1)

    table.choose(table.safeguards(1)[0])

    assert table.names(OPPONENT, "mana") == ["Flux"]
    assert table.names(OPPONENT, "graveyard") == ["Leyline Surge"]


def test_terra_reclamation_returns_two_mana_and_then_puts_two_cards_into_mana():
    table = board("Terra Reclamation", deck=["Flux", "Qroax", "Hulor"])
    table.play("Terra Reclamation")
    chosen = [mana.uid for mana in table.match.zones[ME][Zone.MANA][:2]]
    assert (table.match.decision.minimum, table.match.decision.maximum) == (2, 2)

    table.choose(*chosen)

    assert table.names(ME, "hand") == ["Volta", "Volta"]
    assert table.names(ME, "mana")[-2:] == ["Flux", "Qroax"]
    assert len(table.names(ME, "mana")) == 10
    assert table.names(ME, "deck") == ["Hulor"]


def test_grave_dredge_can_return_what_it_has_just_put_into_the_graveyard():
    table = board("Grave Dredge", deck=["Zrul", "Black Plague", "Flux", "Hulor"])
    table.play("Grave Dredge")

    assert table.option_names() == ["Flux", "Zrul"]
    table.choose(table.mine("Zrul", "graveyard"))

    assert table.names(ME, "hand") == ["Zrul"]
    assert table.names(ME, "graveyard") == ["Black Plague", "Flux", "Grave Dredge"]


def test_grave_dredge_without_a_creature_to_return_only_fills_the_graveyard():
    table = board("Grave Dredge", deck=["Black Plague"])

    table.play("Grave Dredge")

    assert table.match.decision is None
    assert table.names(ME, "graveyard") == ["Black Plague", "Grave Dredge"]


# destroyed creatures that act on the other side


@pytest.mark.parametrize(
    ("target", "can_be_chosen"),
    [
        (engaged(card("Small", power=3000)), True),
        (engaged(card("Small", power=3500)), False),
        (card("Small", power=3000), False),
    ],
)
def test_ash_cowl_stalker_destroys_an_engaged_creature_of_3000_or_less(target, can_be_chosen):
    table = Table(Phase.ATTACK, {"battle": ["Ash-Cowl Stalker"]}, {"battle": [engaged(ROCK), target]})

    table.attack_creature("Ash-Cowl Stalker", "Rock")

    assert bool(table.match.decision) is can_be_chosen
    if can_be_chosen:
        table.choose(table.theirs("Small"))
        assert table.names(OPPONENT, "battle") == ["Rock"]


def test_reliquary_gargoyle_destroys_any_enemy_creature_when_it_is_destroyed():
    table = Table(Phase.ATTACK, {"battle": ["Reliquary Gargoyle"]}, {"battle": [engaged(ROCK), "Zrul"]})
    table.attack_creature("Reliquary Gargoyle", "Rock")

    assert table.option_names() == ["Rock", "Zrul"]
    table.choose(table.theirs("Rock"))

    assert table.names(OPPONENT, "battle") == ["Zrul"]


def test_clothesline_phantom_returns_an_engaged_enemy_creature_when_it_is_destroyed():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": [engaged("Clothesline Phantom")]})
    table.attack_creature("Zrul", "Clothesline Phantom")

    assert table.match.decision.player == OPPONENT
    assert table.option_names() == ["Zrul"]
    table.choose(table.mine("Zrul"))

    assert table.names(ME, "hand") == ["Zrul"]


def test_an_attacker_that_readies_itself_first_escapes_clothesline_phantom():
    table = Table(Phase.ATTACK, {"battle": ["Pyre-Blade Duelist"]}, {"battle": [engaged("Clothesline Phantom")]})

    table.attack_creature("Pyre-Blade Duelist", "Clothesline Phantom")

    assert table.match.decision is None
    assert table.names(ME, "battle") == ["Pyre-Blade Duelist"]
    assert not table.find(ME, "Pyre-Blade Duelist").engaged


# safeguards that are broken and wait to be taken or played are no longer there to be chosen


def breaks_two(first):
    """Rockoz breaks two safeguards, and its opponent looks at `first` and then at Zrul."""
    theirs = [first, "Zrul", "Flux", "Qroax"]
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"safeguards": theirs})
    broken = table.safeguards(1, 2)
    table.match.attack_safeguards(ME, table.mine("Rockoz"), broken)
    table.choose(*broken)
    return table, broken


def test_a_broken_safeguard_that_waits_its_turn_can_not_be_looked_at():
    table, (sonar, zrul) = breaks_two("Sonar Seeker")

    table.choose(sonar)

    decision = table.match.decision
    assert decision.kind is DecisionKind.LOOK
    mine = [card.uid for card in table.match.zones[ME][Zone.SAFEGUARDS]]
    assert sorted(decision.options) == sorted([*mine, *table.safeguards(3, 4)])
    with pytest.raises(IllegalMove):
        table.choose(zrul, mine[0])

    table.choose(*mine[:2])
    # its turn comes as usual
    assert (table.match.decision.kind, table.match.decision.source) == (DecisionKind.REVEAL_SAFEGUARD, zrul)
    table.choose()
    assert "Zrul" in table.names(OPPONENT, "hand")


def test_a_broken_safeguard_that_waits_its_turn_can_not_be_taken_by_an_effect():
    trap = card(
        "Trap",
        power=None,
        cost=2,
        abilities=["safeguard_active"],
        effects=[
            {
                "trigger": "play",
                "action": "move",
                "count": 1,
                "side": "own",
                "zone": "safeguards",
                "destination": "graveyard",
            }
        ],
    )
    table, (first, _) = breaks_two(trap)

    table.choose(first)

    assert sorted(table.match.decision.options) == sorted(table.safeguards(3, 4))
