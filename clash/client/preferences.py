"""What the player prefers, kept between two starts of the client."""

import json
import logging
from pathlib import Path

# in the current folder
PREFERENCES_FILE = Path("preferences.json")

# the name of each preference in the file, with its default
DEFAULTS = {
    # a phase with nothing to do passes by itself
    "auto_advance": True,
    # every broken safeguard goes to the hand without asking, also one that could be played for free
    "safeguards_to_hand": False,
    # a broken safeguard is only asked about when it could be played for free, which the opponent can tell
    "ask_only_for_safeguard_active": False,
}

logger = logging.getLogger(__name__)


class Preferences:
    """Without a path, what is preferred lasts only while the client runs."""

    def __init__(self, path: Path | None):
        self._path = path
        self.auto_advance = DEFAULTS["auto_advance"]
        self.safeguards_to_hand = DEFAULTS["safeguards_to_hand"]
        self.ask_only_for_safeguard_active = DEFAULTS["ask_only_for_safeguard_active"]
        if path:
            self._load()

    def set_auto_advance(self, on: bool) -> None:
        self._set("auto_advance", on)

    def set_safeguards_to_hand(self, on: bool) -> None:
        self._set("safeguards_to_hand", on)

    def set_ask_only_for_safeguard_active(self, on: bool) -> None:
        self._set("ask_only_for_safeguard_active", on)

    def _set(self, name: str, on: bool) -> None:
        """It holds even if it can't be saved, and then the error is raised."""
        setattr(self, name, on)
        if self._path:
            values = {name: getattr(self, name) for name in DEFAULTS}
            self._path.write_text(json.dumps(values), encoding="utf-8")

    def _load(self) -> None:
        try:
            values = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(values, dict):
                raise TypeError(f"an object was expected, not {type(values).__name__}")
            # a newer client may have preferences that this one doesn't, and an older file fewer
            found = {name: values[name] for name in DEFAULTS if name in values}
            for name, value in found.items():
                if not isinstance(value, bool):
                    raise TypeError(f"{name} is true or false, not {value!r}")
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError) as error:
            # the defaults hold, and changing one replaces the file
            logger.warning("Can't use %s: %r", self._path, error)
            return
        for name, value in found.items():
            setattr(self, name, value)
