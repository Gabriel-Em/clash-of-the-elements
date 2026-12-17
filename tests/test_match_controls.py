import pytest
from table import BY_NAME, CARDS, ME, OPPONENT, Table, engaged

from clash.cards import Action, CardType, Effect, Side, State, Trigger, Zone
from clash.client.hidden_notices import Notice
from clash.client.match_controls import MatchControls
from clash.client.match_texts import describe_effect
from clash.protocol import messages as m
from clash.rules import Phase, view_for


class Player:
    """Plays a match through the controls. What they send goes straight to the rules."""

    def __init__(self, table, number=ME):
        self.table = table
        self.number = number
        self.sent = []
        # what the player was asked to confirm, and what confirming does
        self.asked = []
        self.controls = MatchControls(
            CARDS, view_for(table.match, number), self.sent.append, lambda *question: self.asked.append(question)
        )

    def deliver(self):
        """Carries out the last request and shows the new state."""
        match = self.table.match
        request = self.sent[-1]
        arguments = {
            m.PlayMana: (match.play_mana, lambda r: (r.uid,)),
            m.PlayCard: (match.play_card, lambda r: (r.uid, r.mana)),
            m.NextPhase: (match.next_phase, lambda r: ()),
            m.EndTurn: (match.end_turn, lambda r: ()),
            m.AttackCreature: (match.attack_creature, lambda r: (r.attacker, r.target)),
            m.AttackSafeguards: (match.attack_safeguards, lambda r: (r.attacker, r.safeguards)),
            m.AttackPlayer: (match.attack_player, lambda r: (r.attacker,)),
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
            self.controls.click(uid)


def attack_player(mine, theirs=(), **their_zones):
    return Player(Table(Phase.ATTACK, {"battle": mine}, {"battle": list(theirs)} | their_zones))


# phases


def test_mana_phase():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq", "Flux"]}))
    table = player.table
    assert player.buttons() == {"Play as mana": False, "Next phase": True}
    assert set(player.controls.clickable) == {table.mine("Baraq"), table.mine("Flux")}

    player.click(table.mine("Baraq"), table.mine("Flux"))
    assert player.controls.selected == [table.mine("Flux")]
    player.press("Play as mana")

    assert player.sent == [m.PlayMana(table.mine("Flux"))]
    assert player.buttons() == {}
    assert player.controls.clickable == ()
    player.deliver()
    assert player.buttons() == {"Play card": False, "Next phase": True}


def test_clicking_a_selected_card_again_deselects_it():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    baraq = player.table.mine("Baraq")

    player.click(baraq, baraq)

    assert player.controls.selected == []
    assert player.buttons()["Play as mana"] is False


def test_next_phase_and_end_turn():
    player = Player(Table(Phase.MANA))
    for button in ("Next phase", "Next phase", "End turn"):
        player.press(button)
        player.deliver()

    assert player.sent == [m.NextPhase(), m.NextPhase(), m.EndTurn()]
    assert player.buttons() == {}
    assert player.controls.prompt == "It is your opponent's turn."


def test_prompt_says_when_there_is_nothing_to_do():
    assert "no cards" in Player(Table(Phase.MANA)).controls.prompt
    assert "don't have the mana" in Player(Table(Phase.SUMMON, {"hand": ["Flux"], "mana": []})).controls.prompt
    assert "None of your creatures" in Player(Table(Phase.ATTACK)).controls.prompt
    assert "Choose a creature to attack with" in attack_player(["Flux"]).controls.prompt


def test_only_affordable_cards_can_be_selected():
    player = Player(Table(mine={"hand": ["Jollish", "Baraq"], "mana": ["June"]}))

    player.click(player.table.mine("Baraq"))

    assert player.controls.selected == []
    assert player.controls.clickable == (player.table.mine("Jollish"),)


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
def test_first_mana_that_can_pay_is_already_selected(mana, chosen):
    # Cyclonius is an Air card of cost 3
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": mana}))
    uids = [card.uid for card in player.table.match.zones[ME]["mana"]]
    player.click(player.table.mine("Cyclonius"))
    player.press("Play card")
    assert player.controls.selected == [uids[index] for index in chosen]

    player.press("Pay")

    player.deliver()
    assert player.table.names(ME, "battle") == ["Cyclonius"]


def test_selected_mana_can_be_exchanged():
    player = Player(Table(mine={"hand": ["Cyclonius"], "mana": ["June", "June", "June", "Volta", engaged("Volta")]}))
    table = player.table
    junes = [card.uid for card in table.match.zones[ME]["mana"]][:3]
    volta = table.mine("Volta")
    player.click(table.mine("Cyclonius"))
    player.press("Play card")
    assert player.controls.prompt == "Choose 3 mana to pay for Cyclonius. At least one must be Air."
    assert player.controls.clickable == (*junes, volta)
    assert player.buttons() == {"Pay": True, "Cancel": True}

    assert player.controls.selected == [junes[0], junes[1], volta]
    # without Air mana it does not pay for the card
    player.click(volta)
    assert player.buttons()["Pay"] is False
    player.click(junes[2])
    assert player.buttons()["Pay"] is False
    player.click(volta)
    assert player.controls.selected == junes
    player.click(junes[0], volta)
    player.press("Pay")

    assert player.sent == [m.PlayCard(table.mine("Cyclonius"), (junes[1], junes[2], volta))]
    player.deliver()
    assert table.names(ME, "battle") == ["Cyclonius"]


def test_spell_that_would_find_no_target_is_only_paid_for_once_the_player_confirms():
    player = Player(Table(mine={"hand": ["Elemental Burn"], "mana": ["Zrul"] * 4}))
    player.click(player.table.mine("Elemental Burn"))
    player.press("Play card")

    [(notice, text, proceed)] = player.asked
    assert notice is Notice.SPELL_WITHOUT_TARGETS
    assert text == "Elemental Burn has nothing to target right now, so it would go to the graveyard and do nothing."
    assert player.controls.choice is None and player.sent == []

    proceed()
    player.press("Pay")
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
def test_cards_that_do_something_are_paid_for_without_asking(zones):
    mine, theirs = zones
    player = Player(Table(mine=mine, theirs=theirs))
    played = mine["hand"][0]
    player.click(player.table.mine(played))

    player.press("Play card")

    assert player.asked == []
    assert player.controls.choice.confirm == "Pay"


def test_paying_can_be_cancelled():
    player = Player(Table(mine={"hand": ["Cyclonius"]}))
    player.click(player.table.mine("Cyclonius"))
    player.press("Play card")
    player.press("Cancel")

    assert player.sent == []
    assert player.buttons() == {"Play card": False, "Next phase": True}


# attacking


def test_attacking_safeguards():
    player = attack_player(["Rockoz"])
    table = player.table
    assert player.buttons() == {"Attack safeguards": False, "Attack a creature": False, "End turn": True}
    player.click(table.mine("Rockoz"))
    assert player.buttons() == {"Attack safeguards": True, "Attack a creature": False, "End turn": True}

    player.press("Attack safeguards")
    assert player.controls.prompt == "Choose 2 safeguards to break with Rockoz."
    first, third, fifth = table.safeguards(1, 3, 5)
    player.click(first)
    assert player.buttons()["Attack"] is False
    player.click(fifth, third)
    player.press("Attack")

    assert player.sent == [m.AttackSafeguards(table.mine("Rockoz"), (first, fifth))]


def test_attacking_a_creature():
    player = attack_player(["Zrul"], [engaged("Ejzif"), "Flux", engaged("Volta")])
    table = player.table
    player.click(table.mine("Zrul", "battle"))
    player.press("Attack a creature")
    assert set(player.controls.clickable) == {table.theirs("Ejzif"), table.theirs("Volta")}

    player.click(table.theirs("Ejzif"), table.theirs("Volta"))
    player.press("Attack")

    assert player.sent == [m.AttackCreature(table.mine("Zrul", "battle"), table.theirs("Volta"))]


def test_attacking_the_opponent_needs_no_target():
    player = attack_player(["Zrul"], safeguards=[])
    assert player.buttons() == {"Attack opponent!": False, "Attack a creature": False, "End turn": True}
    player.click(player.table.mine("Zrul", "battle"))
    player.press("Attack opponent!")

    player.deliver()
    assert player.table.match.result.winner == ME
    assert player.buttons() == {}


def test_creature_that_only_attacks_creatures_has_only_that_button():
    player = attack_player(["Jugguro, The Protector"], [engaged("Ejzif")])
    player.click(player.table.mine("Jugguro, The Protector"))

    assert player.buttons() == {"Attack safeguards": False, "Attack a creature": True, "End turn": True}


# choices that the rules ask for


def test_choosing_a_card_for_an_effect_can_not_be_avoided():
    player = Player(Table(mine={"hand": ["Baraq"]}, theirs={"battle": ["Zrul", "Volta", "Flux"]}))
    table = player.table
    table.play("Baraq")
    player.look()
    assert player.controls.prompt == (
        "Baraq: Choose a creature of your opponent with power 3000 or less to destroy."
    )
    assert player.buttons() == {"Confirm": False}
    player.click(table.theirs("Flux"), table.mine("Baraq"))
    assert player.controls.selected == []

    player.click(table.theirs("Zrul"), table.theirs("Volta"))
    player.press("Confirm")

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


@pytest.mark.parametrize(
    ("attack", "text"),
    [
        (lambda t: t.attack_safeguards("Rockoz", 4, 2), "attacks your safeguards 2 and 4 with Rockoz."),
        (lambda t: t.attack_creature("Rockoz", "Baraq"), "attacks your Baraq with Rockoz."),
    ],
)
def test_blocking(attack, text):
    table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"battle": ["Hulor", engaged("Baraq")]})
    attack(table)
    player = Player(table, OPPONENT)
    assert text in player.controls.prompt
    assert player.buttons() == {"Block": False, "Don't block": True}

    player.click(table.theirs("Hulor"))
    player.press("Block")

    assert player.sent == [m.Answer((table.theirs("Hulor"),), 1)]
    player.deliver()
    assert table.names(OPPONENT, "graveyard") == ["Hulor"]


def test_not_blocking_ignores_a_selected_creature():
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"], "safeguards": []})
    table.attack_player("Zrul")
    player = Player(table, OPPONENT)
    assert "attacks you directly with Zrul." in player.controls.prompt
    player.click(table.theirs("Hulor"))
    player.press("Don't block")

    assert player.sent == [m.Answer((), 1)]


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
    assert player.controls.prompt == "Your safeguard 2 was June."
    assert player.buttons() == {"Take it to your hand": True}

    player.press("Take it to your hand")

    player.deliver()
    assert table.names(OPPONENT, "hand") == ["June"]


@pytest.mark.parametrize(("button", "zone"), [("Play it for free", "battle"), ("Take it to your hand", "hand")])
def test_revealed_safeguard_that_can_be_played(button, zone):
    table = Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life"]})
    table.attack_safeguards("Zrul", 1)
    player = Player(table, OPPONENT)
    assert "You can play it for free." in player.controls.prompt
    # there is nothing to select, so clicking the card changes nothing
    player.click(*table.safeguards(1))

    player.press(button)

    player.deliver()
    assert table.names(OPPONENT, zone) == ["Decadence of Life"]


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
    assert (player.buttons(), player.controls.clickable, player.controls.selected) == ({}, (), [])

    player.controls.paused = False

    assert player.buttons()


def test_player_can_try_again_after_a_refusal():
    player = Player(Table(Phase.MANA, {"hand": ["Baraq"]}))
    player.click(player.table.mine("Baraq"))
    player.press("Play as mana")

    player.controls.refused()

    assert player.buttons() == {"Play as mana": True, "Next phase": True}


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
        (Effect(E, Action.ENGAGE, count=1, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE), 1,
         "Choose a creature of your opponent to engage."),
        (Effect(E, Action.READY, count=1, side=Side.OWN, zone=Zone.BATTLE, card_type=CardType.CREATURE, lower_power=True), 1,
         "Choose a creature of yours with less power to ready."),
        (Effect(E, Action.DESTROY, count=1, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE, state=State.ENGAGED, max_power=3000), 1,
         "Choose an engaged creature of your opponent with power 3000 or less to destroy."),
        (Effect(E, Action.MODIFY_POWER, count=1, side=Side.OWN, zone=Zone.BATTLE, card_type=CardType.CREATURE, amount=1500), 1,
         "Choose a creature of yours to give +1500 power until the end of the turn."),
        (Effect(E, Action.PREVENT_BLOCKING, count=1, side=Side.OPPONENT, zone=Zone.BATTLE, card_type=CardType.CREATURE), 1,
         "Choose a creature of your opponent to keep from blocking until the end of the turn."),
        (Effect(E, Action.LOOK, count=2, side=Side.BOTH, zone=Zone.SAFEGUARDS), 2, "Choose 2 safeguards to look at."),
        (Effect(E, Action.LOOK, count=1, side=Side.OPPONENT, zone=Zone.SAFEGUARDS), 1, "Choose a safeguard of your opponent to look at."),
        (Effect(E, Action.SEARCH, count=1, side=Side.OWN, zone=Zone.DECK, card_type=CardType.SPELL), 1,
         "Choose a spell in your deck to put into your hand."),
        (Effect(E, Action.MOVE, count=1, side=Side.OPPONENT, zone=Zone.SAFEGUARDS, destination=Zone.GRAVEYARD), 1,
         "Choose a safeguard of your opponent to put into their graveyard."),
        (Effect(E, Action.MOVE, count=1, side=Side.OWN, zone=Zone.GRAVEYARD, destination=Zone.BATTLE, card_type=CardType.CREATURE, max_cost=3), 1,
         "Choose a creature in your graveyard with cost 3 or less to move to your battle zone."),
        (Effect(E, Action.MOVE, count=2, side=Side.OWN, zone=Zone.GRAVEYARD, destination=Zone.HAND, card_type=CardType.CREATURE), 2,
         "Choose 2 creatures in your graveyard to return to your hand."),
    ],
)
def test_every_kind_of_choice_is_described(effect, count, text):
    assert describe_effect(effect, count) == text
