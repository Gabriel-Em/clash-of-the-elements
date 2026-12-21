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


class Shard:
    """A process of a run: it ends after `polls` questions about whether it has, with the code that it was given."""

    started = []

    def __init__(self, command, *, env, stdout, **options):
        self.command, self.shard, self.log = command, env["SHARD"], stdout
        self.polls, self.code = self.script[self.shard]
        self.terminated = False
        self.started.append(self)

    script: dict = {}

    def poll(self):
        if self.terminated:
            return -15
        if self.polls > 0:
            self.polls -= 1
            return None
        return self.code

    def terminate(self):
        self.terminated = True

    def wait(self):
        return self.poll() if self.terminated or self.polls == 0 else self.code


def run_shards(monkeypatch, script, **options):
    Shard.started = []
    Shard.script = script
    monkeypatch.setattr(run_tests.subprocess, "Popen", Shard)
    root = options.pop("root", ROOT)
    code = run_tests.run_in_shards(len(script), options.pop("arguments", []), root, interval=0, **options)
    return code, Shard.started


def test_every_shard_of_the_split_is_given_to_one_process(monkeypatch):
    code, started = run_shards(monkeypatch, {f"{i}/3": (0, 0) for i in range(3)}, arguments=["-m", "not slow"])

    assert code == 0
    assert [shard.shard for shard in started] == ["0/3", "1/3", "2/3"]
    assert all(shard.command[-2:] == ["-m", "not slow"] for shard in started)
    assert not any(shard.terminated for shard in started)


def test_when_a_shard_fails_the_others_are_stopped_and_the_run_fails(monkeypatch):
    code, started = run_shards(monkeypatch, {"0/3": (50, 0), "1/3": (2, 1), "2/3": (50, 0)})

    assert code == 1
    assert [shard.terminated for shard in started] == [True, False, True]
    assert all("-x" in shard.command for shard in started)


def test_a_run_that_keeps_going_lets_every_shard_finish_and_does_not_stop_at_the_first_failure(monkeypatch):
    code, started = run_shards(monkeypatch, {"0/2": (5, 0), "1/2": (1, 1)}, keep_going=True)

    assert code == 1
    assert not any(shard.terminated for shard in started)
    assert not any("-x" in shard.command for shard in started)


def test_a_shard_without_a_test_left_over_is_not_a_failure(monkeypatch):
    code, _ = run_shards(monkeypatch, {"0/2": (0, 0), "1/2": (0, run_tests.NO_TESTS)})

    assert code == 0


def test_the_tests_that_failed_are_read_from_the_logs_with_the_spaces_of_their_names(tmp_path):
    log = tmp_path / "shard.log"
    log.write_text(
        "....F\n"
        "FAILED tests/test_a.py::test_one - assert 1 == 2\n"
        "FAILED tests/test_b.py::test_two[by dragging] - AssertionError\n"
        "ERROR tests/test_c.py::test_three\n"
        "1 failed, 4 passed in 3.00s\n",
        encoding="utf-8",
    )

    assert run_tests.failed_in([log]) == [
        "tests/test_a.py::test_one",
        "tests/test_b.py::test_two[by dragging]",
        "tests/test_c.py::test_three",
    ]


def test_failures_are_remembered_for_the_next_run_and_forgotten_when_there_are_none(tmp_path):
    assert run_tests.remembered_failures(tmp_path) == []

    run_tests.remember_failures(tmp_path, ["tests/test_a.py::test_one", "tests/test_b.py::test_two[by dragging]"])
    assert run_tests.remembered_failures(tmp_path) == [
        "tests/test_a.py::test_one",
        "tests/test_b.py::test_two[by dragging]",
    ]

    run_tests.remember_failures(tmp_path, [])
    assert run_tests.remembered_failures(tmp_path) == []


def test_remembered_failures_run_alone_first_and_the_rest_waits_for_them(monkeypatch, tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    run_tests.remember_failures(tmp_path, ["tests/test_a.py::test_one"])
    ran = []

    def run(command, **options):
        ran.append(command)
        return type("Done", (), {"returncode": 1})()

    monkeypatch.setattr(run_tests.subprocess, "run", run)

    assert run_tests.run_failures_first(tmp_path, ["-m", "not slow"]) == 1
    assert ran[0][-3:] == ["-m", "not slow", "tests/test_a.py::test_one"]
    assert run_tests.remembered_failures(tmp_path) == ["tests/test_a.py::test_one"]


def test_remembered_failures_that_pass_are_forgotten(monkeypatch, tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    run_tests.remember_failures(tmp_path, ["tests/test_a.py::test_one"])
    monkeypatch.setattr(run_tests.subprocess, "run", lambda command, **options: type("Done", (), {"returncode": 0})())

    assert run_tests.run_failures_first(tmp_path, []) == 0
    assert run_tests.remembered_failures(tmp_path) == []


def test_remembered_tests_that_no_longer_exist_are_forgotten_and_do_not_stop_the_run(monkeypatch, tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_gone.py").write_text("", encoding="utf-8")
    run_tests.remember_failures(tmp_path, ["tests/test_gone.py::test_one"])
    monkeypatch.setattr(run_tests.subprocess, "run", lambda command, **options: type("Done", (), {"returncode": 4})())

    assert run_tests.run_failures_first(tmp_path, []) == 0
    assert run_tests.remembered_failures(tmp_path) == []


def test_a_run_that_passes_keeps_the_failures_that_an_earlier_run_remembered(monkeypatch, tmp_path):
    run_tests.remember_failures(tmp_path, ["tests/test_a.py::test_one"])

    code, _ = run_shards(monkeypatch, {"0/2": (0, 0), "1/2": (0, 0)}, root=tmp_path)

    assert code == 0
    assert run_tests.remembered_failures(tmp_path) == ["tests/test_a.py::test_one"]


def test_a_run_that_fails_adds_its_failures_to_the_ones_remembered(monkeypatch, tmp_path):
    run_tests.remember_failures(tmp_path, ["tests/test_a.py::test_one"])

    def Popen(command, *, env, stdout, **options):
        if env["SHARD"] == "0/2":
            stdout.write("FAILED tests/test_b.py::test_two - assert\n")
            stdout.flush()
        return Shard(command, env=env, stdout=stdout)

    Shard.script = {"0/2": (0, 1), "1/2": (0, 0)}
    monkeypatch.setattr(run_tests.subprocess, "Popen", Popen)

    run_tests.run_in_shards(2, [], tmp_path, interval=0)

    assert run_tests.remembered_failures(tmp_path) == ["tests/test_a.py::test_one", "tests/test_b.py::test_two"]


def test_only_the_remembered_tests_whose_files_are_still_there_run_first(monkeypatch, tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    run_tests.remember_failures(tmp_path, ["tests/test_gone.py::test_one", "tests/test_a.py::test_two[by dragging]"])
    ran = []

    def run(command, **options):
        ran.append(command)
        return type("Done", (), {"returncode": 0})()

    monkeypatch.setattr(run_tests.subprocess, "run", run)

    assert run_tests.run_failures_first(tmp_path, []) == 0
    assert ran[0][-1] == "tests/test_a.py::test_two[by dragging]"
    assert "tests/test_gone.py::test_one" not in ran[0]
    assert run_tests.remembered_failures(tmp_path) == []


def test_without_remembered_failures_nothing_runs_first(monkeypatch, tmp_path):
    monkeypatch.setattr(run_tests.subprocess, "run", lambda *arguments, **options: pytest.fail("ran something"))

    assert run_tests.run_failures_first(tmp_path, []) == 0


def test_images_that_the_tests_load_again_are_copies_that_cannot_change_each_other():
    from clash.client import assets

    first = assets.load_image("ui/logo.png")
    before = first.get_at((first.get_width() // 2, first.get_height() // 2))
    first.fill((1, 2, 3, 255))

    second = assets.load_image("ui/logo.png")

    assert second is not first
    assert second.get_at((first.get_width() // 2, first.get_height() // 2)) == before
