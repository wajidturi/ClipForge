"""Storage (Phase 10a): what takes disk space, and a cleanup that only removes what
Cutify can make or download again.

What a cleanup removes, after `retention_days` without use (0 = never):

- **Trash:** Shorts deleted from the library (`deleted_at`) and dropped picks: purged
  for good, with their videos.
- **Unused link sources:** a source from a link whose Shorts are all published,
  rejected or dropped (or that has none), and that nothing touched for that long.
  Its audio, 360p proxy, chat replay and cut cache are removed and it becomes
  `archived`; "Download again" brings it back. Transcript and signals stay in the DB.
  Uploaded files are never removed: they can't be downloaded again.
- **Cut cache:** video segments cut for renders, re-made when a render needs them.
- **Leftovers:** folders and previews with no row in the DB, and `tmp/` files older
  than a day.

A dry run (the preview) lists the same items without touching anything. The cleanup
also runs by itself once a day; its last report is kept in `data/cleanup.json`.
"""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from cutify.core.config import Settings, get_settings
from cutify.core.logging import get_logger
from cutify.db.enums import AssetKind, AssetOwner, Platform, ShortStatus, SourceStatus
from cutify.db.models import (
    AutopilotConfig,
    MediaAsset,
    Run,
    RunSource,
    Short,
    Source,
)
from cutify.services import settings_store

log = get_logger(__name__)

REPORT_FILE = "cleanup.json"
EVERY = timedelta(hours=24)
TMP_AGE = timedelta(days=1)
# Shorts that still need their source: editing, previews and re-renders read from it
IN_USE = (
    ShortStatus.picked,
    ShortStatus.rendering,
    ShortStatus.review,
    ShortStatus.approved,
    ShortStatus.scheduled,
    ShortStatus.failed,
)
KEEP_IN_ARCHIVE = ("words.json", "curves.json")  # small; describe what was analysed
KINDS = ("trash", "source", "cache", "leftover")
FOLDERS = ("sources", "renders", "models", "previews", "live", "brand", "backups", "tmp")


class StorageError(ValueError):
    pass


def _utc(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def size_of(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            continue
    return total


def _rm(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


# ------------------------------------------------------------------ usage
def usage(settings: Settings | None = None) -> dict[str, Any]:
    """Bytes per data folder, the database and the free space on the disk."""
    settings = settings or get_settings()
    root = settings.resolved_data_dir
    folders = {name: size_of(root / name) for name in FOLDERS if (root / name).exists()}
    db_bytes = sum(p.stat().st_size for p in root.glob("*.db*") if p.is_file())
    disk = shutil.disk_usage(root)
    return {
        "folders": folders,
        "database": db_bytes,
        "total": sum(folders.values()) + db_bytes,
        "disk_free": disk.free,
        "disk_total": disk.total,
    }


# ------------------------------------------------------------------ what can go
@dataclass
class Item:
    kind: str  # trash / source / cache / leftover
    label: str
    bytes: int
    ref: str  # an id or a path below the data folder
    paths: list[str] = field(default_factory=list)  # below the data folder

    def public(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "bytes": self.bytes, "ref": self.ref}


def _short_paths(root: Path, short_id: uuid.UUID) -> list[Path]:
    return [root / "renders" / str(short_id), *(root / "previews").glob(f"{short_id}_*.jpg")]


def _trash(db: Session, root: Path, cutoff: datetime) -> list[Item]:
    rows = db.scalars(
        select(Short).where(
            or_(
                Short.deleted_at.is_not(None) & (Short.deleted_at < cutoff),
                (Short.status == ShortStatus.dropped) & (Short.updated_at < cutoff),
            )
        )
    ).all()
    out = []
    for s in rows:
        paths = _short_paths(root, s.id)
        out.append(
            Item(
                "trash",
                s.title or s.hook or "Untitled Short",
                sum(size_of(p) for p in paths if p.exists()),
                str(s.id),
                [p.relative_to(root).as_posix() for p in paths],
            )
        )
    return out


def _autopilot_waiting(db: Session) -> set[str]:
    ids: set[str] = set()
    for cfg in db.scalars(select(AutopilotConfig)):
        ids.update(str(x) for x in (cfg.state or {}).get("source_ids") or [])
    return ids


def idle_sources(db: Session, cutoff: datetime) -> list[Source]:
    """Link sources that no Short in use needs and that nothing touched since `cutoff`."""
    busy = select(Short.source_id).where(Short.status.in_(IN_USE), Short.deleted_at.is_(None))
    last_short = (
        select(Short.source_id, func.max(Short.updated_at).label("at"))
        .group_by(Short.source_id)
        .subquery()
    )
    last_run = (
        select(RunSource.source_id, func.max(Run.created_at).label("at"))
        .join(Run, Run.id == RunSource.run_id)
        .group_by(RunSource.source_id)
        .subquery()
    )
    rows = db.execute(
        select(Source, last_short.c.at, last_run.c.at)
        .outerjoin(last_short, last_short.c.source_id == Source.id)
        .outerjoin(last_run, last_run.c.source_id == Source.id)
        .where(
            Source.status == SourceStatus.ready,
            Source.platform != Platform.file,
            Source.id.not_in(busy),
        )
    ).all()
    waiting = _autopilot_waiting(db)
    out = []
    for src, short_at, run_at in rows:
        if str(src.id) in waiting:
            continue
        last = max(x for x in (_utc(src.updated_at), _utc(short_at), _utc(run_at)) if x)
        if last < cutoff:
            out.append(src)
    return out


def _source_files(root: Path, src: Source) -> list[Path]:
    d = root / "sources" / str(src.id)
    if not d.exists():
        return []
    return [p for p in d.iterdir() if p.name not in KEEP_IN_ARCHIVE]


def _sources(db: Session, root: Path, cutoff: datetime) -> list[Item]:
    out = []
    for src in idle_sources(db, cutoff):
        files = _source_files(root, src)
        out.append(
            Item(
                "source",
                src.title or src.url,
                sum(size_of(p) for p in files),
                str(src.id),
                [p.relative_to(root).as_posix() for p in files],
            )
        )
    return out


def _cache(db: Session, root: Path, cutoff: datetime, skip: set[str]) -> list[Item]:
    """Cut segments not used since `cutoff` (sources being archived are counted there)."""
    out = []
    for d in (root / "sources").glob("*/segments"):
        if d.parent.name in skip:
            continue
        for f in d.iterdir():
            try:
                stamp = datetime.fromtimestamp(f.stat().st_mtime, UTC)
            except OSError:
                continue
            if stamp < cutoff:
                rel = f.relative_to(root).as_posix()
                out.append(Item("cache", f.name, size_of(f), rel, [rel]))
    return out


def _ids(db: Session, model: type[Short] | type[Source]) -> set[str]:
    return {str(i) for i in db.scalars(select(model.id))}


def _leftovers(db: Session, root: Path, now: datetime) -> list[Item]:
    shorts, sources = _ids(db, Short), _ids(db, Source)
    found: list[Path] = []
    if (root / "renders").exists():
        found += [p for p in (root / "renders").iterdir() if p.name not in shorts]
    if (root / "sources").exists():
        found += [
            p
            for p in (root / "sources").iterdir()
            if p.is_dir() and not p.name.startswith("_") and p.name not in sources
        ]
    if (root / "previews").exists():
        found += [
            p
            for p in (root / "previews").glob("*.jpg")
            if p.name.split("_", 1)[0] not in shorts | sources
        ]
    if (root / "tmp").exists():
        for p in (root / "tmp").rglob("*"):
            if p.is_file() and datetime.fromtimestamp(p.stat().st_mtime, UTC) < now - TMP_AGE:
                found.append(p)
    return [
        Item(
            "leftover",
            p.relative_to(root).as_posix(),
            size_of(p),
            p.relative_to(root).as_posix(),
            [p.relative_to(root).as_posix()],
        )
        for p in found
    ]


def plan(db: Session, now: datetime, days: int) -> list[Item]:
    if days <= 0:
        return []
    root = get_settings().resolved_data_dir
    cutoff = now - timedelta(days=days)
    sources = _sources(db, root, cutoff)
    return [
        *_trash(db, root, cutoff),
        *sources,
        *_cache(db, root, cutoff, {i.ref for i in sources}),
        *_leftovers(db, root, now),
    ]


# ------------------------------------------------------------------ doing it
def archive_source(db: Session, src: Source) -> None:
    """Remove a link source's video files; it can be downloaded again."""
    root = get_settings().resolved_data_dir
    for p in _source_files(root, src):
        _rm(p)
    db.execute(
        delete(MediaAsset)
        .where(
            MediaAsset.owner_type == AssetOwner.source,
            MediaAsset.owner_id == src.id,
            MediaAsset.kind.in_(
                (AssetKind.audio, AssetKind.video, AssetKind.proxy, AssetKind.segment)
            ),
        )
        .execution_options(synchronize_session=False)
    )
    src.status = SourceStatus.archived
    src.error = None
    src.error_hint = "The video files were removed to free space. Download it again to use it."


def run(db: Session, now: datetime, *, dry_run: bool, days: int | None = None) -> dict[str, Any]:
    """Preview or do a cleanup. Returns the items, the bytes they hold and when."""
    from cutify.services import shorts as shorts_svc

    if days is None:
        days = settings_store.effective(db).retention_days
    items = plan(db, now, days)
    counts = {k: sum(1 for i in items if i.kind == k) for k in KINDS}
    report: dict[str, Any] = {
        "at": now.isoformat(),
        "days": days,
        "dry_run": dry_run,
        "bytes": sum(i.bytes for i in items),
        "counts": counts,
        "items": [i.public() for i in items],
    }
    if dry_run or not items:
        if not dry_run:
            _save_report(report)
        return report
    root = get_settings().resolved_data_dir
    trash = [uuid.UUID(i.ref) for i in items if i.kind == "trash"]
    if trash:
        shorts_svc.purge(db, trash)
    for i in items:
        if i.kind == "source":
            src = db.get(Source, uuid.UUID(i.ref))
            if src is not None and src.status == SourceStatus.ready:
                archive_source(db, src)
        elif i.kind == "cache":
            _rm(root / i.ref)
            db.execute(
                delete(MediaAsset)
                .where(MediaAsset.kind == AssetKind.segment, MediaAsset.path == i.ref)
                .execution_options(synchronize_session=False)
            )
        elif i.kind == "leftover":
            _rm(root / i.ref)
    db.commit()
    _save_report(report)
    log.info("storage.cleaned", bytes=report["bytes"], **counts)
    return report


# ------------------------------------------------------------------ the daily run
def _report_path() -> Path:
    return get_settings().resolved_data_dir / REPORT_FILE


def _save_report(report: dict[str, Any]) -> None:
    short = {k: v for k, v in report.items() if k != "items"}
    _report_path().write_text(json.dumps(short), encoding="utf-8")


def last_report() -> dict[str, Any] | None:
    try:
        data = json.loads(_report_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def maybe_clean(db: Session, now: datetime) -> bool:
    """Once a day, when a retention is set; the first one a day after Cutify first runs."""
    if settings_store.effective(db).retention_days <= 0:
        return False
    last = last_report()
    if last is None:
        # the first day only starts the clock: the user can look at the preview first
        _save_report({"at": now.isoformat(), "days": 0, "dry_run": True, "bytes": 0, "counts": {}})
        return False
    at = _utc(datetime.fromisoformat(last["at"])) if last.get("at") else None
    if at is not None and now - at < EVERY:
        return False
    run(db, now, dry_run=False)
    return True


def view(db: Session) -> dict[str, Any]:
    return {
        "usage": usage(),
        "retention_days": settings_store.effective(db).retention_days,
        "archived": db.scalar(
            select(func.count()).select_from(Source).where(Source.status == SourceStatus.archived)
        )
        or 0,
        "last": last_report(),
    }
