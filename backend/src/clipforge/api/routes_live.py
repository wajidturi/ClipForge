"""Live recording: start/stop a session, its ring buffer, clips from it."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from clipforge.api.deps import DB, Config
from clipforge.api.schemas import LiveClipOut, LiveClipRequest, LiveSessionOut, LiveStart
from clipforge.core.config import Settings
from clipforge.db.models import Creator, LiveSession
from clipforge.services import live as svc

router = APIRouter(prefix="/live", tags=["live"])


def _out(db: DB, settings: Settings, ses: LiveSession) -> LiveSessionOut:
    creator = db.get(Creator, ses.creator_id) if ses.creator_id else None
    st = svc.status_of(settings, ses)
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


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session_id: uuid.UUID, db: DB, settings: Config) -> Response:
    svc.delete(db, settings, _get(db, session_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
