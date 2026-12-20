"""Messages that the player asked not to be shown again, kept between two starts of the client."""

import json
import logging
from enum import StrEnum
from pathlib import Path

# in the current folder
HIDDEN_NOTICES_FILE = Path("hidden_notices.json")

logger = logging.getLogger(__name__)


class Notice(StrEnum):
    # a spell played while it has nothing to target goes to the graveyard and does nothing
    SPELL_WITHOUT_TARGETS = "spell_without_targets"
    # a card dropped on the battle zone during the mana phase, which is then skipped
    SKIP_MANA = "skip_mana"
    # the mana was chosen for the player
    AUTOMATIC_PAYMENT = "automatic_payment"
    # an attack during the mana phase, which skips it and the summon phase
    ATTACK_FROM_MANA = "attack_from_mana"
    # an attack during the summon phase while cards could still be played
    ATTACK_FROM_SUMMON = "attack_from_summon"
    # asking only for Safeguard Active, which lets the opponent tell that the player has one
    SAFEGUARD_ACTIVE_TELLS = "safeguard_active_tells"


class HiddenNotices:
    """Without a path, what is hidden lasts only while the client runs."""

    def __init__(self, path: Path | None):
        self._path = path
        self._hidden: set[Notice] = self._load() if path else set()

    def __contains__(self, notice: Notice) -> bool:
        return notice in self._hidden

    def hide(self, notice: Notice) -> None:
        self._hidden.add(notice)
        self._save()

    def show(self, notice: Notice) -> None:
        """As if it had never been hidden."""
        self._hidden.discard(notice)
        self._save()

    def _save(self) -> None:
        if self._path:
            self._path.write_text(json.dumps(sorted(self._hidden)), encoding="utf-8")

    def _load(self) -> set[Notice]:
        try:
            names = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(names, list):
                raise TypeError(f"a list was expected, not {type(names).__name__}")
        except FileNotFoundError:
            return set()
        except (OSError, ValueError, TypeError) as error:
            # every notice is shown again, and hiding one replaces the file
            logger.warning("Can't use %s: %r", self._path, error)
            return set()
        # a newer client may know notices that this one doesn't
        known = {notice.value for notice in Notice}
        return {Notice(name) for name in names if isinstance(name, str) and name in known}
