"""Publishing jobs (Phase 9b): upload a confirmed post."""

from __future__ import annotations

import uuid
from typing import Any

from clipforge.db.session import get_sessionmaker
from clipforge.jobs.registry import JobContext, PermanentJobError, job_handler
from clipforge.services import publish


@job_handler(publish.JOB, caps=("net",), description="Post a Short", on_cancel=publish.on_cancel)
def post(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        entry_id = uuid.UUID(str(payload["entry_id"]))
    except (KeyError, ValueError):
        raise PermanentJobError("payload needs a valid 'entry_id'") from None
    with get_sessionmaker()() as db:
        return publish.run(ctx, db, entry_id)
