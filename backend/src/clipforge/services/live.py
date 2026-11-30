"""Live sessions: record a live stream into a ring buffer and clip from it.

The recorders run in the API process (one thread + one ffmpeg each), not as queue jobs:
a stream can run for hours and must not block a worker. A clip becomes an ordinary
`file` source, so the usual analysis, picking and rendering apply.
"""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from clipforge.core.config import Settings
from clipforge.core.logging import get_logger
from clipforge.db.base import utcnow
from clipforge.db.enums import ClipPolicy, LiveStatus
from clipforge.db.models import ChatSpike, Creator, LiveSession, Source
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.ingest import channels
from clipforge.pipeline.ingest.resolver import InvalidSourceError, resolve_url
from clipforge.pipeline.live.chat import ChatReader, ChatWatcher, Spike, SpikeDetector
from clipforge.pipeline.live.recorder import Buffer, Recorder, RecorderStatus, resolve_stream
from clipforge.services import runs as runs_svc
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
    chat: ChatWatcher | None = None

    def stop_chat(self) -> None:
        if self.chat:
            self.chat.stop()


_running: dict[uuid.UUID, _Running] = {}
_stopping: dict[uuid.UUID, _Running] = {}  # stopped, ffmpeg still finishing its piece
_lock = threading.Lock()
# tests swap these (no network, no ffmpeg)
make_recorder = Recorder
resolve = resolve_stream
chat_reader: ChatReader | None = None  # None: the platform's own reader

# a spike clip: this much before the chat got loud (the moment itself) and after
SPIKE_BEFORE_S = 25.0
SPIKE_AFTER_S = 10.0
AUTO_WAIT_S = 90.0  # how long an auto clip waits for the seconds after its spike


def auto_of(ses: LiveSession) -> dict[str, Any]:
    """Auto Shorts: on each spike, clip it and make a Short with this template."""
    return {"enabled": False, "template": "auto", **((ses.meta or {}).get("auto") or {})}


def set_auto(db: Session, ses: LiveSession, *, enabled: bool, template: str) -> None:
    ses.meta = {**(ses.meta or {}), "auto": {"enabled": enabled, "template": template}}
    db.commit()


# creators started automatically during their current stream: once per stream, so a
# session the user stops stays stopped (forgotten when the creator is seen offline)
_auto_started: set[uuid.UUID] = set()


def live_auto_of(c: Creator) -> dict[str, Any]:
    """When the creator goes live: record (and maybe make Auto Shorts)."""
    return {"record": False, "auto_shorts": False, "template": "auto", **(c.live_auto or {})}


def auto_start(db: Session, settings: Settings, c: Creator, is_live: bool) -> LiveSession | None:
    """Called after each live check: start recording a creator who just went live, if
    they asked for it. Not again for the same stream once started (or found running)."""
    if not is_live:
        _auto_started.discard(c.id)
        return None
    cfg = live_auto_of(c)
    if not cfg["record"] or not c.enabled or c.id in _auto_started:
        return None
    if c.clip_policy == ClipPolicy.denied:
        return None
    running = db.scalars(
        select(LiveSession).where(LiveSession.creator_id == c.id, LiveSession.status.in_(ACTIVE))
    ).first()
    if running is not None:
        _auto_started.add(c.id)
        return None
    meta = {
        "auto_started": True,
        "auto": {"enabled": bool(cfg["auto_shorts"]), "template": str(cfg["template"])},
    }
    try:
        ses = start(db, settings, creator_id=c.id, meta=meta)
    except LiveInputError as e:  # e.g. another stream uses the only slot: try next check
        log.info("live.auto_start_skipped", creator=c.handle, reason=str(e))
        return None
    _auto_started.add(c.id)
    log.info("live.auto_started", creator=c.handle, session=str(ses.id))
    return ses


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


def _save_spike(session_id: uuid.UUID, sp: Spike, settings: Settings | None = None) -> None:
    with get_sessionmaker()() as s:
        ses = s.get(LiveSession, session_id)
        if ses is None:
            return
        row = ChatSpike(
            live_session_id=session_id,
            t_utc=datetime.fromtimestamp(sp.t, UTC),
            rate=round(sp.rate, 1),
            ratio=round(sp.ratio, 2),
            baseline=round(sp.baseline, 1),
            top_lines=[[line, n] for line, n in sp.top_lines],
        )
        s.add(row)
        s.commit()
        auto = auto_of(ses)
        spike_id = row.id
    log.info("live.spike", session=str(session_id), rate=round(sp.rate), ratio=round(sp.ratio, 1))
    if auto["enabled"] and settings is not None:
        threading.Thread(
            target=_auto_clip, args=(settings, session_id, spike_id), daemon=True
        ).start()


def _auto_clip(settings: Settings, session_id: uuid.UUID, spike_id: uuid.UUID) -> None:
    """Wait until the seconds after the spike are on disk, then clip it for a Short."""
    deadline = time.time() + AUTO_WAIT_S
    while True:
        with get_sessionmaker()() as s:
            ses = s.get(LiveSession, session_id)
            sp = s.get(ChatSpike, spike_id)
            if ses is None or sp is None or sp.source_id is not None:
                return
            span = buffer_of(settings, ses).span
            t = sp.t_utc.timestamp()
            ready = span is not None and span[1] >= t + SPIKE_AFTER_S
            if ready or ses.status not in ACTIVE or time.time() > deadline:
                try:
                    clip_spike(s, settings, ses, sp, auto=True, force=True)
                except (LiveInputError, ValueError) as e:
                    log.warning("live.auto_clip_failed", spike=str(spike_id), error=str(e)[:200])
                return
        time.sleep(2)


def _launch(settings: Settings, ses: LiveSession) -> None:
    folder = session_dir(settings, ses.id)
    buf = Buffer(folder, keep_s=ses.buffer_s)
    sid = ses.id
    chat = None
    if settings.live_chat:
        chat = ChatWatcher(
            ses.platform.value,
            ses.url,
            folder,
            SpikeDetector(ratio=ses.ratio, min_rate=ses.min_rate),
            on_spike=lambda sp: _save_spike(sid, sp, settings),
            reader=chat_reader,
        )

    def changed(st: RecorderStatus) -> None:
        _save_status(sid, st)
        if st.state in ("stopped", "failed") and chat:
            chat.stop()  # the stream ended: its chat too

    rec = make_recorder(
        ses.url,
        buf,
        resolve=lambda u: resolve(u),
        min_free_bytes=int(settings.live_min_free_gb * 1024**3),
        on_change=changed,
    )
    with _lock:
        _running[sid] = _Running(rec, buf, chat)
    rec.start()
    if chat:
        chat.start()


def start(
    db: Session,
    settings: Settings,
    *,
    url: str | None = None,
    creator_id: uuid.UUID | None = None,
    buffer_s: int | None = None,
    meta: dict[str, Any] | None = None,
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
        ratio=settings.live_spike_ratio,
        min_rate=settings.live_spike_min_rate,
        meta=dict(meta or {}),  # saved before the recorder runs: its updates keep it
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
    if ses.creator_id:  # stopped by hand: no automatic restart for this stream
        _auto_started.add(ses.creator_id)
    ses.status = LiveStatus.stopped
    ses.ended_at = ses.ended_at or utcnow()
    db.commit()
    if run:
        with _lock:
            _stopping[ses.id] = run

        def finish() -> None:
            run.stop_chat()
            run.recorder.stop()
            with _lock:
                _stopping.pop(ses.id, None)

        threading.Thread(target=finish, daemon=True).start()


def delete(db: Session, settings: Settings, ses: LiveSession) -> None:
    """Stop if needed and remove the session and its buffer (clips already made stay)."""
    with _lock:
        run = _running.pop(ses.id, None) or _stopping.pop(ses.id, None)
    if run:
        run.stop_chat()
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


def spikes(db: Session, ses: LiveSession, limit: int = 50) -> list[ChatSpike]:
    q = (
        select(ChatSpike)
        .where(ChatSpike.live_session_id == ses.id)
        .order_by(ChatSpike.t_utc.desc())
        .limit(limit)
    )
    return list(db.scalars(q))


def clip_spike(
    db: Session,
    settings: Settings,
    ses: LiveSession,
    sp: ChatSpike,
    *,
    auto: bool = False,
    force: bool = False,
) -> Source:
    """The moment the chat reacted to: SPIKE_BEFORE_S before the spike, SPIKE_AFTER_S after.
    `auto`: make a Short of it once analysed (template from the session's Auto Shorts);
    `force`: clip what is there even if the seconds after are not recorded yet."""
    t = sp.t_utc.timestamp()
    span = buffer_of(settings, ses).span
    if span is None or t < span[0]:
        raise LiveInputError("that moment is no longer in the buffer")
    if t + SPIKE_AFTER_S > span[1] and ses.status in ACTIVE and not force:
        raise LiveInputError("the seconds after the spike are not recorded yet; try again soon")
    src = clip(db, settings, ses, before_s=SPIKE_BEFORE_S, after_s=SPIKE_AFTER_S, at=t)
    sp.source_id = src.id
    extra: dict[str, object] = {"chat_spike_id": str(sp.id), "chat_lines": sp.top_lines}
    if auto:
        extra["auto_short"] = {"template": auto_of(ses)["template"]}
    src.meta = {**(src.meta or {}), **extra}
    db.commit()
    return src


def after_analysis(source_id: uuid.UUID) -> uuid.UUID | None:
    """Called when a source is analysed: an Auto Shorts clip gets its run (the whole
    clip as one Short, rendered with the session's template). Returns the run id."""
    with get_sessionmaker()() as s:
        src = s.get(Source, source_id)
        auto = (src.meta or {}).get("auto_short") if src else None
        if src is None or not auto or auto.get("run_id") or not src.duration_s:
            return None
        run, _job = runs_svc.create_run(
            s,
            [src.id],
            n=1,
            pick_mode="custom",
            render={"template": auto.get("template") or "auto", "aspects": [], "canvas": None},
            start="0",
            end=f"{src.duration_s:.3f}",
        )
        src.meta = {**(src.meta or {}), "auto_short": {**auto, "run_id": str(run.id)}}
        s.commit()
        log.info("live.auto_short", source=str(source_id), run=str(run.id))
        return run.id


def status_of(settings: Settings, ses: LiveSession) -> dict[str, object]:
    buf = buffer_of(settings, ses)
    span = buf.span
    with _lock:
        run = _running.get(ses.id)
    running = bool(run and run.recorder.running)
    chat: dict[str, object] | None = None
    if run and run.chat:
        st, hist = run.chat.snapshot()
        chat = {
            "state": st.state,
            "error": st.error,
            "messages": st.messages,
            "rate": round(st.rate, 1),
            "baseline": round(st.baseline, 1) if st.baseline is not None else None,
            "history": [round(r, 1) for _, r, _ in hist],
            "threshold": [round(x, 1) if x is not None else None for _, _, x in hist],
            "history_end": datetime.fromtimestamp(hist[-1][0] + 10, UTC) if hist else None,
        }
    return {
        "chat": chat,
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
        r.stop_chat()
        r.recorder.stop(wait=8)
