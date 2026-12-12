import shutil
import ssl
from pathlib import Path

import pytest

from clash.client.settings import InvalidSettings, load_settings
from tools.package_windows_client import write_settings

CERTIFICATES = Path(__file__).parent / "certificates"


@pytest.fixture
def load(tmp_path):
    def load_text(text, encoding="utf-8"):
        path = tmp_path / "client_settings.toml"
        path.write_text(text, encoding=encoding)
        return load_settings(path)

    return load_text


def test_without_a_file_the_server_is_on_this_computer(tmp_path):
    settings = load_settings(tmp_path / "client_settings.toml")

    assert (settings.server, settings.tls) == ("ws://127.0.0.1:8765", None)


@pytest.mark.parametrize("address", ["wss://play.example.com:8765", "ws://192.168.1.20:9000", "wss://[2001:db8::1]:8765"])
def test_address_comes_from_the_file(load, address):
    settings = load(f'# my server\nserver = "{address}"\n')

    assert (settings.server, settings.tls) == (address, None)


def test_file_saved_by_windows_notepad_with_a_byte_order_mark(load):
    assert load('server = "wss://example.com"', encoding="utf-8-sig").server == "wss://example.com"


def test_only_the_given_certificate_is_trusted(load, tmp_path):
    shutil.copy(CERTIFICATES / "server.crt", tmp_path)

    tls = load('server = "wss://203.0.113.5:8765"\ncertificate = "server.crt"').tls

    assert len(tls.get_ca_certs()) == 1
    assert tls.verify_mode is ssl.CERT_REQUIRED


@pytest.mark.parametrize(
    "text, problem",
    [
        ("", "server"),
        ("server = wss://example.com", "TOML"),
        ("server = 5", "server"),
        ('server = ""', "wss://"),
        ('server = "example.com:8765"', "wss://"),
        ('server = "https://example.com"', "wss://"),
        ('server = "wss://"', "wss://"),
        ('server = "wss://example.com:port"', "wss://"),
        ('server = "wss://example.com:99999"', "wss://"),
        ('server = "wss://example.com"\ncertificat = "server.crt"', "certificat"),
        ('server = "wss://example.com"\ncertificate = 1', "certificate"),
        ('server = "wss://example.com"\ncertificate = "missing.crt"', "missing.crt"),
        ('server = "wss://example.com"\ncertificate = "client_settings.toml"', "client_settings.toml"),
        ('server = "ws://example.com"\ncertificate = "client_settings.toml"', "wss://"),
    ],
)
def test_mistakes_are_explained(load, text, problem):
    with pytest.raises(InvalidSettings, match=problem) as error:
        load(text)

    assert "client_settings.toml" in str(error.value)


# the settings inside the package for Windows


def test_packaged_settings_contain_the_address_and_the_certificate(tmp_path):
    write_settings(tmp_path, "wss://203.0.113.5:8765", CERTIFICATES / "server.crt")

    settings = load_settings(tmp_path / "client_settings.toml")
    assert settings.server == "wss://203.0.113.5:8765"
    assert len(settings.tls.get_ca_certs()) == 1
    assert sorted(path.name for path in tmp_path.iterdir()) == ["client_settings.toml", "server.crt"]


def test_private_key_is_never_packaged(tmp_path):
    with pytest.raises(SystemExit, match="private key"):
        write_settings(tmp_path, "wss://203.0.113.5:8765", CERTIFICATES / "server.key")

    assert list(tmp_path.iterdir()) == []


def test_package_with_a_wrong_address_is_refused(tmp_path):
    with pytest.raises(InvalidSettings, match="wss://"):
        write_settings(tmp_path, "203.0.113.5:8765", None)
