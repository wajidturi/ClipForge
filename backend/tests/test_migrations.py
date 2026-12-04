from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, inspect

from cutify.core.config import get_settings
from cutify.db import (
    migrate,
    models,  # noqa: F401
)
from cutify.db.base import Base

EXPECTED = set(Base.metadata.tables)


def _tables(url: str) -> set[str]:
    eng = create_engine(url)
    try:
        return set(inspect(eng).get_table_names()) - {"alembic_version"}
    finally:
        eng.dispose()


def _roundtrip(url: str) -> None:
    migrate.upgrade(url)
    assert _tables(url) == EXPECTED
    migrate.downgrade(url, "base")
    assert _tables(url) == set()
    migrate.upgrade(url)  # upgrade again after a full downgrade
    assert _tables(url) == EXPECTED


def test_migrations_sqlite() -> None:
    _roundtrip(get_settings().resolved_database_url)


def test_models_match_migrations() -> None:
    """Autogenerate must find nothing to do: models and migrations are in sync."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    url = get_settings().resolved_database_url
    migrate.upgrade(url)
    eng = create_engine(url)
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    eng.dispose()
    assert diff == []


@pytest.mark.postgres
@pytest.mark.skipif(
    not os.environ.get("CUTIFY_TEST_POSTGRES_URL"), reason="CUTIFY_TEST_POSTGRES_URL not set"
)
def test_migrations_postgres() -> None:
    _roundtrip(os.environ["CUTIFY_TEST_POSTGRES_URL"])


def test_upgrades_keep_child_rows_sqlite() -> None:
    """SQLite batch migrations rebuild a table and DROP the old one. With foreign keys
    on, that DROP cascaded into every child table: 0008 (a column on `shorts`) wiped
    all short parts and versions, 0006 (on `creators`) unlinked sources. Seed rows on
    the oldest schema, upgrade to head, and check nothing was lost or unlinked."""
    import sqlite3

    url = get_settings().resolved_database_url
    migrate.downgrade(url, "base")
    migrate.upgrade(url, "0005")
    db = sqlite3.connect(url.removeprefix("sqlite:///"))
    # created_at / updated_at: any text works for SQLite
    db.executescript("""
        insert into creators (id, platform, handle, enabled, clip_policy, created_at, updated_at)
          values ('c1', 'youtube', '@x', 1, 'unknown', 'T', 'T');
        insert into sources (id, platform, external_id, url, status, creator_id, meta,
                             created_at, updated_at)
          values ('s1', 'youtube', 'v', 'u', 'ready', 'c1', '{}', 'T', 'T');
        insert into shorts (id, source_id, format, hashtags, keywords, status,
                            created_at, updated_at)
          values ('h1', 's1', 'moment', '[]', '[]', 'review', 'T', 'T');
        insert into short_parts (id, short_id, idx, start_s, end_s) values ('p1', 'h1', 0, 1, 2);
        insert into short_versions (id, short_id, version_no, origin, settings, edl,
                                    caption_overrides, status, created_at, updated_at)
          values ('v1', 'h1', 1, 'render', '{}', '[]', '{}', 'ready', 'T', 'T');
        insert into qc_reports (id, short_version_id, verdict, checks, reasons,
                                created_at, updated_at)
          values ('q1', 'v1', 'pass', '{}', '[]', 'T', 'T');
    """)
    db.commit()
    db.close()
    migrate.upgrade(url)
    db = sqlite3.connect(url.removeprefix("sqlite:///"))
    try:
        counts = {
            "creators": "select count(*) from creators",
            "sources": "select count(*) from sources",
            "shorts": "select count(*) from shorts",
            "short_parts": "select count(*) from short_parts",
            "short_versions": "select count(*) from short_versions",
            "qc_reports": "select count(*) from qc_reports",
        }
        for table, sql in counts.items():
            assert db.execute(sql).fetchone()[0] == 1, table
        assert db.execute("select creator_id from sources").fetchone()[0] == "c1"
    finally:
        db.close()
