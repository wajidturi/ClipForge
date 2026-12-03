from __future__ import annotations

from pathlib import Path

import pytest

from cutify.cli import main
from cutify.core.config import DB_FILE, LEGACY_DB_FILE, get_settings
from cutify.db.legacy import move_legacy_database
from cutify.db.session import get_engine


def test_db_upgrade_on_fresh_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """First run: neither the data dir nor the database exists yet (regression test)."""
    data = tmp_path / "fresh" / "nested" / "data"
    monkeypatch.setenv("CF_DATA_DIR", str(data))
    monkeypatch.delenv("CF_DATABASE_URL")
    get_settings.cache_clear()
    get_engine.cache_clear()
    assert not data.exists()
    main(["db", "upgrade"])
    assert (data / "cutify.db").is_file()
    assert "upgraded" in capsys.readouterr().out


def test_openapi_command(tmp_path: Path) -> None:
    out = tmp_path / "openapi.json"
    main(["openapi", "--out", str(out)])
    assert '"/api/v1/jobs"' in out.read_text(encoding="utf-8")


def _old_db(data: Path) -> Path:
    """A database under the pre-rename file name, left in WAL mode with a row."""
    import sqlite3

    data.mkdir(parents=True)
    old = data / LEGACY_DB_FILE
    con = sqlite3.connect(old)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE keep (v TEXT)")
    con.execute("INSERT INTO keep VALUES ('my library')")
    con.commit()
    con.close()
    return old


def _use_data_dir(monkeypatch: pytest.MonkeyPatch, data: Path) -> None:
    monkeypatch.setenv("CF_DATA_DIR", str(data))
    monkeypatch.delenv("CF_DATABASE_URL")
    get_settings.cache_clear()
    get_engine.cache_clear()


def test_legacy_database_is_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    data = tmp_path / "data"
    old = _old_db(data)
    _use_data_dir(monkeypatch, data)
    assert get_settings().sqlite_path == old  # used as-is until it is moved
    assert move_legacy_database(get_settings()) == data / DB_FILE
    assert not old.exists()
    assert get_settings().sqlite_path == data / DB_FILE
    con = sqlite3.connect(data / DB_FILE)
    assert con.execute("SELECT v FROM keep").fetchall() == [("my library",)]
    con.close()


def test_legacy_database_in_use_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    data = tmp_path / "data"
    old = _old_db(data)
    _use_data_dir(monkeypatch, data)
    other = sqlite3.connect(old)  # another process still has it open
    other.execute("SELECT * FROM keep").fetchall()
    try:
        assert move_legacy_database(get_settings()) is None
    finally:
        other.close()
    assert old.is_file()
    assert not (data / DB_FILE).exists()
    assert get_settings().sqlite_path == old


def test_legacy_database_never_replaces_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    old = _old_db(data)
    (data / DB_FILE).write_bytes(b"")
    _use_data_dir(monkeypatch, data)
    assert move_legacy_database(get_settings()) is None
    assert old.is_file()
    assert get_settings().sqlite_path == data / DB_FILE
