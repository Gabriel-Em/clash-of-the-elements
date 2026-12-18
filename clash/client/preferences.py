"""What the player prefers, kept between two starts of the client."""

import json
import logging
from pathlib import Path

# in the current folder
PREFERENCES_FILE = Path("preferences.json")

logger = logging.getLogger(__name__)


class Preferences:
    """Without a path, what is preferred lasts only while the client runs."""

    def __init__(self, path: Path | None):
        self._path = path
        # a phase with nothing to do passes by itself
        self.auto_advance = True
        if path:
            self._load()

    def set_auto_advance(self, on: bool) -> None:
        self.auto_advance = on
        if self._path:
            self._path.write_text(json.dumps({"auto_advance": on}), encoding="utf-8")

    def _load(self) -> None:
        try:
            values = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(values, dict):
                raise TypeError(f"an object was expected, not {type(values).__name__}")
            # a newer client may have preferences that this one doesn't
            if "auto_advance" in values:
                if not isinstance(values["auto_advance"], bool):
                    raise TypeError(f"auto_advance is true or false, not {values['auto_advance']!r}")
                self.auto_advance = values["auto_advance"]
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError) as error:
            # the defaults hold, and changing one replaces the file
            logger.warning("Can't use %s: %r", self._path, error)
