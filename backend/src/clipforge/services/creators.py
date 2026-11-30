"""Creators: the streamers you clip. Channel link -> name and picture, clip policy,
their recent streams/videos, and whether they are live right now.

Live status is kept in memory (checked in the background every few minutes for
enabled creators, or on demand); nothing about it is stored.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from clipforge.core.logging import get_logger
from clipforge.db.enums import ClipPolicy
from clipforge.db.models import Creator, Source
from clipforge.pipeline.ingest import channels
from clipforge.pipeline.ingest.resolver import InvalidSourceError, resolve_url

log = get_logger(__name__)

VIDEO_CACHE_S = 600.0


class CreatorInputError(ValueError):
    pass


@dataclass
class LiveState:
    info: channels.LiveInfo
    checked_at: float


_live: dict[uuid.UUID, LiveState] = {}
_videos: dict[tuple[uuid.UUID, str], tuple[float, list[channels.ChannelVideo]]] = {}
_lock = threading.Lock()


def channel_of(c: Creator) -> channels.Channel:
    return channels.Channel(c.platform, c.handle)


def add(db: Session, url: str, clip_policy: ClipPolicy = ClipPolicy.unknown) -> Creator:
    try:
        ch = channels.parse_channel(url)
    except InvalidSourceError as e:
        raise CreatorInputError(str(e)) from None
    existing = db.scalar(
        select(Creator).where(Creator.platform == ch.platform, Creator.handle == ch.handle)
    )
    if existing is not None:
        raise CreatorInputError(f"{existing.display_name or ch.handle} is already in your list")
    try:
        meta = channels.channel_meta(ch)
    except Exception as e:  # name and picture are nice to have
        log.warning("creator.meta_failed", handle=ch.handle, error=str(e)[:200])
        meta = channels.ChannelMeta(None, None, None)
    c = Creator(
        platform=ch.platform,
        handle=ch.handle,
        display_name=meta.name or ch.handle.lstrip("@"),
        avatar_url=meta.avatar_url,
        clip_policy=clip_policy,
    )
    db.add(c)
    db.commit()
    return c


def live_of(creator_id: uuid.UUID) -> LiveState | None:
    with _lock:
        return _live.get(creator_id)


def check_live(c: Creator) -> LiveState:
    """Ask the platform now (blocking, ~1 s offline, a few seconds when live)."""
    try:
        info = channels.live_status(channel_of(c))
    except Exception as e:
        info = channels.LiveInfo(False, error=str(e)[:200])
    st = LiveState(info, time.time())
    with _lock:
        _live[c.id] = st
    return st


def check_all_live(db: Session) -> int:
    """Background pass over the enabled creators; returns how many are live. Creators
    set to "record when live" start recording here (services/live.py auto_start)."""
    from clipforge.services import live, settings_store

    settings = settings_store.effective(db)
    n = 0
    for c in db.scalars(select(Creator).where(Creator.enabled.is_(True))).all():
        is_live = check_live(c).info.live
        n += is_live
        try:
            live.auto_start(db, settings, c, is_live)
        except Exception as e:
            log.warning("live.auto_start_failed", creator=c.handle, error=str(e)[:200])
    return n


def forget(creator_id: uuid.UUID) -> None:
    with _lock:
        _live.pop(creator_id, None)
        for k in [k for k in _videos if k[0] == creator_id]:
            _videos.pop(k)


def videos(
    db: Session, c: Creator, kind: channels.VideoKind, refresh: bool = False
) -> list[tuple[channels.ChannelVideo, uuid.UUID | None]]:
    """Recent streams/videos, each with the id of the source made from it (if any)."""
    key = (c.id, kind)
    with _lock:
        hit = _videos.get(key)
    if hit is None or refresh or time.time() - hit[0] > VIDEO_CACHE_S:
        items = channels.list_videos(channel_of(c), kind)
        with _lock:
            _videos[key] = (time.time(), items)
    else:
        items = hit[1]
    ids: dict[tuple[str, str], channels.ChannelVideo] = {}
    for v in items:
        try:
            r = resolve_url(v.url)
        except InvalidSourceError:
            continue
        ids[(r.platform.value, r.external_id)] = v
    have: dict[str, uuid.UUID] = {}
    if ids:
        rows = db.execute(
            select(Source.id, Source.platform, Source.external_id).where(
                Source.external_id.in_([k[1] for k in ids])
            )
        ).all()
        for sid, platform, ext in rows:
            if (k := (platform.value, ext)) in ids:
                have[ids[k].url] = sid
    return [(v, have.get(v.url)) for v in items]
