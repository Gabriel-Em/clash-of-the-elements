"""What the player prefers, kept between two starts of the client."""

import json
import logging
from enum import StrEnum
from pathlib import Path

# in the current folder
PREFERENCES_FILE = Path("preferences.json")



class SafeguardAsking(StrEnum):
    """When the player is asked what to do with a broken safeguard of theirs."""

    # every one is asked about: to the hand, or played for free where it can be
    ALWAYS = "always"
    # only one that could be played for free is asked about, which the opponent can tell; the others go to the hand
    SAFEGUARD_ACTIVE = "safeguard_active"
    # every one goes to the hand, also one that could be played for free
    NEVER = "never"


class Speed(StrEnum):
    """How fast what happens in a match is shown. There is no slower speed than the normal one: the server allows the
    time that it takes, and whoever watched more slowly would still be watching when their clock starts."""

    NORMAL = "normal"
    FAST = "fast"


# the name of each preference in the file, with its default
DEFAULTS = {
    # a phase with nothing to do passes by itself
    "auto_advance": True,
    "safeguard_asking": SafeguardAsking.ALWAYS,
    # cards fade from one place to another instead of flying, and nothing shakes or slides
    "reduced_motion": False,
    "animation_speed": Speed.NORMAL,
}

logger = logging.getLogger(__name__)


class Preferences:
    """Without a path, what is preferred lasts only while the client runs."""

    def __init__(self, path: Path | None):
        self._path = path
        self.auto_advance: bool = DEFAULTS["auto_advance"]
        self.safeguard_asking: SafeguardAsking = DEFAULTS["safeguard_asking"]
        self.reduced_motion: bool = DEFAULTS["reduced_motion"]
        self.animation_speed: Speed = DEFAULTS["animation_speed"]
        if path:
            self._load()

    def set_auto_advance(self, on: bool) -> None:
        self._set("auto_advance", on)

    def set_safeguard_asking(self, asking: SafeguardAsking) -> None:
        self._set("safeguard_asking", asking)

    def set_reduced_motion(self, on: bool) -> None:
        self._set("reduced_motion", on)

    def set_animation_speed(self, speed: Speed) -> None:
        self._set("animation_speed", speed)

    def _set(self, name: str, value: bool | SafeguardAsking | Speed) -> None:
        """It holds even if it can't be saved, and then the error is raised."""
        setattr(self, name, value)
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
                if isinstance(DEFAULTS[name], bool):
                    if not isinstance(value, bool):
                        raise TypeError(f"{name} is true or false, not {value!r}")
                else:
                    found[name] = type(DEFAULTS[name])(value)
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError) as error:
            # the defaults hold, and changing one replaces the file
            logger.warning("Can't use %s: %r", self._path, error)
            return
        for name, value in found.items():
            setattr(self, name, value)
