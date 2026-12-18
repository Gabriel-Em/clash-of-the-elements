"""What the player prefers, kept between two starts of the client."""

import json
import logging

import pytest

from clash.client.preferences import Preferences


def test_auto_advance_is_on_by_default(tmp_path):
    assert Preferences(tmp_path / "preferences.json").auto_advance
    assert Preferences(None).auto_advance


@pytest.mark.parametrize("value", [True, False])
def test_preference_lasts_until_the_next_start(tmp_path, value):
    path = tmp_path / "preferences.json"

    Preferences(path).set_auto_advance(value)

    assert Preferences(path).auto_advance is value
    assert json.loads(path.read_text(encoding="utf-8"))["auto_advance"] is value


def test_preference_without_a_file_lasts_while_the_client_runs():
    preferences = Preferences(None)

    preferences.set_auto_advance(False)

    assert not preferences.auto_advance


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        '{"auto_advance": 1}',
        '{"auto_advance": "no"}',
        '{"auto_advance": null}',
        '{"safeguards_to_hand": "yes"}',
        '{"ask_only_for_safeguard_active": 0}',
        "\udcff",
    ],
)
def test_unreadable_file_gives_the_defaults_and_says_why(tmp_path, caplog, content):
    path = tmp_path / "preferences.json"
    path.write_bytes(content.encode("utf-8", "surrogateescape"))

    with caplog.at_level(logging.WARNING):
        preferences = Preferences(path)

    assert preferences.auto_advance
    assert "preferences.json" in caplog.text


@pytest.mark.parametrize("content", ["{}", '{"from_a_newer_client": 3}'])
def test_what_isnt_there_keeps_its_default(tmp_path, content):
    path = tmp_path / "preferences.json"
    path.write_text(content, encoding="utf-8")

    assert Preferences(path).auto_advance


def test_preference_that_cant_be_saved_still_holds_and_the_error_is_raised(tmp_path):
    preferences = Preferences(tmp_path / "no_such_folder" / "preferences.json")

    with pytest.raises(OSError):
        preferences.set_auto_advance(False)

    assert not preferences.auto_advance


def test_safeguards_are_asked_about_one_by_one_by_default(tmp_path):
    for preferences in (Preferences(tmp_path / "preferences.json"), Preferences(None)):
        assert not preferences.safeguards_to_hand
        assert not preferences.ask_only_for_safeguard_active


def test_each_preference_lasts_and_leaves_the_others_as_they_are(tmp_path):
    path = tmp_path / "preferences.json"
    preferences = Preferences(path)

    preferences.set_auto_advance(False)
    preferences.set_safeguards_to_hand(True)
    preferences.set_ask_only_for_safeguard_active(True)
    preferences.set_safeguards_to_hand(False)

    again = Preferences(path)
    assert (again.auto_advance, again.safeguards_to_hand, again.ask_only_for_safeguard_active) == (False, False, True)
