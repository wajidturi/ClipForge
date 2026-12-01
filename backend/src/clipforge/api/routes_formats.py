"""Formats (Phase 8c): the list, a preview picture each, and a Short's format + parts."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from clipforge.api.deps import DB
from clipforge.api.routes_runs import get_short_or_404, shorts_out
from clipforge.api.schemas import ShortOut
from clipforge.pipeline.render import format_preview, formats
from clipforge.services import short_format

router = APIRouter(tags=["formats"])


class FormatOut(BaseModel):
    id: str
    name: str
    tagline: str
    min_parts: int
    max_parts: int
    ordered: bool
    payoff: bool


class PartIn(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    label: str = Field("", max_length=80)


class FormatSet(BaseModel):
    format: str
    parts: list[PartIn] = Field(min_length=1, max_length=5)
    payoff: float | None = None


class CallbackSuggestion(BaseModel):
    setup: tuple[float, float]
    setup_text: str
    payoff: tuple[float, float]
    payoff_text: str
    gap_s: int
    shared: list[str]


class MomentSuggestion(BaseModel):
    short_id: uuid.UUID
    title: str
    start: float
    end: float


class FormatSuggestions(BaseModel):
    callbacks: list[CallbackSuggestion]
    moments: list[MomentSuggestion]


@router.get("/formats", response_model=list[FormatOut])
def list_formats() -> list[FormatOut]:
    return [FormatOut(**f.__dict__) for f in formats.FORMATS.values()]


@router.get("/render/formats/{fmt}.png", response_class=Response)
async def format_png(fmt: str) -> Response:
    """The format's cards at a telling moment of a made-up Short."""
    if fmt not in formats.FORMATS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown format")
    return Response(
        await run_in_threadpool(format_preview.preview_png, fmt),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.put("/shorts/{short_id}/format", response_model=ShortOut)
def set_format(short_id: uuid.UUID, body: FormatSet, db: DB) -> ShortOut:
    """Save the format and its parts (snapped to whole sentences). Render afterwards:
    the cut changes."""
    short = get_short_or_404(db, short_id)
    parts: list[dict[str, Any]] = [p.model_dump() for p in body.parts]
    try:
        short_format.set_format(db, short, body.format, parts, body.payoff)
    except formats.FormatError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return shorts_out(db, [short])[0]


@router.get("/shorts/{short_id}/format/suggestions", response_model=FormatSuggestions)
def format_suggestions(short_id: uuid.UUID, db: DB) -> FormatSuggestions:
    short = get_short_or_404(db, short_id)
    return FormatSuggestions.model_validate(short_format.suggestions(db, short))
