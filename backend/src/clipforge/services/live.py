"""Live sessions: record a live stream into a ring buffer and clip from it.

The recorders run in the API process (one thread + one ffmpeg each), not as queue jobs:
a stream can run for hours and must not block a worker. A clip becomes an ordinary
`file` source, so the usual analysis, picking and rendering apply.
"""

from __future__ import annotations

import shutil
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from clipforge.core.config import Settings
from clipforge.core.logging import get_logger
from clipforge.db.base import utcnow
from clipforge.db.enums import ClipPolicy, LiveStatus
from clipforge.db.models import Creator, LiveSession, Source
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.ingest import channels
from clipforge.pipeline.ingest.resolver import InvalidSourceError, resolve_url
from clipforge.pipeline.live.recorder import Buffer, Recorder, RecorderStatus, resolve_stream
from clipforge.services import sources as sources_svc

log = get_logger(__name__)

ACTIVE = (LiveStatus.waiting, LiveStatus.recording)


class LiveInputError(ValueError):
    pass


def session_dir(settings: Settings, session_id: uuid.UUID) -> Path:
    return settings.resolved_data_dir / "live" / str(session_id)


@dataclass
class _Running:
    recorder: Recorder
    buffer: Buffer


_running: dict[uuid.UUID, _Running] = {}
_stopping: dict[uuid.UUID, _Running] = {}  # stopped, ffmpeg still finishing its piece
_lock = threading.Lock()
# tests swap these (no network, no ffmpeg)
make_recorder = Recorder
resolve = resolve_stream


def _save_status(session_id: uuid.UUID, st: RecorderStatus) -> None:
    status = {
        "starting": LiveStatus.waiting,
        "recording": LiveStatus.recording,
        "reconnecting": LiveStatus.recording,
        "stopped": LiveStatus.stopped,
        "failed": LiveStatus.failed,
    }[st.state]
    with get_sessionmaker()() as s:
        ses = s.get(LiveSession, session_id)
        if ses is None:
            return
        if ses.status in (LiveStatus.stopped, LiveStatus.failed) and status in ACTIVE:
            return  # stopped by the user meanwhile
        ses.status = status
        ses.error = st.error
        if st.title:
            ses.title = st.title[:300]
        ses.meta = {**(ses.meta or {}), "state": st.state, "height": st.height,
                    "restarts": st.restarts}  # fmt: skip
        if status == LiveStatus.recording and ses.started_at is None:
            ses.started_at = utcnow()
        if status in (LiveStatus.stopped, LiveStatus.failed) and ses.ended_at is None:
            ses.ended_at = utcnow()
        s.commit()


def _launch(settings: Settings, ses: LiveSession) -> None:
    buf = Buffer(session_dir(settings, ses.id), keep_s=ses.buffer_s)
    sid = ses.id
    rec = make_recorder(
        ses.url,
        buf,
        resolve=lambda u: resolve(u),
        min_free_bytes=int(settings.live_min_free_gb * 1024**3),
        on_change=lambda st: _save_status(sid, st),
    )
    with _lock:
        _running[sid] = _Running(rec, buf)
    rec.start()


def start(
    db: Session,
    settings: Settings,
    *,
    url: str | None = None,
    creator_id: uuid.UUID | None = None,
    buffer_s: int | None = None,
) -> LiveSession:
    creator = db.get(Creator, creator_id) if creator_id else None
    if creator_id and creator is None:
        raise LiveInputError("creator not found")
    if creator is not None:
        if creator.clip_policy == ClipPolicy.denied:
            raise LiveInputError("this creator does not allow clipping (your setting)")
        page = channels.Channel(creator.platform, creator.handle).live_url
        platform = creator.platform
    elif url:
        try:  # a channel link (its live page) or the link of the live video itself
            ch = channels.parse_channel(url.removesuffix("/live").removesuffix("/"))
            page, platform = ch.live_url, ch.platform
        except InvalidSourceError:
            try:
                r = resolve_url(url)
            except InvalidSourceError as e:
                raise LiveInputError(str(e)) from None
            page, platform = r.url, r.platform
    else:
        raise LiveInputError("give a live stream link or a creator")
    active = list(db.scalars(select(LiveSession).where(LiveSession.status.in_(ACTIVE))))
    if any(a.url == page for a in active):
        raise LiveInputError("this stream is already being recorded")
    if len(active) >= settings.live_max_sessions:
        raise LiveInputError(
            f"already recording {len(active)} stream(s); stop one first "
            f"(this computer records {settings.live_max_sessions} at a time)"
        )
    free = shutil.disk_usage(settings.resolved_data_dir).free
    if free < settings.live_min_free_gb * 1024**3:
        raise LiveInputError(
            f"only {free / 1024**3:.1f} GB free on the disk; free some space first"
        )
    ses = LiveSession(
        creator_id=creator.id if creator else None,
        url=page,
        platform=platform,
        status=LiveStatus.waiting,
        buffer_s=buffer_s or settings.live_buffer_s,
        title=None,
    )
    db.add(ses)
    db.commit()
    ses.buffer_dir = str(session_dir(settings, ses.id))
    db.commit()
    _launch(settings, ses)
    return ses


def stop(db: Session, ses: LiveSession) -> None:
    with _lock:
        run = _running.pop(ses.id, None)
    ses.status = LiveStatus.stopped
    ses.ended_at = ses.ended_at or utcnow()
    db.commit()
    if run:
        with _lock:
            _stopping[ses.id] = run

        def finish() -> None:
            run.recorder.stop()
            with _lock:
                _stopping.pop(ses.id, None)

        threading.Thread(target=finish, daemon=True).start()


def delete(db: Session, settings: Settings, ses: LiveSession) -> None:
    """Stop if needed and remove the session and its buffer (clips already made stay)."""
    with _lock:
        run = _running.pop(ses.id, None) or _stopping.pop(ses.id, None)
    if run:
        run.recorder.stop()  # waits until ffmpeg and the thread are done
    db.delete(ses)
    db.commit()
    shutil.rmtree(session_dir(settings, ses.id), ignore_errors=True)


def buffer_of(settings: Settings, ses: LiveSession) -> Buffer:
    with _lock:
        run = _running.get(ses.id)
    return run.buffer if run else Buffer(session_dir(settings, ses.id), keep_s=ses.buffer_s)


def clip(
    db: Session,
    settings: Settings,
    ses: LiveSession,
    *,
    before_s: float = 30.0,
    after_s: float = 0.0,
    at: float | None = None,
) -> Source:
    """Cut [at - before, at + after] (wall clock; default: the end of the buffer) into a
    new file source, which is then analysed like any upload."""
    buf = buffer_of(settings, ses)
    span = buf.span
    if span is None:
        raise LiveInputError("nothing recorded yet")
    # default: the newest recorded moment (pieces are written 10 s at a time, so
    # "now" itself is not on disk yet)
    t = at if at is not None else span[1]
    end = min(t + after_s, span[1])
    start = max(end - before_s - after_s, span[0])
    if end - start < 5:
        raise LiveInputError("less than 5 seconds recorded for that moment")
    creator = db.get(Creator, ses.creator_id) if ses.creator_id else None
    who = f"{creator.display_name or creator.handle} live" if creator else "Live"
    stamp = datetime.fromtimestamp(start, UTC).astimezone().strftime("%Y-%m-%d %H.%M.%S")
    tmp = session_dir(settings, ses.id) / f"clip_{uuid.uuid4().hex[:8]}.mp4"
    try:
        buf.cut(start, end, tmp)
        with tmp.open("rb") as f:
            r = sources_svc.create_from_upload(db, settings, f"{who} {stamp}.mp4", f, None)
    finally:
        tmp.unlink(missing_ok=True)
    src = r.source
    src.title = f"{who} {stamp}" + (f" · {ses.title}" if ses.title else "")
    src.channel_name = creator.display_name if creator else None
    src.meta = {**(src.meta or {}), "live_session_id": str(ses.id), "live_start": start,
                "live_end": end}  # fmt: skip
    db.commit()
    return src


def status_of(settings: Settings, ses: LiveSession) -> dict[str, object]:
    buf = buffer_of(settings, ses)
    span = buf.span
    with _lock:
        running = ses.id in _running and _running[ses.id].recorder.running
    return {
        "running": running,
        "buffered_s": round(span[1] - span[0], 1) if span else 0.0,
        "buffer_end": datetime.fromtimestamp(span[1], UTC) if span else None,
        "buffer_bytes": buf.bytes(),
        "state": (ses.meta or {}).get("state"),
    }


def resume_all(settings: Settings) -> int:
    """After an app restart: start recording again where it was recording."""
    n = 0
    with get_sessionmaker()() as s:
        for ses in s.scalars(select(LiveSession).where(LiveSession.status.in_(ACTIVE))):
            with _lock:
                if ses.id in _running:
                    continue
            _launch(settings, ses)
            n += 1
    return n


def shutdown() -> None:
    """App stopping: end the ffmpegs but keep the sessions' status, to resume later."""
    with _lock:
        runs = list(_running.values())
        _running.clear()
    for r in runs:
        r.recorder.on_change = None  # keep "recording" in the database
        r.recorder.stop(wait=8)
