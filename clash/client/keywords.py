"""The keywords of a card, each with its icon and the one definition that is shown for it."""

from collections.abc import Collection
from dataclasses import dataclass

from clash.cards import Ability, Action, Card, Effect, Zone


@dataclass(frozen=True)
class Keyword:
    name: str
    icon: str
    definition: str


BY_ABILITY = {
    Ability.DEFENDER: Keyword("Defender", "icon_defender", "It can block attacks while it is ready."),
    Ability.CANNOT_ATTACK: Keyword("Cannot Attack", "icon_cannot_attack", "It can never attack."),
    Ability.WARDEN: Keyword("Warden", "icon_warden", "It can only attack creatures."),
    Ability.UNBLOCKABLE: Keyword("Unblockable", "icon_unblockable", "Its attacks can't be blocked."),
    Ability.RUSH: Keyword("Rush", "icon_rush", "It can attack the turn it is summoned."),
    Ability.REBOUND: Keyword("Rebound", "icon_rebound", "After it attacks, it returns to its owner's hand."),
    Ability.BANE: Keyword("Bane", "icon_bane", "When it battles, both creatures are destroyed."),
    Ability.CRUSH: Keyword("Crush", "icon_crush", "Safeguards that it breaks go to the graveyard instead of the hand."),
    Ability.SAFEGUARD_ACTIVE: Keyword(
        "Safeguard Active", "icon_safeguard_active", "It can be played for free when it is a broken safeguard."
    ),
    Ability.DOUBLE_BREAKER: Keyword(
        "Double Breaker", "icon_double_breaker", "It breaks two safeguards with one attack."
    ),
    Ability.HUNTER: Keyword("Hunter", "icon_hunter", "It can attack ready enemy creatures with lower power."),
    Ability.CIRCUIT: Keyword(
        "Circuit", "icon_circuit", "Its text only works while you control another Circuit creature."
    ),
    Ability.RECKLESS: Keyword("Reckless", "icon_reckless", "It must attack each turn if it can."),
}
REVIVE = Keyword(
    "Revive", "icon_revive", "A creature comes back from the graveyard into the battle zone for free, as if summoned."
)


def keywords_of(card: Card, abilities: Collection[Ability] | None = None) -> list[Keyword]:
    """Those of the abilities that it has now, which can be more or fewer than are printed; by default the printed
    ones."""
    has = card.abilities if abilities is None else abilities
    found = [keyword for ability, keyword in BY_ABILITY.items() if ability in has]
    if card.bloodthirst:
        found.append(_bloodthirst(card.bloodthirst))
    if card.fortify:
        found.append(Keyword(f"Fortify +{card.fortify}", "icon_fortify", f"+{card.fortify} power while blocking."))
    if card.guardbreaker:
        found.append(
            Keyword(
                f"Guardbreaker {card.guardbreaker}",
                "icon_guardbreaker",
                f"Creatures whose power while blocking would be {card.guardbreaker} or less can't block it.",
            )
        )
    if any(_revives(effect) for effect in card.effects):
        found.append(REVIVE)
    return found


def _bloodthirst(amount: int) -> Keyword:
    return Keyword(f"Bloodthirst +{amount}", "icon_bloodthirst", f"+{amount} power while attacking.")


def named_by_auras(card: Card) -> list[Keyword]:
    """Those that the card's text names because it gives them to creatures, which explains them without the card having
    them."""
    named = []
    for aura in card.auras:
        named += [keyword for ability, keyword in BY_ABILITY.items() if ability in aura.abilities]
        if aura.bloodthirst:
            named.append(_bloodthirst(aura.bloodthirst))
    return named


@dataclass(frozen=True)
class Shown:
    """A keyword as a creature has it now."""

    keyword: Keyword
    # given by an aura, and not printed on the card
    granted: bool = False
    # printed or granted, but of no use now: Defender while the creature can't block, or what an aura took away
    cancelled: bool = False


def keywords_now(
    card: Card, abilities: Collection[Ability] | None = None, cannot_block: bool = False, bloodthirst: int | None = None
) -> list[Shown]:
    """The keywords of a creature as auras have left them. Without abilities, those that are printed."""
    printed = keywords_of(card)
    now = keywords_of(card, abilities)
    names = {keyword.name for keyword in printed}
    defender = BY_ABILITY[Ability.DEFENDER].name
    shown = [Shown(keyword, keyword.name not in names, cannot_block and keyword.name == defender) for keyword in now]
    current = {keyword.name for keyword in now}
    gone = [Shown(keyword, cancelled=True) for keyword in printed if keyword.name not in current]
    if bloodthirst is not None and bloodthirst != card.bloodthirst:
        # what is granted adds up with what is printed, and is shown as one
        replaced = _bloodthirst(card.bloodthirst).name
        shown = [other for other in shown if other.keyword.name != replaced]
        shown.append(Shown(_bloodthirst(bloodthirst), granted=True))
    return shown + gone


def _revives(effect: Effect) -> bool:
    return effect.action is Action.MOVE and (effect.zone, effect.destination) == (Zone.GRAVEYARD, Zone.BATTLE)
