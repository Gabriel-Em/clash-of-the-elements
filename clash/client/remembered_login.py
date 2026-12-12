"""Keeps the player logged in between two starts of the client.

The file never contains the password. The server gives the client a random token, which only this server accepts.
"""

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

# in the current folder
REMEMBERED_LOGIN_FILE = Path("remembered_login.json")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RememberedLogin:
    username: str
    token: str


class LoginStore:
    """One file with the last login that was remembered, for one server."""

    def __init__(self, path: Path, server: str):
        self._path = path
        self._server = server

    def load(self) -> RememberedLogin | None:
        try:
            values = json.loads(self._path.read_text(encoding="utf-8"))
            server, username, token = values["server"], values["username"], values["token"]
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as error:
            # the player can still log in with the password, which replaces the file
            logger.warning("Can't use %s: %r", self._path, error)
            return None
        return RememberedLogin(username, token) if server == self._server else None

    def save(self, login: RememberedLogin) -> None:
        values = {"server": self._server, "username": login.username, "token": login.token}
        # whoever can read the file can log in
        with open(self._path, "w", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as file:
            json.dump(values, file)

    def forget(self) -> None:
        self._path.unlink(missing_ok=True)
