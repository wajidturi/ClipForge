"""Public API schemas (also the source of the generated TypeScript types)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from cutify.db.enums import (
    AssetKind,
    ClipPolicy,
    JobStatus,
    LiveStatus,
    Platform,
    RunStatus,
    ShortStatus,
    SourceStatus,
)
from cutify.pipeline.render.scene import Canvas, Captions, Scene


class HealthOut(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    mode: str


class GpuOut(BaseModel):
    name: str
    memory_total_mb: int
    driver: str


class SystemOut(BaseModel):
    os: str
    python: str
    cpu_cores: int
    ram_gb: float
    disk_free_gb: float
    gpus: list[GpuOut]
    ffmpeg: str | None
    ffprobe: str | None
    light_mode_recommended: bool
    data_dir: str
    database: Literal["sqlite", "postgresql"]


class CheckOut(BaseModel):
    name: str
    ok: bool
    detail: str
    fix: str | None
    required: bool


class DoctorOut(BaseModel):
    ok: bool
    checks: list[CheckOut]


class JobTypeOut(BaseModel):
    type: str
    caps: list[str]
    description: str


class JobCreate(BaseModel):
    type: str = Field(examples=["system.selftest"])
    payload: dict[str, Any] = Field(default_factory=dict)
    label: str | None = None
    priority: int = Field(default=100, ge=0, le=1000)


class CountOut(BaseModel):
    """How many items an action changed."""

    count: int


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    parent_id: uuid.UUID | None
    run_id: uuid.UUID | None
    subject_type: str | None
    subject_id: uuid.UUID | None
    type: str
    label: str | None
    status: JobStatus
    progress: float
    step: str | None
    attempts: int
    max_attempts: int
    cancel_requested: bool
    error: str | None
    result: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobPage(BaseModel):
    items: list[JobOut]
    next_cursor: str | None


class JobEvent(BaseModel):
    type: Literal["job.updated"] = "job.updated"
    job: JobOut


# ------------------------------------------------------------------ sources
ContentType = Literal["gaming", "podcast"]


class SourceCreate(BaseModel):
    url: str = Field(
        min_length=4, max_length=2000, examples=["https://www.youtube.com/watch?v=..."]
    )
    start: str | None = Field(default=None, examples=["1:00:00"], description="window start")
    end: str | None = Field(default=None, examples=["1:30:00"], description="window end")
    content_type: ContentType | None = Field(
        default=None, description="gaming (default) or podcast: how moments are picked"
    )


class SourcePatch(BaseModel):
    content_type: ContentType


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: AssetKind
    bytes: int | None
    duration_s: float | None
    width: int | None
    height: int | None
    codec: str | None
    created_at: datetime


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    platform: Platform
    external_id: str
    url: str
    title: str | None
    channel_name: str | None
    duration_s: float | None
    published_at: datetime | None
    language: str | None
    window_start_s: float | None
    window_end_s: float | None
    status: SourceStatus
    content_type: ContentType = "gaming"
    skip_reason: str | None
    error: str | None
    error_hint: str | None
    latest_job_id: uuid.UUID | None
    thumbnail: str | None = None
    window_note: str | None = None
    disk_bytes: int | None = Field(
        default=None, description="files on disk: the source and the Shorts made from it"
    )
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _from_meta(cls, v: Any) -> Any:
        meta = getattr(v, "meta", None)
        if isinstance(meta, dict):
            data = {k: getattr(v, k) for k in cls.model_fields if hasattr(v, k)}
            data["thumbnail"] = meta.get("thumbnail")
            data["window_note"] = meta.get("window_note")
            return data
        return v


class SourceDetail(SourceOut):
    assets: list[AssetOut] = Field(default_factory=list)
    chapters: list[dict[str, Any]] = Field(default_factory=list)
    has_heatmap: bool = False


class SourceCreated(BaseModel):
    source: SourceOut
    created: bool
    job_id: uuid.UUID | None


class SourcePage(BaseModel):
    items: list[SourceOut]
    next_cursor: str | None


class SourceEvent(BaseModel):
    type: Literal["source.updated"] = "source.updated"
    source: SourceOut


class SourceDeleted(BaseModel):
    type: Literal["source.deleted"] = "source.deleted"
    id: uuid.UUID


class SegmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    idx: int
    start_s: float
    end_s: float
    text: str
    heat: float
    tags: list[dict[str, Any]]


class TranscriptOut(BaseModel):
    language: str | None
    language_prob: float | None
    model: str
    device: str
    word_count: int
    segments: list[SegmentOut]


class Marker(BaseModel):
    type: str
    start_s: float
    end_s: float
    score: float
    label: str | None


class TimelineOut(BaseModel):
    """Everything the timeline graph needs, already downsampled to `bins` points."""

    start_s: float
    end_s: float
    bins: int
    heat: list[float]  # 0..100, max heat of sentences in each bin
    loud: list[float]  # 0..1
    chat: list[float]  # 0..1 (relative to the busiest bin)
    motion: list[float]  # 0..1
    replay: list[float]  # 0..1
    markers: list[Marker]
    available: list[str]
    steps: dict[str, str]
    warnings: list[str]


class AnalyzeRequest(BaseModel):
    vision: bool | None = Field(default=None, description="analyse the picture (default: setting)")
    banners: bool | None = Field(default=None, description="read on-screen banners (slow)")
    force_transcribe: bool = False


# ------------------------------------------------------------------ runs & picks
class RunRender(BaseModel):
    template: TemplateChoice = "auto"
    aspects: list[Literal["4:5", "1:1"]] = Field(default_factory=list)
    canvas: Canvas | None = Field(
        default=None, description="video size: a preset or any width x height (default 9:16)"
    )


class RunCreate(BaseModel):
    source_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    n: int = Field(default=5, ge=1, le=50, description="how many Shorts to pick")
    pick_mode: Literal["free", "smart", "deep", "whole", "custom"] = Field(
        default="smart",
        description=(
            "smart = AI picks moments of the chosen length; deep = whole action scenes, "
            "any length; custom = exactly start..end; whole = each short source as one Short"
        ),
    )
    render: RunRender | None = Field(
        default=None, description="render the picks right away with this template"
    )
    topic: str | None = Field(default=None, max_length=200, description="e.g. a game or a name")
    ai_model: str | None = Field(default=None, max_length=100)
    content_type: ContentType | None = Field(
        default=None, description="set the sources' content type (podcast: picks by what is said)"
    )
    length: Literal["short", "medium", "long"] = Field(
        default="short",
        description="short 15-60 s, medium 30-90 s, long = whole scenes up to 3 min",
    )
    start: str | None = Field(
        default=None, max_length=20, examples=["5:00"], description="pick only from here on"
    )
    end: str | None = Field(
        default=None, max_length=20, examples=["11:00"], description="pick only up to here"
    )


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: RunStatus
    params: dict[str, Any]
    ai_provider: str | None
    ai_model: str | None
    ai_usage: dict[str, Any]
    result: dict[str, Any]
    error: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ShortPartOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    idx: int
    start_s: float
    end_s: float
    label: str | None


class ActiveVersion(BaseModel):
    id: uuid.UUID
    version_no: int
    origin: str
    layout: str | None
    style: str | None
    mp4_asset_id: uuid.UUID | None
    cover_asset_id: uuid.UUID | None
    extra_assets: dict[str, uuid.UUID] = Field(default_factory=dict)
    qc_verdict: str | None
    qc_reasons: list[str] = Field(default_factory=list)
    render_ms: int | None
    duration_s: float | None


class ShortOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID | None
    source_id: uuid.UUID
    format: str
    format_opts: dict[str, Any] = Field(default_factory=dict)
    hook: str | None
    title: str | None
    hashtags: list[str]
    keywords: list[str]
    credit: str | None
    score: float | None
    ai_reason: str | None
    status: ShortStatus
    reject_reason: str | None = None
    source_title: str | None = None
    parts: list[ShortPartOut] = Field(default_factory=list)
    has_preview: bool = False
    active: ActiveVersion | None = None
    render_job_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class VersionOut(ActiveVersion):
    created_at: datetime
    qc_checks: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)


class ShortDetail(ShortOut):
    versions: list[VersionOut] = Field(default_factory=list)


TemplateChoice = Literal[
    "auto", "streamer_first", "gameplay_first", "dual_vision", "floating_facecam", "cinematic",
    "pod_single", "pod_double", "pod_triple",
    # the first podcast templates, still accepted (-> the three layouts above)
    "pod_split", "pod_solo", "pod_trio", "pod_boxed", "pod_guest", "pod_multicam",
]  # fmt: skip


class RenderRequest(BaseModel):
    template: TemplateChoice | None = Field(
        default=None, description="look of the Short; auto = by facecam detection"
    )
    scene: Scene | None = Field(
        default=None, description="the full look from the studio (overrides template/style)"
    )
    style: str | None = Field(default=None, description="caption preset id")
    layout: Literal["auto", "crop", "stack", "bubble", "full"] | None = Field(
        default=None, description="deprecated: use template"
    )
    aspects: list[Literal["4:5", "1:1"]] | None = None
    canvas: Canvas | None = Field(
        default=None, description="video size (ignored when a full scene is sent: it has one)"
    )
    caption_overrides: dict[str, str] | None = Field(
        default=None,
        description="word key (source start time, 2 decimals) -> new text; empty hides the word."
        " Left out: the previous version's fixes are kept.",
    )
    origin: Literal["render", "rerender", "manual_edit"] | None = None

    @model_validator(mode="after")
    def _limit_overrides(self) -> RenderRequest:
        if self.caption_overrides and len(self.caption_overrides) > 2000:
            raise ValueError("too many caption fixes")
        if self.caption_overrides:
            self.caption_overrides = {k: v[:40] for k, v in self.caption_overrides.items()}
        return self


class RunRenderRequest(RenderRequest):
    short_ids: list[uuid.UUID] | None = Field(default=None, description="default: all picks")


class RenderQueued(BaseModel):
    job_ids: list[uuid.UUID]


class OptionOut(BaseModel):
    id: str
    label: str


class CanvasPresetOut(BaseModel):
    id: str
    label: str
    w: int
    h: int


class TemplateOut(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    needs_cam: bool
    controls: list[str]
    kind: Literal["gaming", "podcast"] = "gaming"


class FontOut(BaseModel):
    id: str
    label: str
    category: str
    em_scale: float = 1.0  # caption px in the browser = ASS size * em_scale


class RenderOptions(BaseModel):
    styles: list[OptionOut]
    templates: list[TemplateOut]
    fonts: list[FontOut]
    caption_presets: dict[str, Captions]
    aspects: list[OptionOut]
    cam_backgrounds: list[OptionOut] = Field(
        default_factory=list, description="backgrounds behind the cut-out streamer"
    )
    canvases: list[CanvasPresetOut] = Field(
        default_factory=list, description="video size presets (any size is allowed too)"
    )
    canvas_limits: dict[str, float] = Field(
        default_factory=dict, description="min/max side in px and the largest side ratio"
    )
    encoder: str


class PodPerson(BaseModel):
    talk: float = Field(description="seconds this person talks in the clip")
    seen: float = Field(description="seconds this person is on screen")


class PodContext(BaseModel):
    """Footage around the clip, where people are seen listening."""

    asset: uuid.UUID | None = Field(None, description="its preview video")
    shots: list[tuple[float, float]]
    faces: list[tuple[int, int, float, float, float, float]]


class PodData(BaseModel):
    """Podcast analysis of a clip (pipeline/render/speakers.py); person 0 talks most."""

    ready: bool = Field(False, description="false: not analysed yet, a simple stand-in")
    people: list[PodPerson]
    shots: list[tuple[float, float]]
    faces: list[tuple[int, int, float, float, float, float]] = Field(
        description="shot, person, face box x, y, w, h (fractions)"
    )
    turns: list[tuple[float, float, int]] = Field(description="t0, t1, who talks (-1 nobody)")
    single: list[tuple[float, float, int, int]] = Field(
        description="Single Screen: t0, t1, person shown (-1: whole picture), shot"
    )
    tracks: list[list[tuple[float, float, float, int, int, int]]] = Field(
        description=(
            "per person: t0, t1, source time at t0, shot, file (0: the clip, 1: the "
            "footage around it), backwards (1: plays from source time + length back)"
        )
    )
    ctx: PodContext | None = Field(None, description="the footage around the clip")


class CutOut(BaseModel):
    """What the studio's live preview needs about the prepared cut."""

    key: str
    preview_asset_id: uuid.UUID
    src_w: int
    src_h: int
    duration: float
    cam: list[float] | None
    cams: list[list[float]] = Field(
        default_factory=list, description="facecam panel boxes, left to right (x, y, w, h)"
    )
    primary: int = Field(0, description="index in cams of the main person (floating bubble)")
    matte_asset_id: uuid.UUID | None = Field(
        None, description="person cut-out video (white = person), same timing as the preview"
    )
    matte_w: int = 0
    matte_h: int = 0
    cam_kind: Literal["overlay", "camera", "action"] = Field(
        "overlay",
        description="overlay = streamer facecams, camera = people on the main camera, "
        "action = nobody found (a close-up of the action)",
    )
    targets: list[tuple[float, float | None]]
    cuts: list[float]
    zoom_peaks: list[float]
    words: list[tuple[float, float, str, str]] = Field(
        description="caption words: start, end (output s), text, key"
    )
    reaction: str | None
    pod: PodData = Field(description="podcast layouts: people, who talks when, what frames show")


class StudioData(BaseModel):
    version_id: uuid.UUID | None
    scene: Scene
    note: str | None
    values: dict[str, str | None] = Field(description="placeholder values ({hook}, ...)")
    caption_overrides: dict[str, str]
    cut: CutOut | None = Field(description="null: render once to enable live editing")


class TemplateSwitch(BaseModel):
    template: TemplateChoice
    scene: Scene | None = Field(default=None, description="current scene (user layers are kept)")


class ImageOut(BaseModel):
    id: uuid.UUID
    name: str | None
    width: int | None
    height: int | None


class ShortEvent(BaseModel):
    type: Literal["short.updated"] = "short.updated"
    id: uuid.UUID
    run_id: uuid.UUID | None
    status: ShortStatus


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rank: int
    source_id: uuid.UUID
    start_s: float
    end_s: float
    score: float
    tags: list[str]
    head_text: str | None
    tail_text: str | None


class RunDetail(RunOut):
    shorts: list[ShortOut]
    candidates: list[CandidateOut]
    job_id: uuid.UUID | None


class RunEvent(BaseModel):
    type: Literal["run.updated"] = "run.updated"
    run: RunOut


class ShortPatch(BaseModel):
    hook: str | None = Field(default=None, max_length=120)
    title: str | None = Field(default=None, max_length=200)
    hashtags: list[str] | None = None
    keywords: list[str] | None = None
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, ge=0)


class AIStatusOut(BaseModel):
    provider: str
    model: str | None
    ok: bool
    detail: str
    models: list[str]


class PlatformOut(BaseModel):
    id: Platform
    name: str
    example: str


# ------------------------------------------------------------------ Phase 6: settings
class SettingField(BaseModel):
    key: str
    section: str
    kind: Literal["bool", "int", "float", "str", "choice", "list"]
    nullable: bool
    choices: list[Any] | None
    min: float | None
    max: float | None
    value: Any
    default: Any = Field(description="value from the environment / built-in default")
    overridden: bool


class SettingsOut(BaseModel):
    fields: list[SettingField]


class SettingsPatch(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    reset: list[str] = Field(default_factory=list, description="keys to return to default")


# ------------------------------------------------------------------ library & review
class ShortPage(BaseModel):
    items: list[ShortOut]
    next_cursor: uuid.UUID | None
    total: int


class ReviewRequest(BaseModel):
    action: Literal["approve", "reject", "reopen"]
    reason: str | None = Field(default=None, max_length=500)


class BulkReviewRequest(ReviewRequest):
    short_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class ShortsDelete(BaseModel):
    short_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class ShortsDeleted(BaseModel):
    deleted: list[uuid.UUID]


class BulkSkip(BaseModel):
    id: uuid.UUID
    reason: str


class BulkReviewOut(BaseModel):
    updated: list[uuid.UUID]
    skipped: list[BulkSkip]


class StatsOut(BaseModel):
    sources: dict[str, int]
    sources_ready: int
    shorts: dict[str, int]
    qc: dict[str, int]
    runs: int
    renders: int
    active_jobs: int


# ------------------------------------------------------------------ studio
class WordOut(BaseModel):
    key: str
    start: float
    end: float
    text: str
    override: str | None


class ContextSentence(BaseModel):
    start: float
    end: float
    text: str
    heat: float
    inside: bool


class ShortWords(BaseModel):
    start_s: float
    end_s: float
    words: list[WordOut]
    overrides: dict[str, str]
    sentences: list[ContextSentence]


class AIEditRequest(BaseModel):
    instruction: str = Field(min_length=2, max_length=2000)


class EditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    short_id: uuid.UUID
    kind: str
    instruction: str | None
    plan: dict[str, Any]
    status: str
    error: str | None
    base_version_id: uuid.UUID | None
    result_version_id: uuid.UUID | None
    created_at: datetime


class EditApplied(BaseModel):
    edit: EditOut
    short: ShortOut
    job_id: uuid.UUID | None


# ------------------------------------------------------------------ creators
class CreatorCreate(BaseModel):
    url: str = Field(
        min_length=2,
        max_length=500,
        examples=["https://www.youtube.com/@IShowSpeed", "https://www.twitch.tv/kaicenat"],
    )
    clip_policy: ClipPolicy = ClipPolicy.unknown


class CreatorPatch(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    enabled: bool | None = None
    clip_policy: ClipPolicy | None = None
    policy_note: str | None = Field(default=None, max_length=2000)
    auto_record: bool | None = Field(default=None, description="record when they go live")
    auto_shorts: bool | None = Field(default=None, description="Auto Shorts in that recording")
    auto_template: TemplateChoice | None = None


class LiveOut(BaseModel):
    live: bool
    url: str | None = None
    title: str | None = None
    viewers: int | None = None
    error: str | None = None
    checked_at: datetime


class CreatorOut(BaseModel):
    id: uuid.UUID
    platform: Platform
    handle: str
    url: str
    display_name: str | None
    avatar_url: str | None
    enabled: bool
    clip_policy: ClipPolicy
    policy_note: str | None
    live: LiveOut | None = Field(default=None, description="last live check (None = not yet)")
    auto_record: bool = Field(default=False, description="start recording when they go live")
    auto_shorts: bool = False
    auto_template: str = "auto"
    created_at: datetime


class ChannelVideoOut(BaseModel):
    url: str
    title: str
    duration_s: float | None
    views: int | None
    thumbnail: str | None
    live: bool
    source_id: uuid.UUID | None = Field(default=None, description="already added as this source")


# ------------------------------------------------------------------ live
class LiveStart(BaseModel):
    url: str | None = Field(default=None, max_length=2000, description="live video or channel link")
    creator_id: uuid.UUID | None = None
    buffer_min: int | None = Field(
        default=None, ge=1, le=120, description="minutes kept on disk (default 15)"
    )
    auto_shorts: bool = Field(default=False, description="make a Short of every chat spike")
    template: TemplateChoice = "auto"


class LivePatch(BaseModel):
    auto_shorts: bool | None = None
    template: TemplateChoice | None = None


class LiveClipRequest(BaseModel):
    before_s: float = Field(default=30.0, ge=5, le=600)
    after_s: float = Field(default=0.0, ge=0, le=120)


class LiveChatOut(BaseModel):
    state: str = Field(description="connecting | reading | reconnecting | unavailable | stopped")
    error: str | None
    messages: int
    rate: float = Field(description="messages per minute over the last 30 s")
    baseline: float | None = Field(description="usual messages per minute (None while warming up)")
    history: list[float] = Field(description="messages per minute every 10 s, oldest first")
    threshold: list[float | None] = Field(
        default_factory=list,
        description="per history point: the rate a spike needed then (None while warming up)",
    )
    history_end: datetime | None = Field(default=None, description="end of the last point")


class ChatLineOut(BaseModel):
    text: str
    count: int


class ChatSpikeOut(BaseModel):
    id: uuid.UUID
    t: datetime
    rate: float
    baseline: float | None
    ratio: float
    top_lines: list[ChatLineOut] = Field(description="most repeated lines in the spike")
    source_id: uuid.UUID | None
    source_status: str | None = Field(default=None, description="the clip's analysis status")
    auto: bool = Field(default=False, description="clipped by Auto Shorts")
    run_id: uuid.UUID | None = Field(default=None, description="the run making its Short")


class LiveSessionOut(BaseModel):
    id: uuid.UUID
    creator_id: uuid.UUID | None
    creator_name: str | None
    url: str
    platform: Platform
    status: LiveStatus
    title: str | None
    error: str | None
    started_at: datetime | None
    ended_at: datetime | None
    buffer_s: int
    running: bool
    state: str | None
    buffered_s: float
    buffer_end: datetime | None
    buffer_bytes: int
    chat: LiveChatOut | None = Field(default=None, description="None when not reading chat")
    spikes: int = 0
    auto_shorts: bool = False
    template: TemplateChoice = "auto"
    auto_started: bool = Field(default=False, description="started because the creator went live")
    created_at: datetime


class LiveClipOut(BaseModel):
    source_id: uuid.UUID
    title: str | None
