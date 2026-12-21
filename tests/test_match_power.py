"""Power, keywords and costs as they are now: printed, changed by auras, by effects until end of turn, and in battle."""

import itertools
import random

import pytest
from table import BY_NAME, ME, OPPONENT, Table, card, engaged, sick

from clash.cards import Ability, Zone
from clash.rules import (
    AttackDeclared,
    BattleFought,
    Blocked,
    Bonus,
    CardMoved,
    DecisionKind,
    Forecast,
    Payment,
    Phase,
    PowerChanged,
    StatesChanged,
    view_for,
)
from clash.rules.match import Modifier

GOLEM = card("Golem", power=2000)
FIRE_IMP = card("Fire Imp", power=1000)
WATER_IMP = card("Water Imp", element="Water", power=1000)
FIRE_LORD = card("Fire Lord", power=6000, auras=[{"power": 1000, "element": "Fire", "others_only": True}])
CIRCUIT_DRONE = card("Circuit Drone", power=1000, abilities=["circuit"])
# "Circuit: your Circuit creatures have Defender and +1000 power"
CIRCUIT_RELAY = card(
    "Circuit Relay", power=2000, abilities=["circuit"],
    auras=[{"power": 1000, "abilities": ["defender"], "circuit_only": True}],
)
RAGER = card("Rager", power=2000, bloodthirst=1000)
HORN_CALLER = card("Horn Caller", power=1000, auras=[{"bloodthirst": 500}])
WALL = card("Wall", power=1500, abilities=["defender"], fortify=1500)
SMALL_WALL = card("Small Wall", power=3000, abilities=["defender"])
BIG_WALL = card("Big Wall", power=3500, abilities=["defender"])
BREAKER = card("Breaker", power=5000, guardbreaker=3000)
HUNTER = card("Hunter", power=4500, abilities=["hunter"])
RUSH_GIVER = card("Rush Giver", power=1000, auras=[{"abilities": ["rush"]}])
THINKER = card("Thinker", element="Water", power=2000, auras=[{"cost": -1}])
SPARK = card("Spark", power=None, cost=3)
WATER_SPELL = card("Water Spell", element="Water", power=None, cost=1)
PULSE = card(
    "Pulse",
    power=None,
    cost=2,
    effects=[
        {"trigger": "play", "action": "modify_power", "count": "all", "side": "own", "zone": "battle", "amount": 1500}
    ],
)
STOKER = card(
    "Stoker",
    power=1000,
    effects=[{"trigger": "attack", "action": "modify_power", "count": 1, "itself": True, "amount": 1500}],
)
FREEZE = card(
    "Freeze",
    power=None,
    cost=2,
    effects=[{"trigger": "play", "action": "prevent_blocking", "count": 1, "side": "opponent", "zone": "battle"}],
)


def power(table, player, name):
    return table.match.power(table.find(player, name, "battle"))


def battle_powers(events):
    fought = next(event for event in events if isinstance(event, BattleFought))
    return fought.attacker_power, fought.defender_power


# auras


def test_power_is_printed_while_nothing_changes_it():
    table = Table(mine={"battle": [GOLEM]})

    assert power(table, ME, "Golem") == 2000


def test_aura_raises_the_power_of_its_owners_creatures_that_it_names():
    table = Table(mine={"battle": [FIRE_LORD, FIRE_IMP, WATER_IMP]}, theirs={"battle": [FIRE_IMP]})

    assert power(table, ME, "Fire Imp") == 2000
    assert power(table, ME, "Fire Lord") == 6000
    assert power(table, ME, "Water Imp") == 1000
    assert power(table, OPPONENT, "Fire Imp") == 1000


def test_auras_add_up_and_end_when_their_card_leaves():
    table = Table(mine={"battle": [FIRE_LORD, FIRE_LORD, FIRE_IMP]})
    assert power(table, ME, "Fire Imp") == 3000

    table.match.zones[ME][Zone.BATTLE].pop(0)

    assert power(table, ME, "Fire Imp") == 2000


def test_circuit_aura_works_only_beside_another_circuit_creature_and_includes_its_source():
    alone = Table(mine={"battle": [CIRCUIT_RELAY, GOLEM]})
    linked = Table(mine={"battle": [CIRCUIT_RELAY, CIRCUIT_DRONE, GOLEM]})

    assert power(alone, ME, "Circuit Relay") == 2000
    assert Ability.DEFENDER not in alone.match.abilities(alone.find(ME, "Circuit Relay"))
    assert power(linked, ME, "Circuit Relay") == 3000
    assert power(linked, ME, "Circuit Drone") == 2000
    assert Ability.DEFENDER in linked.match.abilities(linked.find(ME, "Circuit Drone"))
    assert power(linked, ME, "Golem") == 2000


def test_creature_given_defender_by_an_aura_can_block():
    table = Table(Phase.ATTACK, {"battle": [GOLEM]}, {"battle": [CIRCUIT_RELAY, CIRCUIT_DRONE]})

    table.attack_safeguards("Golem", 1)

    assert table.match.decision.kind is DecisionKind.BLOCK
    assert table.option_names() == ["Circuit Drone", "Circuit Relay"]


def test_bloodthirst_counts_only_while_attacking_and_adds_up_with_granted_bloodthirst():
    table = Table(Phase.ATTACK, {"battle": [RAGER, HORN_CALLER]}, {"battle": [engaged(card("Target", power=3500))]})
    assert power(table, ME, "Rager") == 2000

    events = table.attack_creature("Rager", "Target")

    assert battle_powers(events) == (3500, 3500)
    assert table.names(ME, "graveyard") == ["Rager"]


# effects until end of turn


def test_power_given_until_end_of_turn_reaches_only_the_creatures_present_and_ends_with_the_turn():
    table = Table(mine={"hand": [PULSE, FIRE_IMP], "battle": [GOLEM], "mana": ["Zrul"] * 4})
    table.play("Pulse")
    table.play("Fire Imp")
    assert power(table, ME, "Golem") == 3500
    assert power(table, ME, "Fire Imp") == 1000

    table.match.next_phase(ME)
    table.match.end_turn(ME)

    assert power(table, ME, "Golem") == 2000


def test_creature_that_leaves_loses_what_it_was_given_until_end_of_turn():
    table = Table(mine={"hand": [PULSE, "Glynrid"], "battle": [GOLEM], "mana": ["Zrul"] * 4 + ["June"] * 4})
    table.play("Pulse")
    table.play("Glynrid")
    table.choose(table.mine("Golem"))

    table.play("Golem")

    assert power(table, ME, "Golem") == 2000


def test_attack_trigger_can_raise_the_attackers_own_power_for_the_battle():
    table = Table(Phase.ATTACK, {"battle": [STOKER]}, {"battle": [engaged(GOLEM)]})

    events = table.attack_creature("Stoker", "Golem")

    assert battle_powers(events) == (2500, 2000)
    assert table.names(OPPONENT, "graveyard") == ["Golem"]


def test_creature_that_was_prevented_from_blocking_cant_block_until_end_of_turn():
    table = Table(mine={"hand": [FREEZE], "battle": [GOLEM]}, theirs={"battle": [SMALL_WALL, BIG_WALL]})
    table.play("Freeze")
    table.choose(table.theirs("Big Wall"))
    table.match.next_phase(ME)

    table.attack_safeguards("Golem", 1)

    assert table.option_names() == ["Small Wall"]


# keywords in battle


def test_fortify_counts_while_blocking():
    table = Table(Phase.ATTACK, {"battle": [card("Raider", power=2500)]}, {"battle": [WALL]})
    table.attack_safeguards("Raider", 1)

    events = table.choose(table.theirs("Wall"))

    assert battle_powers(events) == (2500, 3000)
    assert table.names(ME, "graveyard") == ["Raider"]
    assert power(table, OPPONENT, "Wall") == 1500


def test_guardbreaker_keeps_creatures_from_blocking_that_have_that_power_or_less_while_they_block():
    table = Table(
        Phase.ATTACK,
        {"battle": [BREAKER]},
        {"battle": [SMALL_WALL, BIG_WALL, card("Thick Wall", power=2000, abilities=["defender"], fortify=2000)]},
    )

    table.attack_safeguards("Breaker", 1)

    # Thick Wall has 4000 while it blocks, and Small Wall stays at its 3000
    assert table.option_names() == ["Big Wall", "Thick Wall"]


def test_hunter_attacks_ready_creatures_with_lower_power_only():
    weaker, equal = card("Weaker", power=4000), card("Equal", power=4500)
    table = Table(
        Phase.ATTACK, {"battle": [HUNTER, GOLEM]}, {"battle": [weaker, equal, engaged(card("Giant", power=9000))]}
    )

    attacks = {attack.attacker: attack for attack in table.match.actions(ME).attacks}

    hunted = {table.theirs("Weaker"), table.theirs("Giant")}
    assert set(attacks[table.mine("Hunter")].creatures) == hunted
    assert set(attacks[table.mine("Golem")].creatures) == {table.theirs("Giant")}


def test_creature_attacked_by_a_hunter_cant_block_its_own_attack():
    prey = card("Prey", power=3000, abilities=["defender"])
    table = Table(Phase.ATTACK, {"battle": [HUNTER]}, {"battle": [prey, SMALL_WALL]})

    table.attack_creature("Hunter", "Prey")

    assert table.option_names() == ["Small Wall"]


def test_double_breaker_breaks_two_safeguards():
    table = Table(Phase.ATTACK, {"battle": [card("Smasher", power=5000, abilities=["double_breaker"])]})

    (attack,) = table.match.actions(ME).attacks

    assert attack.safeguards == 2


def test_rush_given_by_an_aura_allows_attacking_only_while_it_is_given():
    table = Table(Phase.ATTACK, {"battle": [RUSH_GIVER, sick(GOLEM)]})
    golem = table.find(ME, "Golem")
    assert golem.uid in [attack.attacker for attack in table.match.actions(ME).attacks]

    table.match.zones[ME][Zone.BATTLE].remove(table.find(ME, "Rush Giver"))

    assert golem.uid not in [attack.attacker for attack in table.match.actions(ME).attacks]


# costs


def test_spells_cost_less_while_an_aura_lowers_their_cost_but_never_less_than_1():
    table = Table(mine={"battle": [THINKER], "hand": [SPARK, WATER_SPELL, GOLEM]})

    assert table.match.cost(table.find(ME, "Spark", "hand")) == 2
    assert table.match.cost(table.find(ME, "Water Spell", "hand")) == 1
    assert table.match.cost(table.find(ME, "Golem", "hand")) == 1


def test_cost_reductions_add_up():
    table = Table(mine={"battle": [THINKER, THINKER], "hand": [SPARK]})

    assert table.match.cost(table.find(ME, "Spark", "hand")) == 1


def test_lowered_cost_is_what_is_paid_and_still_needs_mana_of_the_spells_element():
    table = Table(mine={"battle": [THINKER], "hand": [SPARK], "mana": ["Zrul", "Zrul", "Volta"]})
    spark = table.find(ME, "Spark", "hand")
    assert spark.uid in table.match.actions(ME).play

    table.match.play_card(ME, spark.uid, table.payment("Spark"))

    assert sum(mana.engaged for mana in table.match.zones[ME][Zone.MANA]) == 2


def test_cheaper_spell_still_needs_mana_of_its_element():
    table = Table(mine={"battle": [THINKER, THINKER], "hand": [SPARK], "mana": ["Volta"]})

    assert table.match.actions(ME).play == ()


@pytest.mark.parametrize("cost", [-1, -3])
def test_cost_auras_leave_creatures_alone(cost):
    table = Table(
        mine={"battle": [card("Discounter", power=1000, auras=[{"cost": cost}])], "hand": [card("Ogre", cost=4)]}
    )

    assert table.match.cost(table.find(ME, "Ogre", "hand")) == 4


# what the view tells about it


def state(table, player, name, viewer=ME, zone="battle"):
    uid = table.find(player, name, zone).uid
    return next(card for card in view_for(table.match, viewer).states if card.uid == uid)


def test_view_tells_the_power_and_keywords_of_creatures_as_they_are_now_with_where_bonuses_come_from():
    table = Table(mine={"hand": [PULSE], "battle": [FIRE_LORD, FIRE_IMP, RAGER]})
    table.play("Pulse")
    lord, pulse = table.mine("Fire Lord"), table.mine("Pulse", "graveyard")

    imp = state(table, ME, "Fire Imp", viewer=OPPONENT)

    assert imp.power == 1000 + 1000 + 1500
    assert set(imp.bonuses) == {Bonus(lord, 1000, until_end_of_turn=False), Bonus(pulse, 1500, until_end_of_turn=True)}
    assert state(table, ME, "Rager").bloodthirst == 1000


def test_view_tells_keywords_given_by_auras_and_who_cant_block():
    table = Table(mine={"hand": [FREEZE], "battle": [CIRCUIT_RELAY, CIRCUIT_DRONE]}, theirs={"battle": [SMALL_WALL]})
    table.play("Freeze")
    table.choose(table.theirs("Small Wall"))

    assert Ability.DEFENDER in state(table, ME, "Circuit Drone").abilities
    assert state(table, OPPONENT, "Small Wall").cannot_block
    assert not state(table, ME, "Circuit Drone").cannot_block


def test_view_tells_the_cost_of_cards_in_the_own_hand_only():
    table = Table(mine={"battle": [THINKER], "hand": [SPARK]})
    spark = table.find(ME, "Spark", "hand").uid

    assert state(table, ME, "Spark", zone="hand").cost == 2
    assert spark not in {card.uid for card in view_for(table.match, OPPONENT).states}


def test_attack_tells_the_outcome_of_battling_each_creature_before_effects():
    table = Table(
        Phase.ATTACK,
        {"battle": [RAGER]},
        {"battle": [engaged(GOLEM), engaged(card("Brute", power=3000)), engaged("Araneidae")]},
    )

    (attack,) = table.match.actions(ME).attacks

    assert set(attack.forecasts) == {
        Forecast(table.theirs("Golem"), 3000, 2000, attacker_destroyed=False, defender_destroyed=True),
        Forecast(table.theirs("Brute"), 3000, 3000, attacker_destroyed=True, defender_destroyed=True),
        Forecast(table.theirs("Araneidae"), 3000, 1000, attacker_destroyed=True, defender_destroyed=True),
    }


def test_block_tells_the_outcome_for_each_blocker_with_fortify():
    table = Table(Phase.ATTACK, {"battle": [RAGER]}, {"battle": [WALL, SMALL_WALL]})

    table.attack_safeguards("Rager", 1)

    assert set(table.match.decision.forecasts) == {
        Forecast(table.theirs("Wall"), 3000, 3000, attacker_destroyed=True, defender_destroyed=True),
        Forecast(table.theirs("Small Wall"), 3000, 3000, attacker_destroyed=True, defender_destroyed=True),
    }


def reasons(table, player=ME):
    return {refusal.uid: refusal.reason for refusal in table.match.actions(player).reasons}


def test_view_tells_why_a_card_in_hand_cant_be_played():
    table = Table(
        mine={"hand": [card("Ogre", cost=4), card("Wave", element="Water", cost=1), GOLEM], "mana": ["Zrul", "Zrul"]}
    )

    assert reasons(table) == {
        table.mine("Ogre", "hand"): "Needs 4 mana",
        table.mine("Wave", "hand"): "Needs Water mana",
    }


def test_view_tells_why_a_creature_cant_attack():
    table = Table(
        Phase.ATTACK,
        {
            "battle": [
                engaged(GOLEM),
                sick(FIRE_IMP),
                "Hulor",
                card("Warden Imp", power=1000, abilities=["warden"]),
                RAGER,
            ]
        },
        {"battle": []},
    )

    assert reasons(table) == {
        table.mine("Golem"): "Engaged",
        table.mine("Fire Imp"): "Summoned this turn",
        table.mine("Hulor"): "Can't attack",
        table.mine("Warden Imp"): "Nothing to attack",
    }


@pytest.mark.parametrize("phase", [Phase.MANA, Phase.SUMMON])
def test_view_tells_before_the_attack_phase_why_a_creature_could_not_attack(phase):
    table = Table(phase, {"battle": [engaged(GOLEM), sick(FIRE_IMP), RAGER]})

    assert reasons(table) == {table.mine("Golem"): "Engaged", table.mine("Fire Imp"): "Summoned this turn"}
    assert [attack.attacker for attack in table.match.actions(ME).next_attacks] == [table.mine("Rager")]


def test_view_tells_during_the_mana_phase_what_skipping_it_would_allow():
    ogre = card("Ogre", cost=4)
    table = Table(Phase.MANA, {"hand": [ogre, "Jollish", "Black Plague"], "mana": ["June", "Zrul", engaged("Ejzif")]})

    actions = table.match.actions(ME)

    assert actions.ready_mana == (table.mine("June", "mana"), table.mine("Zrul", "mana"))
    assert reasons(table) == {
        table.mine("Ogre", "hand"): "Needs 4 mana",
        table.mine("Black Plague", "hand"): "Needs 5 mana",
    }
    assert actions.payments == (Payment(table.mine("Jollish", "hand"), (table.mine("June", "mana"),)),)
    assert actions.play == () and actions.attacks == ()


def test_view_tells_during_the_mana_phase_which_spell_would_do_nothing():
    table = Table(Phase.MANA, {"hand": ["Elemental Burn"]})

    assert table.match.actions(ME).without_targets == (table.mine("Elemental Burn", "hand"),)


def test_nothing_is_suggested_once_summoning_is_over_or_for_the_other_player():
    table = Table(Phase.ATTACK, {"hand": ["Jollish"]})

    assert table.match.actions(ME).payments == ()
    assert Table(Phase.SUMMON, {"hand": ["Jollish"]}).match.actions(OPPONENT).payments == ()


def test_view_tells_why_a_target_cant_be_attacked():
    table = Table(
        Phase.ATTACK,
        {"battle": [HUNTER, RAGER, card("Warden Imp", power=1000, abilities=["warden"])]},
        {"battle": [engaged(GOLEM), card("Brute", power=4500), card("Runt", power=500)]},
    )
    found = {
        attack.attacker: {refusal.uid: refusal.reason for refusal in attack.reasons}
        for attack in table.match.actions(ME).attacks
    }
    brute, runt = table.theirs("Brute"), table.theirs("Runt")
    only_creatures = dict.fromkeys(table.safeguards(1, 2, 3, 4, 5), "A Warden only attacks creatures")

    assert found == {
        table.mine("Hunter"): {brute: "Hunter only reaches ready creatures with lower power"},
        table.mine("Rager"): {
            brute: "Only engaged creatures can be attacked",
            runt: "Only engaged creatures can be attacked",
        },
        table.mine("Warden Imp"): {
            brute: "Only engaged creatures can be attacked",
            runt: "Only engaged creatures can be attacked",
        }
        | only_creatures,
    }


def test_view_tells_the_defender_why_a_creature_cant_block():
    walls = [
        card(name, power=power, abilities=["defender"])
        for name, power in (("Able", 3500), ("Weak", 3000), ("Tired", 4000), ("Stunned", 4000))
    ]
    table = Table(
        Phase.ATTACK, {"battle": [BREAKER]}, {"battle": [walls[0], walls[1], engaged(walls[2]), walls[3], GOLEM]}
    )
    table.find(OPPONENT, "Stunned").modifiers = [Modifier(1, prevents_blocking=True)]

    table.attack_safeguards("Breaker", 1)

    decision = table.match.decision
    assert {refusal.uid: refusal.reason for refusal in decision.reasons} == {
        table.theirs("Weak"): "Power 3000 or less can't block it",
        table.theirs("Tired"): "Engaged",
        table.theirs("Stunned"): "Can't block this turn",
        table.theirs("Golem"): "Not a Defender",
    }
    assert view_for(table.match, OPPONENT).decision.reasons == decision.reasons
    assert view_for(table.match, ME).decision.reasons == ()


def test_attacked_defender_is_told_that_it_cant_block_for_itself():
    table = Table(Phase.ATTACK, {"battle": [HUNTER]}, {"battle": [WALL, SMALL_WALL]})

    table.attack_creature("Hunter", "Wall")

    assert [(refusal.uid, refusal.reason) for refusal in table.match.decision.reasons] == [
        (table.theirs("Wall"), "It is being attacked")
    ]


# the suggested payment


@pytest.mark.parametrize(
    ("hand", "mana", "paid"),
    [
        # Cyclonius is Air and costs 3. Nobody else needs anything, so the most plentiful pays
        (["Cyclonius"], ["Flux", "June", "Zrul", "June", "June"], [0, 1, 3]),
        # Jollish still needs its Water
        (["Cyclonius", "Jollish"], ["Flux", "June", "Zrul", "Ejzif"], [0, 2, 3]),
        (["Cyclonius", "Jollish"], ["June", "Volta", "Zrul", "Zrul"], [1, 2, 3]),
        # two need Water and one Fire, so Fire is given up
        (
            ["Cyclonius", "Jollish", "Jollish", card("Spit", element="Fire")],
            ["Flux", "Flux", "Zrul", "June"],
            [0, 1, 2],
        ),
        # what couldn't be paid for afterwards keeps nothing
        (["Cyclonius", "Orkallion"], ["Flux", "June", "Zrul"], [0, 1, 2]),
        # engaged mana pays nothing
        (["Cyclonius"], [engaged("Flux"), "June", "June", "Volta"], [1, 2, 3]),
    ],
)
def test_suggested_payment_keeps_the_elements_that_the_rest_of_the_hand_needs(hand, mana, paid):
    table = Table(mine={"hand": hand, "mana": mana})
    uids = [instance.uid for instance in table.match.zones[ME][Zone.MANA]]

    suggested = {payment.uid: payment.mana for payment in table.match.actions(ME).payments}

    assert suggested[table.mine("Cyclonius", "hand")] == tuple(uids[index] for index in paid)


def test_suggested_payment_follows_a_lowered_cost():
    table = Table(mine={"hand": [SPARK], "battle": [THINKER], "mana": ["Zrul", "Zrul", "Zrul"]})

    [payment] = table.match.actions(ME).payments

    assert len(payment.mana) == 2


def test_no_other_payment_leaves_more_of_the_hand_playable():
    """Against every way to pay, on small random tables."""
    rng = random.Random(11)
    elements = {"Air": "Flux", "Earth": "Terrane", "Ether": "Ejzif", "Fire": "Zrul", "Water": "June"}
    compared = 0
    for _ in range(1_500):
        hand = [
            card(f"Card {index}", element=rng.choice(list(elements)), cost=rng.randint(1, 4))
            for index in range(rng.randint(1, 5))
        ]
        mana = [elements[rng.choice(list(elements))] for _ in range(rng.randint(1, 7))]
        table = Table(mine={"hand": hand, "mana": mana})
        ready = table.match.zones[ME][Zone.MANA]
        in_hand = table.match.zones[ME][Zone.HAND]

        def playable_after(paying, paid):
            left = [instance for instance in ready if instance.uid not in paid]
            kinds = {instance.card.element for instance in left}
            return sum(
                other is not paying and other.card.cost <= len(left) and other.card.element in kinds
                for other in in_hand
            )

        payments = table.match.actions(ME).payments
        assert [payment.uid for payment in payments] == list(table.match.actions(ME).play)
        for payment in payments:
            paying = next(instance for instance in in_hand if instance.uid == payment.uid)
            ways = [
                {instance.uid for instance in way}
                for way in itertools.combinations(ready, paying.card.cost)
                if any(instance.card.element == paying.card.element for instance in way)
            ]
            assert set(payment.mana) in ways
            assert playable_after(paying, set(payment.mana)) == max(playable_after(paying, way) for way in ways)
            compared += 1
    assert compared > 1_000


def test_view_tells_which_playable_cards_would_find_no_target():
    plague = "Black Plague"
    table = Table(mine={"hand": [plague, "Glynrid", "Jollish"]})

    assert table.match.actions(ME).without_targets == (table.mine(plague, "hand"),)


NO_CREATURE = {"mana": ["Zrul"]}
WEAK_CREATURE = {"battle": ["Volta"]}
STRONG_CREATURE = {"battle": ["Eliondrox"]}


@pytest.mark.parametrize(
    ("spell", "theirs", "does_nothing"),
    [
        ("Cataclysm", {}, True),
        ("Cataclysm", NO_CREATURE, False),
        ("Cataclysm", WEAK_CREATURE, False),
        ("Cataclysm", STRONG_CREATURE, False),
        ("Tsunami", {}, True),
        ("Tsunami", NO_CREATURE, True),
        ("Tsunami", WEAK_CREATURE, False),
        ("Decadence of Life", NO_CREATURE, True),
        ("Decadence of Life", STRONG_CREATURE, False),
        ("Black Plague", NO_CREATURE, True),
        ("Black Plague", STRONG_CREATURE, False),
        ("Elemental Burn", STRONG_CREATURE, True),
        ("Elemental Burn", WEAK_CREATURE, False),
    ],
)
def test_spell_is_without_targets_only_if_all_of_it_would_do_nothing(spell, theirs, does_nothing):
    table = Table(mine={"hand": [spell]}, theirs=theirs)

    assert table.match.actions(ME).without_targets == ((table.mine(spell, "hand"),) if does_nothing else ())


DRAWS = {"trigger": "play", "action": "draw", "count": 1}
MILLS = {"trigger": "play", "action": "move", "count": 2, "side": "own", "zone": "deck", "destination": "graveyard"}
DISCARDS = {
    "trigger": "play",
    "action": "move",
    "count": 1,
    "side": "opponent",
    "zone": "hand",
    "destination": "graveyard",
    "at_random": True,
}
FINDS_A_SPELL = {"trigger": "play", "action": "search", "count": 1, "side": "own", "zone": "deck", "card_type": "spell"}
DISCARDS_A_SPELL = DISCARDS | {"card_type": "spell"}


@pytest.mark.parametrize(
    ("effects", "deck", "their_hand", "does_nothing"),
    [
        ([DRAWS], [], [], True),
        ([DRAWS], ["Flux"], [], False),
        ([MILLS], [], [], True),
        ([MILLS], ["Flux"], [], False),
        ([DISCARDS], ["Flux"], [], True),
        ([DISCARDS], [], ["Flux"], False),
        ([DISCARDS, DRAWS], ["Flux"], [], False),
        ([DISCARDS, DRAWS], [], [], True),
        # whether there is a spell among them is secret, so only whether there are cards counts
        ([FINDS_A_SPELL], ["Flux"], [], False),
        ([DISCARDS_A_SPELL], [], ["Flux"], False),
        ([], [], [], False),
    ],
)
def test_effects_on_decks_and_hands_find_nothing_only_where_there_are_no_cards(effects, deck, their_hand, does_nothing):
    trick = card("Trick", power=None, effects=effects)
    table = Table(mine={"hand": [trick], "deck": deck}, theirs={"hand": their_hand})

    assert bool(table.match.actions(ME).without_targets) is does_nothing


def test_view_tells_what_the_next_phase_would_allow():
    mana_phase = Table(Phase.MANA, {"hand": ["Jollish", card("Ogre", cost=11)], "battle": [GOLEM]})
    summon_phase = Table(mine={"battle": [GOLEM, sick(FIRE_IMP)]})

    assert mana_phase.match.actions(ME).next_play == (mana_phase.mine("Jollish", "hand"),)
    assert [attack.attacker for attack in summon_phase.match.actions(ME).next_attacks] == [summon_phase.mine("Golem")]


# the keywords of single cards


def test_spark_skitterer_has_1500_power_and_500_more_while_attacking():
    table = Table(Phase.ATTACK, {"battle": ["Spark Skitterer"]}, {"battle": [engaged(card("Equal", power=2000))]})

    assert power(table, ME, "Spark Skitterer") == 1500
    table.attack_creature("Spark Skitterer", "Equal")

    assert table.names(ME, "graveyard") == ["Spark Skitterer"]
    assert table.names(OPPONENT, "graveyard") == ["Equal"]


# the power printed on each, and what it has while blocking
FORTIFIED = [("Aegis Drifter", 1500, 3000), ("Aegis-Plate Rhino", 2500, 4000), ("Bastion Cub", 1500, 2000)]


@pytest.mark.parametrize("name, printed, blocking", FORTIFIED)
def test_defender_with_fortify_is_stronger_while_it_blocks(name, printed, blocking):
    attacker = card("Attacker", power=blocking)
    table = Table(Phase.ATTACK, {"battle": [attacker]}, {"battle": [name]})

    assert power(table, OPPONENT, name) == printed
    table.attack_safeguards("Attacker", 1)
    table.choose(table.theirs(name))

    assert table.names(ME, "graveyard") == ["Attacker"]
    assert table.names(OPPONENT, "graveyard") == [name]


@pytest.mark.parametrize("name, limit", [("Goliath Breaker", 3000)])
def test_guardbreaker_card_can_only_be_blocked_by_more_power_than_its_limit(name, limit):
    walls = [card("At", power=limit, abilities=["defender"]), card("Over", power=limit + 500, abilities=["defender"])]
    table = Table(Phase.ATTACK, {"battle": [name]}, {"battle": [*walls, "Bastion Cub"]})

    table.attack_safeguards(name, 1, 2)

    assert table.option_names() == ["Over"]


@pytest.mark.parametrize("name, limit", [("Ironbark Crusher", 2000), ("Iron-Vane Weathercock", 3000)])
def test_guardbreaker_card_that_breaks_one_safeguard_can_only_be_blocked_by_more_power_than_its_limit(name, limit):
    walls = [card("At", power=limit, abilities=["defender"]), card("Over", power=limit + 500, abilities=["defender"])]
    table = Table(Phase.ATTACK, {"battle": [name]}, {"battle": walls})

    table.attack_safeguards(name, 1)

    assert table.option_names() == ["Over"]


def test_bastion_cub_can_not_attack():
    table = Table(Phase.ATTACK, {"battle": ["Bastion Cub"]})

    assert not table.match.actions(ME).attacks


def test_block_is_reported_with_the_power_of_the_blocker():
    table = Table(Phase.ATTACK, {"battle": ["Eliondrox"]}, {"battle": ["Aegis Drifter"]})
    table.attack_safeguards("Eliondrox", 1, 2)

    events = table.choose(table.theirs("Aegis Drifter"))

    [blocked] = [event for event in events if isinstance(event, Blocked)]
    assert blocked.blocker_power == 3000


def test_attack_is_reported_with_the_power_of_the_attacker():
    table = Table(Phase.ATTACK, {"battle": ["Qroax"]}, {"battle": [engaged("Jollish")]})

    events = table.attack_creature("Qroax", "Jollish")

    [declared] = [event for event in events if isinstance(event, AttackDeclared)]
    assert declared.attacker_power == 3000


@pytest.mark.parametrize(
    ("name", "mana", "enemy", "power"),
    [
        ("Ironbark Crusher", 5, "Hulor", 4000),
        ("Ironbark Crusher", 6, "Hulor", 6000),
        ("Thistledown Swarm", 5, "Hulor", 1500),
        ("Thistledown Swarm", 5, engaged("Hulor"), 3000),
    ],
)
def test_attack_is_forecast_and_declared_with_the_bonus_that_the_attack_itself_will_give(name, mana, enemy, power):
    table = Table(Phase.ATTACK, {"battle": [name], "mana": ["Zrul"] * mana}, {"battle": [enemy]})

    [attack] = table.match.actions(ME).attacks
    events = table.attack_safeguards(name, 1)

    [declared] = [event for event in events if isinstance(event, AttackDeclared)]
    assert (attack.power, declared.attacker_power) == (power, power)


def test_power_changed_carries_the_power_that_each_creature_has_afterwards():
    table = Table(
        mine={"hand": ["Overdrive Pulse"], "battle": ["Zrul", "Flux"]},
        theirs={"battle": [card("Foe", power=2000)]},
    )

    events = table.play("Overdrive Pulse")

    [changed] = [event for event in events if isinstance(event, PowerChanged)]
    assert (changed.uids, changed.powers) == ((table.mine("Zrul"), table.mine("Flux")), (4500, 5500))


# the cards with Circuit and auras


def beside(*names):
    """A table with these creatures on my side, summoned earlier."""
    return Table(Phase.SUMMON, {"battle": list(names)})


@pytest.mark.parametrize(
    ("lord", "kin", "other"),
    [
        ("Ignis Core Sovereign", "Zrul", "Jollish"),
        ("Apex Vault Titan", "Terrane", "Zrul"),
        ("Stormwake Albatross", "Flux", "Zrul"),
        ("Abyssal Necrolord", "Araneidae", "Zrul"),
    ],
)
def test_lords_raise_the_other_creatures_of_their_element(lord, kin, other):
    table = beside(lord, kin, other)

    printed = {name: BY_NAME[name].power for name in (lord, kin, other)}
    assert power(table, ME, kin) == printed[kin] + 1000
    assert power(table, ME, other) == printed[other]
    assert power(table, ME, lord) == printed[lord]


@pytest.mark.parametrize(
    ("relay", "gained"),
    [("Synapse Relay", Ability.UNBLOCKABLE), ("Coven Hex-Relay", Ability.BANE), ("Gale-Spur Artificer", Ability.RUSH),
     ("Monolith Relay", Ability.DEFENDER)],
)  # fmt: skip
def test_relays_give_their_ability_to_circuit_creatures_only_beside_one(relay, gained):
    alone = beside(relay, "Zrul")
    linked = beside(relay, "Ember Node", "Hulor")

    assert gained not in alone.match.abilities(alone.find(ME, relay))
    assert gained in linked.match.abilities(linked.find(ME, relay))
    assert gained in linked.match.abilities(linked.find(ME, "Ember Node"))
    assert gained not in linked.match.abilities(linked.find(ME, "Hulor")) or gained is Ability.DEFENDER


def test_arc_furnace_relay_gives_bloodthirst_and_monolith_relay_power():
    table = beside("Arc-Furnace Relay", "Monolith Relay", "Zrul")

    relay = table.find(ME, "Arc-Furnace Relay")
    assert (table.match.bloodthirst(relay), power(table, ME, "Arc-Furnace Relay")) == (1500, 4000)
    assert table.match.bloodthirst(table.find(ME, "Zrul")) == 0
    assert power(table, ME, "Zrul") == 3000


@pytest.mark.parametrize(("partner", "expected"), [("Zrul", 1000), ("Cryo-Lens Node", 2500)])
def test_ember_node_grows_when_it_attacks_only_beside_a_circuit_creature(partner, expected):
    table = Table(Phase.ATTACK, {"battle": ["Ember Node", partner]})

    table.attack_safeguards("Ember Node", 1)

    assert power(table, ME, "Ember Node") == expected


def summoned(name, *battle, theirs=(), **zones):
    table = Table(mine={"hand": [name], "battle": list(battle)} | zones, theirs={"battle": list(theirs)})
    table.play(name)
    return table


@pytest.mark.parametrize(
    "name", ["Slag-Coil Runner", "Cryo-Lens Node", "Moss-Core Drone", "Thimble-Gale Moth", "Flesh-Weaver Acolyte"]
)
def test_summoning_a_circuit_creature_alone_does_nothing_more_and_is_not_warned_about(name):
    table = Table(mine={"hand": [name], "graveyard": ["Jollish"]})
    before = len(table.names(ME, "hand")), len(table.names(ME, "mana"))

    [uid] = [table.mine(name, "hand")]
    assert uid not in table.match.actions(ME).without_targets
    table.play(name)

    assert table.match.decision is None
    assert (len(table.names(ME, "hand")), len(table.names(ME, "mana"))) == (before[0] - 1, before[1])


def test_slag_coil_runner_destroys_a_creature_of_2000_or_less():
    table = summoned("Slag-Coil Runner", "Ember Node", theirs=["Qroax", "Zrul"])

    assert table.option_names() == ["Qroax"]


def test_cryo_lens_node_draws_and_moss_core_drone_fills_the_mana_zone():
    drawn = summoned("Cryo-Lens Node", "Ember Node", deck=["Zrul", "Hulor"])
    filled = summoned("Moss-Core Drone", "Ember Node", deck=["Zrul", "Hulor"])

    assert drawn.names(ME, "hand") == ["Zrul"]
    assert filled.names(ME, "mana")[-1] == "Zrul"


def test_thimble_gale_moth_engages_a_creature_of_3000_or_less():
    table = summoned("Thimble-Gale Moth", "Ember Node", theirs=["Zrul", "Goliath Breaker"])

    assert table.option_names() == ["Zrul"]


def test_flesh_weaver_acolyte_revives_a_creature_of_cost_1():
    table = summoned("Flesh-Weaver Acolyte", "Ember Node", graveyard=["Jollish", "Zrul"])

    assert table.option_names() == ["Jollish"]


@pytest.mark.parametrize(("name", "element"), [("Abyssal Necrolord", "Ether")])
def test_abyssal_necrolord_revives_a_creature_of_cost_5_or_less(name, element):
    table = summoned(name, graveyard=["Terrane", "Rockoz"])

    assert table.option_names() == ["Terrane"]


def test_pulse_skimmer_looks_at_a_safeguard_when_it_attacks():
    table = Table(Phase.ATTACK, {"battle": ["Pulse Skimmer", "Ember Node"]})

    table.attack_safeguards("Pulse Skimmer", 1)

    assert (table.match.decision.kind, table.match.decision.maximum) == (DecisionKind.LOOK, 1)


def test_brass_chime_starling_returns_an_engaged_creature_when_it_attacks():
    theirs = {"battle": [engaged("Zrul"), "Qroax"]}
    table = Table(Phase.ATTACK, {"battle": ["Brass-Chime Starling", "Ember Node"]}, theirs)

    table.attack_safeguards("Brass-Chime Starling", 1)

    assert table.option_names() == ["Zrul"]


@pytest.mark.parametrize("partner", ["Ember Node", "Zrul"])
def test_tectonic_node_and_ossuary_wisp_act_on_their_destruction_only_beside_a_circuit_creature(partner):
    node = Table(Phase.ATTACK, {"battle": ["Tectonic Node", partner]}, {"battle": [engaged("Goliath Breaker")]})
    wisp = Table(Phase.ATTACK, {"battle": ["Ossuary Wisp", partner]}, {"battle": [engaged("Zrul")], "hand": ["Flux"]})

    node.attack_creature("Tectonic Node", "Goliath Breaker")
    wisp.attack_creature("Ossuary Wisp", "Zrul")

    linked = partner == "Ember Node"
    assert len(node.names(ME, "safeguards")) == 5 + linked
    assert wisp.names(OPPONENT, "graveyard") == (["Flux"] if linked else [])


def test_stormwake_albatross_engages_every_enemy_creature():
    table = summoned("Stormwake Albatross", theirs=["Zrul", "Goliath Breaker"])

    assert all(card.engaged for card in table.match.zones[OPPONENT][Zone.BATTLE])


def test_hydro_glyph_savant_makes_spells_cheaper():
    table = Table(mine={"battle": ["Hydro-Glyph Savant"], "hand": ["Deep Scan", "Zrul"]})

    assert table.match.cost(table.find(ME, "Deep Scan")) == 2
    assert table.match.cost(table.find(ME, "Zrul")) == 3


# what auras change is told at the step that changes it


def told(events):
    """For each report, the powers by card number."""
    return [{state.uid: state.power for state in event.states} for event in events if isinstance(event, StatesChanged)]


def test_states_are_reported_as_soon_as_the_source_of_an_aura_arrives():
    table = Table(mine={"hand": ["Ignis Core Sovereign"], "battle": ["Zrul"]})
    zrul = table.mine("Zrul")

    events = table.play("Ignis Core Sovereign")

    report = next(index for index, event in enumerate(events) if isinstance(event, StatesChanged))
    arrival = next(index for index, event in enumerate(events) if isinstance(event, CardMoved))
    assert report == arrival + 1
    assert told(events)[0][zrul] == 4000


def test_states_are_reported_as_soon_as_a_circuit_is_broken():
    table = Table(Phase.ATTACK, {"battle": ["Ember Node", "Monolith Relay"]}, {"battle": [engaged("Goliath Breaker")]})
    node = table.mine("Ember Node")

    events = table.attack_creature("Monolith Relay", "Goliath Breaker")

    assert told(events)[-1][node] == 1000
    report = [event for event in events if isinstance(event, StatesChanged)][-1]
    assert not next(state for state in report.states if state.uid == node).circuit
