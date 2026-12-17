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
    Ability.ONLY_ATTACKS_CREATURES: Keyword("Warden", "icon_warden", "It can only attack creatures."),
    Ability.UNBLOCKABLE: Keyword("Unblockable", "icon_unblockable", "Its attacks can't be blocked."),
    Ability.ATTACKS_WHEN_SUMMONED: Keyword("Rush", "icon_rush", "It can attack the turn it is summoned."),
    Ability.RETURNS_AFTER_ATTACK: Keyword(
        "Rebound", "icon_rebound", "After it attacks, it returns to its owner's hand."
    ),
    Ability.DESTROYS_BOTH_IN_BATTLE: Keyword("Bane", "icon_bane", "When it battles, both creatures are destroyed."),
    Ability.CRUSHES_SAFEGUARDS: Keyword(
        "Crush", "icon_crush", "Safeguards that it breaks go to the graveyard instead of the hand."
    ),
    Ability.SAFEGUARD_ACTIVE: Keyword(
        "Safeguard Active", "icon_safeguard_active", "It can be played for free when it is a broken safeguard."
    ),
}
DOUBLE_BREAKER = Keyword("Double Breaker", "icon_double_breaker", "It breaks two safeguards with one attack.")


def keywords_of(card: Card) -> list[Keyword]:
    found = [keyword for ability, keyword in BY_ABILITY.items() if ability in card.abilities]
    if card.safeguards_broken == 2:
        found.append(DOUBLE_BREAKER)
    if card.attack_bonus:
        found.append(
            Keyword(
                f"Bloodthirst +{card.attack_bonus}", "icon_bloodthirst", f"+{card.attack_bonus} power while attacking."
            )
        )
    return found
