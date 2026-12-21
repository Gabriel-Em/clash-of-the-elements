import pytest
from table import ME, OPPONENT, Table, card, engaged, sick

from clash.rules import AttackTarget, BattleFought, DecisionKind, IllegalMove, Phase


def attack_table(mine, theirs=(), **their_zones):
    return Table(Phase.ATTACK, {"battle": mine}, {"battle": list(theirs)} | their_zones)


def survivors(table):
    return table.names(ME, "battle"), table.names(OPPONENT, "battle")


# battles


@pytest.mark.parametrize(
    ("attacker", "target", "expected"),
    [
        ("Flux", "Baraq", (["Flux"], [])),  # 4000 against 3500
        ("Orkallion", "Baraq", ([], ["Baraq"])),  # 3000 against 3500
        ("Orkallion", "Zrul", ([], [])),  # 3000 each
        ("Qroax", "Cyclonius", (["Qroax"], [])),  # 2000 + 1000 against 2500
        ("Qroax", "Zrul", ([], [])),  # 2000 + 1000 against 3000
        ("Cyclonius", "Qroax", (["Cyclonius"], [])),  # no bonus while defending: 2500 against 2000
        ("Araneidae", "Eliondrox", ([], [])),  # 1000 against 8000
        ("Rockoz", "Araneidae", ([], [])),  # 6000 against 1000
        ("Araneidae", "Ejzif", ([], [])),  # 1000 against 500
        ("Araneidae", "Araneidae", ([], [])),
    ],
)
def test_battle(attacker, target, expected):
    table = attack_table([attacker], [engaged(target)])

    table.attack_creature(attacker, target)

    remaining = (
        table.names(ME, "battle") + [n for n in table.names(ME, "hand")],  # Flux returns to hand when it survives
        table.names(OPPONENT, "battle"),
    )
    assert remaining == expected
    lost_mine = [] if expected[0] else [attacker]
    lost_theirs = [] if expected[1] else [target]
    assert (table.names(ME, "graveyard"), table.names(OPPONENT, "graveyard")) == (lost_mine, lost_theirs)


def test_attacking_engages_the_creature_and_it_attacks_only_once():
    table = attack_table(["Orkallion"])

    table.attack_safeguards("Orkallion", 1)
    table.choose()

    assert table.find(ME, "Orkallion").engaged
    with pytest.raises(IllegalMove):
        table.attack_safeguards("Orkallion", 2)


def test_ready_creatures_cannot_be_attacked():
    table = attack_table(["Flux"], ["Ejzif"])

    with pytest.raises(IllegalMove):
        table.attack_creature("Flux", "Ejzif")


@pytest.mark.parametrize("attacker", [sick("Flux"), engaged("Flux"), "Hulor", "Tsunami"])
def test_creature_that_cannot_attack(attacker):
    table = attack_table([attacker], [engaged("Ejzif")])
    name = attacker if isinstance(attacker, str) else attacker[0]

    with pytest.raises(IllegalMove):
        table.attack_safeguards(name, 1)
    with pytest.raises(IllegalMove):
        table.attack_creature(name, "Ejzif")


def test_opponents_creatures_cannot_be_used_to_attack():
    table = attack_table([], ["Flux"])

    with pytest.raises(IllegalMove):
        table.match.attack_safeguards(ME, table.theirs("Flux"), table.safeguards(1))


def test_creature_that_only_attacks_creatures():
    table = attack_table(["Jugguro, The Protector"], [engaged("Ejzif")])

    with pytest.raises(IllegalMove):
        table.attack_safeguards("Jugguro, The Protector", 1)
    table.attack_creature("Jugguro, The Protector", "Ejzif")

    assert survivors(table) == (["Jugguro, The Protector"], [])


def test_creature_that_only_attacks_creatures_cannot_win_the_match():
    table = attack_table(["Jugguro, The Protector"], safeguards=[])

    with pytest.raises(IllegalMove):
        table.attack_player("Jugguro, The Protector")


def test_creature_can_attack_the_turn_it_is_summoned_only_if_its_card_says_so():
    table = Table(mine={"hand": ["Zrul", "Orkallion"]})
    table.play("Zrul")
    table.play("Orkallion")
    table.match.next_phase(ME)

    assert [attack.attacker for attack in table.match.actions(ME).attacks] == [table.mine("Zrul", "battle")]


# safeguards


def test_broken_safeguard_goes_to_its_owners_hand():
    table = attack_table(["Orkallion"], safeguards=["Flux", "Baraq", "June"])

    table.attack_safeguards("Orkallion", 2)
    decision = table.match.decision
    assert (decision.kind, decision.player) == (DecisionKind.REVEAL_SAFEGUARD, OPPONENT)
    assert decision.revealed_card == 1  # Baraq
    assert decision.options == ()
    table.choose()

    assert table.names(OPPONENT, "hand") == ["Baraq"]
    assert table.names(OPPONENT, "safeguards") == ["Flux", "June"]
    assert table.find(OPPONENT, "Baraq").safeguard_number is None
    assert table.safeguards(1, 3) == [table.theirs("Flux", "safeguards"), table.theirs("June", "safeguards")]


@pytest.mark.parametrize("numbers", [(), (1, 2)])
def test_ordinary_creature_breaks_exactly_one_safeguard(numbers):
    table = attack_table(["Flux"])

    with pytest.raises(IllegalMove):
        table.attack_safeguards("Flux", *numbers)


def test_breaker_must_choose_two_different_safeguards():
    table = attack_table(["Rockoz"])
    first = table.safeguards(1)[0]

    for uids in ([first], [first, first], table.safeguards(1, 2, 3), [first, 99999]):
        with pytest.raises(IllegalMove):
            table.match.attack_safeguards(ME, table.mine("Rockoz"), uids)


def test_breaker_breaks_the_last_safeguard_alone():
    table = attack_table(["Rockoz"], safeguards=["Flux"])

    table.attack_safeguards("Rockoz", 1)
    table.choose()

    assert table.names(OPPONENT, "hand") == ["Flux"]
    assert table.match.result is None


def test_defender_chooses_the_order_in_which_safeguards_are_revealed():
    table = attack_table(["Rockoz"], safeguards=["Flux", "Baraq", "June"])
    flux, june = table.safeguards(1, 3)

    table.attack_safeguards("Rockoz", 1, 3)
    assert table.match.decision.kind is DecisionKind.ORDER_SAFEGUARDS
    assert table.match.decision.player == OPPONENT
    for wrong in ([june], [june, june], [june, flux, flux]):
        with pytest.raises(IllegalMove):
            table.choose(*wrong)
    table.choose(june, flux)

    assert table.match.decision.revealed_card == 24  # June
    table.choose()
    assert table.match.decision.revealed_card == 4  # Flux
    table.choose()
    assert table.names(OPPONENT, "hand") == ["June", "Flux"]
    assert table.match.decision is None


def test_safeguard_active_card_can_be_played_for_free():
    table = attack_table(["Orkallion", "Flux"], safeguards=["Decadence of Life"], mana=[])
    spell = table.theirs("Decadence of Life", "safeguards")

    table.attack_safeguards("Orkallion", 1)
    assert table.match.decision.options == (spell,)
    table.choose(spell)

    # the spell's owner now picks one of the attacking player's creatures
    assert table.match.decision.player == OPPONENT
    assert table.option_names() == ["Flux", "Orkallion"]
    table.choose(table.mine("Flux"))

    assert table.names(ME, "battle") == ["Orkallion"]
    assert "Flux" in table.names(ME, "mana")
    assert table.names(OPPONENT, "battle") == []
    assert table.names(OPPONENT, "graveyard") == ["Decadence of Life"]
    assert table.match.actions(ME).end_turn


def test_safeguard_active_card_can_be_taken_to_hand():
    table = attack_table(["Orkallion"], safeguards=["Decadence of Life"])

    table.attack_safeguards("Orkallion", 1)
    table.choose()

    assert table.names(OPPONENT, "hand") == ["Decadence of Life"]
    assert table.names(ME, "battle") == ["Orkallion"]


def test_card_without_safeguard_active_cannot_be_played_from_a_safeguard():
    table = attack_table(["Orkallion"], safeguards=["Jollish"])
    table.attack_safeguards("Orkallion", 1)

    with pytest.raises(IllegalMove):
        table.choose(table.theirs("Jollish", "safeguards"))


def test_second_safeguard_still_breaks_after_the_attacker_is_removed():
    table = attack_table(["Rockoz"], safeguards=["Decadence of Life", "Flux"])
    spell, flux = table.safeguards(1, 2)

    table.attack_safeguards("Rockoz", 1, 2)
    table.choose(spell, flux)
    table.choose(spell)
    table.choose(table.mine("Rockoz"))
    table.choose()

    assert table.names(ME, "battle") == []
    assert table.names(OPPONENT, "hand") == ["Flux"]
    assert table.names(OPPONENT, "safeguards") == []


def test_crushed_safeguards_go_to_the_graveyard_and_cannot_be_activated():
    table = attack_table(["Eliondrox"], safeguards=["Decadence of Life", "Flux", "June"])

    table.attack_safeguards("Eliondrox", 1, 2)

    # nothing to decide: the order makes no difference when the cards cannot be activated
    assert table.match.decision is None
    assert sorted(table.names(OPPONENT, "graveyard")) == ["Decadence of Life", "Flux"]
    assert table.names(OPPONENT, "hand") == []
    assert table.names(OPPONENT, "safeguards") == ["June"]


# attacking the player


def test_unblocked_attack_on_a_player_without_safeguards_wins():
    table = attack_table(["Orkallion"], safeguards=[])

    table.attack_player("Orkallion")

    assert (table.match.result.winner, table.match.result.reason) == (ME, "attack")


def test_player_with_safeguards_cannot_be_attacked():
    table = attack_table(["Orkallion"], safeguards=["Flux"])

    with pytest.raises(IllegalMove):
        table.attack_player("Orkallion")


def test_next_creature_can_win_after_the_last_safeguard_broke():
    table = attack_table(["Orkallion", "Zrul"], safeguards=["Flux"])

    table.attack_safeguards("Orkallion", 1)
    table.choose()
    table.attack_player("Zrul")

    assert table.match.result.winner == ME


# blocking


def test_both_players_see_what_is_being_attacked_while_blocking_is_decided():
    table = attack_table(["Rockoz", "Zrul", "Volta"], ["Hulor", engaged("Baraq")])
    table.attack_safeguards("Rockoz", 2, 4)
    for player in (ME, OPPONENT):
        decision = table.match.decision.seen_by(player)
        assert (decision.source, decision.attack_target) == (table.mine("Rockoz"), AttackTarget.SAFEGUARDS)
        assert decision.attacked == tuple(table.safeguards(2, 4))
    table.choose(table.theirs("Hulor"))

    table = attack_table(["Zrul"], ["Hulor", engaged("Baraq")])
    table.attack_creature("Zrul", "Baraq")
    assert table.match.decision.attack_target is AttackTarget.CREATURE
    assert table.match.decision.attacked == (table.theirs("Baraq"),)

    table = attack_table(["Zrul"], ["Hulor"], safeguards=[])
    table.attack_player("Zrul")
    assert (table.match.decision.attack_target, table.match.decision.attacked) == (AttackTarget.PLAYER, ())


def test_blocker_takes_over_an_attack_on_safeguards():
    table = attack_table(["Zrul"], ["Jugguro, The Protector", "Flux"])

    table.attack_safeguards("Zrul", 1)
    assert table.match.decision.kind is DecisionKind.BLOCK
    assert table.match.decision.player == OPPONENT
    assert table.option_names() == ["Jugguro, The Protector"]
    table.choose(table.theirs("Jugguro, The Protector"))

    assert survivors(table) == ([], ["Jugguro, The Protector", "Flux"])
    assert table.find(OPPONENT, "Jugguro, The Protector").engaged
    assert len(table.names(OPPONENT, "safeguards")) == 5


def test_blocker_takes_over_an_attack_on_a_creature():
    table = attack_table(["Zrul"], [engaged("Ejzif"), "Jugguro, The Protector"])

    table.attack_creature("Zrul", "Ejzif")
    table.choose(table.theirs("Jugguro, The Protector"))

    assert survivors(table) == ([], ["Ejzif", "Jugguro, The Protector"])


def test_blocker_takes_over_an_attack_on_the_player():
    table = attack_table(["Flux"], ["Hulor"], safeguards=[])

    table.attack_player("Flux")
    table.choose(table.theirs("Hulor"))

    assert table.match.result is None
    assert table.names(OPPONENT, "graveyard") == ["Hulor"]


def test_attack_continues_when_the_player_does_not_block():
    table = attack_table(["Zrul"], ["Jugguro, The Protector"], safeguards=[])

    table.attack_player("Zrul")
    table.choose()

    assert table.match.result.winner == ME


def test_unblockable_creature_is_not_offered_for_blocking():
    table = attack_table(["Orkallion"], ["Jugguro, The Protector"], safeguards=[])

    table.attack_player("Orkallion")

    assert table.match.result.winner == ME


def test_engaged_defender_cannot_block():
    table = attack_table(["Zrul"], [engaged("Jugguro, The Protector")], safeguards=[])

    table.attack_player("Zrul")

    assert table.match.result.winner == ME


def test_defender_can_block_on_the_turn_after_it_was_summoned():
    table = attack_table(["Zrul"], [sick("Jugguro, The Protector")], safeguards=[])

    table.attack_player("Zrul")

    assert table.option_names() == ["Jugguro, The Protector"]


def test_defender_blocks_only_once():
    table = attack_table(["Zrul", "Volta"], ["Jugguro, The Protector"], safeguards=[])

    table.attack_player("Zrul")
    table.choose(table.theirs("Jugguro, The Protector"))
    table.attack_player("Volta")

    assert table.match.result.winner == ME


def test_attack_bonus_counts_against_a_blocker():
    table = attack_table(["Qroax"], ["Hulor"])

    table.attack_safeguards("Qroax", 1)
    table.choose(table.theirs("Hulor"))

    assert survivors(table) == ([], [])


def test_only_one_creature_can_block():
    table = attack_table(["Zrul"], ["Rockoz", "Hulor"])
    table.attack_safeguards("Zrul", 1)

    with pytest.raises(IllegalMove):
        table.choose(table.theirs("Rockoz"), table.theirs("Hulor"))


# returning after an attack


def test_flux_returns_to_hand_after_breaking_a_safeguard():
    table = attack_table(["Flux"], safeguards=["June"])

    table.attack_safeguards("Flux", 1)
    assert table.names(ME, "battle") == ["Flux"]
    table.choose()

    assert (table.names(ME, "battle"), table.names(ME, "hand")) == ([], ["Flux"])
    assert not table.find(ME, "Flux").engaged


def test_flux_stays_destroyed_when_it_loses():
    table = attack_table(["Flux"], [engaged("Rockoz")])

    table.attack_creature("Flux", "Rockoz")
    table.choose() if table.match.decision else None

    assert (table.names(ME, "hand"), table.names(ME, "graveyard")) == ([], ["Flux"])


def test_flux_does_not_return_from_the_mana_zone():
    table = attack_table(["Flux"], safeguards=["Decadence of Life"])

    table.attack_safeguards("Flux", 1)
    table.choose(*table.match.decision.options)
    table.choose(table.mine("Flux"))

    assert table.names(ME, "hand") == []
    assert "Flux" in table.names(ME, "mana")


def test_flux_does_not_return_after_blocking_or_being_attacked():
    table = attack_table(["Zrul"], [engaged("Flux")])

    table.attack_creature("Zrul", "Flux")

    assert table.names(OPPONENT, "battle") == ["Flux"]


# winning battles

DRAW_ON_WIN = [{"trigger": "wins_battle", "action": "draw", "count": 1}]


def victor(name, power, **entry):
    return card(name, power=power, effects=DRAW_ON_WIN, **entry)


def hand_sizes(table):
    return len(table.names(ME, "hand")), len(table.names(OPPONENT, "hand"))


def test_attacker_that_destroys_the_creature_it_attacks_wins_the_battle():
    table = attack_table([victor("Champion", 4000)], [engaged("Zrul")])

    table.attack_creature("Champion", "Zrul")

    assert hand_sizes(table) == (1, 0)


def test_creature_that_survives_an_attack_on_it_wins_the_battle():
    table = attack_table(["Qroax"], [engaged(victor("Rampart", 5000))])

    table.attack_creature("Qroax", "Rampart")

    assert hand_sizes(table) == (0, 1)


def test_blocker_that_destroys_the_attacker_wins_the_battle():
    table = attack_table(["Zrul"], [victor("Sentinel", 5000, abilities=["defender"])])
    table.attack_safeguards("Zrul", 1)

    table.choose(table.theirs("Sentinel"))

    assert hand_sizes(table) == (0, 1)


@pytest.mark.parametrize(
    ("champion", "target"),
    [
        (victor("Champion", 3000), engaged("Zrul")),  # a tie destroys both
        (victor("Champion", 9000), engaged("Araneidae")),  # Bane destroys both
        (victor("Champion", 9000, abilities=["bane"]), engaged("Zrul")),
    ],
)
def test_battle_without_a_survivor_has_no_winner(champion, target):
    table = attack_table([champion], [target])

    table.attack_creature("Champion", target[0])

    assert hand_sizes(table) == (0, 0)


def test_breaking_a_safeguard_is_not_winning_a_battle():
    table = attack_table([victor("Champion", 4000)])

    table.attack_safeguards("Champion", 1)
    table.choose()

    assert hand_sizes(table) == (0, 1)


# interrupted attacks

SELF_DESTRUCTING = card(
    "Self-Destructing",
    power=1000,
    effects=[
        {
            "trigger": "attack",
            "action": "destroy",
            "count": "all",
            "side": "both",
            "zone": "battle",
            "card_type": "creature",
            "max_power": 1000,
        }
    ],
)


def test_attack_ends_when_the_attacker_leaves_during_its_own_attack():
    table = attack_table([SELF_DESTRUCTING], [engaged("Zrul")])

    events = table.attack_creature("Self-Destructing", "Zrul")

    assert not [event for event in events if isinstance(event, BattleFought)]
    assert survivors(table) == ([], ["Zrul"])


def test_attack_on_safeguards_ends_when_the_attacker_leaves_during_its_own_attack():
    table = attack_table([SELF_DESTRUCTING])

    table.attack_safeguards("Self-Destructing", 1)

    assert table.match.decision is None
    assert len(table.names(OPPONENT, "safeguards")) == 5


def test_creature_that_leaves_and_comes_back_during_an_attack_on_it_is_no_longer_attacked():
    # destroyed by the attacker's trigger, then brought back by its own
    phoenix = card(
        "Phoenix",
        power=1000,
        effects=[
            {
                "trigger": "destroyed",
                "action": "move",
                "count": 1,
                "side": "own",
                "zone": "graveyard",
                "destination": "battle",
                "card_type": "creature",
            }
        ],
    )
    table = attack_table(["Baraq"], [engaged(phoenix)])
    table.attack_creature("Baraq", "Phoenix")
    table.choose(table.theirs("Phoenix"))

    events = table.choose(table.theirs("Phoenix"))

    assert not [event for event in events if isinstance(event, BattleFought)]
    assert survivors(table) == (["Baraq"], ["Phoenix"])


def test_one_of_two_attacked_safeguards_that_leaves_during_the_attack_leaves_the_other_to_break():
    thief = card(
        "Thief",
        power=5000,
        abilities=["double_breaker"],
        effects=[
            {
                "trigger": "attack",
                "action": "move",
                "count": 1,
                "side": "opponent",
                "zone": "safeguards",
                "destination": "graveyard",
            }
        ],
    )
    table = attack_table([thief])
    first, second = table.safeguards(1, 2)
    table.match.attack_safeguards(ME, table.mine("Thief"), [first, second])
    table.choose(first)

    assert table.match.decision.kind is DecisionKind.REVEAL_SAFEGUARD
    assert table.match.decision.source == second
    table.choose()
    assert len(table.names(OPPONENT, "safeguards")) == 3


def test_rebound_creature_that_left_and_came_back_during_its_attack_stays():
    bouncer = card("Bouncer", power=4000, abilities=["rebound"])
    table = attack_table([bouncer], [engaged("Zrul")])
    bouncer_instance = table.find(ME, "Bouncer")

    table.attack_creature("Bouncer", "Zrul")

    assert bouncer_instance.zone == "hand"


def test_attack_on_the_player_ends_when_they_gained_a_safeguard_meanwhile():
    node = card(
        "Node",
        power=2500,
        effects=[
            {
                "trigger": "destroyed",
                "action": "move",
                "count": 1,
                "side": "own",
                "zone": "deck",
                "destination": "safeguards",
            }
        ],
    )
    table = attack_table(["Baraq"], [node], safeguards=[])
    table.attack_player("Baraq")

    table.choose(table.theirs("Node"))

    assert table.match.result is None
    assert table.names(OPPONENT, "safeguards") == ["Hulor"]
    assert table.match.actions(ME).end_turn


def test_attacker_readied_after_its_attack_can_attack_again():
    duelist = card(
        "Duelist", power=3500, effects=[{"trigger": "wins_battle", "action": "ready", "count": 1, "itself": True}]
    )
    table = attack_table([duelist], [engaged("Zrul"), engaged("Qroax")])

    table.attack_creature("Duelist", "Zrul")

    assert not table.find(ME, "Duelist").engaged
    table.attack_creature("Duelist", "Qroax")
    assert table.names(OPPONENT, "graveyard") == ["Zrul", "Qroax"]


# a creature that leaves during a battle and comes back is another one

COMES_BACK = {
    "trigger": "destroyed",
    "action": "move",
    "count": 1,
    "side": "own",
    "zone": "graveyard",
    "destination": "battle",
    "card_type": "creature",
}
KILLS = {"trigger": "destroyed", "action": "destroy", "count": 1, "side": "opponent", "zone": "battle"}


# each of the two dies, comes back and then asks for a choice, which the attack waits for
def test_attacker_that_dies_and_returns_during_its_attack_no_longer_has_bloodthirst():
    lasting = card("Lasting", power=1000, bloodthirst=2000, effects=[COMES_BACK, KILLS])
    giants = [engaged(card("Giant", power=9000)), card("Other Giant", power=9000)]
    table = Table(Phase.ATTACK, {"battle": [lasting]}, {"battle": giants})

    table.attack_creature("Lasting", "Giant")
    table.choose(table.mine("Lasting", "graveyard"))

    assert table.match.decision
    assert table.match.power(table.find(ME, "Lasting", "battle")) == 1000


def test_blocker_that_dies_and_returns_during_its_block_no_longer_has_fortify():
    wall = card("Lasting Wall", power=1000, abilities=["defender"], fortify=2000, effects=[COMES_BACK, KILLS])
    giants = [card("Giant", power=9000), card("Other Giant", power=9000)]
    table = Table(Phase.ATTACK, {"battle": giants}, {"battle": [wall]})

    table.attack_safeguards("Giant", 1)
    table.choose(table.theirs("Lasting Wall"))
    table.choose(table.theirs("Lasting Wall", "graveyard"))

    assert table.match.decision
    assert table.match.power(table.find(OPPONENT, "Lasting Wall", "battle")) == 1000


def test_what_a_creature_earned_for_itself_is_lost_when_it_leaves_even_if_it_comes_back():
    grows = {"trigger": "wins_battle", "action": "modify_power", "count": 1, "itself": True, "amount": 500}
    winner = card("Winner", power=5000, abilities=["defender"], effects=[COMES_BACK, grows])
    avenger = card("Avenger", power=1000, effects=[KILLS])
    table = Table(Phase.ATTACK, {"battle": [avenger]}, {"battle": [winner]})

    table.attack_safeguards("Avenger", 1)
    # it blocks and wins; what the attacker leaves behind destroys it, and it comes back
    table.choose(table.theirs("Winner"))
    table.choose(table.theirs("Winner"))
    table.choose(table.theirs("Winner", "graveyard"))

    assert table.match.power(table.find(OPPONENT, "Winner", "battle")) == 5000


@pytest.mark.parametrize("name, printed", [("Magma Stalker", 4500), ("Galewing Drake", 3500)])
def test_hunter_card_reaches_ready_creatures_with_lower_power_only(name, printed):
    weaker, equal = card("Weaker", power=printed - 500), card("Equal", power=printed)
    table = Table(Phase.ATTACK, {"battle": [name]}, {"battle": [weaker, equal]})

    [attack] = table.match.actions(ME).attacks

    assert attack.creatures == (table.theirs("Weaker"),)


def test_overclock_drake_attacks_at_once_and_crushes_what_it_breaks():
    table = Table(mine={"hand": ["Overclock Drake"]}, theirs={"safeguards": ["Flare Trap", "Jollish"]})
    table.play("Overclock Drake")
    table.match.next_phase(ME)

    table.attack_safeguards("Overclock Drake", 1)

    assert table.match.decision is None
    assert table.names(OPPONENT, "graveyard") == ["Flare Trap"]
    assert not table.names(OPPONENT, "hand")


def test_leviathan_nexus_breaks_two_safeguards_and_can_not_be_blocked():
    table = Table(Phase.ATTACK, {"battle": ["Leviathan Nexus"]}, {"battle": ["Jugguro, The Protector"]})

    table.attack_safeguards("Leviathan Nexus", 1, 2)

    assert table.match.decision.kind is DecisionKind.ORDER_SAFEGUARDS


# the cards that act on winning a battle, and those that have to attack


def test_pyre_blade_duelist_is_readied_by_winning_and_not_by_breaking_a_safeguard():
    table = attack_table(["Pyre-Blade Duelist"], [engaged("Zrul")])
    table.attack_creature("Pyre-Blade Duelist", "Zrul")
    assert not table.find(ME, "Pyre-Blade Duelist").engaged

    table.attack_safeguards("Pyre-Blade Duelist", 1)
    table.choose()

    assert table.find(ME, "Pyre-Blade Duelist").engaged


def test_abyssal_sentinel_blocks_with_6000_and_draws_for_the_win():
    attacker = card("Attacker", power=5500)
    table = attack_table([attacker], ["Abyssal Sentinel"])
    table.attack_safeguards("Attacker", 1)

    table.choose(table.theirs("Abyssal Sentinel"))

    assert table.names(OPPONENT, "battle") == ["Abyssal Sentinel"]
    assert hand_sizes(table) == (0, 1)


def test_runestone_ram_puts_a_card_into_mana_when_it_wins():
    table = attack_table(["Runestone Ram"], [engaged("Qroax")])

    table.attack_creature("Runestone Ram", "Qroax")

    assert table.names(ME, "mana")[-1] == "Hulor"
    assert len(table.names(ME, "deck")) == 4


def test_diving_bell_ray_returns_an_enemy_creature_when_its_block_wins():
    table = attack_table(["Zrul", "Flux"], ["Diving-Bell Ray"])
    table.attack_safeguards("Zrul", 1)
    table.choose(table.theirs("Diving-Bell Ray"))

    assert table.match.decision.player == OPPONENT
    table.choose(table.mine("Flux"))

    assert table.names(ME, "hand") == ["Flux"]


@pytest.mark.parametrize(("power", "blocks"), [(3000, False), (3500, True)])
def test_forge_breaker_titan_can_not_be_blocked_by_3000_or_less(power, blocks):
    wall = card("Wall", power=power, abilities=["defender"])
    table = attack_table(["Forge-Breaker Titan"], [wall])

    table.attack_safeguards("Forge-Breaker Titan", 1)

    assert (table.match.decision.kind is DecisionKind.BLOCK) is blocks


@pytest.mark.parametrize("name", ["Cinder Charger", "Forge-Breaker Titan", "Ash-Cowl Stalker"])
def test_the_turn_can_not_end_before_a_reckless_card_has_attacked(name):
    table = attack_table([name])

    with pytest.raises(IllegalMove, match=f"{name} has to attack first"):
        table.match.end_turn(ME)


def test_player_is_told_which_creatures_still_have_to_attack():
    table = Table(
        Phase.ATTACK,
        {"battle": ["Cinder Charger", "Zrul", engaged("Ash-Cowl Stalker"), sick("Forge-Breaker Titan")]},
    )
    charger = table.mine("Cinder Charger")

    assert table.match.actions(ME).must_attack == (charger,)

    table.attack_safeguards("Cinder Charger", 1)
    table.choose()

    assert table.match.actions(ME).must_attack == ()
    assert table.match.actions(ME).end_turn


def test_nothing_has_to_attack_before_the_attack_phase():
    table = Table(Phase.SUMMON, {"battle": ["Cinder Charger"]})

    assert table.match.actions(ME).must_attack == ()
