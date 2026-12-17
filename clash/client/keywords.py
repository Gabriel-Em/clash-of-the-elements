"""The keywords of a card, each with its icon and the one definition that is shown for it."""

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
    Ability.HUNTER: Keyword("Hunter", "icon_hunter", "It can attack ready enemy creatures with lower power."),
    Ability.CIRCUIT: Keyword("Circuit", "icon_circuit", "Its text only works while you control another Circuit creature."),
    Ability.RECKLESS: Keyword("Reckless", "icon_reckless", "It must attack each turn if it can."),
}
REVIVE = Keyword(
    "Revive", "icon_revive", "A creature comes back from the graveyard into the battle zone for free, as if summoned."
)


def keywords_of(card: Card) -> list[Keyword]:
    found = [keyword for ability, keyword in BY_ABILITY.items() if ability in card.abilities]
    if card.bloodthirst:
        found.append(
            Keyword(
                f"Bloodthirst +{card.bloodthirst}", "icon_bloodthirst", f"+{card.bloodthirst} power while attacking."
            )
        )
    if card.fortify:
        found.append(Keyword(f"Fortify +{card.fortify}", "icon_fortify", f"+{card.fortify} power while blocking."))
    if card.guardbreaker:
        found.append(
            Keyword(
                f"Guardbreaker {card.guardbreaker}",
                "icon_guardbreaker",
                f"Creatures with power {card.guardbreaker} or less can't block it.",
            )
        )
    if any(_revives(effect) for effect in card.effects):
        found.append(REVIVE)
    return found


def _revives(effect: Effect) -> bool:
    return effect.action is Action.MOVE and (effect.zone, effect.destination) == (Zone.GRAVEYARD, Zone.BATTLE)
