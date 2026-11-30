"""Live recording: start/stop a session, its ring buffer, clips from it."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from clipforge.api.deps import DB, Config
from clipforge.api.schemas import (
    ChatLineOut,
    ChatSpikeOut,
    LiveChatOut,
    LiveClipOut,
    LiveClipRequest,
    LivePatch,
    LiveSessionOut,
    LiveStart,
)
from clipforge.core.config import Settings
from clipforge.db.models import ChatSpike, Creator, LiveSession, Source
from clipforge.services import live as svc

router = APIRouter(prefix="/live", tags=["live"])


def _out(db: DB, settings: Settings, ses: LiveSession) -> LiveSessionOut:
    creator = db.get(Creator, ses.creator_id) if ses.creator_id else None
    st = svc.status_of(settings, ses)
    chat = st["chat"]
    auto = svc.auto_of(ses)
    n_spikes = db.scalar(
        select(func.count()).select_from(ChatSpike).where(ChatSpike.live_session_id == ses.id)
    )
    return LiveSessionOut(
        id=ses.id,
        creator_id=ses.creator_id,
        creator_name=(creator.display_name or creator.handle) if creator else None,
        url=ses.url,
        platform=ses.platform,
        status=ses.status,
        title=ses.title,
        error=ses.error,
        started_at=ses.started_at,
        ended_at=ses.ended_at,
        buffer_s=ses.buffer_s,
        running=bool(st["running"]),
        state=st["state"],
        buffered_s=float(st["buffered_s"]),  # type: ignore[arg-type]
        buffer_end=st["buffer_end"],
        buffer_bytes=int(st["buffer_bytes"]),  # type: ignore[call-overload]
        chat=LiveChatOut.model_validate(chat) if chat else None,
        spikes=n_spikes or 0,
        auto_shorts=bool(auto["enabled"]),
        template=auto["template"],
        auto_started=bool((ses.meta or {}).get("auto_started")),
        created_at=ses.created_at,
    )


def _get(db: DB, session_id: uuid.UUID) -> LiveSession:
    ses = db.get(LiveSession, session_id)
    if ses is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "live session not found")
    return ses


@router.get("", response_model=list[LiveSessionOut])
def list_sessions(db: DB, settings: Config) -> list[LiveSessionOut]:
    rows = db.scalars(select(LiveSession).order_by(LiveSession.created_at.desc()).limit(20))
    return [_out(db, settings, s) for s in rows]


@router.post("", response_model=LiveSessionOut, status_code=status.HTTP_201_CREATED)
def start_session(body: LiveStart, db: DB, settings: Config) -> LiveSessionOut:
    try:
        ses = svc.start(
            db,
            settings,
            url=body.url,
            creator_id=body.creator_id,
            buffer_s=body.buffer_min * 60 if body.buffer_min else None,
        )
    except svc.LiveInputError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    if body.auto_shorts or body.template != "auto":
        svc.set_auto(db, ses, enabled=body.auto_shorts, template=body.template)
    return _out(db, settings, ses)


@router.patch("/{session_id}", response_model=LiveSessionOut)
def patch_session(
    session_id: uuid.UUID, body: LivePatch, db: DB, settings: Config
) -> LiveSessionOut:
    """Turn Auto Shorts on/off or change its template (applies to the next spikes)."""
    ses = _get(db, session_id)
    cur = svc.auto_of(ses)
    svc.set_auto(
        db,
        ses,
        enabled=cur["enabled"] if body.auto_shorts is None else body.auto_shorts,
        template=body.template or str(cur["template"]),
    )
    return _out(db, settings, ses)


@router.get("/{session_id}", response_model=LiveSessionOut)
def get_session(session_id: uuid.UUID, db: DB, settings: Config) -> LiveSessionOut:
    return _out(db, settings, _get(db, session_id))


@router.post("/{session_id}/stop", response_model=LiveSessionOut)
def stop_session(session_id: uuid.UUID, db: DB, settings: Config) -> LiveSessionOut:
    ses = _get(db, session_id)
    svc.stop(db, ses)
    return _out(db, settings, ses)


@router.post("/{session_id}/clip", response_model=LiveClipOut, status_code=201)
async def clip_now(
    session_id: uuid.UUID, body: LiveClipRequest, db: DB, settings: Config
) -> LiveClipOut:
    """Clip the last `before_s` seconds (plus `after_s` once they are recorded) into a
    new source; it is analysed like an upload."""
    ses = _get(db, session_id)
    try:
        src = await run_in_threadpool(
            svc.clip, db, settings, ses, before_s=body.before_s, after_s=body.after_s
        )
    except svc.LiveInputError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    return LiveClipOut(source_id=src.id, title=src.title)


def _spike_out(db: DB, sp: ChatSpike) -> ChatSpikeOut:
    src = db.get(Source, sp.source_id) if sp.source_id else None
    auto = (src.meta or {}).get("auto_short") if src else None
    run_id = (auto or {}).get("run_id")
    return ChatSpikeOut(
        source_status=src.status.value if src else None,
        auto=bool(auto),
        run_id=uuid.UUID(run_id) if run_id else None,
        id=sp.id,
        t=sp.t_utc,
        rate=sp.rate,
        baseline=sp.baseline,
        ratio=sp.ratio,
        top_lines=[ChatLineOut(text=str(a), count=int(b)) for a, b in sp.top_lines],
        source_id=sp.source_id,
    )


@router.get("/{session_id}/spikes", response_model=list[ChatSpikeOut])
def list_spikes(session_id: uuid.UUID, db: DB) -> list[ChatSpikeOut]:
    """Moments where the chat suddenly got loud, newest first."""
    return [_spike_out(db, sp) for sp in svc.spikes(db, _get(db, session_id))]


@router.post("/{session_id}/spikes/{spike_id}/clip", response_model=LiveClipOut, status_code=201)
async def clip_spike(
    session_id: uuid.UUID, spike_id: uuid.UUID, db: DB, settings: Config
) -> LiveClipOut:
    """Clip the moment of a spike (25 s before it, 10 s after) into a new source."""
    ses = _get(db, session_id)
    sp = db.get(ChatSpike, spike_id)
    if sp is None or sp.live_session_id != ses.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "spike not found")
    try:
        src = await run_in_threadpool(svc.clip_spike, db, settings, ses, sp)
    except svc.LiveInputError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    return LiveClipOut(source_id=src.id, title=src.title)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session_id: uuid.UUID, db: DB, settings: Config) -> Response:
    svc.delete(db, settings, _get(db, session_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
