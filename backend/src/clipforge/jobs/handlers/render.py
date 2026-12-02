from __future__ import annotations

import uuid
from typing import Any

from clipforge.jobs.registry import JobContext, PermanentJobError, job_handler
from clipforge.services import render as render_service


def _render_stopped(payload: dict[str, Any]) -> None:
    render_service.restore_after_stop(uuid.UUID(str(payload["short_id"])))


@job_handler(
    "short.render", caps=("cpu", "net"), description="Render a Short", on_cancel=_render_stopped
)
def render(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        short_id = uuid.UUID(str(payload["short_id"]))
    except (KeyError, ValueError):
        raise PermanentJobError("payload needs a valid 'short_id'") from None
    return render_service.render(ctx, short_id, payload.get("options") or {})


@job_handler("short.translate", caps=("cpu", "net"), description="Translate captions")
def translate(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    from clipforge.services import translate as translate_service

    try:
        short_id = uuid.UUID(str(payload["short_id"]))
    except (KeyError, ValueError):
        raise PermanentJobError("payload needs a valid 'short_id'") from None
    return translate_service.translate_short(ctx, short_id, str(payload.get("target", "")))
