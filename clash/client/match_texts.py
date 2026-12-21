"""Sentences that tell the player what is happening in a match and what to choose."""

from collections.abc import Sequence

from clash.cards import Action, CardType, Effect, Element, Side, Zone
from clash.rules import DecisionKind

WAITING = {
    DecisionKind.CHOOSE_CARDS: "Your opponent is choosing cards for an effect.",
    DecisionKind.BLOCK: "Your opponent is deciding whether to block.",
    DecisionKind.ORDER_SAFEGUARDS: "Your opponent is choosing the order of the broken safeguards.",
    DecisionKind.REVEAL_SAFEGUARD: "Your opponent is looking at a broken safeguard.",
    DecisionKind.SEARCH: "Your opponent is searching their deck.",
    DecisionKind.LOOK: "Your opponent is choosing safeguards to look at.",
}

SKIP_MANA, TO_ATTACK, END_TURN = "Skip mana", "To attack", "End turn"

# why a card can't be let go where it was
DROP_ON_OWN_SIDE = "Drop a card on your own battle zone to play it."
MANA_IS_OVER = "Cards can only become mana during the Mana phase."
SUMMONING_IS_OVER = "Summoning is over for this turn."

# what the opponent can tell when only Safeguard Active is asked about
SAFEGUARD_ACTIVE_TITLE = "Ask only for Safeguard Active"
SAFEGUARD_ACTIVE_TELLS = (
    "Your opponent will be able to tell when one of your broken safeguards has Safeguard Active, because the game "
    "then waits for you to choose, while every other safeguard goes to your hand at once."
)

# the settings of a match
SETTINGS_TITLE = "Settings"
AUTO_ADVANCE_TITLE = "Auto-advance"
AUTO_ADVANCE_TEXT = (
    "The Mana and Summon phases pass by themselves once there is nothing left to do in them. The Attack phase never "
    "does, so a turn only ends when you end it or its time runs out."
)
EARLY_ATTACK_TITLE = "Ask before attacking early"
EARLY_ATTACK_TEXT = (
    "An attack during the Mana or Summon phase skips the rest of them, so the game asks first. “Don't ask again” on "
    "that question turns this off."
)
REDUCED_MOTION_TITLE = "Reduced motion"
REDUCED_MOTION_TEXT = "Cards fade from one place to another instead of flying, and nothing shakes or slides."
FAST_ANIMATIONS_TITLE = "Fast animations"
FAST_ANIMATIONS_TEXT = "Everything that happens is shown faster."
SAFEGUARDS_TITLE = "When a safeguard of yours is broken"
# the title and the explanation of each way of being asked, by name
SAFEGUARD_ASKING = {
    "always": (
        "Ask me every time",
        "You choose for each broken safeguard: take it to your hand or, if it has Safeguard Active, play it for free.",
    ),
    "safeguard_active": (
        SAFEGUARD_ACTIVE_TITLE,
        "A broken safeguard that couldn't be played goes to your hand at once, and you are only asked about one that "
        "could. Your opponent can tell when that happens.",
    ),
    "never": (
        "Never ask me",
        "Every broken safeguard goes to your hand at once, also one with Safeguard Active. Several broken together go "
        "in the order of their numbers.",
    ),
}

def only_to_the_hand(name: str) -> str:
    return f"{name} has no Safeguard Active, so it can only go to your hand."


# on the guard on what is attacked
GUARD = "Block"

# attacks that pass the phases before the attack phase
ATTACK_TITLE = "Attack now?"
ATTACK_FROM_MANA = "Attack and skip mana and summoning this turn?"
ATTACK_FROM_SUMMON = "Attack and stop summoning this turn?"

# the titles of the questions
SKIP_MANA_TITLE = "Skip mana?"
PAYMENT_TITLE = "Mana chosen for you"
NO_TARGET_TITLE = "Nothing to target"

ZONES = {Zone.MANA: "mana zone", Zone.BATTLE: "battle zone", Zone.GRAVEYARD: "graveyard", Zone.DECK: "deck"}


def describe_effect(effect: Effect, count: int) -> str:
    """What to choose for an effect, for example "Choose a creature of your opponent to destroy."."""
    nouns = {CardType.CREATURE: "creature", CardType.SPELL: "spell"}
    noun = "safeguard" if effect.zone is Zone.SAFEGUARDS else nouns.get(effect.card_type, "card")
    described = f"{effect.state} {noun}" if effect.state else noun
    if count == 1:
        amount = f"{'an' if described[0] in 'aeiou' else 'a'} {described}"
    else:
        amount = f"{count} {described}s"

    own = effect.side is Side.OWN
    if effect.zone in (Zone.BATTLE, Zone.SAFEGUARDS):
        where = {Side.OWN: " of yours", Side.OPPONENT: " of your opponent"}.get(effect.side, "")
    else:
        where = f" in your {ZONES[effect.zone]}" if own else f" in your opponent's {ZONES[effect.zone]}"
    limits = ""
    if effect.lower_power:
        limits += " with less power"
    if effect.max_power:
        limits += f" with power {effect.max_power} or less"
    if effect.max_cost:
        limits += f" with cost {effect.max_cost} or less"

    whose = "your" if own else "their"
    purposes = {
        Action.DESTROY: "destroy",
        Action.ENGAGE: "engage",
        Action.READY: "ready",
        Action.MODIFY_POWER: f"give {effect.amount:+} power until the end of the turn",
        Action.PREVENT_BLOCKING: "keep from blocking until the end of the turn",
        Action.LOOK: "look at",
        Action.SEARCH: "put into your hand",
    }
    if effect.action in purposes:
        purpose = purposes[effect.action]
    elif effect.destination is Zone.HAND:
        purpose = f"return to {whose} hand"
    elif effect.destination is Zone.GRAVEYARD:
        purpose = f"put into {whose} graveyard"
    else:
        purpose = f"move to {whose} {ZONES[effect.destination]}"
    return f"Choose {amount}{where}{limits} to {purpose}."


def refusal(name: str, reason: str) -> str:
    """Why a card can't attack, be attacked or block, as the server tells it."""
    return f"{name}: {reason}."


def lets_go_to_block(defender: str) -> str:
    return f"Let go to block with {defender}."


def forecast(attacker: str, defender: str, attacker_destroyed: bool, defender_destroyed: bool) -> str:
    """What a battle would do, before any triggered effect."""
    if attacker_destroyed and defender_destroyed:
        return "Both are destroyed"
    if attacker_destroyed:
        return f"{attacker} is destroyed"
    if defender_destroyed:
        return f"{defender} is destroyed"
    return "Neither is destroyed"


def has_to_attack(name: str) -> str:
    return f"{name} has to attack first."


FIND_NOTHING = "Find nothing"


def describe_search(effect: Effect, count: int) -> str:
    """What to take from the deck, of which there may be nothing."""
    if not count:
        return "There is nothing in your deck that you can take."
    if effect.one_of_each:
        wanted = "a creature and a spell" if count > 1 else "a card"
    else:
        wanted = f"a {effect.card_type}" if effect.card_type else "a card"
    return f"Choose {wanted} to put into your hand."


def destroyed_card(name: str) -> str:
    return f"{name} is destroyed and can't be chosen."


def choose_in_graveyard(name: str) -> str:
    return f"{name} is destroyed. Choose it in the graveyard."


def cannot_play(name: str, reason: str) -> str:
    return f"{name} can't be played: {reason[:1].lower()}{reason[1:]}."


def wrong_amount(name: str, cost: int, selected: int) -> str:
    return f"{name} costs {cost} mana and you selected {selected}."


def wrong_element(name: str, element: Element) -> str:
    return f"{name} needs at least one {element} mana among what you selected."


def skips_mana(verb: str, name: str) -> str:
    return f"{verb} {name} and skip putting a card into mana this turn?"


def automatic_payment(name: str, amount: int) -> str:
    return f"{amount} mana will pay for {name}. To choose it yourself, select it before you drop the card."


def without_targets(name: str) -> str:
    return f"{name} has nothing to target right now, so it would go to the graveyard and do nothing."


def list_safeguards(numbers: Sequence[int]) -> str:
    """For example "safeguard 2" or "safeguards 2 and 4"."""
    return f"safeguard{'s' if len(numbers) > 1 else ''} {' and '.join(map(str, sorted(numbers)))}"
