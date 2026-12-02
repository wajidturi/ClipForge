"""Insights (Phase 9d): how the posted Shorts did, why, and what to do more of.

- **Numbers:** for every sent YouTube post (uploaded by ClipForge, or a link added by
  hand) the public counts come from the Data API and the watch time from YouTube
  Analytics. One `PostMetric` row per post per day; TikTok and other platforms get
  numbers typed in by hand (`source = "manual"`).
- **Learning:** posts are grouped by what they had in common (length, creator, hook
  style, format, posting time, weekday). A group that does clearly better or worse
  than the channel becomes a `LearnedRule`, *suggested* first. Only rules the user
  turns on change anything: length, creator and hook rules nudge the score of new
  picks; the others stay tips.
- **Diagnosis:** per post, plain findings from the numbers plus, when an AI provider
  is set, a short explanation and ideas for the next Short.
"""

from __future__ import annotations

import statistics
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from clipforge.ai.base import AIError, Provider
from clipforge.core.logging import get_logger
from clipforge.db.enums import JobStatus, Platform, ScheduleStatus, ShortStatus
from clipforge.db.models import (
    ChannelInsight,
    Creator,
    Job,
    LearnedRule,
    PostMetric,
    ScheduleEntry,
    Short,
    ShortPart,
    Source,
)
from clipforge.jobs import queue
from clipforge.jobs.registry import JobContext
from clipforge.services import integrations as integ
from clipforge.services import youtube as yt

log = get_logger(__name__)

JOB = "insights.refresh"
REFRESH_EVERY = timedelta(hours=6)
MIN_POSTS = 6  # posts with numbers before any rule is suggested
MIN_GROUP = 3  # posts in a group before it can become a rule
MIN_AGE = timedelta(days=2)  # younger posts are still climbing: left out of learning
GOOD, BAD = 1.3, 0.75  # group / channel typical views to count as a pattern
RANKING = ("length", "creator", "hook")  # rules that can change the score of new picks
NUDGE = (0.85, 1.2)  # the most a rule can move a score


class InsightsError(ValueError):
    """A request that can't be done, in words for the user."""


def _utc(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


# ------------------------------------------------------------------ features
def length_bucket(seconds: float) -> str:
    return "under 30 s" if seconds < 30 else "30-60 s" if seconds <= 60 else "over 60 s"


def hook_style(hook: str | None) -> str:
    h = (hook or "").strip()
    if not h:
        return "no hook"
    if "?" in h:
        return "question"
    if any(ch.isdigit() for ch in h):
        return "number"
    letters = [c for c in h if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.8:
        return "all caps"
    return "statement"


def hour_bucket(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def short_length(db: Session, short_id: uuid.UUID) -> float:
    parts = db.scalars(select(ShortPart).where(ShortPart.short_id == short_id)).all()
    return sum(max(0.0, p.end_s - p.start_s) for p in parts)


def creator_name(db: Session, source_id: uuid.UUID) -> str | None:
    src = db.get(Source, source_id)
    if src is None or src.creator_id is None:
        return None
    c = db.get(Creator, src.creator_id)
    return (c.display_name or c.handle) if c else None


def features(db: Session, short: Short, entry: ScheduleEntry) -> dict[str, str]:
    at = _utc(entry.scheduled_at_utc) or datetime.now(UTC)
    local = at.astimezone(_zone(entry.timezone))
    f = {
        "length": length_bucket(short_length(db, short.id)),
        "hook": hook_style(short.hook),
        "format": short.format.value,
        "time": hour_bucket(local.hour),
        "weekday": local.strftime("%A"),
        "platform": entry.platform.value,
    }
    if name := creator_name(db, short.source_id):
        f["creator"] = name
    return f


# ------------------------------------------------------------------ posts
@dataclass
class Post:
    entry: ScheduleEntry
    short: Short
    metric: PostMetric | None


def _latest_metrics(db: Session, entry_ids: list[uuid.UUID]) -> dict[uuid.UUID, PostMetric]:
    if not entry_ids:
        return {}
    newest = (
        select(PostMetric.schedule_entry_id, func.max(PostMetric.fetched_at).label("at"))
        .where(PostMetric.schedule_entry_id.in_(entry_ids))
        .group_by(PostMetric.schedule_entry_id)
        .subquery()
    )
    rows = db.scalars(
        select(PostMetric).join(
            newest,
            (PostMetric.schedule_entry_id == newest.c.schedule_entry_id)
            & (PostMetric.fetched_at == newest.c.at),
        )
    ).all()
    return {m.schedule_entry_id: m for m in rows}


def posts(db: Session) -> list[Post]:
    rows = db.execute(
        select(ScheduleEntry, Short)
        .join(Short, Short.id == ScheduleEntry.short_id)
        .where(ScheduleEntry.status == ScheduleStatus.sent, Short.deleted_at.is_(None))
        .order_by(ScheduleEntry.scheduled_at_utc.desc())
    ).all()
    latest = _latest_metrics(db, [e.id for e, _ in rows])
    return [Post(e, s, latest.get(e.id)) for e, s in rows]


def link_post(
    db: Session,
    short_id: uuid.UUID,
    url: str,
    platform: Platform,
    posted_at: datetime | None,
    tz: str,
    now: datetime,
) -> ScheduleEntry:
    """A Short the user posted by hand: record it as a sent post so it gets numbers."""
    short = db.get(Short, short_id)
    if short is None or short.deleted_at is not None:
        raise InsightsError("the Short does not exist")
    if short.active_version_id is None:
        raise InsightsError("render the Short first")
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        raise InsightsError("paste the link to the post")
    ext: str | None = None
    if platform == Platform.youtube:
        ext = yt.video_id(url)
        if ext is None:
            raise InsightsError("that doesn't look like a YouTube video link")
        dup = db.scalar(
            select(ScheduleEntry.id).where(
                ScheduleEntry.platform == Platform.youtube,
                ScheduleEntry.external_post_id == ext,
                ScheduleEntry.status == ScheduleStatus.sent,
            )
        )
        if dup is not None:
            raise InsightsError("this video is already linked")
    when = _utc(posted_at) or now
    entry = ScheduleEntry(
        short_id=short.id,
        short_version_id=short.active_version_id,
        platform=platform,
        scheduled_at_utc=when,
        timezone=tz,
        status=ScheduleStatus.sent,
        external_post_id=ext,
        external_url=url[:1000],
        confirmed_at=now,
    )
    db.add(entry)
    if short.status in (ShortStatus.review, ShortStatus.approved):
        short.status = ShortStatus.published
    db.commit()
    return entry


def unlink_post(db: Session, entry_id: uuid.UUID) -> None:
    """Forget a post's numbers (the post itself stays on the platform)."""
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None or entry.status != ScheduleStatus.sent:
        raise InsightsError("no such post")
    for m in db.scalars(select(PostMetric).where(PostMetric.schedule_entry_id == entry.id)):
        db.delete(m)
    entry.status = ScheduleStatus.cancelled
    entry.diagnosis = None
    db.commit()


def set_numbers(
    db: Session,
    entry_id: uuid.UUID,
    *,
    views: int | None,
    likes: int | None,
    comments: int | None,
    avg_view_pct: float | None,
    now: datetime,
) -> PostMetric:
    """Numbers typed in by hand (TikTok, Instagram, … or a correction)."""
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None or entry.status != ScheduleStatus.sent:
        raise InsightsError("no such post")
    m = PostMetric(
        schedule_entry_id=entry.id,
        views=views,
        likes=likes,
        comments=comments,
        avg_view_pct=avg_view_pct,
        fetched_at=now,
        source="manual",
    )
    db.add(m)
    db.commit()
    return m


# ------------------------------------------------------------------ refreshing
def last_channel(db: Session) -> ChannelInsight | None:
    return db.scalar(select(ChannelInsight).order_by(ChannelInsight.fetched_at.desc()).limit(1))


def refresh_job(db: Session) -> Job | None:
    return db.scalar(
        select(Job)
        .where(Job.type == JOB, Job.status.in_((JobStatus.queued, JobStatus.running)))
        .limit(1)
    )


def start_refresh(db: Session) -> Job:
    if (job := refresh_job(db)) is not None:
        return job
    row = integ.youtube_row(db)
    if not integ.view(row)["connected"]:
        raise InsightsError("connect your YouTube channel in Settings first")
    job = queue.enqueue(
        db, JOB, {}, label="Insights: fetch YouTube numbers", caps=("net",), max_attempts=2
    )
    db.commit()
    return job


def maybe_refresh(db: Session, now: datetime) -> bool:
    """Every few hours by itself, when there is something to fetch."""
    if not integ.view(integ.youtube_row(db))["connected"]:
        return False
    has_posts = db.scalar(
        select(ScheduleEntry.id)
        .where(
            ScheduleEntry.status == ScheduleStatus.sent,
            ScheduleEntry.platform == Platform.youtube,
            ScheduleEntry.external_post_id.is_not(None),
        )
        .limit(1)
    )
    last = last_channel(db)
    if has_posts is None or (last and now - (_utc(last.fetched_at) or now) < REFRESH_EVERY):
        return False
    if refresh_job(db) is not None:
        return False
    start_refresh(db)
    return True


def _same_day(m: PostMetric | None, now: datetime) -> bool:
    return (
        m is not None
        and m.source == "youtube"
        and (_utc(m.fetched_at) or now).date() == (now.date())
    )


def refresh(ctx: JobContext, db: Session, now: datetime) -> dict[str, Any]:
    """The job: counts and watch time for every sent YouTube post, then learn."""
    row, token = integ.access_token(db)
    db.commit()
    entries = db.scalars(
        select(ScheduleEntry).where(
            ScheduleEntry.status == ScheduleStatus.sent,
            ScheduleEntry.platform == Platform.youtube,
            ScheduleEntry.external_post_id.is_not(None),
        )
    ).all()
    ids = sorted({str(e.external_post_id) for e in entries})
    warnings: list[str] = []
    ctx.progress(0.1, "Counts")
    counts = yt.video_stats(token, ids) if ids else {}
    watch: dict[str, dict[str, float | None]] = {}
    if ids and integ.view(row)["analytics"]:
        ctx.progress(0.4, "Watch time")
        first = min((_utc(e.scheduled_at_utc) or now) for e in entries).date()
        try:
            watch = yt.video_analytics(
                token, ids, (first - timedelta(days=1)).isoformat(), now.date().isoformat()
            )
        except yt.YouTubeError as e:
            warnings.append(f"watch time: {e}")
    elif ids:
        warnings.append("watch time needs the channel connected again (Settings > YouTube)")
    ctx.progress(0.7, "Channel")
    try:
        channel = yt.channel_stats(token)
    except yt.YouTubeError as e:
        channel = {}
        warnings.append(f"channel: {e}")

    latest = _latest_metrics(db, [e.id for e in entries])
    updated = missing = 0
    for entry in entries:
        vid = str(entry.external_post_id)
        c = counts.get(vid)
        if c is None:
            missing += 1
            continue
        w = watch.get(vid, {})
        m = latest.get(entry.id)
        if not _same_day(m, now):
            m = PostMetric(schedule_entry_id=entry.id, fetched_at=now, source="youtube")
            db.add(m)
        assert m is not None
        m.fetched_at = now
        m.views, m.likes, m.comments = c["views"], c["likes"], c["comments"]
        if w:
            m.avg_view_pct = w.get("avg_view_pct")
            m.avg_view_s = w.get("avg_view_s")
            m.shares = _int(w.get("shares"))
            m.subscribers = _int(w.get("subscribers"))
        updated += 1
    if missing:
        warnings.append(f"{missing} video(s) are private, deleted or not found")
    ch = (row.config or {}).get("channel") or {}
    db.add(
        ChannelInsight(
            channel_handle=str(ch.get("id") or "youtube"),
            fetched_at=now,
            stats={**channel, "warnings": warnings, "posts": updated},
        )
    )
    db.commit()
    ctx.progress(0.9, "Learning")
    rules = learn(db, now)
    log.info("insights.refreshed", posts=updated, warnings=len(warnings))
    return {"posts": updated, "warnings": warnings, "rules": rules}


def _int(v: Any) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ learning
def _views(p: Post) -> int | None:
    return p.metric.views if p.metric is not None else None


def learn(db: Session, now: datetime) -> int:
    """Turn clear patterns into suggested rules. Returns how many rules there are."""
    usable = [
        p
        for p in posts(db)
        if _views(p) is not None and now - (_utc(p.entry.scheduled_at_utc) or now) >= MIN_AGE
    ]
    existing = {(r.feature, r.value): r for r in db.scalars(select(LearnedRule)).all()}
    seen: set[tuple[str, str]] = set()
    if len(usable) >= MIN_POSTS:
        typical = statistics.median(_views(p) or 0 for p in usable) or 1
        groups: dict[tuple[str, str], list[Post]] = {}
        for p in usable:
            for k, v in features(db, p.short, p.entry).items():
                if k != "platform":
                    groups.setdefault((k, v), []).append(p)
        for key, members in groups.items():
            if len(members) < MIN_GROUP or len(members) == len(usable):
                continue
            med = statistics.median(_views(p) or 0 for p in members)
            effect = round(med / typical, 2)
            if BAD < effect < GOOD:
                continue
            pcts = [p.metric.avg_view_pct for p in members if p.metric and p.metric.avg_view_pct]
            evidence = {
                "median_views": med,
                "channel_median": typical,
                "avg_view_pct": round(statistics.mean(pcts), 1) if pcts else None,
                "updated": now.isoformat(),
            }
            seen.add(key)
            r = existing.get(key)
            if r is None:
                r = LearnedRule(feature=key[0], value=key[1], status="suggested")
                db.add(r)
            r.effect, r.posts, r.evidence = effect, len(members), evidence
    for key, r in existing.items():  # a pattern that faded: drop it unless the user chose
        if key not in seen and r.status == "suggested":
            db.delete(r)
    db.commit()
    return len(seen)


def rule_text(r: LearnedRule) -> str:
    pct = round(abs(r.effect - 1) * 100)
    better = r.effect >= 1
    what = {
        "length": f"Shorts {r.value} long",
        "creator": f"Shorts from {r.value}",
        "hook": f"Shorts with a {r.value} hook"
        if r.value not in ("no hook", "all caps")
        else f"Shorts with {'no hook' if r.value == 'no hook' else 'an all-caps hook'}",
        "format": f"{r.value.replace('_', ' ').capitalize()} Shorts",
        "time": f"Posts in the {r.value}",
        "weekday": f"Posts on {r.value}",
    }.get(r.feature, f"{r.feature} = {r.value}")
    return f"{what} get {pct}% {'more' if better else 'fewer'} views than usual ({r.posts} posts)"


def set_rule(db: Session, rule_id: uuid.UUID, status: str) -> LearnedRule:
    if status not in ("suggested", "on", "off", "dismissed"):
        raise InsightsError("unknown rule state")
    r = db.get(LearnedRule, rule_id)
    if r is None:
        raise InsightsError("no such rule")
    if status == "on" and r.feature not in RANKING:
        raise InsightsError("this one is a tip: it can't change the ranking")
    r.status = status
    db.commit()
    return r


def rank_factor(
    db: Session, *, length_s: float, hook: str | None, creator: str | None
) -> tuple[float, list[str]]:
    """How much the rules the user turned on move a new pick's score, and why."""
    have = {"length": length_bucket(length_s), "hook": hook_style(hook)}
    if creator:
        have["creator"] = creator
    rules = db.scalars(
        select(LearnedRule).where(LearnedRule.status == "on", LearnedRule.feature.in_(RANKING))
    ).all()
    factor, why = 1.0, []
    for r in rules:
        if have.get(r.feature) == r.value:
            step = min(max(r.effect, NUDGE[0]), NUDGE[1])
            factor *= step
            why.append(f"{'+' if step >= 1 else '-'}{round(abs(step - 1) * 100)}% {rule_text(r)}")
    return min(max(factor, NUDGE[0]), NUDGE[1]), why


# ------------------------------------------------------------------ diagnosis
class AIDiagnosis(BaseModel):
    summary: str = Field(max_length=600)
    ideas: list[str] = Field(default_factory=list, max_length=3)


SYSTEM = (
    "You coach a gaming YouTube Shorts channel. Given one Short's numbers, the "
    "channel's usual numbers and what the Short was like, explain in 2-3 plain "
    "sentences why it did well or badly, then give up to 3 short, concrete ideas for "
    "the next Short. Only use the facts given. Answer with JSON: "
    '{"summary": "...", "ideas": ["...", "..."]}'
)


def _channel_typical(all_posts: list[Post]) -> dict[str, float | None]:
    views = [p.metric.views for p in all_posts if p.metric and p.metric.views is not None]
    pcts = [p.metric.avg_view_pct for p in all_posts if p.metric and p.metric.avg_view_pct]
    likes = [
        p.metric.likes / p.metric.views
        for p in all_posts
        if p.metric and p.metric.views and p.metric.likes is not None
    ]
    return {
        "views": statistics.median(views) if views else None,
        "avg_view_pct": statistics.median(pcts) if pcts else None,
        "like_rate": statistics.median(likes) if likes else None,
    }


def findings(
    m: PostMetric, typical: dict[str, float | None], length_s: float, age: timedelta
) -> list[str]:
    out: list[str] = []
    if age < MIN_AGE:
        out.append("Posted less than 2 days ago: the numbers are still climbing.")
    tv = typical.get("views")
    if m.views is not None and tv:
        r = m.views / tv
        if r >= 1.5:
            out.append(f"{r:.1f}x the channel's usual views.")
        elif r <= 0.6:
            out.append(f"Only {round(r * 100)}% of the channel's usual views.")
        else:
            out.append("Views about as usual for the channel.")
    if m.avg_view_pct is not None:
        p = m.avg_view_pct
        if p >= 90:
            out.append(f"Viewers watched {p:.0f}% on average: it holds and probably loops.")
        elif p < 50:
            out.append(
                f"Viewers watched only {p:.0f}% on average: most left before the middle: "
                "a slow start or a weak hook."
            )
        else:
            out.append(f"Viewers watched {p:.0f}% on average.")
        tp = typical.get("avg_view_pct")
        if tp and abs(p - tp) >= 10:
            out.append(f"That is {'more' if p > tp else 'less'} than the usual {tp:.0f}%.")
    if m.avg_view_s is not None and length_s:
        out.append(f"Average watch {m.avg_view_s:.0f} s of {length_s:.0f} s.")
    if m.views and m.likes is not None:
        rate = m.likes / m.views
        tl = typical.get("like_rate")
        if tl and rate >= 1.5 * tl:
            out.append("Liked more than usual: people enjoyed it.")
        elif tl and rate <= 0.5 * tl and m.views >= 100:
            out.append("Liked less than usual.")
    if m.subscribers:
        out.append(f"Brought {m.subscribers} new subscriber(s).")
    return out


def diagnose(
    db: Session, entry_id: uuid.UUID, provider: Provider | None, now: datetime
) -> dict[str, Any]:
    entry = db.get(ScheduleEntry, entry_id)
    if entry is None or entry.status != ScheduleStatus.sent:
        raise InsightsError("no such post")
    short = db.get(Short, entry.short_id)
    assert short is not None
    all_posts = posts(db)
    m = _latest_metrics(db, [entry.id]).get(entry.id)
    if m is None or m.views is None:
        raise InsightsError("no numbers yet: refresh Insights or type them in")
    length_s = short_length(db, short.id)
    age = now - (_utc(entry.scheduled_at_utc) or now)
    typical = _channel_typical([p for p in all_posts if p.entry.id != entry.id])
    found = findings(m, typical, length_s, age)
    feats = features(db, short, entry)
    rules = [
        rule_text(r)
        for r in db.scalars(select(LearnedRule).where(LearnedRule.status != "dismissed")).all()
        if feats.get(r.feature) == r.value
    ]
    out: dict[str, Any] = {
        "at": now.isoformat(),
        "findings": found,
        "rules": rules,
        "ai": None,
        "ai_error": None,
    }
    if provider is not None:
        facts = {
            "title": short.title,
            "hook": short.hook,
            "format": feats["format"],
            "length_s": round(length_s),
            "posted": feats["time"] + ", " + feats["weekday"],
            "age_days": round(age.total_seconds() / 86400, 1),
            "numbers": {
                "views": m.views,
                "likes": m.likes,
                "comments": m.comments,
                "avg_view_pct": m.avg_view_pct,
                "avg_view_s": m.avg_view_s,
                "subscribers_gained": m.subscribers,
            },
            "channel_usual": typical,
            "findings": found,
            "patterns": rules,
        }
        try:
            ai, _usage = provider.complete_json(SYSTEM, str(facts), AIDiagnosis, timeout=90)
            out["ai"] = {"summary": ai.summary, "ideas": ai.ideas[:3]}
        except AIError as e:
            out["ai_error"] = str(e)[:300]
    entry.diagnosis = out
    db.commit()
    return out


# ------------------------------------------------------------------ overview
def overview(db: Session, now: datetime) -> dict[str, Any]:
    yt_view = integ.view(integ.youtube_row(db))
    ch = last_channel(db)
    all_posts = posts(db)
    out_posts = []
    for p in all_posts:
        m = p.metric
        posted = _utc(p.entry.scheduled_at_utc) or now
        days = max((now - posted).total_seconds() / 86400, 1 / 24)
        out_posts.append(
            {
                "entry_id": str(p.entry.id),
                "short_id": str(p.short.id),
                "title": p.short.title or p.short.hook or "",
                "format": p.short.format.value,
                "platform": p.entry.platform.value,
                "url": p.entry.external_url,
                "posted_at": posted.isoformat(),
                "length_s": round(short_length(db, p.short.id), 1),
                "views": m.views if m else None,
                "likes": m.likes if m else None,
                "comments": m.comments if m else None,
                "avg_view_pct": m.avg_view_pct if m else None,
                "avg_view_s": m.avg_view_s if m else None,
                "subscribers": m.subscribers if m else None,
                "views_per_day": round(m.views / days, 1) if m and m.views is not None else None,
                "numbers_at": _utc(m.fetched_at).isoformat() if m else None,  # type: ignore[union-attr]
                "numbers_by": m.source if m else None,
                "diagnosis": p.entry.diagnosis,
            }
        )
    view_counts = [p.metric.views for p in all_posts if p.metric and p.metric.views is not None]
    rules = db.scalars(
        select(LearnedRule)
        .where(LearnedRule.status != "dismissed")
        .order_by(LearnedRule.effect.desc())
    ).all()
    job = refresh_job(db)
    stats = dict(ch.stats or {}) if ch else {}
    return {
        "connected": yt_view["connected"],
        "analytics": yt_view["analytics"],
        "channel": yt_view.get("channel"),
        "channel_stats": {
            "subscribers": stats.get("subscribers"),
            "views": stats.get("views"),
            "videos": stats.get("videos"),
        },
        "refreshed_at": _utc(ch.fetched_at).isoformat() if ch else None,  # type: ignore[union-attr]
        "warnings": list(stats.get("warnings") or []),
        "refresh_job_id": str(job.id) if job else None,
        "totals": {
            "posts": len(out_posts),
            "views": sum(view_counts),
            "likes": sum(p.metric.likes or 0 for p in all_posts if p.metric),
            "median_views": statistics.median(view_counts) if view_counts else None,
        },
        "posts": out_posts,
        "rules": [
            {
                "id": str(r.id),
                "feature": r.feature,
                "value": r.value,
                "effect": r.effect,
                "posts": r.posts,
                "status": r.status,
                "ranking": r.feature in RANKING,
                "text": rule_text(r),
                "evidence": r.evidence,
            }
            for r in rules
        ],
        "learning": {
            "posts_needed": MIN_POSTS,
            "posts_usable": sum(
                1
                for p in all_posts
                if _views(p) is not None
                and now - (_utc(p.entry.scheduled_at_utc) or now) >= MIN_AGE
            ),
        },
    }
