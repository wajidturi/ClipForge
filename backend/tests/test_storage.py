"""Phase 10a: storage use and the cleanup (only what can be made or downloaded again)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from cutify.core.config import get_settings
from cutify.db.enums import AssetKind, AssetOwner, Platform, ShortStatus, SourceStatus
from cutify.db.models import MediaAsset, Short, Source
from cutify.db.session import get_sessionmaker
from cutify.services import storage

from .test_render_flow import client

__all__ = ["client"]

OLD = datetime.now(UTC) - timedelta(days=30)


def root() -> Path:
    return get_settings().resolved_data_dir


def write(rel: str, size: int = 1000, old: bool = True) -> Path:
    p = root() / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0" * size)
    if old:
        t = OLD.timestamp()
        os.utime(p, (t, t))
    return p


def source(platform: Platform = Platform.youtube, title: str = "stream") -> str:
    with get_sessionmaker()() as s:
        src = Source(
            platform=platform,
            external_id=uuid.uuid4().hex,
            url="https://www.youtube.com/watch?v=abcdefghijk",
            title=title,
            status=SourceStatus.ready,
        )
        s.add(src)
        s.flush()
        sid = str(src.id)
        for kind, name in ((AssetKind.audio, "audio.m4a"), (AssetKind.proxy, "proxy_360p.mp4")):
            write(f"sources/{sid}/{name}", 50_000)
            s.add(
                MediaAsset(
                    owner_type=AssetOwner.source,
                    owner_id=src.id,
                    kind=kind,
                    path=f"sources/{sid}/{name}",
                )
            )
        write(f"sources/{sid}/words.json", 100)
        write(f"sources/{sid}/segments/seg_1.mp4", 7_000)
        s.commit()
    return sid


def short(source_id: str, status: ShortStatus, deleted: bool = False) -> str:
    with get_sessionmaker()() as s:
        sh = Short(
            source_id=uuid.UUID(source_id),
            title=f"{status.value} short",
            status=status,
            deleted_at=OLD if deleted else None,
        )
        s.add(sh)
        s.commit()
        write(f"renders/{sh.id}/v1/short.mp4", 20_000)
        return str(sh.id)


def age_everything() -> None:
    with get_sessionmaker()() as s:
        s.execute(update(Source).values(updated_at=OLD))
        s.execute(update(Short).values(updated_at=OLD))
        s.commit()


def test_cleanup_preview_then_clean(client: TestClient) -> None:
    c = client
    idle = source(title="old stream")  # its only Short was rejected
    short(idle, ShortStatus.rejected)
    busy = source(title="busy stream")  # an approved Short still needs it
    keep = short(busy, ShortStatus.approved)
    upload = source(Platform.file, title="my upload")  # can't be downloaded again
    trashed = short(busy, ShortStatus.approved, deleted=True)
    dropped = short(busy, ShortStatus.dropped)
    write("renders/not-a-short/v1/x.mp4", 3_000)  # leftovers
    write(f"previews/{uuid.uuid4()}_1.00_2.00.jpg", 500)
    write("tmp/exports/old.zip", 4_000)
    write("tmp/exports/new.zip", 4_000, old=False)
    age_everything()

    usage = c.get("/api/v1/storage").json()
    assert usage["retention_days"] == 14 and usage["usage"]["folders"]["sources"] > 0
    assert usage["last"] is None

    r = c.post("/api/v1/storage/cleanup", json={"dry_run": True})
    assert r.status_code == 200, r.text
    p = r.json()
    kinds = {(i["kind"], i["label"]) for i in p["items"]}
    assert ("source", "old stream") in kinds
    assert ("trash", "approved short") in kinds and ("trash", "dropped short") in kinds
    # cut cache of the busy source and of the upload (re-cut from its original)
    assert p["counts"] == {"trash": 2, "source": 1, "cache": 2, "leftover": 3}
    assert not any(i["label"] in ("busy stream", "my upload") for i in p["items"])
    assert (root() / f"sources/{idle}/audio.m4a").exists()  # a preview touches nothing

    r = c.post("/api/v1/storage/cleanup", json={"dry_run": False})
    assert r.json()["bytes"] == p["bytes"]
    assert not (root() / f"sources/{idle}/audio.m4a").exists()
    assert not (root() / f"sources/{idle}/segments").exists()
    assert (root() / f"sources/{idle}/words.json").exists()  # what was analysed stays
    assert not (root() / f"sources/{busy}/segments/seg_1.mp4").exists()  # cut cache
    assert (root() / f"sources/{busy}/audio.m4a").exists()
    assert (root() / f"sources/{upload}/audio.m4a").exists()
    assert not (root() / f"renders/{trashed}").exists()
    assert (root() / f"renders/{keep}").exists()
    assert not (root() / "renders/not-a-short").exists()
    assert not (root() / "tmp/exports/old.zip").exists()
    assert (root() / "tmp/exports/new.zip").exists()
    with get_sessionmaker()() as s:
        src = s.get(Source, uuid.UUID(idle))
        assert src is not None and src.status == SourceStatus.archived
        assert not s.scalars(select(MediaAsset).where(MediaAsset.owner_id == src.id)).all()
        assert s.get(Short, uuid.UUID(trashed)) is None
        assert s.get(Short, uuid.UUID(dropped)) is None
        assert s.get(Short, uuid.UUID(keep)) is not None

    after = c.get("/api/v1/storage").json()
    assert after["archived"] == 1 and after["last"]["bytes"] == p["bytes"]

    # an archived source can't make Shorts until it is downloaded again
    r = c.post("/api/v1/runs", json={"source_ids": [idle], "n": 1, "pick_mode": "free"})
    assert r.status_code == 422 and "download it again" in r.json()["detail"]
    r = c.post(f"/api/v1/sources/{idle}/retry")
    assert r.status_code < 300, r.text
    with get_sessionmaker()() as s:
        src = s.get(Source, uuid.UUID(idle))
        assert src is not None and src.status == SourceStatus.new


def test_retention_off_and_once_a_day(client: TestClient) -> None:
    idle = source()
    age_everything()
    now = datetime.now(UTC)
    with get_sessionmaker()() as s:
        assert storage.plan(s, now, 0) == []
        assert storage.maybe_clean(s, now) is False  # the first day only starts the clock
        src = s.get(Source, uuid.UUID(idle))
        assert src is not None and src.status == SourceStatus.ready
        later = now + timedelta(days=1, minutes=1)
        assert storage.maybe_clean(s, later) is True  # 14 days by default
        assert storage.maybe_clean(s, later + timedelta(hours=2)) is False  # once a day
        s.expire_all()
        src = s.get(Source, uuid.UUID(idle))
        assert src is not None and src.status == SourceStatus.archived
    r = client.patch("/api/v1/settings", json={"values": {"retention_days": 0}})
    assert r.status_code == 200, r.text
    with get_sessionmaker()() as s:
        assert storage.maybe_clean(s, now + timedelta(days=5)) is False
