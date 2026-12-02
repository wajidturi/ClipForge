"""Autopilot (Phase 9c): when to run, what to make, a preview and Run now."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from clipforge.api.deps import DB
from clipforge.api.schemas import JobOut
from clipforge.services import autopilot as ap

router = APIRouter(tags=["autopilot"])


class ParamsModel(BaseModel):
    kind: Literal["streams", "videos"] = "streams"
    per_creator: int = Field(default=1, ge=1, le=5)
    max_videos: int = Field(default=3, ge=1, le=10)
    n: int = Field(default=5, ge=1, le=30)
    pick_mode: Literal["smart", "deep", "free"] = "smart"
    length: Literal["short", "medium", "long"] = "short"


class CreatorCounts(BaseModel):
    allowed: int  # enabled creators that allow clipping: the ones autopilot uses
    other: int  # enabled creators with another clip policy: skipped


class LastRound(BaseModel):
    at: datetime
    outcome: str  # run / nothing / failed / stopped
    message: str
    run_id: str | None = None
    problems: list[str] = []


class AutopilotOut(BaseModel):
    enabled: bool
    days: list[int]  # 0 = Monday
    time_local: str
    timezone: str
    params: ParamsModel
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_id: str | None
    phase: str | None  # finding / waiting / None (idle)
    job_id: str | None
    waiting_for: int  # new videos still being downloaded or analysed
    last: LastRound | None
    creators: CreatorCounts


class AutopilotIn(BaseModel):
    enabled: bool
    days: list[int] = Field(max_length=7)
    time_local: str = Field(pattern=r"^\d{1,2}:\d{2}$")
    timezone: str = Field(min_length=1, max_length=64)
    params: ParamsModel = ParamsModel()


class PreviewVideo(BaseModel):
    creator: str
    url: str
    title: str
    duration_s: float | None


class AutopilotPreview(BaseModel):
    next_runs: list[datetime]
    videos: list[PreviewVideo]  # what a round would add right now
    problems: list[str]  # creators that could not be read
    creators: CreatorCounts


def _now() -> datetime:
    return datetime.now(UTC)


@router.get("/autopilot", response_model=AutopilotOut)
def get_autopilot(db: DB) -> AutopilotOut:
    return AutopilotOut.model_validate(ap.view(db, _now()))


@router.put("/autopilot", response_model=AutopilotOut)
def put_autopilot(body: AutopilotIn, db: DB) -> AutopilotOut:
    try:
        ap.save(
            db,
            enabled=body.enabled,
            days=body.days,
            time_local=body.time_local,
            timezone=body.timezone,
            params=body.params.model_dump(),
            now=_now(),
        )
    except ap.AutopilotError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return AutopilotOut.model_validate(ap.view(db, _now()))


@router.post("/autopilot/preview", response_model=AutopilotPreview)
def preview_autopilot(db: DB, body: AutopilotIn | None = None) -> AutopilotPreview:
    """Reads the creators' channels; adds nothing. With a body, previews those
    settings (the form before it is saved)."""
    try:
        if body is None:
            out = ap.preview(db, _now())
        else:
            out = ap.preview(
                db,
                _now(),
                days=body.days,
                time_local=body.time_local,
                timezone=body.timezone,
                params=body.params.model_dump(),
            )
        return AutopilotPreview.model_validate(out)
    except ap.AutopilotError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None


@router.post("/autopilot/run", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def run_autopilot(db: DB) -> JobOut:
    """Start a round now, whatever the schedule says."""
    try:
        job = ap.start(db, _now())
    except ap.AutopilotError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    return JobOut.model_validate(job)
