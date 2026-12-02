"""Autopilot (Phase 9c): on the chosen days at the chosen time, take the newest
videos of the creators who allow clipping, add them as sources and, once they are
analysed, make Shorts from them. The Shorts land in Review like any other run;
nothing is scheduled or posted by autopilot.

One round:
1. **Due** (`tick`, every minute in the API process): the next run time has passed.
   The time is claimed with a conditional update, so two processes never both start.
2. **Finding** (`autopilot.discover` job, needs `net`): list each creator's recent
   streams or videos, skip what is already a source or still live, and add the rest
   (at most `per_creator` each, `max_videos` in all). Download and analysis follow
   on their own.
3. **Waiting** (`tick`): once every new source is ready or failed (or after
   `WAIT_LIMIT`), one run is made from the ready ones, with rendering on.

The current round lives in `AutopilotConfig.state`; the outcome of the last one in
`state["last"]`.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from clipforge.core.logging import get_logger
from clipforge.db.enums import ClipPolicy, JobStatus, RunTrigger, SourceStatus
from clipforge.db.models import AutopilotConfig, Creator, Job, Source
from clipforge.jobs import queue
from clipforge.jobs.registry import JobContext
from clipforge.pipeline.ingest.resolver import InvalidSourceError

log = get_logger(__name__)

JOB = "autopilot.discover"
TICK_S = 60
WAIT_LIMIT = timedelta(hours=24)  # stop waiting for analysis after this
FINAL_SOURCE = (SourceStatus.ready, SourceStatus.failed, SourceStatus.skipped)
PICK_MODES = ("smart", "deep", "free")
KINDS = ("streams", "videos")
LENGTHS = ("short", "medium", "long")

Phase = Literal["finding", "waiting"]


class AutopilotError(ValueError):
    """A setting or request that can't be done, in words for the user."""


@dataclass
class Params:
    kind: str = "streams"  # which list of each creator to look at
    per_creator: int = 1  # newest videos taken per creator per round
    max_videos: int = 3  # in all, per round
    n: int = 5  # Shorts per round
    pick_mode: str = "smart"
    length: str = "short"

    @classmethod
    def of(cls, raw: dict[str, Any] | None) -> Params:
        known = {k: v for k, v in (raw or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def check(self) -> Params:
        if self.kind not in KINDS:
            raise AutopilotError("look at either streams or videos")
        if self.pick_mode not in PICK_MODES:
            raise AutopilotError("autopilot can use Smart, Deep or No AI")
        if self.length not in LENGTHS:
            raise AutopilotError("unknown length")
        if not 1 <= self.per_creator <= 5:
            raise AutopilotError("take 1 to 5 videos per creator")
        if not 1 <= self.max_videos <= 10:
            raise AutopilotError("take 1 to 10 videos per round")
        if not 1 <= self.n <= 30:
            raise AutopilotError("make 1 to 30 Shorts per round")
        return self


def _utc(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _iso(at: datetime | None) -> str | None:
    a = _utc(at)
    return a.isoformat() if a else None


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise AutopilotError(f"unknown timezone '{name}'") from e


def parse_time(text: str) -> time:
    try:
        h, m = text.split(":")
        return time(int(h), int(m))
    except ValueError:
        raise AutopilotError("the time looks like 09:00") from None


# ------------------------------------------------------------------ config
def config(db: Session) -> AutopilotConfig:
    cfg = db.scalar(select(AutopilotConfig).order_by(AutopilotConfig.id).limit(1))
    if cfg is None:
        cfg = AutopilotConfig(
            enabled=False, days=[0, 2, 4], time_local="09:00", timezone="UTC", params={}
        )
        db.add(cfg)
        db.flush()
    return cfg


def next_runs(
    days: list[int], time_local: str, tz: str, after: datetime, count: int = 1
) -> list[datetime]:
    """The next `count` run times strictly after `after`, in UTC."""
    if not days:
        return []
    z, at = zone(tz), parse_time(time_local)
    start: date = after.astimezone(z).date()
    out: list[datetime] = []
    for i in range(7 * count + 8):
        d = start + timedelta(days=i)
        if d.weekday() not in days:
            continue
        when = datetime.combine(d, at, tzinfo=z).astimezone(UTC)
        if when > after:
            out.append(when)
            if len(out) == count:
                break
    return out


def save(
    db: Session,
    *,
    enabled: bool,
    days: list[int],
    time_local: str,
    timezone: str,
    params: dict[str, Any],
    now: datetime,
) -> AutopilotConfig:
    days = sorted(set(days))
    if any(not 0 <= d <= 6 for d in days):
        raise AutopilotError("days go from 0 (Monday) to 6 (Sunday)")
    if enabled and not days:
        raise AutopilotError("choose at least one day")
    parse_time(time_local)
    zone(timezone)
    p = Params.of(params).check()
    cfg = config(db)
    cfg.enabled = enabled
    cfg.days = days
    cfg.time_local = f"{parse_time(time_local):%H:%M}"
    cfg.timezone = timezone
    cfg.params = asdict(p)
    nxt = next_runs(days, cfg.time_local, timezone, now) if enabled else []
    cfg.next_run_at = nxt[0] if nxt else None
    db.commit()
    return cfg


def view(db: Session, now: datetime) -> dict[str, Any]:
    cfg = config(db)
    db.commit()
    state = dict(cfg.state or {})
    return {
        "enabled": cfg.enabled,
        "days": list(cfg.days or []),
        "time_local": cfg.time_local,
        "timezone": cfg.timezone,
        "params": asdict(Params.of(cfg.params)),
        "next_run_at": _iso(cfg.next_run_at),
        "last_run_at": _iso(cfg.last_run_at),
        "last_run_id": str(cfg.last_run_id) if cfg.last_run_id else None,
        "phase": state.get("phase"),
        "job_id": state.get("job_id"),
        "waiting_for": len(state.get("source_ids") or []),
        "last": state.get("last"),
        "creators": creator_counts(db),
    }


# ------------------------------------------------------------------ creators & videos
def creator_counts(db: Session) -> dict[str, int]:
    rows = db.scalars(select(Creator).where(Creator.enabled.is_(True))).all()
    allowed = sum(1 for c in rows if c.clip_policy == ClipPolicy.allowed)
    return {"allowed": allowed, "other": len(rows) - allowed}


@dataclass
class Pick:
    creator: str
    url: str
    title: str
    duration_s: float | None


def candidates(db: Session, p: Params, refresh: bool = False) -> tuple[list[Pick], list[str]]:
    """What a round would take now, and the creators that could not be read."""
    from clipforge.services import creators as creators_svc

    rows = db.scalars(
        select(Creator)
        .where(Creator.enabled.is_(True), Creator.clip_policy == ClipPolicy.allowed)
        .order_by(Creator.display_name, Creator.handle)
    ).all()
    per: list[list[Pick]] = []
    problems: list[str] = []
    for c in rows:
        name = c.display_name or c.handle
        try:
            listed = creators_svc.videos(db, c, cast(Any, p.kind), refresh=refresh)
        except Exception as e:  # yt-dlp and network errors: skip this creator
            problems.append(f"{name}: {str(e)[:160]}")
            continue
        mine = [
            Pick(name, v.url, v.title, v.duration_s)
            for v, source_id in listed
            if source_id is None and not v.live
        ]
        per.append(mine[: p.per_creator])
    # newest first per creator, taken in turns so one creator can't fill the round
    out: list[Pick] = []
    for i in range(p.per_creator):
        for lst in per:
            if i < len(lst) and len(out) < p.max_videos:
                out.append(lst[i])
    return out, problems


def preview(
    db: Session,
    now: datetime,
    *,
    days: list[int] | None = None,
    time_local: str | None = None,
    timezone: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Nothing is added: the next run times and what a round would take right now.
    Values passed in (the form, before saving) win over the saved ones."""
    cfg = config(db)
    db.commit()
    days = sorted(set(cfg.days if days is None else days))
    time_local = time_local or cfg.time_local
    timezone = timezone or cfg.timezone
    p = Params.of(cfg.params if params is None else params).check()
    picks, problems = candidates(db, p, refresh=True)
    return {
        "next_runs": [w.isoformat() for w in next_runs(days, time_local, timezone, now, 5)],
        "videos": [asdict(x) for x in picks],
        "problems": problems,
        "creators": creator_counts(db),
    }


# ------------------------------------------------------------------ a round
def _set_last(cfg: AutopilotConfig, now: datetime, **last: Any) -> None:
    cfg.state = {"last": {"at": now.isoformat(), **last}}


def start(db: Session, now: datetime) -> Job:
    """Begin a round now (Run now, or the time came)."""
    cfg = config(db)
    if (cfg.state or {}).get("phase"):
        raise AutopilotError("autopilot is already busy with a round")
    job = queue.enqueue(
        db,
        JOB,
        {"config_id": str(cfg.id)},
        label="Autopilot: find new videos",
        caps=("net",),
        subject=("autopilot", cfg.id),
        max_attempts=2,
    )
    cfg.state = {
        "phase": "finding",
        "job_id": str(job.id),
        "started_at": now.isoformat(),
        "last": (cfg.state or {}).get("last"),
    }
    cfg.last_run_at = now
    db.commit()
    return job


def discover(ctx: JobContext, db: Session, now: datetime) -> dict[str, Any]:
    """The job: add the new videos as sources (download and analysis follow)."""
    from clipforge.services import sources as sources_svc

    cfg = config(db)
    p = Params.of(cfg.params)
    ctx.progress(0.1, "Looking for new videos")
    picks, problems = candidates(db, p, refresh=True)
    ids: list[str] = []
    for pick in picks:
        ctx.check_cancelled()
        try:
            res = sources_svc.create_from_url(db, pick.url, None)
        except InvalidSourceError as e:
            problems.append(f"{pick.title[:60]}: {e}")
            continue
        ids.append(str(res.source.id))
    cfg = config(db)
    if not ids:
        _set_last(
            cfg,
            now,
            outcome="nothing",
            message="no new videos"
            + (f" ({len(problems)} creator(s) could not be read)" if problems else ""),
            problems=problems,
        )
    else:
        cfg.state = {
            "phase": "waiting",
            "source_ids": ids,
            "started_at": (cfg.state or {}).get("started_at") or now.isoformat(),
            "problems": problems,
            "last": (cfg.state or {}).get("last"),
        }
    db.commit()
    log.info("autopilot.found", videos=len(ids), problems=len(problems))
    return {"videos": len(ids), "problems": problems}


def on_cancel(payload: dict[str, Any]) -> None:
    from clipforge.db.session import get_sessionmaker

    with get_sessionmaker()() as db:
        cfg = config(db)
        if (cfg.state or {}).get("phase") == "finding":
            _set_last(cfg, datetime.now(UTC), outcome="stopped", message="stopped")
            db.commit()


def _make_run(db: Session, cfg: AutopilotConfig, now: datetime) -> None:
    from clipforge.services import runs as runs_svc

    state = dict(cfg.state or {})
    ids = [uuid.UUID(x) for x in state.get("source_ids") or []]
    srcs = db.scalars(select(Source).where(Source.id.in_(ids))).all() if ids else []
    started = datetime.fromisoformat(state.get("started_at") or now.isoformat())
    if any(s.status not in FINAL_SOURCE for s in srcs) and now - started < WAIT_LIMIT:
        return  # still downloading or analysing
    ready = [s for s in srcs if s.status == SourceStatus.ready]
    failed = len(srcs) - len(ready)
    problems = list(state.get("problems") or [])
    if not ready:
        _set_last(
            cfg,
            now,
            outcome="failed",
            message=f"none of the {len(srcs)} new video(s) could be analysed",
            problems=problems,
        )
        db.commit()
        return
    p = Params.of(cfg.params)
    try:
        run, _job = runs_svc.create_run(
            db,
            [s.id for s in ready],
            n=p.n,
            pick_mode=cast(Any, p.pick_mode),
            length=cast(Any, p.length),
            render={},
            trigger=RunTrigger.autopilot,
        )
    except runs_svc.RunInputError as e:
        db.rollback()
        cfg = config(db)
        _set_last(cfg, now, outcome="failed", message=str(e), problems=problems)
        db.commit()
        return
    cfg = config(db)
    cfg.last_run_id = run.id
    msg = f"{len(ready)} new video(s), {p.n} Shorts asked for"
    if failed:
        msg += f"; {failed} could not be analysed"
    _set_last(cfg, now, outcome="run", message=msg, run_id=str(run.id), problems=problems)
    db.commit()


def tick(db: Session, now: datetime) -> str | None:
    """Called every minute: start a due round, finish a waiting one. Returns what it did."""
    cfg = config(db)
    db.commit()
    state = dict(cfg.state or {})
    phase = state.get("phase")
    if phase == "finding":
        job = db.get(Job, uuid.UUID(state["job_id"])) if state.get("job_id") else None
        if job is None or (job.status.is_final and job.status != JobStatus.succeeded):
            _set_last(
                cfg,
                now,
                outcome="failed",
                message=(job.error if job is not None and job.error else "finding videos failed"),
            )
            db.commit()
            return "failed"
    elif phase == "waiting":
        _make_run(db, cfg, now)
        cfg = config(db)
        phase = (cfg.state or {}).get("phase")
    due = _utc(cfg.next_run_at)
    if not cfg.enabled or due is None or due > now:
        return cast(str | None, phase)  # busy: "finding" or "waiting"
    nxt = next_runs(cfg.days, cfg.time_local, cfg.timezone, now)
    claimed = db.execute(
        update(AutopilotConfig)
        .where(AutopilotConfig.id == cfg.id, AutopilotConfig.next_run_at == cfg.next_run_at)
        .values(next_run_at=nxt[0] if nxt else None)
    ).rowcount  # type: ignore[attr-defined]
    db.commit()
    if not claimed:
        return None  # another process took this round
    db.refresh(cfg)
    if phase:
        log.info("autopilot.skipped_busy")
        return "busy"
    start(db, now)
    log.info("autopilot.started")
    return "started"
