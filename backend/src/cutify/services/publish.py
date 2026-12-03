"""Sending a planned post (Phase 9b). Nothing is sent without an explicit confirm.

preview() shows exactly what will go out and why it can't yet. confirm() marks the
entry `approved` and queues one `schedule.publish` job, which uploads the Short's
current video. A scheduled time goes to YouTube as `publishAt`. The job never retries
by itself: a retried upload could post the video twice.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cutify.core.config import get_settings
from cutify.db.base import utcnow
from cutify.db.enums import AssetKind, AssetOwner, Platform, ScheduleStatus, ShortStatus
from cutify.db.models import Job, MediaAsset, ScheduleEntry, Short
from cutify.jobs import queue
from cutify.jobs.registry import JobContext, PermanentJobError
from cutify.services import integrations
from cutify.services import youtube as yt
from cutify.services.schedule import OPEN

JOB = "schedule.publish"
SENDABLE = (ScheduleStatus.planned, ScheduleStatus.approved, ScheduleStatus.failed)
SUPPORTED = (Platform.youtube,)


class PublishError(Exception):
    pass


def _video(db: Session, short: Short) -> Path | None:
    if short.active_version_id is None:
        return None
    a = db.scalar(
        select(MediaAsset).where(
            MediaAsset.owner_type == AssetOwner.short_version,
            MediaAsset.owner_id == short.active_version_id,
            MediaAsset.kind == AssetKind.mp4,
        )
    )
    if a is None:
        return None
    p = get_settings().resolved_data_dir / a.path
    return p if p.exists() else None


def _tags(short: Short) -> list[str]:
    return [*(str(h) for h in short.hashtags or []), *(str(k) for k in short.keywords or [])]


def preview(db: Session, entry_id: uuid.UUID) -> dict[str, Any]:
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None:
        raise PublishError("the schedule entry does not exist")
    short = db.get(Short, entry.short_id)
    problems: list[str] = []
    if entry.status not in SENDABLE:
        problems.append(f"this post is already {entry.status.value}")
    if entry.platform not in SUPPORTED:
        problems.append(
            f"Cutify can't post to {entry.platform.value} yet; export the CSV and post it there"
        )
    yt_view = integrations.view(integrations.youtube_row(db))
    if entry.platform == Platform.youtube and not yt_view["connected"]:
        problems.append("connect your YouTube channel in Settings first")
    if short is None or short.deleted_at is not None:
        problems.append("the Short was deleted")
        video = None
    else:
        if short.status != ShortStatus.scheduled:
            problems.append("approve the Short again: it changed after it was planned")
        video = _video(db, short)
        if video is None:
            problems.append("the Short has no rendered video")
    meta = yt.video_metadata(
        (short.title or short.hook or "") if short else "",
        entry.caption_text or "",
        _tags(short) if short else [],
        entry.scheduled_at_utc,
        utcnow(),
    )
    return {
        "entry_id": entry.id,
        "platform": entry.platform,
        "channel": yt_view["channel"],
        "title": meta["snippet"]["title"],
        "description": meta["snippet"]["description"],
        "tags": meta["snippet"]["tags"],
        "privacy": meta["status"]["privacyStatus"],
        "publish_at": entry.scheduled_at_utc if "publishAt" in meta["status"] else None,
        "video_bytes": video.stat().st_size if video else None,
        "problems": problems,
    }


def confirm(db: Session, entry_id: uuid.UUID) -> Job:
    p = preview(db, entry_id)
    if p["problems"]:
        raise PublishError(p["problems"][0])
    entry = db.get(ScheduleEntry, entry_id)
    assert entry is not None
    busy = db.scalar(
        select(Job.id).where(
            Job.type == JOB,
            Job.subject_type == "schedule",
            Job.subject_id == entry.id,
            Job.status.in_(["queued", "running"]),
        )
    )
    if busy:
        raise PublishError("this post is already being sent")
    entry.status = ScheduleStatus.approved
    entry.confirmed_at = utcnow()
    entry.error = None
    short = db.get(Short, entry.short_id)
    return queue.enqueue(
        db,
        JOB,
        {"entry_id": str(entry.id)},
        label=f"Post to YouTube: {((short.title or short.hook) if short else '') or 'Short'}"[:120],
        caps=("net",),
        subject=("schedule", entry.id),
        max_attempts=1,
    )


def _finish(db: Session, entry: ScheduleEntry) -> None:
    """A Short whose last open post went out is published."""
    short = db.get(Short, entry.short_id)
    if short is None:
        return
    open_left = db.scalar(
        select(ScheduleEntry.id).where(
            ScheduleEntry.short_id == short.id,
            ScheduleEntry.status.in_(OPEN),
        )
    )
    if not open_left and short.status == ShortStatus.scheduled:
        short.status = ShortStatus.published


def fail(db: Session, entry_id: uuid.UUID, error: str) -> None:
    entry = db.get(ScheduleEntry, entry_id)
    # sending, or confirmed but stopped before the upload began
    if entry is not None and entry.status in (ScheduleStatus.sending, ScheduleStatus.approved):
        entry.status = ScheduleStatus.failed
        entry.error = error[:2000]
        db.commit()


def run(ctx: JobContext, db: Session, entry_id: uuid.UUID) -> dict[str, Any]:
    """The job: upload the Short's current video and record where it went."""
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None:
        raise PermanentJobError("the schedule entry does not exist")
    if entry.status != ScheduleStatus.approved or entry.confirmed_at is None:
        raise PermanentJobError("the post was not confirmed")
    short = db.get(Short, entry.short_id)
    video = _video(db, short) if short else None
    if short is None or video is None:
        entry.status = ScheduleStatus.failed
        entry.error = "the Short has no rendered video"
        db.commit()
        raise PermanentJobError(entry.error)
    entry.status = ScheduleStatus.sending
    db.commit()
    ctx.progress(2, "connecting to YouTube")
    try:
        _, token = integrations.access_token(db)
        db.commit()  # a refreshed token
        meta = yt.video_metadata(
            short.title or short.hook or "",
            entry.caption_text or "",
            _tags(short),
            entry.scheduled_at_utc,
            utcnow(),
        )
        ctx.progress(5, "uploading to YouTube")
        res = yt.upload(
            token,
            video,
            meta,
            progress=lambda f: ctx.progress(5 + 93 * f, "uploading to YouTube"),
            cancelled=lambda: ctx.cancelled,
        )
    except (yt.YouTubeError, integrations.IntegrationError) as e:
        db.rollback()
        fail(db, entry_id, str(e))
        raise PermanentJobError(str(e)) from e
    except Exception as e:  # network trouble, a stop: never retried (no double posts)
        db.rollback()
        fail(db, entry_id, "the upload stopped" if ctx.cancelled else f"the upload failed: {e}")
        raise PermanentJobError(str(e)) from e
    vid = str(res.get("id") or "")
    entry.status = ScheduleStatus.sent
    entry.external_post_id = vid
    entry.external_url = yt.watch_url(vid) if vid else None
    entry.error = None
    _finish(db, entry)
    db.commit()
    return {
        "video_id": vid,
        "url": entry.external_url,
        "privacy": (res.get("status") or {}).get("privacyStatus"),
        "publish_at": (res.get("status") or {}).get("publishAt"),
    }


def on_cancel(payload: dict[str, Any]) -> None:
    from cutify.db.session import get_sessionmaker

    with get_sessionmaker()() as db:
        fail(db, uuid.UUID(str(payload["entry_id"])), "the upload stopped")


# ------------------------------------------------------------------ posting by hand
# TikTok, Instagram, Facebook and X: the Post helper downloads the video, copies the
# caption and opens the platform's upload page; the user posts there and says so here.
HELPED = (Platform.tiktok, Platform.instagram, Platform.facebook, Platform.x)


def video_file(db: Session, entry_id: uuid.UUID) -> tuple[Path, str]:
    """The post's current video and a file name made from its title."""
    entry = db.get(ScheduleEntry, entry_id)
    short = db.get(Short, entry.short_id) if entry else None
    if entry is None or short is None:
        raise PublishError("no such post")
    video = _video(db, short)
    if video is None:
        raise PublishError("the Short has no rendered video")
    name = re.sub(r"[^A-Za-z0-9 _-]+", "", short.title or short.hook or "short").strip()
    return video, f"{(name or 'short')[:80]}.mp4"


def mark_posted(db: Session, entry_id: uuid.UUID, url: str | None) -> ScheduleEntry:
    """The user posted it by hand: the post is sent (with its link, when given)."""
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None:
        raise PublishError("no such post")
    if entry.status not in (ScheduleStatus.planned, ScheduleStatus.failed):
        raise PublishError("only a planned post can be marked as posted")
    url = (url or "").strip() or None
    if url is not None and not url.startswith(("http://", "https://")):
        raise PublishError("paste the link to the post, or leave it empty")
    entry.status = ScheduleStatus.sent
    entry.external_url = url
    entry.external_post_id = (
        yt.video_id(url) if url and entry.platform == Platform.youtube else None
    )
    entry.error = None
    entry.confirmed_at = utcnow()
    _finish(db, entry)
    return entry
