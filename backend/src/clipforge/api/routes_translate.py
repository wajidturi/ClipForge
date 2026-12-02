"""Caption translation (Phase 8f): which languages there are, and a job that turns the
Short's words into another language (downloads the model the first time)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select

from clipforge.api.deps import DB, Config
from clipforge.api.routes_runs import get_short_or_404
from clipforge.api.schemas import JobOut
from clipforge.db.models import Transcript
from clipforge.jobs import queue
from clipforge.pipeline import translate as tl

router = APIRouter(tags=["translate"])


class LanguageOut(BaseModel):
    code: str
    name: str


class TranslateInfo(BaseModel):
    languages: list[LanguageOut]
    model_ready: bool  # False: the first translation downloads ~490 MB
    source: str  # the captions' own language (M2M100 code)


class TranslateIn(BaseModel):
    target: str


@router.get("/shorts/{short_id}/translate", response_model=TranslateInfo)
def translate_info(short_id: uuid.UUID, db: DB, settings: Config) -> TranslateInfo:
    short = get_short_or_404(db, short_id)
    lang = db.scalar(select(Transcript.language).where(Transcript.source_id == short.source_id))
    return TranslateInfo(
        languages=[LanguageOut(code=c, name=n) for c, n in tl.LANGUAGES.items()],
        model_ready=tl.model_ready(settings.resolved_data_dir / "models"),
        source=tl.source_code(lang),
    )


@router.post(
    "/shorts/{short_id}/translate", response_model=JobOut, status_code=status.HTTP_201_CREATED
)
def translate_short(short_id: uuid.UUID, body: TranslateIn, db: DB) -> JobOut:
    """Start a translation job; its result holds `overrides` for the Caption words tab."""
    short = get_short_or_404(db, short_id)
    if body.target not in tl.LANGUAGES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "unknown language")
    job = queue.enqueue(
        db,
        "short.translate",
        {"short_id": str(short.id), "target": body.target},
        label=f"Translate captions to {tl.LANGUAGES[body.target]}",
        caps=("cpu", "net"),
    )
    db.commit()
    return JobOut.model_validate(job)
