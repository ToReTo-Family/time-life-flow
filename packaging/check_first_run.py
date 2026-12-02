"""Verify that a distribution opens a new, empty database in a test profile."""

import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

database = Path(sys.argv[1]).resolve()
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if {"profile", "tasks", "operations", "profile_view"} <= names:
                for table in ("profile", "tasks", "operations"):
                    assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
                assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
                assert not database.with_suffix(".session").exists()
                print("Fresh database is empty and no saved session exists.")
                break
    time.sleep(.5)
else:
    raise SystemExit("The application did not initialize a fresh database")
