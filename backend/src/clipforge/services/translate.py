"""Translate a Short's captions (Phase 8f): a job that downloads the model once, then
returns caption fixes (word key -> shown text) for the studio's Caption words tab.
Nothing is saved: the studio shows the result as a draft and renders it on request."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from clipforge.db.models import Short, Transcript
from clipforge.db.session import get_sessionmaker
from clipforge.jobs.registry import JobCancelledError, JobContext, PermanentJobError
from clipforge.pipeline import translate as tl
from clipforge.services import shorts as shorts_svc


def translate_short(ctx: JobContext, short_id: uuid.UUID, target: str) -> dict[str, Any]:
    if target not in tl.LANGUAGES:
        raise PermanentJobError(f"unknown language '{target}'")
    with get_sessionmaker()() as db:
        short = db.get(Short, short_id)
        if short is None:
            raise PermanentJobError("the Short no longer exists")
        try:
            view = shorts_svc.words_view(db, short)
        except shorts_svc.ShortInputError as e:
            raise PermanentJobError(str(e)) from None
        lang = db.scalar(select(Transcript.language).where(Transcript.source_id == short.source_id))
    src = tl.source_code(lang)
    if src == target:
        raise PermanentJobError(f"the captions are already in {tl.LANGUAGES[target]}")
    words = [tl.SrcWord(w["key"], w["start"], w["end"], w["text"]) for w in view["words"]]

    models = ctx.data_dir / "models"
    if not tl.model_ready(models):
        ctx.progress(0, "downloading the translation model (~490 MB, once)")
        try:
            tl.ensure_model(
                models,
                lambda f: ctx.progress(80 * f, "downloading the translation model"),
                lambda: ctx.cancelled,
            )
        except InterruptedError:
            raise JobCancelledError from None
    ctx.check_cancelled()
    ctx.progress(85, "loading the translation model")
    model = tl.translator(tl.model_dir(models))
    ctx.progress(90, f"translating to {tl.LANGUAGES[target]}")
    try:
        overrides = tl.translate_words(model, words, src, target)
    except tl.TranslateError as e:
        raise PermanentJobError(str(e)) from None
    return {"overrides": overrides, "source": src, "target": target, "words": len(words)}
