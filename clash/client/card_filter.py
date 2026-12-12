"""Filters of the card collection."""

import operator
from dataclasses import dataclass

from clash.cards import Card, CardType, Element

COMPARISONS = {"=": operator.eq, "<=": operator.le, ">=": operator.ge}


@dataclass(frozen=True)
class CardFilter:
    """None lets every card through."""

    type: CardType | None = None
    element: Element | None = None
    cost: int | None = None
    cost_comparison: str = "="
    # also hides spells, because they have no power
    power: int | None = None
    power_comparison: str = "="

    def matches(self, card: Card) -> bool:
        return (
            self.type in (None, card.type)
            and self.element in (None, card.element)
            and (self.cost is None or COMPARISONS[self.cost_comparison](card.cost, self.cost))
            and (
                self.power is None
                or (card.power is not None and COMPARISONS[self.power_comparison](card.power, self.power))
            )
        )
