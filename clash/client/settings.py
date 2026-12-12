"""Where the server is, from a file next to the program that players can edit."""

import ssl
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from clash.protocol import DEFAULT_PORT

# in the current folder
SETTINGS_FILE = Path("client_settings.toml")
LOCAL_SERVER = f"ws://127.0.0.1:{DEFAULT_PORT}"


class InvalidSettings(Exception):
    """The message can be shown to the player."""


@dataclass(frozen=True)
class Settings:
    server: str = LOCAL_SERVER
    # None for the certificates that the operating system trusts
    tls: ssl.SSLContext | None = None


def load_settings(path: Path = SETTINGS_FILE) -> Settings:
    """Without the file, the server is on this computer."""
    if not path.exists():
        return Settings()
    try:
        # Windows editors may put a byte order mark at the beginning
        values = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        return _read(values, path.parent)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise InvalidSettings(f"{path.name} is not a valid TOML file: {error}") from error
    except InvalidSettings as error:
        raise InvalidSettings(f"{path.name}: {error}") from error


def _read(values: dict, folder: Path) -> Settings:
    if unknown := values.keys() - {"server", "certificate"}:
        raise InvalidSettings(f"unknown setting {', '.join(sorted(unknown))}")
    server, certificate = values.get("server"), values.get("certificate")
    if not isinstance(server, str):
        raise InvalidSettings('server must be an address in quotes, such as "wss://example.com:8765"')
    if not _is_address(server):
        raise InvalidSettings(f'server must look like "wss://example.com:8765", not "{server}"')
    if certificate is None:
        return Settings(server)

    if not isinstance(certificate, str):
        raise InvalidSettings("certificate must be the name of a file, in quotes")
    if not server.startswith("wss://"):
        raise InvalidSettings("a certificate needs a server address that starts with wss://")
    return Settings(server, _trust_only(folder / certificate))


def _is_address(text: str) -> bool:
    try:
        parts = urlsplit(text)
        # reading the port checks it
        return parts.scheme in ("ws", "wss") and bool(parts.hostname) and parts.port != 0
    except ValueError:
        return False


def _trust_only(certificate: Path) -> ssl.SSLContext:
    try:
        context = ssl.create_default_context(cafile=certificate)
    except OSError as error:
        raise InvalidSettings(f"the certificate {certificate.name} can't be read: {error}") from error
    # only the server has the key of this certificate, so it may have any address, which often changes at home
    context.check_hostname = False
    return context
