"""Packages the client for Windows as a zip file that runs without installing anything. Needs uv, and works on any system.

The package contains the official embeddable Python, the dependencies, the client and its assets, but not the server.
"""

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from clash.client.settings import LOCAL_SERVER, SETTINGS_FILE, load_settings

PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"

ROOT = Path(__file__).parent.parent
NAME = "Clash of the Elements"
PACKAGE = ROOT / "dist" / "clash-of-the-elements-windows.zip"
CLIENT_PARTS = ("cards", "client", "protocol", "rules")
# listed, so that working files don't slip into the package; the client plays no audio
ASSET_FOLDERS = ("avatars", "backgrounds", "card_art", "cursors", "fonts", "frames", "icons", "ui", "vfx")

# where the packaged Python looks for modules, relative to its own folder
MODULE_PATHS = "python314.zip\n.\nlib\n"

LAUNCHER = """\
@echo off
cd /d "%~dp0"
start "" "program\\pythonw.exe" "program\\start.py"
"""

# there is no console that could show errors
START_SCRIPT = """\
import sys

sys.stdout = sys.stderr = open("client.log", "a", encoding="utf-8", buffering=1)

from clash.client.__main__ import main

main()
"""


def main():
    parser = argparse.ArgumentParser(prog="python -m tools.package_windows_client", description=__doc__.splitlines()[0])
    parser.add_argument("--server", default=LOCAL_SERVER, help="address the client connects to (default: %(default)s)")
    parser.add_argument("--certificate", type=Path, help="the server's certificate, if it made its own")
    arguments = parser.parse_args()

    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / NAME
        program = folder / "program"
        program.mkdir(parents=True)

        write_settings(folder, arguments.server, arguments.certificate)
        add_python(program, Path(temporary) / "python.zip")
        add_dependencies(program / "lib")
        add_program(program)
        (program / "start.py").write_text(START_SCRIPT, encoding="utf-8")
        (folder / f"{NAME}.bat").write_text(LAUNCHER, encoding="ascii", newline="\r\n")

        PACKAGE.parent.mkdir(exist_ok=True)
        shutil.make_archive(str(PACKAGE.with_suffix("")), "zip", temporary, NAME)
    print(f"Created {PACKAGE.relative_to(ROOT)} ({PACKAGE.stat().st_size / 1e6:.0f} MB) for {arguments.server}")


def write_settings(folder: Path, server: str, certificate: Path | None) -> None:
    lines = [f'server = "{server}"']
    if certificate:
        # only the certificate: a key in the same file would let everybody pose as the server
        if "PRIVATE KEY" in certificate.read_text(encoding="ascii"):
            raise SystemExit(f"{certificate} contains a private key, which must stay on the server.")
        shutil.copy(certificate, folder / "server.crt")
        lines.append('certificate = "server.crt"')
    path = folder / SETTINGS_FILE
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\r\n")
    # finds mistakes before the package is handed out
    load_settings(path)


def add_program(program: Path) -> None:
    # the last pattern is for the marks that Windows puts on downloaded files
    ignored = shutil.ignore_patterns("__pycache__", ".gitkeep", "*:Zone.Identifier", "images")
    for part in CLIENT_PARTS:
        shutil.copytree(ROOT / "clash" / part, program / "clash" / part, ignore=ignored)
    shutil.copy(ROOT / "clash" / "__init__.py", program / "clash")
    for folder in ASSET_FOLDERS:
        shutil.copytree(ROOT / "assets" / folder, program / "assets" / folder, ignore=ignored)


def add_python(program: Path, archive: Path) -> None:
    with urllib.request.urlopen(PYTHON_URL) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != PYTHON_SHA256:
        raise SystemExit(f"{PYTHON_URL} is not the expected file.")
    archive.write_bytes(content)
    shutil.unpack_archive(archive, program)
    (program / "python314._pth").write_text(MODULE_PATHS, encoding="ascii")


def add_dependencies(folder: Path) -> None:
    requirements = folder.parent / "requirements.txt"
    subprocess.run(["uv", "export", "--quiet", "--no-dev", "--output-file", requirements], cwd=ROOT, check=True)
    subprocess.run(
        ["uv", "pip", "install", "--quiet", "--target", folder, "--requirements", requirements, "--require-hashes",
         "--python-platform", "x86_64-pc-windows-msvc", "--python-version", "3.14", "--only-binary", ":all:"],
        cwd=ROOT, check=True,
    )  # fmt: skip
    requirements.unlink()


if __name__ == "__main__":
    main()
