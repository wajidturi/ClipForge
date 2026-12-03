"""Move the database from its pre-rename file name (backward compat).

The app was renamed from ClipForge to Cutify, and the default SQLite file from
``LEGACY_DB_FILE`` to ``DB_FILE``. On start the old file is renamed, never copied or
deleted. When it can't be moved safely (another program still has it open, or the
rename fails), nothing changes and ``Settings.sqlite_path`` keeps using the old file.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from cutify.core.config import DB_FILE, LEGACY_DB_FILE, Settings
from cutify.core.logging import get_logger

log = get_logger(__name__)

_SIDE_FILES = ("-wal", "-shm", "-journal")


def move_legacy_database(settings: Settings) -> Path | None:
    """Rename the old database file to the new name; return the new path if it moved."""
    if settings.database_url:
        return None  # a database chosen by the user is never touched
    data = settings.resolved_data_dir
    old, new = data / LEGACY_DB_FILE, data / DB_FILE
    if new.exists() or not old.is_file():
        return None
    try:
        # Fold the write-ahead log into the file. Closing the last connection then
        # removes -wal/-shm; if they stay, another process is using the database.
        con = sqlite3.connect(old, timeout=5)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            con.close()
        busy = [s for s in _SIDE_FILES if old.with_name(old.name + s).exists()]
        if busy:
            log.warning("db.legacy_in_use", path=str(old), files=busy)
            return None
        old.rename(new)
    except (OSError, sqlite3.Error) as e:
        log.warning("db.legacy_move_failed", path=str(old), error=str(e))
        return None
    log.info("db.legacy_moved", old=str(old), new=str(new))
    return new
