"""A Short's format and parts (studio Format tab).

Parts are snapped to whole sentences, like Trim. Changing them changes the cut, so
the studio renders right after saving. Suggestions: callback pairs (claim -> payoff)
from the source, and the other picked moments of the same source (for compilations
and escalations).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from clipforge.db.enums import ShortFormat
from clipforge.db.models import Short, ShortPart
from clipforge.pipeline.render import formats
from clipforge.pipeline.selection.callbacks import find_callbacks
from clipforge.pipeline.selection.validate import snap
from clipforge.services.render import EXACT, _from_custom_run
from clipforge.services.runs import load_sentences


def set_format(
    db: Session,
    short: Short,
    fmt: str,
    parts: list[dict[str, Any]],
    payoff: float | None = None,
) -> Short:
    """Validate, snap to sentences and save. Raises formats.FormatError."""
    sents = load_sentences(db, short.source_id)
    old = db.scalars(
        select(ShortPart).where(ShortPart.short_id == short.id).order_by(ShortPart.idx)
    ).all()
    # a Custom Short (typed range) keeps every second, like render._load decides
    exact = (bool(old) and old[0].label == EXACT) or _from_custom_run(db, short)
    snapped: list[formats.Part] = []
    for i, p in enumerate(parts, 1):
        start, end = float(p["start"]), float(p["end"])
        if not exact:
            ij = snap(sents, start, end)
            if ij is None:
                raise formats.FormatError(
                    f"part {i}: end must be after start, inside the transcript"
                )
            start, end = sents[ij[0]].start, sents[ij[1]].end
        snapped.append(formats.Part(start, end, str(p.get("label") or "").strip()[:80]))
    formats.validate(fmt, snapped, payoff)
    db.execute(delete(ShortPart).where(ShortPart.short_id == short.id))
    for i, sp in enumerate(snapped):
        label = EXACT if exact and fmt == "moment" else (sp.label or None)
        db.add(ShortPart(short_id=short.id, idx=i, start_s=sp.start, end_s=sp.end, label=label))
    short.format = ShortFormat(fmt)
    short.format_opts = {"payoff": payoff} if payoff is not None else {}
    db.commit()
    db.refresh(short)
    return short


def suggestions(db: Session, short: Short) -> dict[str, Any]:
    sents = load_sentences(db, short.source_id)
    callbacks = [
        {
            "setup": [cb.setup.start, cb.setup.end],
            "setup_text": cb.setup.text,
            "payoff": [cb.payoff.start, cb.payoff.end],
            "payoff_text": cb.payoff.text,
            "gap_s": round(cb.gap_s),
            "shared": list(cb.shared),
        }
        for cb in find_callbacks(sents, limit=5)
    ]
    rows = db.execute(
        select(Short.id, Short.title, Short.hook, ShortPart.start_s, ShortPart.end_s)
        .join(ShortPart, ShortPart.short_id == Short.id)
        .where(
            Short.source_id == short.source_id,
            Short.deleted_at.is_(None),
            ShortPart.idx == 0,
        )
        .order_by(ShortPart.start_s)
    ).all()
    moments = [
        {"short_id": str(sid), "title": title or hook or "", "start": a, "end": b}
        for sid, title, hook, a, b in rows
        if sid != short.id
    ]
    return {"callbacks": callbacks, "moments": moments[:30]}
