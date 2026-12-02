"""The posting schedule (Phase 9a): when each approved Short goes out, and where.

A schedule entry is a plan, not a send. Sending (9b) happens only after an explicit
confirm, and always sends the Short's current version. `short_version_id` records the
version that was current when the entry was planned.

A Short with an open entry (planned or approved) has the status `scheduled`; when its
last open entry is cancelled it goes back to `approved`.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from clipforge.db.base import utcnow
from clipforge.db.enums import Platform, ScheduleStatus, ShortStatus
from clipforge.db.models import ScheduleEntry, Short

# still meant to go out (a failed send can be sent again or removed)
OPEN = (ScheduleStatus.planned, ScheduleStatus.approved, ScheduleStatus.failed)
SCHEDULABLE = (ShortStatus.approved, ShortStatus.scheduled)
PLATFORMS = (Platform.youtube, Platform.tiktok, Platform.instagram, Platform.facebook, Platform.x)
MIN_GAP = timedelta(minutes=30)  # auto-plan keeps this far from other posts
MIN_LEAD = timedelta(minutes=5)  # nothing is planned in the past
MAX_DAYS = 60


class ScheduleError(Exception):
    """A request that can't be done (wrong state, bad time or timezone)."""


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise ScheduleError(f"unknown timezone '{name}'") from e


def _aware(at: datetime) -> datetime:
    if at.tzinfo is None:
        raise ScheduleError("the time needs a timezone")
    return at.astimezone(UTC)


def default_caption(short: Short) -> str:
    """Title, then the hashtags: what most platforms show under the video."""
    tags = " ".join(h if h.startswith("#") else f"#{h}" for h in short.hashtags if h)
    return "\n\n".join(p for p in ((short.title or short.hook or "").strip(), tags) if p)


def sync_status(db: Session, short: Short) -> None:
    """`scheduled` while the Short has an open entry, `approved` once it has none."""
    if short.status not in SCHEDULABLE:
        return
    has_open = db.scalar(
        select(ScheduleEntry.id)
        .where(ScheduleEntry.short_id == short.id, ScheduleEntry.status.in_(OPEN))
        .limit(1)
    )
    short.status = ShortStatus.scheduled if has_open else ShortStatus.approved


def _check_short(db: Session, short_id: uuid.UUID) -> Short:
    short = db.get(Short, short_id)
    if short is None or short.deleted_at is not None:
        raise ScheduleError("the Short does not exist")
    if short.status not in SCHEDULABLE:
        raise ScheduleError("approve the Short before scheduling it")
    if short.active_version_id is None:
        raise ScheduleError("render the Short before scheduling it")
    return short


def plan(
    db: Session,
    short_id: uuid.UUID,
    at: datetime,
    tz: str,
    platform: Platform = Platform.youtube,
    caption: str | None = None,
) -> ScheduleEntry:
    zone(tz)
    if platform not in PLATFORMS:
        raise ScheduleError(f"{platform.value} is not a posting platform")
    at = _aware(at)
    if at < utcnow() + MIN_LEAD - timedelta(minutes=4):
        raise ScheduleError("pick a time in the future")
    short = _check_short(db, short_id)
    if db.scalar(
        select(ScheduleEntry.id).where(
            ScheduleEntry.short_id == short.id,
            ScheduleEntry.platform == platform,
            ScheduleEntry.status.in_(OPEN),
        )
    ):
        raise ScheduleError(f"the Short is already scheduled for {platform.value}")
    entry = ScheduleEntry(
        short_id=short.id,
        short_version_id=short.active_version_id,
        platform=platform,
        scheduled_at_utc=at,
        timezone=tz,
        caption_text=caption if caption is not None else default_caption(short),
        status=ScheduleStatus.planned,
    )
    db.add(entry)
    db.flush()
    sync_status(db, short)
    return entry


def _open_entry(db: Session, entry_id: uuid.UUID) -> ScheduleEntry:
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None:
        raise ScheduleError("the schedule entry does not exist")
    if entry.status == ScheduleStatus.approved:
        raise ScheduleError("this post is being sent; stop its job first")
    if entry.status not in OPEN:
        raise ScheduleError(f"a {entry.status.value} post can't be changed")
    return entry


def update(
    db: Session,
    entry_id: uuid.UUID,
    at: datetime | None = None,
    tz: str | None = None,
    caption: str | None = None,
) -> ScheduleEntry:
    entry = _open_entry(db, entry_id)
    if tz is not None:
        zone(tz)
        entry.timezone = tz
    if at is not None:
        at = _aware(at)
        if at < utcnow() + MIN_LEAD - timedelta(minutes=4):
            raise ScheduleError("pick a time in the future")
        entry.scheduled_at_utc = at
    if caption is not None:
        entry.caption_text = caption
    return entry


def cancel(db: Session, entry_id: uuid.UUID) -> ScheduleEntry:
    entry = _open_entry(db, entry_id)
    entry.status = ScheduleStatus.cancelled
    db.flush()
    short = db.get(Short, entry.short_id)
    if short is not None:
        sync_status(db, short)
    return entry


def entries(
    db: Session, start: datetime, end: datetime, *, include_cancelled: bool = False
) -> list[ScheduleEntry]:
    q = (
        select(ScheduleEntry)
        .join(Short, Short.id == ScheduleEntry.short_id)
        .where(
            ScheduleEntry.scheduled_at_utc >= _aware(start),
            ScheduleEntry.scheduled_at_utc < _aware(end),
            Short.deleted_at.is_(None),
        )
        .order_by(ScheduleEntry.scheduled_at_utc)
    )
    if not include_cancelled:
        q = q.where(ScheduleEntry.status != ScheduleStatus.cancelled)
    return list(db.scalars(q))


def unscheduled(db: Session) -> list[Short]:
    """Approved Shorts with a render and no open entry, best first."""
    return list(
        db.scalars(
            select(Short)
            .where(
                Short.status == ShortStatus.approved,
                Short.deleted_at.is_(None),
                Short.active_version_id.is_not(None),
            )
            .order_by(Short.score.desc().nulls_last(), Short.created_at)
        )
    )


# ------------------------------------------------------------------ auto-plan
@dataclass(frozen=True)
class AutoPlan:
    start: date  # first day, in `tz`
    per_day: int = 2
    first: time = time(12, 0)
    last: time = time(20, 0)
    tz: str = "UTC"
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)  # Monday = 0


def day_slots(day: date, p: AutoPlan) -> list[datetime]:
    """`per_day` times spread evenly from `first` to `last` on `day`, in UTC."""
    tz = zone(p.tz)
    a = datetime.combine(day, p.first, tz)
    b = datetime.combine(day, p.last, tz)
    if b < a:
        raise ScheduleError("the last posting time is before the first")
    if p.per_day == 1:
        return [a.astimezone(UTC)]
    step = (b - a) / (p.per_day - 1)
    return [(a + step * i).astimezone(UTC) for i in range(p.per_day)]


def auto_plan(
    db: Session, short_ids: list[uuid.UUID], p: AutoPlan, *, now: datetime | None = None
) -> list[tuple[uuid.UUID, datetime]]:
    """Free times for the Shorts, in order: `per_day` a day on the chosen weekdays, each at
    least MIN_GAP from any other open post, none in the past. Nothing is saved."""
    if not 1 <= p.per_day <= 12:
        raise ScheduleError("post 1 to 12 times a day")
    if not p.weekdays or any(d not in range(7) for d in p.weekdays):
        raise ScheduleError("pick at least one weekday")
    if not short_ids:
        return []
    earliest = (now or utcnow()) + MIN_LEAD
    taken = [
        e.scheduled_at_utc
        for e in db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.status.in_(OPEN),
                ScheduleEntry.scheduled_at_utc >= earliest - MIN_GAP,
            )
        )
    ]
    out: list[tuple[uuid.UUID, datetime]] = []
    todo = list(short_ids)
    for d in range(MAX_DAYS):
        day = p.start + timedelta(days=d)
        if day.weekday() not in p.weekdays:
            continue
        for slot in day_slots(day, p):
            if not todo:
                return out
            if slot < earliest or any(abs(slot - t) < MIN_GAP for t in taken):
                continue
            out.append((todo.pop(0), slot))
            taken.append(slot)
    if todo:
        raise ScheduleError(f"no free times in the next {MAX_DAYS} days for {len(todo)} Shorts")
    return out


# ------------------------------------------------------------------ CSV
CSV_COLUMNS = (
    "local_time",
    "timezone",
    "utc_time",
    "platform",
    "status",
    "title",
    "caption",
    "short_id",
    "video",
)


def to_csv(db: Session, rows: list[ScheduleEntry], video_path: dict[uuid.UUID, str]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    shorts = {
        s.id: s for s in db.scalars(select(Short).where(Short.id.in_({e.short_id for e in rows})))
    }
    for e in rows:
        s = shorts.get(e.short_id)
        local = e.scheduled_at_utc.astimezone(zone(e.timezone))
        w.writerow(
            [
                local.strftime("%Y-%m-%d %H:%M"),
                e.timezone,
                e.scheduled_at_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                e.platform.value,
                e.status.value,
                (s.title or s.hook or "") if s else "",
                e.caption_text or "",
                str(e.short_id),
                video_path.get(e.short_id, ""),
            ]
        )
    return buf.getvalue()
