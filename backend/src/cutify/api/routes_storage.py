"""Storage (Phase 10a): disk use per folder and a cleanup with a preview."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter
from pydantic import BaseModel

from cutify.api.deps import DB
from cutify.services import storage

router = APIRouter(tags=["storage"])


class Usage(BaseModel):
    folders: dict[str, int]  # bytes per data folder (sources, renders, models, ...)
    database: int
    total: int
    disk_free: int
    disk_total: int


class CleanupItem(BaseModel):
    kind: str  # trash / source / cache / leftover
    label: str
    bytes: int
    ref: str


class CleanupReport(BaseModel):
    at: datetime
    days: int
    dry_run: bool
    bytes: int
    counts: dict[str, int]
    items: list[CleanupItem] = []


class StorageOut(BaseModel):
    usage: Usage
    retention_days: int  # 0 = never clean up by itself
    archived: int  # sources whose video was removed (download again to use)
    last: CleanupReport | None  # the last cleanup that ran (by itself or by hand)


class CleanupIn(BaseModel):
    dry_run: bool = True


@router.get("/storage", response_model=StorageOut)
def get_storage(db: DB) -> StorageOut:
    return StorageOut.model_validate(storage.view(db))


@router.post("/storage/cleanup", response_model=CleanupReport)
def cleanup(body: CleanupIn, db: DB) -> CleanupReport:
    """`dry_run` (the default) only lists what would go; otherwise it goes."""
    return CleanupReport.model_validate(storage.run(db, datetime.now(UTC), dry_run=body.dry_run))
