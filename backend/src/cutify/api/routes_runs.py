from __future__ import annotations

import io
import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from cutify.ai.ollama import OllamaProvider
from cutify.api.deps import DB, Config
from cutify.api.schemas import (
    ActiveVersion,
    AIStatusOut,
    CandidateOut,
    CanvasPresetOut,
    CountOut,
    FontOut,
    OptionOut,
    RenderOptions,
    RenderQueued,
    RenderRequest,
    RunCreate,
    RunDetail,
    RunOut,
    RunRenderRequest,
    ShortDetail,
    ShortOut,
    ShortPartOut,
    ShortPatch,
    TemplateOut,
    VersionOut,
)
from cutify.db.enums import AssetKind, AssetOwner, ShortStatus
from cutify.db.models import Candidate, Job, MediaAsset, Run, Short, ShortPart, ShortVersion
from cutify.pipeline.render import caption_preview, captions, compose, fonts, raster
from cutify.pipeline.render import scene as sc
from cutify.services import preview as preview_svc
from cutify.services import runs as runs_svc
from cutify.services import settings_store
from cutify.services import shorts as shorts_svc
from cutify.services import versions as versions_svc

router = APIRouter(tags=["runs"])


def shorts_out(db: DB, shorts: list[Short]) -> list[ShortOut]:
    if not shorts:
        return []
    ids = [s.id for s in shorts]
    parts: dict[uuid.UUID, list[ShortPartOut]] = {}
    for p in db.scalars(
        select(ShortPart).where(ShortPart.short_id.in_(ids)).order_by(ShortPart.idx)
    ):
        parts.setdefault(p.short_id, []).append(ShortPartOut.model_validate(p))
    with_video = set(
        db.scalars(
            select(MediaAsset.owner_id).where(
                MediaAsset.owner_type == AssetOwner.source,
                MediaAsset.owner_id.in_({s.source_id for s in shorts}),
                MediaAsset.kind.in_([AssetKind.proxy, AssetKind.video]),
            )
        )
    )
    active = versions_svc.version_dicts(
        db, [s.active_version_id for s in shorts if s.active_version_id]
    )
    jobs = versions_svc.latest_render_jobs(db, ids)
    titles = shorts_svc.source_titles(db, {s.source_id for s in shorts})
    return [
        ShortOut.model_validate(s).model_copy(
            update={
                "parts": parts.get(s.id, []),
                "has_preview": s.source_id in with_video,
                "active": ActiveVersion(**active[s.active_version_id])
                if s.active_version_id in active
                else None,
                "render_job_id": jobs.get(s.id),
                "source_title": titles.get(s.source_id),
            }
        )
        for s in shorts
    ]


def _get_run(db: DB, run_id: uuid.UUID) -> Run:
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return run


def get_short_or_404(db: DB, short_id: uuid.UUID) -> Short:
    short = db.get(Short, short_id)
    if short is None or short.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "short not found")
    return short


@router.post("/runs", response_model=RunOut, status_code=status.HTTP_201_CREATED)
def create_run(body: RunCreate, db: DB) -> RunOut:
    try:
        run, _job = runs_svc.create_run(
            db,
            body.source_ids,
            n=body.n,
            pick_mode=body.pick_mode,
            topic=body.topic,
            ai_model=body.ai_model,
            render=body.render.model_dump() if body.render else None,
            length=body.length,
            start=body.start,
            end=body.end,
            content_type=body.content_type,
        )
    except runs_svc.RunInputError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return RunOut.model_validate(run)


@router.get("/runs", response_model=list[RunOut])
def list_runs(db: DB, limit: Annotated[int, Query(ge=1, le=200)] = 30) -> list[RunOut]:
    rows = db.scalars(select(Run).order_by(Run.id.desc()).limit(limit)).all()
    return [RunOut.model_validate(r) for r in rows]


@router.delete("/runs", response_model=CountOut)
def clear_runs(db: DB) -> CountOut:
    """Clear the finished runs from the list; their Shorts stay in the library."""
    return CountOut(count=runs_svc.clear_runs(db))


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_run(run_id: uuid.UUID, db: DB) -> Response:
    run = _get_run(db, run_id)
    if run.status not in runs_svc.FINISHED:
        raise HTTPException(status.HTTP_409_CONFLICT, "this run is still picking; stop it first")
    runs_svc.clear_runs(db, run_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, db: DB) -> RunDetail:
    run = _get_run(db, run_id)
    shorts = list(
        db.scalars(
            select(Short)
            .where(Short.run_id == run_id, Short.status != ShortStatus.dropped)
            .order_by(Short.score.desc())
        )
    )
    cands = db.scalars(select(Candidate).where(Candidate.run_id == run_id).order_by(Candidate.rank))
    job_id = db.scalar(select(Job.id).where(Job.run_id == run_id).order_by(Job.id.desc()))
    return RunDetail(
        **RunOut.model_validate(run).model_dump(),
        shorts=shorts_out(db, shorts),
        candidates=[CandidateOut.model_validate(c) for c in cands],
        job_id=job_id,
    )


@router.patch("/shorts/{short_id}", response_model=ShortOut)
def edit_short(short_id: uuid.UUID, body: ShortPatch, db: DB) -> ShortOut:
    """Edit texts or times (not while rendering). Times snap to whole sentences.

    Changes to the picture (times, hook, keywords) show up after the next render.
    """
    short = get_short_or_404(db, short_id)
    try:
        shorts_svc.apply_patch(db, short, body.model_dump(exclude_none=True))
    except shorts_svc.ShortStateError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    except shorts_svc.ShortInputError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    db.commit()
    return shorts_out(db, [short])[0]


@router.delete("/shorts/{short_id}", status_code=status.HTTP_204_NO_CONTENT)
def drop_short(short_id: uuid.UUID, db: DB) -> None:
    """Drop a pick (kept for history; its time range becomes free again)."""
    short = get_short_or_404(db, short_id)
    short.status = ShortStatus.dropped
    db.commit()


@router.get("/shorts/{short_id}/preview.jpg", response_class=FileResponse)
async def short_preview(short_id: uuid.UUID, db: DB, settings: Config) -> FileResponse:
    get_short_or_404(db, short_id)
    try:
        path = await run_in_threadpool(preview_svc.preview_strip, db, settings, short_id)
    except preview_svc.NoPreviewError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from None
    return FileResponse(path, media_type="image/jpeg")


@router.get("/ai/status", response_model=AIStatusOut)
async def ai_status() -> AIStatusOut:
    settings = await run_in_threadpool(settings_store.effective)
    if settings.ai_provider == "none":
        return AIStatusOut(
            provider="none",
            model=None,
            ok=True,
            detail="AI is off; picks use signal scores",
            models=[],
        )
    p = OllamaProvider(settings.ollama_model, settings.ollama_url)
    ok, detail = await run_in_threadpool(p.health)
    try:
        models = await run_in_threadpool(p.list_models) if ok or "not installed" in detail else []
    except Exception:
        models = []
    return AIStatusOut(
        provider="ollama", model=settings.ollama_model, ok=ok, detail=detail, models=models
    )


# ------------------------------------------------------------------ rendering
@router.get("/render/backgrounds/{bg_id}.png", response_class=Response)
async def cam_background_png(
    bg_id: str,
    w: Annotated[int, Query(ge=16, le=1920)] = 540,
    h: Annotated[int, Query(ge=16, le=1920)] = 400,
) -> Response:
    """A facecam background picture at the given size: the same one the renderer uses."""
    if bg_id not in sc.CAM_BACKGROUNDS or bg_id in sc.BLUR_BACKGROUNDS or bg_id == "original":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no picture for this background")

    def png() -> bytes:
        buf = io.BytesIO()
        raster.cam_background(bg_id, w, h).save(buf, "PNG")
        return buf.getvalue()

    return Response(
        await run_in_threadpool(png),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/render/captions/{style}.png", response_class=Response)
async def caption_style_png(style: str) -> Response:
    """One frame of a caption style, burned by libass like a real render."""
    if style not in captions.STYLES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown caption style")
    return Response(
        await run_in_threadpool(caption_preview.preview_png, style),
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/render/options", response_model=RenderOptions)
async def render_options() -> RenderOptions:
    """Templates, caption presets, fonts and sizes for the template picker and studio."""
    enc = await run_in_threadpool(compose.video_encoder)
    return RenderOptions(
        styles=[OptionOut(id=k, label=s.label) for k, s in captions.STYLES.items()],
        templates=[
            TemplateOut(
                id=t.id,
                name=t.name,
                tagline=t.tagline,
                description=t.description,
                needs_cam=t.needs_cam,
                controls=list(t.controls),
                kind=t.kind,
            )
            for t in sc.TEMPLATES.values()
        ],
        fonts=[
            FontOut(id=f.id, label=f.label, category=f.category, em_scale=fonts.em_scale(f.id))
            for f in fonts.available()
        ],
        caption_presets={k: sc.Captions(**v) for k, v in sc.caption_presets().items()},
        aspects=[
            OptionOut(id="4:5", label="4:5 (Instagram feed)"),
            OptionOut(id="1:1", label="1:1 (square)"),
        ],
        cam_backgrounds=[OptionOut(id=k, label=v) for k, v in sc.CAM_BACKGROUNDS.items()],
        canvases=[
            CanvasPresetOut(id=k, label=lbl, w=w, h=h)
            for k, (w, h, lbl) in sc.CANVAS_PRESETS.items()
        ],
        canvas_limits={
            "min": sc.CANVAS_MIN,
            "max": sc.CANVAS_MAX,
            "ratio": sc.CANVAS_MAX_RATIO,
        },
        encoder="GPU (NVENC)" if enc[1] == "h264_nvenc" else "CPU (x264)",
    )


@router.get("/shorts/{short_id}", response_model=ShortDetail)
def get_short(short_id: uuid.UUID, db: DB) -> ShortDetail:
    short = get_short_or_404(db, short_id)
    base = shorts_out(db, [short])[0]
    vids = list(
        db.scalars(
            select(ShortVersion.id)
            .where(ShortVersion.short_id == short_id)
            .order_by(ShortVersion.version_no.desc())
        )
    )
    vd = versions_svc.version_dicts(db, vids)
    return ShortDetail(**base.model_dump(), versions=[VersionOut(**vd[v]) for v in vids if v in vd])


@router.post(
    "/shorts/{short_id}/render", response_model=RenderQueued, status_code=status.HTTP_202_ACCEPTED
)
def render_short(short_id: uuid.UUID, body: RenderRequest, db: DB) -> RenderQueued:
    short = get_short_or_404(db, short_id)
    if body.style and body.style not in captions.STYLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown style '{body.style}'")
    opts = body.model_dump(exclude_none=True)
    if opts.get("origin") != "manual_edit":  # studio saves say so; otherwise infer it
        opts["origin"] = "rerender" if short.active_version_id else "render"
    try:
        job = versions_svc.enqueue_render(db, short, opts)
    except versions_svc.RenderStateError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from None
    db.commit()
    return RenderQueued(job_ids=[job.id])


@router.post(
    "/runs/{run_id}/render", response_model=RenderQueued, status_code=status.HTTP_202_ACCEPTED
)
def render_run(run_id: uuid.UUID, body: RunRenderRequest, db: DB) -> RenderQueued:
    _get_run(db, run_id)
    if body.style and body.style not in captions.STYLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"unknown style '{body.style}'")
    q = select(Short).where(Short.run_id == run_id, Short.status == ShortStatus.picked)
    if body.short_ids:
        q = q.where(Short.id.in_(body.short_ids))
    opts = body.model_dump(exclude_none=True, exclude={"short_ids", "origin"})
    jobs = []
    for short in db.scalars(q):
        try:
            jobs.append(versions_svc.enqueue_render(db, short, opts).id)
        except versions_svc.RenderStateError:
            continue
    db.commit()
    if not jobs:
        raise HTTPException(status.HTTP_409_CONFLICT, "nothing to render: no picks waiting")
    return RenderQueued(job_ids=jobs)
