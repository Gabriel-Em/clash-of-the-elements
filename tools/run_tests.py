"""Runs the tests in several processes at once, and keeps track of whether the files as they are now have passed them.

    uv run python -m tools.run_tests            all the tests, in 4 shards: the run before a commit
    uv run python -m tools.run_tests --quick    the same without the slow tests, while working
    uv run python -m tools.run_tests --rules    the tests that need no window: the rules, cards, server and protocol
    uv run python -m tools.run_tests --check    whether the files are the ones that last passed all the tests

Arguments after the options go to pytest, for example `-k flies_back`, and then only those tests run.

The first failure stops the run, and the tests that failed are run alone first the next time. `--keep-going` lets every
shard finish instead, to see all the failures at once.
"""

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
# holds the stamp of the files that passed every test; neither it nor the next file is part of the repository
STAMP_FILE = ".tested_tree"
# the tests that failed in the last run, one for each line
FAILURES_FILE = ".failed_tests"
SHARDS = 4
# the shard of a run that has no test left over
NO_TESTS = 5
# pytest could not find what it was asked to run
USAGE_ERROR = 4
MEMORY_GUARD = 3


def tree_stamp(root: Path = ROOT) -> str:
    """Identifies the files as they are now: the commit, and what has been changed, added or deleted since."""

    def git(*arguments: str) -> bytes:
        return subprocess.run(["git", *arguments], cwd=root, capture_output=True).stdout

    digest = hashlib.sha256(git("rev-parse", "-q", "--verify", "HEAD"))
    names = set(git("ls-files", "-z", "--modified", "--others", "--deleted", "--exclude-standard").split(b"\0"))
    for name in sorted(names - {b"", STAMP_FILE.encode()}):
        path = root / name.decode()
        digest.update(name + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest() if path.is_file() else b"deleted")
    return digest.hexdigest()


def write_stamp(root: Path, stamp: str) -> None:
    (root / STAMP_FILE).write_text(stamp + "\n", encoding="ascii")


def is_stamped(root: Path = ROOT) -> bool:
    """Whether every test passed on the files exactly as they are."""
    stamp = root / STAMP_FILE
    return stamp.is_file() and stamp.read_text(encoding="ascii").strip() == tree_stamp(root)


def run_in_shards(
    count: int, pytest_arguments: list[str], root: Path = ROOT, keep_going: bool = False, interval: float = 0.2
) -> int:
    """Starts a process for each shard, and returns 0 when all of them passed. The first one that fails stops the
    others, unless the run keeps going."""
    started = time.monotonic()
    fail_fast = [] if keep_going else ["-x"]
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *fail_fast, *pytest_arguments]
    with tempfile.TemporaryDirectory() as folder:
        logs = [Path(folder) / f"shard_{index}.log" for index in range(count)]
        processes = []
        for index, log in enumerate(logs):
            env = {**_environment(), "SHARD": f"{index}/{count}"}
            processes.append(
                subprocess.Popen(command, cwd=root, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
            )
        codes: list[int | None] = [None] * count
        while None in codes:
            for index, process in enumerate(processes):
                if codes[index] is None:
                    codes[index] = process.poll()
            if not keep_going and any(code not in (None, 0, NO_TESTS) for code in codes):
                for index, process in enumerate(processes):
                    if codes[index] is None:
                        process.terminate()
                        codes[index] = process.wait()
                print("A shard failed, so the others were stopped.")
            elif None in codes:
                time.sleep(interval)
        print("\n".join(_summary(logs)))
        if failed := failed_in(logs):
            # with what an earlier run remembered, which a run of some of the tests can't tell has been fixed
            remember_failures(root, list(dict.fromkeys([*remembered_failures(root), *failed])))
    print(f"{time.monotonic() - started:.0f} s in {count} shards")
    finished = [code for code in codes if code is not None]
    if MEMORY_GUARD in finished:
        print("A shard was stopped by the memory guard: run with fewer shards (--shards).")
    # a shard that was stopped by this run is not what failed
    bad = [code for code in finished if code not in (0, NO_TESTS) and code >= 0]
    return max(bad, default=0)


def failed_in(logs: list[Path]) -> list[str]:
    """The tests that failed or had an error, as the logs of the shards name them."""
    failed = []
    for log in logs:
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if found := re.match(r"(?:FAILED|ERROR) (\S.*?)(?: - .*)?$", line):
                failed.append(found.group(1))
    return failed


def remember_failures(root: Path, failed: list[str]) -> None:
    """For the next run, which runs them first. Without any, nothing is left to run first."""
    file = root / FAILURES_FILE
    if failed:
        file.write_text("\n".join(failed) + "\n", encoding="utf-8")
    else:
        file.unlink(missing_ok=True)


def remembered_failures(root: Path) -> list[str]:
    file = root / FAILURES_FILE
    return file.read_text(encoding="utf-8").splitlines() if file.is_file() else []


def run_failures_first(root: Path, pytest_arguments: list[str]) -> int:
    """Runs the tests that failed last time, alone. What passes is forgotten; the exit code is 0 when all of them did,
    or when there were none."""
    # a test of a file that is gone can't be run, and would stop the others from running
    failed = [test for test in remembered_failures(root) if (root / test.split("::")[0]).is_file()]
    if not failed:
        remember_failures(root, [])
        return 0
    print(f"Running the {len(failed)} test(s) that failed last time first.")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *pytest_arguments, *failed]
    code = subprocess.run(command, cwd=root).returncode
    if code in (0, USAGE_ERROR, NO_TESTS):
        # or tests that are gone, renamed or no longer selected, which pytest can't find
        if code:
            print("They can't be found any more, so they are forgotten.")
        remember_failures(root, [])
        return 0
    return code


def _environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key != "SHARD"}


def _summary(logs: list[Path]) -> list[str]:
    """The last line of each shard, and every test that failed."""
    lines, failed = [], []
    for index, log in enumerate(logs):
        text = log.read_text(encoding="utf-8", errors="replace").splitlines()
        lines.append(f"shard {index}: {next((line for line in reversed(text) if line.strip()), 'no output')}")
        failed += [line for line in text if re.match(r"(FAILED|ERROR) ", line) or "guard" in line.lower()]
    return lines + failed


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tools.run_tests", description=__doc__.split("\n\n")[0])
    parser.add_argument("--quick", action="store_true", help="leaves out the slow tests")
    parser.add_argument(
        "--rules", action="store_true", help="only the tests that need no window, without the slow ones"
    )
    parser.add_argument("--check", action="store_true", help="says whether the files have passed every test")
    parser.add_argument("--shards", type=int, default=SHARDS, help="processes at once (default: %(default)s)")
    parser.add_argument("--keep-going", action="store_true", help="doesn't stop at the first failure")
    arguments, pytest_arguments = parser.parse_known_args()

    if arguments.check:
        if is_stamped():
            print("The files are the ones that passed every test.")
            return
        sys.exit("The files have changed since every test passed, or have not been tested.")

    if arguments.rules:
        windowless = sorted(str(path) for path in (ROOT / "tests").glob("test_*.py") if "test_client_" not in path.name)
        code = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-m", "not slow", *windowless, *pytest_arguments], cwd=ROOT
        ).returncode
        sys.exit(code)

    full = not (arguments.quick or pytest_arguments)
    stamp = tree_stamp()
    marks = ["-m", "not slow"] if arguments.quick else []
    if not pytest_arguments and (code := run_failures_first(ROOT, marks)):
        sys.exit(code)
    code = run_in_shards(arguments.shards, [*marks, *pytest_arguments], keep_going=arguments.keep_going)
    if code == 0 and full:
        remember_failures(ROOT, [])
    if code == 0 and full and tree_stamp() == stamp:
        write_stamp(ROOT, stamp)
        print("Every test passed on these files.")
    sys.exit(code)


if __name__ == "__main__":
    main()
