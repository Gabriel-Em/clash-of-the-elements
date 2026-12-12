"""Sentences that tell the player what is happening in a match and what to choose."""

from collections.abc import Sequence

from clash.cards import Action, Effect, Side, Zone
from clash.rules import DecisionKind, Phase

WAITING = {
    DecisionKind.CHOOSE_CARDS: "Your opponent is choosing cards for an effect.",
    DecisionKind.BLOCK: "Your opponent is deciding whether to block.",
    DecisionKind.ORDER_SAFEGUARDS: "Your opponent is choosing the order of the broken safeguards.",
    DecisionKind.REVEAL_SAFEGUARD: "Your opponent is looking at a broken safeguard.",
}

IDLE = {
    Phase.MANA: "Choose a card to play as mana, or go on to the next phase.",
    Phase.SUMMON: "Choose a card to play, or go on to the next phase.",
    Phase.ATTACK: "Choose a creature to attack with, or end your turn.",
}
NOTHING_TO_DO = {
    Phase.MANA: "You have no cards to play as mana.",
    Phase.SUMMON: "You don't have the mana to play any of your cards.",
    Phase.ATTACK: "None of your creatures can attack.",
}

ZONES = {Zone.MANA: "mana zone", Zone.BATTLE: "battle zone", Zone.GRAVEYARD: "graveyard"}


def describe_effect(effect: Effect, count: int) -> str:
    """What to choose for an effect, for example "Choose a creature of your opponent to destroy."."""
    kind = "creature" if effect.creatures_only else "card"
    amount = f"a {kind}" if count == 1 else f"{count} {kind}s"
    own = effect.side is Side.OWN
    if effect.zone is Zone.BATTLE:
        where = "of yours" if own else "of your opponent"
    else:
        where = f"in your {ZONES[effect.zone]}" if own else f"in your opponent's {ZONES[effect.zone]}"
    limit = f" with power {effect.max_power} or less" if effect.max_power else ""

    if effect.action is Action.DESTROY:
        purpose = "destroy"
    elif effect.destination is Zone.HAND:
        purpose = f"return to {'your' if own else 'their'} hand"
    else:
        purpose = f"move to {'your' if own else 'their'} {ZONES[effect.destination]}"
    return f"Choose {amount} {where}{limit} to {purpose}."


def list_safeguards(numbers: Sequence[int]) -> str:
    """For example "safeguard 2" or "safeguards 2 and 4"."""
    return f"safeguard{'s' if len(numbers) > 1 else ''} {' and '.join(map(str, sorted(numbers)))}"


def count_safeguards(count: int) -> str:
    return "a safeguard" if count == 1 else f"{count} safeguards"
