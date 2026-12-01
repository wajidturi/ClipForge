"""The brand kit: the watermark, progress bar and end card new Shorts start with.

Kept as ``kit`` on the default ``brand_profiles`` row (created on first save).
A Short copies the kit into its scene when its first scene is made; after that
the Short keeps its own copy (changed in the studio), so editing the kit never
changes Shorts that are already made.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from clipforge.db.models import BrandProfile
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.render.scene import Brand


def _row(db: Session) -> BrandProfile | None:
    return db.scalars(
        select(BrandProfile).order_by(BrandProfile.is_default.desc(), BrandProfile.created_at)
    ).first()


def get(db: Session) -> Brand:
    row = _row(db)
    return Brand.model_validate(row.kit or {}) if row else Brand()


def save(db: Session, kit: Brand) -> Brand:
    row = _row(db)
    if row is None:
        row = BrandProfile(name="Default", is_default=True)
        db.add(row)
    row.kit = kit.model_dump(mode="json")
    # the older summary columns, kept in step for anything that reads them
    row.watermark = kit.watermark.model_dump(mode="json")
    row.progress_bar = kit.progress.visible
    row.endcard_text = kit.end_card.text[:120] if kit.end_card.visible else None
    db.commit()
    return kit


def load() -> Brand:
    """The kit, from its own session (render jobs)."""
    with get_sessionmaker()() as db:
        return get(db)
