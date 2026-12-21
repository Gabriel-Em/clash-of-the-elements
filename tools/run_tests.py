"""Runs the tests in several processes at once, and keeps track of whether the files as they are now have passed them.

    uv run python -m tools.run_tests            all the tests, in 4 shards: the run before a commit
    uv run python -m tools.run_tests --quick    the same without the slow tests, while working
    uv run python -m tools.run_tests --rules    the tests that need no window: the rules, cards, server and protocol
    uv run python -m tools.run_tests --check    whether the files are the ones that last passed all the tests

Arguments after the options go to pytest, for example `-k flies_back`, and then only those tests run.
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
# holds the stamp of the files that passed every test; it is not part of the repository
STAMP_FILE = ".tested_tree"
SHARDS = 4
# the shard of a run that has no test left over
NO_TESTS = 5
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


def run_in_shards(count: int, pytest_arguments: list[str], root: Path = ROOT) -> int:
    """Starts a process for each shard, and returns 0 when all of them passed."""
    started = time.monotonic()
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *pytest_arguments]
    with tempfile.TemporaryDirectory() as folder:
        logs = [Path(folder) / f"shard_{index}.log" for index in range(count)]
        processes = []
        for index, log in enumerate(logs):
            env = {**_environment(), "SHARD": f"{index}/{count}"}
            processes.append(
                subprocess.Popen(command, cwd=root, env=env, stdout=log.open("w"), stderr=subprocess.STDOUT)
            )
        codes = [process.wait() for process in processes]
        print("\n".join(_summary(logs)))
    print(f"{time.monotonic() - started:.0f} s in {count} shards")
    if MEMORY_GUARD in codes:
        print("A shard was stopped by the memory guard: run with fewer shards (--shards).")
    return 0 if all(code in (0, NO_TESTS) for code in codes) else max(codes)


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
    code = run_in_shards(arguments.shards, [*(["-m", "not slow"] if arguments.quick else []), *pytest_arguments])
    if code == 0 and full and tree_stamp() == stamp:
        write_stamp(ROOT, stamp)
        print("Every test passed on these files.")
    sys.exit(code)


if __name__ == "__main__":
    main()
