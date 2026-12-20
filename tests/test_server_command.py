"""The command that starts the server."""

import contextlib
import sqlite3
import sys

import pytest

from clash.server.__main__ import main

POSITION = '{"players": [{}, {}]}'


def run(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["clash.server", *arguments])
    with pytest.raises(SystemExit) as stopped:
        main()
    return stopped.value.code


def test_a_position_that_is_not_there_or_not_valid_stops_the_server_and_names_the_file(monkeypatch, tmp_path, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text('{"players": [{"hand": ["Flx"]}, {}]}', encoding="utf-8")

    for path in (tmp_path / "missing.json", broken):
        assert run(monkeypatch, "--position", str(path)) == 2
        assert str(path) in capsys.readouterr().err


def test_a_position_is_not_played_on_a_server_that_others_can_reach(monkeypatch, tmp_path, capsys):
    path = tmp_path / "position.json"
    path.write_text(POSITION, encoding="utf-8")

    assert run(monkeypatch, "--position", str(path), "--host", "0.0.0.0") == 2

    assert "only for this computer" in capsys.readouterr().err


def test_a_position_and_a_scenario_cannot_be_asked_for_together(monkeypatch, tmp_path, capsys):
    path = tmp_path / "position.json"
    path.write_text(POSITION, encoding="utf-8")

    assert run(monkeypatch, "--position", str(path), "--scenario", "Deaths", "Blocking") == 2

    assert "not allowed with" in capsys.readouterr().err


def test_database_is_backed_up_before_the_server_opens_it(monkeypatch, tmp_path):
    database = tmp_path / "online.sqlite3"
    with contextlib.closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE before_the_update (id INTEGER)")
    # a database from a newer game, which the server refuses to open
    with contextlib.closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA user_version = 999")

    assert run(monkeypatch, "--database", str(database), "--port", "0") == 2

    (copy,) = (tmp_path / "backups").iterdir()
    with contextlib.closing(sqlite3.connect(copy)) as connection:
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == [("before_the_update",)]
