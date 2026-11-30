"""Creators: streamers you clip, their recent streams and whether they are live."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from clipforge.api.deps import DB
from clipforge.api.schemas import (
    ChannelVideoOut,
    CreatorCreate,
    CreatorOut,
    CreatorPatch,
    LiveOut,
)
from clipforge.db.models import Creator
from clipforge.services import creators as svc
from clipforge.services import live as live_svc

router = APIRouter(prefix="/creators", tags=["creators"])


def _out(c: Creator) -> CreatorOut:
    st = svc.live_of(c.id)
    live = (
        LiveOut(
            live=st.info.live,
            url=st.info.url,
            title=st.info.title,
            viewers=st.info.viewers,
            error=st.info.error,
            checked_at=datetime.fromtimestamp(st.checked_at, UTC),
        )
        if st
        else None
    )
    auto = live_svc.live_auto_of(c)
    return CreatorOut(
        id=c.id,
        platform=c.platform,
        handle=c.handle,
        url=svc.channel_of(c).url,
        display_name=c.display_name,
        avatar_url=c.avatar_url,
        enabled=c.enabled,
        clip_policy=c.clip_policy,
        policy_note=c.policy_note,
        live=live,
        auto_record=bool(auto["record"]),
        auto_shorts=bool(auto["auto_shorts"]),
        auto_template=str(auto["template"]),
        created_at=c.created_at,
    )


def _get(db: DB, creator_id: uuid.UUID) -> Creator:
    c = db.get(Creator, creator_id)
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "creator not found")
    return c


@router.get("", response_model=list[CreatorOut])
def list_creators(db: DB) -> list[CreatorOut]:
    rows = db.scalars(select(Creator).order_by(Creator.display_name, Creator.handle)).all()
    return [_out(c) for c in rows]


@router.post("", response_model=CreatorOut, status_code=status.HTTP_201_CREATED)
async def add_creator(body: CreatorCreate, db: DB) -> CreatorOut:
    try:
        c = await run_in_threadpool(svc.add, db, body.url, body.clip_policy)
    except svc.CreatorInputError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    await run_in_threadpool(svc.check_live, c)
    return _out(c)


@router.patch("/{creator_id}", response_model=CreatorOut)
def update_creator(creator_id: uuid.UUID, body: CreatorPatch, db: DB) -> CreatorOut:
    c = _get(db, creator_id)
    data = body.model_dump(exclude_unset=True)
    auto = {
        k: data.pop(f"auto_{k}") for k in ("record", "shorts", "template") if f"auto_{k}" in data
    }
    for k, v in data.items():
        setattr(c, k, v)
    if auto:
        if "shorts" in auto:
            auto["auto_shorts"] = auto.pop("shorts")
        c.live_auto = {
            **live_svc.live_auto_of(c),
            **{k: v for k, v in auto.items() if v is not None},
        }
    db.commit()
    return _out(c)


@router.delete("/{creator_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_creator(creator_id: uuid.UUID, db: DB) -> Response:
    """Removes the creator from the list; sources and Shorts made from them stay."""
    c = _get(db, creator_id)
    db.delete(c)
    db.commit()
    svc.forget(creator_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{creator_id}/check-live", response_model=CreatorOut)
async def check_live(creator_id: uuid.UUID, db: DB) -> CreatorOut:
    c = _get(db, creator_id)
    await run_in_threadpool(svc.check_live, c)
    return _out(c)


@router.get("/{creator_id}/videos", response_model=list[ChannelVideoOut])
async def creator_videos(
    creator_id: uuid.UUID,
    db: DB,
    kind: Literal["streams", "videos"] = "streams",
    refresh: bool = Query(default=False, description="ask the platform again (else ≤ 10 min old)"),
) -> list[ChannelVideoOut]:
    c = _get(db, creator_id)
    try:
        rows = await run_in_threadpool(svc.videos, db, c, kind, refresh)
    except Exception as e:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"could not read the channel: {str(e)[:200]}"
        ) from None
    return [
        ChannelVideoOut(
            url=v.url,
            title=v.title,
            duration_s=v.duration_s,
            views=v.views,
            thumbnail=v.thumbnail,
            live=v.live,
            source_id=sid,
        )
        for v, sid in rows
    ]
