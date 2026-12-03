"""The posting schedule (Phase 9a): plan approved Shorts on a calendar, move or cancel
them, spread many over the coming days, and export the plan as CSV. Nothing is sent
from here: sending a post (9b) needs an explicit confirm for that post."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from cutify.api.deps import DB, Config
from cutify.api.routes_runs import shorts_out
from cutify.api.schemas import JobOut, ShortOut
from cutify.db.enums import AssetKind, AssetOwner, Platform, ScheduleStatus
from cutify.db.models import Job, MediaAsset, ScheduleEntry, Short
from cutify.services import publish
from cutify.services import schedule as sched

router = APIRouter(tags=["schedule"])


class EntryOut(BaseModel):
    id: uuid.UUID
    short_id: uuid.UUID
    short_version_id: uuid.UUID
    platform: Platform
    scheduled_at_utc: datetime
    timezone: str
    caption_text: str | None
    status: ScheduleStatus
    external_post_id: str | None = None
    external_url: str | None
    error: str | None
    confirmed_at: datetime | None = None
    send_job_id: uuid.UUID | None = None  # the latest send job (its progress)
    short: ShortOut | None = None


class SendPreview(BaseModel):
    """Exactly what a confirm would send, or why it can't be sent yet."""

    entry_id: uuid.UUID
    platform: Platform
    channel: dict[str, str] | None
    title: str
    description: str
    tags: list[str]
    privacy: str  # private + publish_at: YouTube publishes it then; public: right away
    publish_at: datetime | None
    video_bytes: int | None
    problems: list[str]


class SendIn(BaseModel):
    confirm: bool = False


class ScheduleView(BaseModel):
    entries: list[EntryOut]
    unscheduled: list[ShortOut]  # approved Shorts that are not on the schedule yet


class EntryCreate(BaseModel):
    short_id: uuid.UUID
    at: datetime  # with a UTC offset
    timezone: str = "UTC"  # the user's IANA zone, used for display and CSV
    platform: Platform = Platform.youtube
    caption: str | None = Field(None, max_length=5000)


class EntryPatch(BaseModel):
    at: datetime | None = None
    timezone: str | None = None
    caption: str | None = Field(None, max_length=5000)


class AutoPlanIn(BaseModel):
    short_ids: list[uuid.UUID] | None = None  # None: every unscheduled approved Short
    start: date
    per_day: int = Field(2, ge=1, le=12)
    first: time = time(12, 0)
    last: time = time(20, 0)
    timezone: str = "UTC"
    weekdays: list[int] = Field(default_factory=lambda: list(range(7)))
    platform: Platform = Platform.youtube
    dry_run: bool = True


class PlannedSlot(BaseModel):
    short_id: uuid.UUID
    at: datetime


class AutoPlanOut(BaseModel):
    slots: list[PlannedSlot]
    created: list[EntryOut] = Field(default_factory=list)


def _bad(e: sched.ScheduleError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(e))


def entries_out(db: DB, rows: list[ScheduleEntry]) -> list[EntryOut]:
    shorts = {
        s.id: s for s in db.scalars(select(Short).where(Short.id.in_({e.short_id for e in rows})))
    }
    outs = {o.id: o for o in shorts_out(db, list(shorts.values()))}
    jobs = dict(
        db.execute(
            select(Job.subject_id, Job.id)
            .where(
                Job.type == publish.JOB,
                Job.subject_type == "schedule",
                Job.subject_id.in_([e.id for e in rows]),
            )
            .order_by(Job.id)
        ).all()
    )  # later rows win: the newest job
    return [
        EntryOut.model_validate(e, from_attributes=True).model_copy(
            update={"short": outs.get(e.short_id), "send_job_id": jobs.get(e.id)}
        )
        for e in rows
    ]


def _range(start: datetime, end: datetime) -> None:
    if end <= start or (end - start).days > 62:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "pick up to 62 days")
    if start.tzinfo is None or end.tzinfo is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "times need a UTC offset")


Range = Annotated[datetime, Query(description="ISO time with a UTC offset")]


@router.get("/schedule", response_model=ScheduleView)
def get_schedule(db: DB, start: Range, end: Range) -> ScheduleView:
    _range(start, end)
    return ScheduleView(
        entries=entries_out(db, sched.entries(db, start, end)),
        unscheduled=shorts_out(db, sched.unscheduled(db)),
    )


@router.post("/schedule", response_model=EntryOut, status_code=status.HTTP_201_CREATED)
def create_entry(body: EntryCreate, db: DB) -> EntryOut:
    try:
        e = sched.plan(db, body.short_id, body.at, body.timezone, body.platform, body.caption)
    except sched.ScheduleError as err:
        raise _bad(err) from err
    db.commit()
    return entries_out(db, [e])[0]


@router.patch("/schedule/{entry_id}", response_model=EntryOut)
def patch_entry(entry_id: uuid.UUID, body: EntryPatch, db: DB) -> EntryOut:
    try:
        e = sched.update(db, entry_id, body.at, body.timezone, body.caption)
    except sched.ScheduleError as err:
        raise _bad(err) from err
    db.commit()
    return entries_out(db, [e])[0]


@router.post("/schedule/{entry_id}/cancel", response_model=EntryOut)
def cancel_entry(entry_id: uuid.UUID, db: DB) -> EntryOut:
    try:
        e = sched.cancel(db, entry_id)
    except sched.ScheduleError as err:
        raise _bad(err) from err
    db.commit()
    return entries_out(db, [e])[0]


class PostedIn(BaseModel):
    url: str | None = Field(default=None, max_length=1000)


@router.get("/schedule/{entry_id}/video", response_class=FileResponse)
def entry_video(entry_id: uuid.UUID, db: DB) -> FileResponse:
    """The post's video as a download (Post helper)."""
    try:
        path, name = publish.video_file(db, entry_id)
    except publish.PublishError as err:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(err)) from err
    return FileResponse(path, media_type="video/mp4", filename=name)


@router.post("/schedule/{entry_id}/posted", response_model=EntryOut)
def mark_posted(entry_id: uuid.UUID, body: PostedIn, db: DB) -> EntryOut:
    """Posted by hand (TikTok, Instagram, Facebook, X): the post counts as sent."""
    try:
        e = publish.mark_posted(db, entry_id, body.url)
    except publish.PublishError as err:
        raise HTTPException(status.HTTP_409_CONFLICT, str(err)) from err
    db.commit()
    return entries_out(db, [e])[0]


@router.get("/schedule/{entry_id}/send", response_model=SendPreview)
def send_preview(entry_id: uuid.UUID, db: DB) -> SendPreview:
    try:
        return SendPreview(**publish.preview(db, entry_id))
    except publish.PublishError as err:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(err)) from err


@router.post(
    "/schedule/{entry_id}/send", response_model=JobOut, status_code=status.HTTP_201_CREATED
)
def send(entry_id: uuid.UUID, body: SendIn, db: DB) -> JobOut:
    """Upload the post now (YouTube publishes it at its time). Needs `confirm: true`."""
    if not body.confirm:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "confirm the post before it is sent"
        )
    try:
        job = publish.confirm(db, entry_id)
    except publish.PublishError as err:
        raise HTTPException(status.HTTP_409_CONFLICT, str(err)) from err
    db.commit()
    return JobOut.model_validate(job)


@router.post("/schedule/auto-plan", response_model=AutoPlanOut)
def auto_plan(body: AutoPlanIn, db: DB) -> AutoPlanOut:
    """Free times for many Shorts. `dry_run` (the default) only shows them."""
    ids = body.short_ids if body.short_ids is not None else [s.id for s in sched.unscheduled(db)]
    p = sched.AutoPlan(
        start=body.start,
        per_day=body.per_day,
        first=body.first,
        last=body.last,
        tz=body.timezone,
        weekdays=tuple(body.weekdays),
    )
    try:
        slots = sched.auto_plan(db, ids, p)
        created = []
        if not body.dry_run:
            created = [sched.plan(db, sid, at, body.timezone, body.platform) for sid, at in slots]
    except sched.ScheduleError as err:
        db.rollback()
        raise _bad(err) from err
    db.commit()
    return AutoPlanOut(
        slots=[PlannedSlot(short_id=s, at=a) for s, a in slots],
        created=entries_out(db, created),
    )


@router.get("/schedule.csv", response_class=Response)
def schedule_csv(db: DB, settings: Config, start: Range, end: Range) -> Response:
    _range(start, end)
    rows = sched.entries(db, start, end)
    short_ids = {e.short_id for e in rows}
    versions = {
        s.id: s.active_version_id for s in db.scalars(select(Short).where(Short.id.in_(short_ids)))
    }
    root = settings.resolved_data_dir
    paths = {
        a.owner_id: str(root / a.path)
        for a in db.scalars(
            select(MediaAsset).where(
                MediaAsset.owner_type == AssetOwner.short_version,
                MediaAsset.kind == AssetKind.mp4,
                MediaAsset.owner_id.in_({v for v in versions.values() if v}),
            )
        )
    }
    video = {sid: paths.get(vid, "") for sid, vid in versions.items() if vid}
    return Response(
        # with a BOM, so Excel reads Urdu, Hindi or emoji captions as UTF-8
        "\ufeff" + sched.to_csv(db, rows, video),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="cutify-schedule.csv"'},
    )
