"""Daily copies of the database, which holds everything that the server keeps."""

import contextlib
import sqlite3
from datetime import date
from pathlib import Path

# days of which a copy is kept
KEPT_BACKUPS = 14


def back_up(database: Path, folder: Path, day: date) -> None:
    """Copies the database into the folder, unless there is a copy of the day already: the first one of a day is the
    one that shows the database from before whatever happened since. Older copies than the newest ones are deleted."""
    folder.mkdir(parents=True, exist_ok=True)
    copy = folder / f"{database.stem}-{day.isoformat()}{database.suffix}"
    if not copy.exists():
        _copy(database, copy)

    # only names with a date, as nothing else in the folder is ours to delete
    copies = sorted(folder.glob(f"{database.stem}-????-??-??{database.suffix}"))
    for old in copies[:-KEPT_BACKUPS]:
        old.unlink()


def _copy(database: Path, copy: Path) -> None:
    """Consistent also while the database is written to. A failure leaves no partial copy."""
    partial = copy.with_name(copy.name + ".partial")
    try:
        # read-only, so that a database that isn't there is not created
        with contextlib.closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as source:
            with contextlib.closing(sqlite3.connect(partial)) as target:
                source.backup(target)
        partial.replace(copy)
    finally:
        partial.unlink(missing_ok=True)
