"""How the test suite is run: in shards that together run every test once, and the stamp of a tree that was tested."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import run_tests

ROOT = Path(__file__).parent.parent
SMALL_FILE = "tests/test_decks.py"


def collected(shard: str | None) -> list[str]:
    env = {key: value for key, value in os.environ.items() if key != "SHARD"}
    if shard:
        env["SHARD"] = shard
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", SMALL_FILE],
        cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return [line for line in result.stdout.splitlines() if "::" in line]


def test_shards_together_hold_every_test_exactly_once():
    everything = collected(None)

    shards = [collected(f"{index}/3") for index in range(3)]

    assert len(everything) > 30
    assert sorted(test for shard in shards for test in shard) == sorted(everything)
    assert all(shard for shard in shards)


@pytest.mark.parametrize("shard", ["3/3", "-1/3", "0/0", "one", "1/2/3"])
def test_a_shard_that_does_not_exist_is_refused(shard):
    env = {**os.environ, "SHARD": shard}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", SMALL_FILE],
        cwd=ROOT, env=env, capture_output=True, text=True,
    )  # fmt: skip

    assert result.returncode != 0
    assert "SHARD" in result.stdout + result.stderr


def test_the_stamp_of_a_tree_changes_with_a_file_and_not_with_the_stamp_itself(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.py").write_text("one", encoding="utf-8")
    first = run_tests.tree_stamp(tmp_path)

    run_tests.write_stamp(tmp_path, first)
    assert run_tests.tree_stamp(tmp_path) == first
    assert run_tests.is_stamped(tmp_path)

    (tmp_path / "a.py").write_text("two", encoding="utf-8")
    assert run_tests.tree_stamp(tmp_path) != first
    assert not run_tests.is_stamped(tmp_path)

    (tmp_path / "a.py").write_text("one", encoding="utf-8")
    assert run_tests.is_stamped(tmp_path)


def test_a_tree_without_a_stamp_is_not_stamped(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)

    assert not run_tests.is_stamped(tmp_path)


def test_every_shard_of_the_split_is_given_to_one_process(monkeypatch):
    commands = []

    class Process:
        returncode = 0

        def __init__(self, command, **options):
            commands.append((command, options["env"]["SHARD"]))

        def wait(self):
            return 0

    monkeypatch.setattr(run_tests.subprocess, "Popen", Process)
    monkeypatch.setattr(run_tests, "_summary", lambda logs: [])

    run_tests.run_in_shards(3, ["-m", "not slow"], ROOT)

    assert [shard for _, shard in commands] == ["0/3", "1/3", "2/3"]
    assert all(command[-2:] == ["-m", "not slow"] for command, _ in commands)


def test_images_that_the_tests_load_again_are_copies_that_cannot_change_each_other():
    from clash.client import assets

    first = assets.load_image("ui/logo.png")
    before = first.get_at((first.get_width() // 2, first.get_height() // 2))
    first.fill((1, 2, 3, 255))

    second = assets.load_image("ui/logo.png")

    assert second is not first
    assert second.get_at((first.get_width() // 2, first.get_height() // 2)) == before
