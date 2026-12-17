"""The keywords of a card, each with its icon and the one definition that is shown for it."""

from dataclasses import dataclass

from clash.cards import Ability, Card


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
    Ability.REBOUND: Keyword(
        "Rebound", "icon_rebound", "After it attacks, it returns to its owner's hand."
    ),
    Ability.BANE: Keyword("Bane", "icon_bane", "When it battles, both creatures are destroyed."),
    Ability.CRUSH: Keyword(
        "Crush", "icon_crush", "Safeguards that it breaks go to the graveyard instead of the hand."
    ),
    Ability.SAFEGUARD_ACTIVE: Keyword(
        "Safeguard Active", "icon_safeguard_active", "It can be played for free when it is a broken safeguard."
    ),
    Ability.DOUBLE_BREAKER: Keyword("Double Breaker", "icon_double_breaker", "It breaks two safeguards with one attack."),
}


def keywords_of(card: Card) -> list[Keyword]:
    found = [keyword for ability, keyword in BY_ABILITY.items() if ability in card.abilities]
    if card.bloodthirst:
        found.append(
            Keyword(
                f"Bloodthirst +{card.bloodthirst}", "icon_bloodthirst", f"+{card.bloodthirst} power while attacking."
            )
        )
    return found
