"""Publishing jobs (Phase 9b): upload a confirmed post. Autopilot (9c): find new videos.
Insights (9d): fetch the posts' numbers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from clipforge.db.session import get_sessionmaker
from clipforge.jobs.registry import JobContext, PermanentJobError, job_handler
from clipforge.services import autopilot, insights, publish


@job_handler(publish.JOB, caps=("net",), description="Post a Short", on_cancel=publish.on_cancel)
def post(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        entry_id = uuid.UUID(str(payload["entry_id"]))
    except (KeyError, ValueError):
        raise PermanentJobError("payload needs a valid 'entry_id'") from None
    with get_sessionmaker()() as db:
        return publish.run(ctx, db, entry_id)


@job_handler(
    autopilot.JOB,
    caps=("net",),
    description="Autopilot: find new videos",
    on_cancel=autopilot.on_cancel,
)
def autopilot_discover(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        return autopilot.discover(ctx, db, datetime.now(UTC))


@job_handler(insights.JOB, caps=("net",), description="Insights: fetch YouTube numbers")
def insights_refresh(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    with get_sessionmaker()() as db:
        return insights.refresh(ctx, db, datetime.now(UTC))
