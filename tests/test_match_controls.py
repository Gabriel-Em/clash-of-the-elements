import pytest
from table import BY_NAME, CARDS, ME, OPPONENT, Table, card, engaged, sick

from clash.cards import Action, CardType, Effect, Side, State, Trigger, Zone
from clash.client.board import ATTACKER, CLICKABLE, highlights
from clash.client.hidden_notices import Notice
from clash.client.match_controls import MatchControls
from clash.client.match_moves import Area
from clash.client.match_texts import describe_effect
from clash.client.preferences import SafeguardAsking
from clash.protocol import messages as m
from clash.rules import Phase, view_for

# where the mouse is: on the card, and far enough from it that letting go is meant
HOME, AWAY = (500, 900), (500, 600)


class Player:
    """Plays a match through the controls. What they send goes straight to the rules."""

    def __init__(self, table, number=ME):
        self.table = table
        self.number = number
        self.sent = []
        # what the player was asked to confirm, and what confirming does
        self.asked = []
        # with the cards that were made for the test
        cards = CARDS | {i.card.id: i.card for side in table.match.zones for zone in side.values() for i in zone}
        self.controls = MatchControls(
            cards, view_for(table.match, number), self.sent.append, lambda *question: self.asked.append(question)
        )

    def deliver(self):
        """Carries out the last request and shows the new state."""
        match = self.table.match
        request = self.sent[-1]
        arguments = {
            m.PlayMana: (match.play_mana, lambda r: (r.uid,)),
            m.PlayCard: (match.play_card, lambda r: (r.uid, r.mana, r.advance)),
            m.NextPhase: (match.next_phase, lambda r: ()),
            m.EndTurn: (match.end_turn, lambda r: ()),
            m.AttackCreature: (match.attack_creature, lambda r: (r.attacker, r.target, r.advance)),
            m.AttackSafeguards: (match.attack_safeguards, lambda r: (r.attacker, r.safeguards, r.advance)),
            m.AttackPlayer: (match.attack_player, lambda r: (r.attacker, r.advance)),
            m.Answer: (match.answer, lambda r: (r.chosen,)),
        }
        command, values = arguments[type(request)]
        command(self.number, *values(request))
        self.look()

    def look(self):
        self.controls.set_view(view_for(self.table.match, self.number))

    def buttons(self):
        return {button.text: button.enabled for button in self.controls.buttons}

    def press(self, text):
        button = next(button for button in self.controls.buttons if button.text == text)
        assert button.enabled, f"{text} can't be pressed"
        button.press()

    def click(self, *uids):
        for uid in uids:
            if not self.moves.press(uid, None, HOME):
                self.controls.click(uid)
            self.moves.release(None, HOME)

    @property
    def moves(self):
        return self.controls.moves

    def drop(self, uid, spot):
        self.moves.press(uid, None, HOME)
        self.moves.point(spot, AWAY)
        self.moves.release(spot, AWAY)

    def aim(self, attacker, *targets):
        """Drags an arrow to the first target, and clicks each further one while the arrow follows the mouse."""
        self.drop(attacker, targets[0])
        for target in targets[1:]:
            self.moves.press(target if isinstance(target, int) else None, target, AWAY)

    def confirm_all(self):
        """Answers each question as it comes. Returns what they were about."""
        notices = []
        while self.asked:
            question, proceed = self.asked.pop(0)
            notices.append(question.notice)
            proceed()
        return notices


def attack_player(mine, theirs=(), **their_zones):
    return Player(Table(Phase.ATTACK, {"battle": mine}, {"battle": list(theirs)} | their_zones))


# phases


def test_mana_phase():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq", "Flux"]}))
    table = player.table
    assert player.buttons() == {"Skip mana": True}
    assert set(player.moves.usable) == {table.mine("Baraq"), table.mine("Flux")}

    player.click(table.mine("Baraq"), table.mine("Flux"))
    assert player.moves.holding is None
    player.click(table.mine("Flux"))
    assert player.moves.holding == table.mine("Flux")
    player.moves.press(None, Area.MANA, AWAY)

    assert player.sent == [m.PlayMana(table.mine("Flux"))]
    assert player.buttons() == {}
    assert (player.moves.usable, player.moves.holding) == ((), None)
    player.deliver()
    assert player.buttons() == {"To attack": True}


def test_card_dragged_to_the_mana_zone_becomes_mana():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))

    player.drop(player.table.mine("Baraq"), Area.MANA)

    assert player.sent == [m.PlayMana(player.table.mine("Baraq"))]
    assert player.asked == []


def test_clicking_a_held_card_again_puts_it_back():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    baraq = player.table.mine("Baraq")

    player.click(baraq, baraq)

    assert (player.moves.holding, player.sent) == (None, [])


def test_phase_button_says_what_it_does():
    player = Player(Table(Phase.MANA))
    for button in ("Skip mana", "To attack", "End turn"):
        player.press(button)
        player.deliver()

    assert player.sent == [m.NextPhase(), m.NextPhase(), m.EndTurn()]
    assert player.buttons() == {}
    assert player.controls.prompt == ""


@pytest.mark.parametrize("phase", list(Phase))
def test_nothing_is_said_while_there_is_nothing_to_ask(phase):
    assert Player(Table(phase, {"hand": ["Flux"], "battle": ["Zrul"]})).controls.prompt == ""
    assert Player(Table(phase, {"mana": []})).controls.prompt == ""


def test_only_affordable_cards_light_up_and_only_those_can_be_played():
    player = Player(Table(mine={"hand": ["Jollish", "Baraq"], "mana": ["June"]}))

    assert player.moves.usable == (player.table.mine("Jollish"),)
    player.drop(player.table.mine("Baraq"), Area.BATTLE)

    assert player.sent == []
    assert player.moves.refusal == "Baraq can't be played: needs 7 mana."


# paying


@pytest.mark.parametrize(
    ("mana", "chosen"),
    [
        (["Volta", "June", "June", "June"], [0, 1, 2]),
        (["June", "June", "Volta", "Volta"], [0, 1, 2]),
        (["June", "June", "June", "June", "Volta"], [0, 1, 4]),
        ([engaged("Volta"), "June", engaged("June"), "June", "June", "Volta"], [1, 3, 5]),
        (["June", "Volta", "June"], [0, 1, 2]),
    ],
)
def test_mana_that_will_pay_lights_up_and_pays(mana, chosen):
    # Cyclonius is an Air card of cost 3
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": mana}))
    uids = [card.uid for card in player.table.match.zones[ME]["mana"]]
    player.click(player.table.mine("Cyclonius"))
    assert list(player.moves.paying) == [uids[index] for index in chosen]

    player.moves.press(None, Area.BATTLE, AWAY)
    assert player.confirm_all() == [Notice.AUTOMATIC_PAYMENT]

    player.deliver()
    assert player.table.names(ME, "battle") == ["Cyclonius"]


def test_mana_selected_by_hand_pays_instead():
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": ["June", "June", "June", "Volta", engaged("Volta")]}))
    table = player.table
    junes = [card.uid for card in table.match.zones[ME]["mana"]][:3]
    volta, engaged_volta = [card.uid for card in table.match.zones[ME]["mana"]][3:]
    cyclonius = table.mine("Cyclonius")
    ready = [card.uid for card in table.match.zones[ME]["mana"] if player.moves.takes_click(card.uid)]
    assert ready == [*junes, volta]
    player.click(cyclonius)
    assert list(player.moves.paying) == [junes[0], junes[1], volta]
    player.moves.cancel()

    # without Air mana it does not pay for the card
    player.click(*junes)
    player.click(engaged_volta)
    assert player.moves.selected == junes
    player.drop(cyclonius, Area.BATTLE)
    assert player.moves.refusal == "Cyclonius needs at least one Air mana among what you selected."
    # and neither does more than its cost
    player.click(volta)
    player.drop(cyclonius, Area.BATTLE)
    assert player.moves.refusal == "Cyclonius costs 3 mana and you selected 4."
    player.click(junes[0])
    player.drop(cyclonius, Area.BATTLE)

    assert player.asked == []
    assert player.sent == [m.PlayCard(cyclonius, (junes[1], junes[2], volta))]
    player.deliver()
    assert table.names(ME, "battle") == ["Cyclonius"]
    assert player.moves.selected == []


def test_fewer_than_the_cost_selected_is_refused_every_time():
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": ["Flux"] * 3}))
    player.click(player.table.mine("Flux", "mana"))

    for _ in range(2):
        player.drop(player.table.mine("Cyclonius"), Area.BATTLE)
        assert player.moves.refusal == "Cyclonius costs 3 mana and you selected 1."
        # it snaps back, and the selection stays to be put right
        assert (player.moves.holding, len(player.moves.selected)) == (None, 1)

    assert (player.sent, player.asked) == ([], [])


def test_mana_can_be_selected_while_a_card_is_held():
    player = Player(Table(mine={"hand": ["Jollish"], "mana": ["June", "June"]}))
    second = player.table.match.zones[ME]["mana"][1].uid
    player.click(player.table.mine("Jollish"))

    player.moves.press(second, Area.MANA, AWAY)
    assert player.moves.holding == player.table.mine("Jollish")
    assert list(player.moves.paying) == [second]
    player.moves.press(None, Area.BATTLE, AWAY)

    assert player.sent == [m.PlayCard(player.table.mine("Jollish"), (second,))]


def test_lowered_cost_is_what_has_to_be_selected():
    spark = card("Spark", power=None, cost=3)
    thinker = card("Thinker", element="Water", power=2000, auras=[{"cost": -1}])
    player = Player(Table(mine={"hand": [spark], "battle": [thinker], "mana": ["Zrul"] * 3}))
    player.click(player.table.match.zones[ME]["mana"][0].uid)

    player.drop(player.table.mine("Spark"), Area.BATTLE)

    assert player.moves.refusal == "Spark costs 2 mana and you selected 1."


def test_spell_that_would_find_no_target_is_only_played_once_the_player_confirms():
    player = Player(Table(mine={"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    player.click(*[card.uid for card in player.table.match.zones[ME]["mana"]])
    player.drop(player.table.mine("Elemental Burn"), Area.BATTLE)

    [(question, proceed)] = player.asked
    assert question.notice is Notice.SPELL_WITHOUT_TARGETS
    assert question.text == (
        "Elemental Burn has nothing to target right now, so it would go to the graveyard and do nothing."
    )
    assert player.sent == []

    proceed()
    player.deliver()
    assert player.table.names(ME, "graveyard") == ["Elemental Burn"]


@pytest.mark.parametrize(
    "zones",
    [
        # a target to destroy
        ({"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}, {"battle": ["Flux"]}),
        # a creature lands on the board even with no enemy mana to return
        ({"hand": ["Cyclonius"], "mana": ["Flux"] * 3}, {}),
    ],
    ids=["spell with a target", "creature"],
)
def test_cards_that_do_something_are_played_without_asking_once_their_mana_is_selected(zones):
    mine, theirs = zones
    player = Player(Table(mine=mine, theirs=theirs))
    played = mine["hand"][0]
    paid = [card.uid for card in player.table.match.zones[ME]["mana"]]
    player.click(*paid)

    player.drop(player.table.mine(played, "hand"), Area.BATTLE)

    assert player.asked == []
    assert player.sent == [m.PlayCard(player.table.mine(played, "hand"), tuple(paid))]


def test_automatic_payment_is_explained():
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": ["Flux"] * 3}))

    player.drop(player.table.mine("Cyclonius"), Area.BATTLE)

    [(question, _)] = player.asked
    assert (question.notice, question.title) == (Notice.AUTOMATIC_PAYMENT, "Mana chosen for you")
    assert question.text == (
        "3 mana will pay for Cyclonius. To choose it yourself, select it before you drop the card."
    )


def test_canceling_a_question_changes_nothing():
    player = Player(Table(mine={"hand": ["Cyclonius"]}))
    player.drop(player.table.mine("Cyclonius"), Area.BATTLE)

    player.asked.clear()

    assert player.sent == []
    assert player.buttons() == {"To attack": True}
    assert player.moves.usable == (player.table.mine("Cyclonius"),)


# going on to the summon phase with a drop


@pytest.mark.parametrize(
    ("name", "text", "go_on"),
    [
        ("Zrul", "Summon Zrul and skip putting a card into mana this turn?", "Summon and skip mana"),
        ("Black Plague", "Play Black Plague and skip putting a card into mana this turn?", "Play and skip mana"),
    ],
)
def test_dropping_on_the_battle_zone_during_mana_asks_and_then_skips_mana(name, text, go_on):
    player = Player(Table(Phase.MANA, {"hand": [name]}, {"battle": ["Flux"]}))

    player.drop(player.table.mine(name, "hand"), Area.BATTLE)

    question, _ = player.asked[0]
    assert (question.notice, question.text, question.go_on) == (Notice.SKIP_MANA, text, go_on)
    assert player.sent == []
    player.confirm_all()
    [request] = player.sent
    assert (request.uid, request.advance) == (player.table.mine(name, "hand"), True)
    player.deliver()
    assert player.table.match.phase is Phase.SUMMON


def test_questions_of_one_drop_come_one_after_the_other():
    player = Player(Table(Phase.MANA, {"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    player.drop(player.table.mine("Elemental Burn"), Area.BATTLE)

    for expected in (Notice.SKIP_MANA, Notice.AUTOMATIC_PAYMENT, Notice.SPELL_WITHOUT_TARGETS):
        assert player.sent == []
        [(question, proceed)] = player.asked
        assert question.notice is expected
        player.asked.clear()
        proceed()

    assert player.asked == []
    assert [request.advance for request in player.sent] == [True]


@pytest.mark.parametrize("answered", [0, 1, 2])
def test_canceling_any_of_the_questions_keeps_the_mana_phase(answered):
    player = Player(Table(Phase.MANA, {"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    player.drop(player.table.mine("Elemental Burn"), Area.BATTLE)
    for _ in range(answered):
        _, proceed = player.asked.pop()
        proceed()

    player.asked.clear()

    assert player.sent == []
    assert player.buttons() == {"Skip mana": True}


def test_card_that_cant_be_paid_is_refused_before_anything_is_asked():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"], "mana": ["June"]}))

    player.drop(player.table.mine("Baraq"), Area.BATTLE)

    assert (player.asked, player.sent) == ([], [])
    assert player.moves.refusal == "Baraq can't be played: needs 7 mana."


def test_answer_that_comes_after_the_match_has_gone_on_sends_nothing():
    player = Player(Table(mine={"hand": ["Cyclonius"]}))
    player.drop(player.table.mine("Cyclonius"), Area.BATTLE)
    player.table.match.time_out(ME)
    player.look()

    player.confirm_all()

    assert player.sent == []


@pytest.mark.parametrize(
    ("phase", "area", "reason"),
    [
        (Phase.SUMMON, Area.MANA, "Cards can only become mana during the Mana phase."),
        (Phase.ATTACK, Area.MANA, "Cards can only become mana during the Mana phase."),
        (Phase.ATTACK, Area.BATTLE, "Summoning is over for this turn."),
        (Phase.SUMMON, Area.THEIRS, "Drop a card on your own battle zone to play it."),
        (Phase.SUMMON, None, None),
    ],
)
def test_drop_where_the_card_cant_go_snaps_back_with_the_reason(phase, area, reason):
    player = Player(Table(phase, {"hand": ["Jollish"]}))

    player.drop(player.table.mine("Jollish"), area)

    assert (player.sent, player.asked, player.moves.holding) == ([], [], None)
    assert player.moves.refusal == reason


def test_reason_goes_away_by_itself_after_five_seconds():
    player = Player(Table(Phase.ATTACK, {"hand": ["Jollish"]}))
    player.drop(player.table.mine("Jollish"), Area.BATTLE)

    player.moves.pass_time(4.9)
    assert player.moves.refusal
    player.moves.pass_time(0.2)

    assert player.moves.refusal is None


def test_cards_of_the_hand_cant_be_picked_up_in_the_other_players_turn():
    table = Table(Phase.MANA, theirs={"hand": ["Flux"]})
    player = Player(table, OPPONENT)

    player.click(table.theirs("Flux"))

    assert (player.moves.holding, player.moves.usable) == (None, ())


def test_update_lets_go_of_the_held_card():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    player.click(player.table.mine("Baraq"))

    player.controls.start_animations()

    assert player.moves.holding is None


# auto-advance


@pytest.mark.parametrize(
    ("phase", "mine", "advances"),
    [
        (Phase.MANA, {"hand": []}, True),
        (Phase.MANA, {"hand": ["Eliondrox"], "mana": []}, False),
        (Phase.SUMMON, {"hand": ["Jollish"], "mana": ["June"]}, False),
        (Phase.SUMMON, {"hand": ["Jollish"], "mana": []}, True),
        (Phase.SUMMON, {"hand": ["Jollish"], "mana": [engaged("June")]}, True),
        (Phase.SUMMON, {"hand": [], "mana": ["June"]}, True),
        (Phase.SUMMON, {"hand": ["Jollish"], "mana": ["Zrul"]}, True),
        (Phase.ATTACK, {"hand": [], "battle": []}, False),
        (Phase.ATTACK, {"battle": ["Zrul"]}, False),
    ],
)
def test_phase_advances_by_itself_only_when_nothing_is_left_in_it(phase, mine, advances):
    player = Player(Table(phase, mine))

    player.moves.advance_by_itself()

    assert player.sent == ([m.NextPhase()] if advances else [])


@pytest.mark.parametrize("hindrance", ["paused", "busy", "waiting"])
def test_advancing_waits_until_nothing_else_is_going_on(hindrance):
    player = Player(Table(Phase.MANA))
    setattr(player.controls, hindrance, True)

    player.moves.advance_by_itself()

    assert player.sent == []


def test_advancing_waits_for_a_held_card():
    player = Player(Table(mine={"hand": ["Baraq"], "mana": []}))
    player.click(player.table.mine("Baraq"))

    player.moves.advance_by_itself()

    assert player.sent == []


def test_advancing_waits_for_a_decision_and_for_the_other_players_turn():
    table = Table(mine={"hand": ["Black Plague"]}, theirs={"battle": ["Flux"]})
    waiting = Player(table, OPPONENT)
    table.play("Black Plague")
    deciding = Player(table)

    for player in (waiting, deciding):
        player.moves.advance_by_itself()
        assert player.sent == []


def test_refused_advance_is_not_sent_again_and_again():
    player = Player(Table(Phase.MANA))
    player.moves.advance_by_itself()
    player.controls.refused()

    player.moves.advance_by_itself()

    assert player.sent == [m.NextPhase()]


# attacking


def test_only_end_turn_is_a_button_in_the_attack_phase():
    player = attack_player(["Rockoz"])

    assert player.buttons() == {"End turn": True}


def test_double_breaker_pins_its_first_arrow_and_attacks_with_the_second():
    player = attack_player(["Rockoz"])
    table = player.table
    first, fifth = table.safeguards(1, 5)
    rockoz = table.mine("Rockoz")

    player.aim(rockoz, first)
    assert (player.sent, player.moves.holding, player.moves.pinned) == ([], rockoz, (first,))
    player.moves.press(fifth, fifth, AWAY)

    assert player.sent == [m.AttackSafeguards(rockoz, (first, fifth))]
    assert player.moves.holding is None


def test_right_click_takes_back_the_pinned_arrow_and_keeps_aiming():
    player = attack_player(["Rockoz"])
    table = player.table
    first, third, fifth = table.safeguards(1, 3, 5)
    rockoz = table.mine("Rockoz")
    player.aim(rockoz, first)

    player.moves.back()
    assert (player.moves.holding, player.moves.pinned) == (rockoz, ())
    player.moves.press(third, third, AWAY)
    player.moves.press(fifth, fifth, AWAY)

    assert player.sent == [m.AttackSafeguards(rockoz, (third, fifth))]


def test_attacking_a_creature():
    player = attack_player(["Zrul"], [engaged("Ejzif"), "Flux", engaged("Volta")])
    table = player.table
    zrul = table.mine("Zrul", "battle")

    player.aim(zrul, table.theirs("Volta"))

    assert player.sent == [m.AttackCreature(zrul, table.theirs("Volta"))]
    player.deliver()
    assert table.names(OPPONENT, "graveyard") == ["Volta"]


def test_creature_that_cant_be_attacked_says_why_and_nothing_is_sent():
    player = attack_player(["Zrul"], ["Flux"], safeguards=[])
    zrul = player.table.mine("Zrul", "battle")

    player.aim(zrul, player.table.theirs("Flux"))

    assert player.sent == []
    assert player.moves.refusal == "Flux: Only engaged creatures can be attacked."
    assert player.moves.holding is None


def test_warden_says_why_it_cant_attack_a_safeguard():
    player = attack_player(["Jugguro, The Protector"], [engaged("Ejzif")])
    first = player.table.safeguards(1)[0]

    player.aim(player.table.mine("Jugguro, The Protector"), first)

    assert player.sent == []
    assert player.moves.refusal == "Safeguard 1: A Warden only attacks creatures."


def test_attacking_the_opponent():
    player = attack_player(["Zrul"], safeguards=[])
    zrul = player.table.mine("Zrul", "battle")

    player.aim(zrul, Area.OPPONENT)

    assert player.sent == [m.AttackPlayer(zrul)]
    player.deliver()
    assert player.table.match.result.winner == ME


def test_opponent_is_no_target_while_they_have_safeguards():
    player = attack_player(["Zrul"])
    zrul = player.table.mine("Zrul", "battle")
    player.moves.press(zrul, None, HOME)
    player.moves.point(None, AWAY)

    assert Area.OPPONENT not in player.moves.open_targets
    assert set(player.moves.open_targets) == set(player.table.safeguards(1, 2, 3, 4, 5))


def test_letting_go_of_an_arrow_on_nothing_sends_nothing():
    player = attack_player(["Zrul"])

    player.aim(player.table.mine("Zrul", "battle"), None)

    assert (player.sent, player.moves.holding, player.moves.refusal) == ([], None, None)


def test_creature_that_cant_attack_says_why_when_it_is_clicked():
    player = attack_player(["Zrul", sick("Flux")])
    flux = player.table.mine("Flux", "battle")

    player.click(flux)

    assert player.moves.holding is None
    assert player.moves.refusal == "Flux: Summoned this turn."


def test_forecast_while_aiming_at_a_creature():
    player = attack_player(["Zrul"], [engaged("Volta")])
    volta = player.table.theirs("Volta")
    player.moves.press(player.table.mine("Zrul", "battle"), None, HOME)
    assert player.moves.forecast is None

    player.moves.point(volta, AWAY)

    forecast = player.moves.forecast
    assert (forecast.creature, forecast.attacker_power, forecast.defender_power) == (volta, 3000, 1000)
    assert (forecast.attacker_destroyed, forecast.defender_destroyed) == (False, True)


# attacks that pass the phases before the attack phase


def test_attack_from_the_summon_phase_asks_first_when_cards_could_still_be_played():
    mine = {"battle": ["Zrul"], "hand": ["Hulor"], "mana": ["Zrul"] * 2}
    table = Table(Phase.SUMMON, mine, {"battle": [engaged("Volta")]})
    player = Player(table)
    zrul, volta = table.mine("Zrul", "battle"), table.theirs("Volta")

    player.aim(zrul, volta)
    assert player.sent == []
    assert player.confirm_all() == [Notice.ATTACK_FROM_SUMMON]

    assert player.sent == [m.AttackCreature(zrul, volta, advance=True)]
    player.deliver()
    assert (table.match.phase, table.names(OPPONENT, "graveyard")) == (Phase.ATTACK, ["Volta"])


def test_attack_from_the_summon_phase_with_nothing_to_play_asks_nothing():
    table = Table(Phase.SUMMON, {"battle": ["Zrul"], "hand": ["Baraq"], "mana": ["Zrul"] * 2}, {"safeguards": []})
    player = Player(table)
    zrul = table.mine("Zrul", "battle")

    player.aim(zrul, Area.OPPONENT)

    assert player.asked == []
    assert player.sent == [m.AttackPlayer(zrul, advance=True)]


def test_attack_from_the_mana_phase_asks_first():
    table = Table(Phase.MANA, {"battle": ["Zrul"], "hand": ["Flux"]})
    player = Player(table)
    zrul, first = table.mine("Zrul", "battle"), table.safeguards(1)[0]

    player.aim(zrul, first)

    assert player.confirm_all() == [Notice.ATTACK_FROM_MANA]
    assert player.sent == [m.AttackSafeguards(zrul, (first,), advance=True)]
    player.deliver()
    assert table.match.phase is Phase.ATTACK


def test_canceled_attack_from_the_mana_phase_sends_nothing():
    table = Table(Phase.MANA, {"battle": ["Zrul"], "hand": ["Flux"]})
    player = Player(table)

    player.aim(table.mine("Zrul", "battle"), table.safeguards(1)[0])
    player.asked.clear()

    assert player.sent == []
    assert player.moves.holding is None


def test_creature_that_can_attack_later_in_the_turn_can_be_aimed_with_in_the_mana_phase():
    table = Table(Phase.MANA, {"battle": ["Zrul", sick("Flux")], "hand": ["June"]})
    player = Player(table)

    player.moves.press(table.mine("Zrul", "battle"), None, HOME)
    player.moves.point(None, AWAY)

    assert player.moves.aiming


# choices that the rules ask for


def test_choosing_a_card_for_an_effect_can_not_be_avoided():
    player = Player(Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta", "Flux"]}))
    table = player.table
    table.play("Baraq")
    player.look()
    assert player.controls.prompt == ("Baraq: Choose a creature of your opponent with power 3000 or less to destroy.")
    # one click chooses a single card, and nothing declines
    assert player.buttons() == {}
    player.click(table.theirs("Flux"), table.mine("Baraq"))
    assert (player.controls.selected, player.sent) == ([], [])

    player.click(table.theirs("Volta"))

    assert player.sent == [m.Answer((table.theirs("Volta"),), 1)]
    player.deliver()
    assert table.names(OPPONENT, "graveyard") == ["Volta"]


def test_lydia_can_only_be_confirmed_with_two_creatures_when_there_are_as_many():
    player = Player(Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux", "June", "Volta"]}))
    table = player.table
    table.play("Lydia Von Stein")
    player.look()
    assert "Choose 2 creatures in your graveyard to return to your hand." in player.controls.prompt

    player.click(table.mine("Flux"))
    assert player.buttons() == {"Confirm": False}
    player.click(table.mine("June", "graveyard"))
    player.press("Confirm")

    player.deliver()
    assert table.names(ME, "hand") == ["Flux", "June"]


def test_a_single_card_of_a_graveyard_is_selected_by_its_click_and_chosen_by_confirming():
    player = Player(Table(mine={"hand": ["Ejzif"], "graveyard": ["Flux", "Zrul"]}))
    table = player.table
    table.play("Ejzif")
    player.look()
    assert player.buttons() == {"Confirm": False}

    player.click(table.mine("Flux"))
    assert (player.sent, player.controls.selected) == ([], [table.mine("Flux")])
    assert player.buttons() == {"Confirm": True}
    # a card is taken back by clicking it again, and another one replaces it
    player.click(table.mine("Flux"))
    assert (player.controls.selected, player.buttons()) == ([], {"Confirm": False})
    player.click(table.mine("Flux"))
    player.click(table.mine("Zrul", "graveyard"))
    assert player.controls.selected == [table.mine("Zrul", "graveyard")]
    player.press("Confirm")

    assert player.sent == [m.Answer((table.mine("Zrul", "graveyard"),), 1)]


def test_the_cards_chosen_so_far_are_counted_only_when_an_effect_asks_for_several():
    player = Player(Table(mine={"hand": ["Lydia Von Stein"], "graveyard": ["Flux", "Volta"]}))
    table = player.table
    table.play("Lydia Von Stein")
    player.look()
    assert player.controls.progress == "0 / 2"

    player.click(table.mine("Flux"))

    assert player.controls.progress == "1 / 2"
    single = Player(Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta"]}))
    single.table.play("Baraq")
    single.look()
    assert single.controls.progress == ""
    assert Player(Table()).controls.progress == ""


@pytest.mark.parametrize(
    ("attack", "text"),
    [
        (
            lambda t: t.attack_safeguards("Rockoz", 4, 2),
            "Your opponent attacks your safeguards 2 and 4 with Rockoz. Drag a Defender onto either of them to block, "
            "or lose safeguards 2 and 4.",
        ),
        (
            lambda t: t.attack_safeguards("Zrul", 3),
            "Your opponent attacks your safeguard 3 with Zrul. Drag a Defender onto it to block, or lose safeguard 3.",
        ),
        (
            lambda t: t.attack_creature("Rockoz", "Baraq"),
            "Your opponent attacks your Baraq with Rockoz. Drag a Defender onto Baraq to block, or let Baraq fight "
            "Rockoz.",
        ),
    ],
)
def test_blocking_by_dragging_a_defender_onto_the_guard_on_what_is_attacked(attack, text):
    table = Table(Phase.ATTACK, {"battle": ["Rockoz", "Zrul"]}, {"battle": ["Hulor", engaged("Baraq")]})
    attack(table)
    player = Player(table, OPPONENT)
    assert player.controls.prompt == text
    assert player.buttons() == {"Don't block": True}

    player.drop(table.theirs("Hulor"), Area.GUARD)

    assert player.sent == [m.Answer((table.theirs("Hulor"),), 1)]
    player.deliver()
    assert table.names(OPPONENT, "graveyard") == ["Hulor"]


def test_blocking_by_clicking_the_defender_and_then_the_guard():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)

    player.click(table.theirs("Hulor"))
    player.moves.press(None, Area.GUARD, AWAY)

    assert player.sent == [m.Answer((table.theirs("Hulor"),), 1)]


def test_defender_let_go_on_the_attacker_doesnt_block():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)

    player.drop(table.theirs("Hulor"), table.mine("Zrul", "battle"))

    assert (player.sent, player.moves.holding) == ([], None)


def test_direct_attack_names_the_match_as_what_is_lost():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"], "safeguards": []})
    table.attack_player("Zrul")
    player = Player(table, OPPONENT)

    assert player.controls.prompt == (
        "Your opponent attacks you directly with Zrul. Drag a Defender onto your portrait to block, or lose the match."
    )


def test_not_blocking():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"], "safeguards": []})
    table.attack_player("Zrul")
    player = Player(table, OPPONENT)
    player.click(table.theirs("Hulor"))
    player.press("Don't block")

    assert player.sent == [m.Answer((), 1)]


def test_defender_let_go_elsewhere_sends_nothing_and_can_be_dragged_again():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)
    hulor = table.theirs("Hulor")

    player.drop(hulor, Area.BATTLE)
    assert (player.sent, player.moves.holding) == ([], None)
    player.drop(hulor, Area.GUARD)

    assert player.sent == [m.Answer((hulor,), 1)]


def test_creature_that_cant_block_says_why():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor", engaged("Jugguro, The Protector"), "Flux"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)

    player.click(table.theirs("Jugguro, The Protector"))
    assert player.moves.refusal == "Jugguro, The Protector: Engaged."
    player.click(table.theirs("Flux"))

    assert player.moves.refusal == "Flux: Not a Defender."
    assert player.sent == []


def test_forecast_while_a_defender_is_held_over_the_guard():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)
    hulor = table.theirs("Hulor")
    player.moves.press(hulor, None, HOME)
    player.moves.point(None, AWAY)
    assert (player.moves.forecast, player.moves.would_block) == (None, False)

    player.moves.point(Area.GUARD, AWAY)

    forecast = player.moves.forecast
    assert (forecast.creature, forecast.attacker_power, forecast.defender_power) == (hulor, 3000, 3000)
    assert (forecast.attacker_destroyed, forecast.defender_destroyed) == (True, True)
    assert player.moves.would_block


def test_guard_is_only_there_while_the_player_decides_on_a_block():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})
    assert not Player(table, OPPONENT).moves.guards
    table.attack_safeguards("Zrul", 1)

    assert Player(table, OPPONENT).moves.guards
    assert not Player(table, ME).moves.guards


def test_the_attacking_player_can_do_nothing_while_the_opponent_decides():
    table = Table(Phase.ATTACK, {"battle": ["Zrul", "Flux"]}, {"battle": ["Hulor"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table)

    player.drop(table.mine("Flux", "battle"), table.safeguards(2)[0])

    assert (player.sent, player.moves.holding) == ([], None)


def test_order_of_broken_safeguards_is_the_order_of_the_clicks():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"safeguards": ["Flux", "June", "Baraq"]})
    first, third = table.safeguards(1, 3)
    table.attack_safeguards("Rockoz", 1, 3)
    player = Player(table, OPPONENT)
    assert player.controls.choice.ordered

    player.click(third)
    assert player.buttons() == {"Confirm": False}
    player.click(first)
    player.press("Confirm")

    assert player.sent == [m.Answer((third, first), 1)]


def test_revealed_safeguard_without_an_effect_is_only_taken():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Flux", "June"]})
    table.attack_safeguards("Zrul", 2)
    player = Player(table, OPPONENT)
    assert player.controls.revealed_card == BY_NAME["June"].id
    assert player.controls.prompt == "Your safeguard 2 was June. Drag it to your hand."
    assert player.buttons() == {"Take it to your hand": True}

    player.press("Take it to your hand")

    player.deliver()
    assert table.names(OPPONENT, "hand") == ["June"]


@pytest.mark.parametrize(("button", "zone"), [("Play it for free", "battle"), ("Take it to your hand", "hand")])
def test_revealed_safeguard_that_can_be_played(button, zone):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)
    assert "You can play it for free" in player.controls.prompt
    # there is nothing to select, so clicking the card changes nothing
    player.click(*table.safeguards(1))

    player.press(button)

    player.deliver()
    assert table.names(OPPONENT, zone) == ["Decadence of Life"]


def revealed(safeguard, number=1):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": [safeguard, "Hulor"]})
    table.attack_safeguards("Zrul", number)
    player = Player(table, OPPONENT)
    return table, player, player.controls.view.decision.source


def test_revealed_safeguard_is_dragged_to_the_hand_and_says_so():
    table, player, uid = revealed("Flux")
    assert player.controls.prompt == "Your safeguard 1 was Flux. Drag it to your hand."
    assert player.moves.reveal_areas == {Area.HAND}

    player.drop(uid, Area.HAND)

    assert player.sent == [m.Answer((), 1)]
    player.deliver()
    assert table.names(OPPONENT, "hand") == ["Flux"]


def test_revealed_safeguard_that_can_be_played_is_dragged_to_the_battle_zone_or_to_the_hand():
    table, player, uid = revealed("Decadence of Life")
    assert "You can play it for free" in player.controls.prompt
    assert player.moves.reveal_areas == {Area.BATTLE, Area.HAND}

    player.drop(uid, Area.BATTLE)

    assert player.sent == [m.Answer((uid,), 1)]
    player.deliver()
    assert table.names(OPPONENT, "battle") == ["Decadence of Life"]


def test_revealed_safeguard_is_also_moved_by_clicking_it_and_then_where_it_goes():
    table, player, uid = revealed("Flux")

    player.click(uid)
    assert player.moves.holding == uid
    player.moves.press(None, Area.HAND, AWAY)

    assert player.sent == [m.Answer((), 1)]


def test_revealed_safeguard_that_cannot_be_played_says_why_when_dropped_on_the_battle_zone():
    table, player, uid = revealed("Flux")

    player.drop(uid, Area.BATTLE)

    assert player.sent == []
    assert player.moves.refusal == "Flux has no Safeguard Active, so it can only go to your hand."
    assert player.moves.holding is None


def test_revealed_safeguard_let_go_anywhere_else_goes_back_and_nothing_is_sent():
    table, player, uid = revealed("Decadence of Life")

    player.drop(uid, Area.MANA)

    assert player.sent == []
    assert player.moves.holding is None
    assert player.moves.reveal_areas == {Area.BATTLE, Area.HAND}


def test_nothing_of_the_revealed_safeguard_can_be_moved_once_it_is_answered_or_for_the_other_player():
    table, player, uid = revealed("Flux")
    player.press("Take it to your hand")
    assert player.moves.reveal_areas == set()
    assert not player.moves.can_pick_up(uid)
    attacker = Player(table)
    assert attacker.moves.reveal_areas == set()


def test_the_revealed_safeguard_is_not_aimed_like_an_attack():
    table, player, uid = revealed("Flux")

    player.moves.press(uid, None, HOME)
    player.moves.point(Area.HAND, AWAY)

    assert player.moves.holding == uid
    assert player.moves.carrying and not player.moves.aims_at_cards()


def test_other_player_only_waits():
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"battle": ["Hulor"], "safeguards": ["Flux", "June"]})
    table.attack_safeguards("Rockoz", 1, 2)
    waiting = Player(table)
    assert waiting.controls.prompt == (
        "You attack your opponent's safeguards 1 and 2 with Rockoz. Your opponent is deciding whether to block."
    )
    for text in ("order of the broken safeguards", "looking at a broken safeguard"):
        table.choose(*(table.match.decision.options if table.match.decision.minimum else ()))
        waiting.look()
        assert text in waiting.controls.prompt
        assert (waiting.buttons(), waiting.controls.clickable, waiting.controls.revealed_card) == ({}, (), None)


# interruptions


def test_nothing_can_be_done_while_the_match_is_paused():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    player.controls.paused = True
    player.click(player.table.mine("Baraq"))
    assert (player.buttons(), player.moves.usable, player.moves.holding) == ({}, (), None)

    player.controls.paused = False

    assert player.buttons()


def test_player_can_try_again_after_a_refusal():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    baraq = player.table.mine("Baraq")
    player.drop(baraq, Area.MANA)

    player.controls.refused()

    assert player.buttons() == {"Skip mana": True}
    player.drop(baraq, Area.MANA)
    assert player.sent == [m.PlayMana(baraq)] * 2


# texts


@pytest.mark.parametrize(
    ("card", "index", "text"),
    [
        ("Cataclysm", 0, "Choose a creature of your opponent to return to their hand."),
        ("Cataclysm", 1, "Choose a card in your opponent's mana zone to return to their hand."),
        ("Cyclonius", 0, "Choose a card in your opponent's mana zone to return to their hand."),
        ("Decadence of Life", 0, "Choose a creature of your opponent to move to their mana zone."),
        ("Murriephan, The Puny", 0, "Choose a card in your mana zone to return to your hand."),
        ("Black Plague", 0, "Choose a creature of your opponent to destroy."),
        ("Ejzif", 0, "Choose a creature in your graveyard with cost 3 or less to move to your battle zone."),
        ("Elemental Burn", 0, "Choose a creature of your opponent with power 5000 or less to destroy."),
        ("Glynrid", 0, "Choose a creature of yours to return to your hand."),
    ],
)
def test_every_choice_is_described(card, index, text):
    effect = BY_NAME[card].effects[index]
    assert describe_effect(effect, effect.count) == text


E = Trigger.PLAY


@pytest.mark.parametrize(
    ("effect", "count", "text"),
    [
        (
            Effect(E, Action.ENGAGE, count=1, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE),
            1,
            "Choose a creature of your opponent to engage.",
        ),
        (
            Effect(
                E, Action.READY, count=1, side=Side.OWN, zone=Zone.BATTLE, card_type=CardType.CREATURE, lower_power=True
            ),
            1,
            "Choose a creature of yours with less power to ready.",
        ),
        (
            Effect(
                E,
                Action.DESTROY,
                count=1,
                side=Side.OPPONENT,
                zone=Zone.BATTLE,
                card_type=CardType.CREATURE,
                state=State.ENGAGED,
                max_power=3000,
            ),
            1,
            "Choose an engaged creature of your opponent with power 3000 or less to destroy.",
        ),
        (
            Effect(
                E,
                Action.MODIFY_POWER,
                count=1,
                side=Side.OWN,
                zone=Zone.BATTLE,
                card_type=CardType.CREATURE,
                amount=1500,
            ),
            1,
            "Choose a creature of yours to give +1500 power until the end of the turn.",
        ),
        (
            Effect(
                E, Action.PREVENT_BLOCKING, count=1, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE
            ),
            1,
            "Choose a creature of your opponent to keep from blocking until the end of the turn.",
        ),
        (Effect(E, Action.LOOK, count=2, side=Side.BOTH, zone=Zone.SAFEGUARDS), 2, "Choose 2 safeguards to look at."),
        (
            Effect(E, Action.LOOK, count=1, side=Side.OPPONENT, zone=Zone.SAFEGUARDS),
            1,
            "Choose a safeguard of your opponent to look at.",
        ),
        (
            Effect(E, Action.SEARCH, count=1, side=Side.OWN, zone=Zone.DECK, card_type=CardType.SPELL),
            1,
            "Choose a spell in your deck to put into your hand.",
        ),
        (
            Effect(E, Action.MOVE, count=1, side=Side.OPPONENT, zone=Zone.SAFEGUARDS, destination=Zone.GRAVEYARD),
            1,
            "Choose a safeguard of your opponent to put into their graveyard.",
        ),
        (
            Effect(
                E,
                Action.MOVE,
                count=1,
                side=Side.OWN,
                zone=Zone.GRAVEYARD,
                destination=Zone.BATTLE,
                card_type=CardType.CREATURE,
                max_cost=3,
            ),
            1,
            "Choose a creature in your graveyard with cost 3 or less to move to your battle zone.",
        ),
        (
            Effect(
                E,
                Action.MOVE,
                count=2,
                side=Side.OWN,
                zone=Zone.GRAVEYARD,
                destination=Zone.HAND,
                card_type=CardType.CREATURE,
            ),
            2,
            "Choose 2 creatures in your graveyard to return to your hand.",
        ),
    ],
)
def test_every_kind_of_choice_is_described(effect, count, text):
    assert describe_effect(effect, count) == text


# what lights up while cards are chosen


def test_a_card_in_a_graveyard_that_asks_is_not_lit_and_the_others_that_can_be_chosen_are():
    table = Table(
        Phase.ATTACK, {"battle": ["Eliondrox"]}, {"battle": [engaged("Rockoz")], "graveyard": ["Zrul", "Gulgurd"]}
    )
    table.match.attack_creature(ME, table.mine("Eliondrox"), table.theirs("Rockoz"))
    player = Player(table, OPPONENT)
    rockoz, zrul = table.theirs("Rockoz", "graveyard"), table.theirs("Zrul", "graveyard")

    lit = highlights(player.controls)

    assert rockoz not in lit
    assert lit[zrul] == CLICKABLE
    # Gulgurd costs too much
    assert table.theirs("Gulgurd", "graveyard") not in lit


def test_a_card_on_the_board_that_asks_is_lit_as_the_start_of_the_arrow():
    table = Table(Phase.SUMMON, {"hand": ["Cataclysm"]}, {"mana": ["June"]})
    table.play("Cataclysm")
    player = Player(table)

    lit = highlights(player.controls)

    assert lit[player.controls.choice.source] == ATTACKER


# broken safeguards taken to the hand without asking


def broken(safeguards, *numbers, attacker="Zrul"):
    table = Table(Phase.ATTACK, {"battle": [attacker]}, {"safeguards": safeguards})
    table.attack_safeguards(attacker, *numbers)
    return table, Player(table, OPPONENT)


@pytest.mark.parametrize("safeguard", ["Flux", "Decadence of Life"])
def test_every_broken_safeguard_goes_to_the_hand_when_the_player_prefers_so(safeguard):
    table, player = broken([safeguard], 1)

    player.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)

    assert player.sent == [m.Answer((), 1)]
    player.deliver()
    assert table.names(OPPONENT, "hand") == [safeguard]


@pytest.mark.parametrize(("safeguard", "asked"), [("Flux", False), ("Decadence of Life", True)])
def test_only_a_safeguard_that_could_be_played_is_asked_about_when_the_player_prefers_so(safeguard, asked):
    table, player = broken([safeguard], 1)

    player.controls.take_safeguards_by_itself(SafeguardAsking.SAFEGUARD_ACTIVE)

    assert player.sent == ([] if asked else [m.Answer((), 1)])
    # asked, the player still has to answer; otherwise the answer is on its way
    assert player.controls.waiting is not asked


@pytest.mark.parametrize("safeguard", ["Flux", "Decadence of Life"])
def test_every_broken_safeguard_is_asked_about_by_default(safeguard):
    table, player = broken([safeguard], 1)

    player.controls.take_safeguards_by_itself(SafeguardAsking.ALWAYS)

    assert player.sent == []


def test_safeguards_broken_together_are_taken_in_the_order_of_their_numbers_when_all_go_to_the_hand():
    table, player = broken(["Flux", "June", "Baraq"], 3, 1, attacker="Rockoz")
    first, third = table.safeguards(1, 3)
    assert player.controls.choice.ordered

    player.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)

    assert player.sent == [m.Answer((first, third), 1)]


def test_order_is_still_asked_for_when_only_safeguard_active_is_asked_about():
    table, player = broken(["Flux", "June", "Baraq"], 3, 1, attacker="Rockoz")

    player.controls.take_safeguards_by_itself(SafeguardAsking.SAFEGUARD_ACTIVE)

    assert player.sent == []


@pytest.mark.parametrize("safeguard", ["Flux", "Decadence of Life"])
def test_nothing_is_shown_as_chosen_while_the_answer_given_by_itself_is_on_its_way(safeguard):
    table, player = broken([safeguard], 1)
    assert player.controls.choice and player.controls.revealed_card

    player.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)

    assert player.controls.choice is None
    assert player.controls.revealed_card is None
    assert player.controls.clickable == ()


def test_a_refused_answer_given_by_itself_brings_the_choice_back():
    table, player = broken(["Flux"], 1)
    player.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)

    player.controls.refused()

    assert player.controls.choice
    assert not player.controls.waiting


def test_a_safeguard_is_taken_only_once_and_not_for_the_other_player():
    table, player = broken(["Flux"], 1)
    attacker = Player(table, ME)

    for _ in range(3):
        player.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)
        attacker.controls.take_safeguards_by_itself(SafeguardAsking.NEVER)

    assert (player.sent, attacker.sent) == ([m.Answer((), 1)], [])
