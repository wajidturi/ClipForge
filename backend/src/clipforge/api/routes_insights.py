"""Insights (Phase 9d): numbers per post, diagnosis, learned rules."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from clipforge.ai.registry import make_provider
from clipforge.api.deps import DB
from clipforge.api.schemas import JobOut
from clipforge.db.enums import Platform
from clipforge.services import insights as ins
from clipforge.services import integrations as integ
from clipforge.services import settings_store

router = APIRouter(tags=["insights"])


class AIDiagnosisOut(BaseModel):
    summary: str
    ideas: list[str]


class DiagnosisOut(BaseModel):
    at: datetime
    findings: list[str]
    rules: list[str] = []
    ai: AIDiagnosisOut | None = None
    ai_error: str | None = None


class PostOut(BaseModel):
    entry_id: str
    short_id: str
    title: str
    format: str
    platform: str
    url: str | None
    posted_at: datetime
    length_s: float
    views: int | None
    likes: int | None
    comments: int | None
    avg_view_pct: float | None
    avg_view_s: float | None
    subscribers: int | None
    views_per_day: float | None
    numbers_at: datetime | None
    numbers_by: str | None  # youtube / manual
    diagnosis: DiagnosisOut | None


class RuleOut(BaseModel):
    id: str
    feature: str
    value: str
    effect: float  # the group's typical views / the channel's
    posts: int
    status: str  # suggested / on / off
    ranking: bool  # can change the ranking of new picks (else a tip)
    text: str
    evidence: dict[str, Any]


class ChannelOut(BaseModel):
    id: str
    title: str
    handle: str = ""


class ChannelStats(BaseModel):
    subscribers: int | None = None
    views: int | None = None
    videos: int | None = None


class Totals(BaseModel):
    posts: int
    views: int
    likes: int
    median_views: float | None


class Learning(BaseModel):
    posts_needed: int
    posts_usable: int


class InsightsOut(BaseModel):
    connected: bool
    analytics: bool  # watch time allowed
    channel: ChannelOut | None
    channel_stats: ChannelStats
    refreshed_at: datetime | None
    warnings: list[str]
    refresh_job_id: str | None
    totals: Totals
    posts: list[PostOut]
    rules: list[RuleOut]
    learning: Learning


class LinkIn(BaseModel):
    short_id: uuid.UUID
    url: str = Field(min_length=8, max_length=1000)
    platform: Platform = Platform.youtube
    posted_at: datetime | None = None
    timezone: str = Field(default="UTC", max_length=64)


class NumbersIn(BaseModel):
    views: int | None = Field(default=None, ge=0)
    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    avg_view_pct: float | None = Field(default=None, ge=0, le=100)


class RuleIn(BaseModel):
    status: Literal["suggested", "on", "off", "dismissed"]


def _now() -> datetime:
    return datetime.now(UTC)


def _bad(e: Exception, code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(code, str(e))


@router.get("/insights", response_model=InsightsOut)
def get_insights(db: DB) -> InsightsOut:
    return InsightsOut.model_validate(ins.overview(db, _now()))


@router.post("/insights/refresh", response_model=JobOut, status_code=status.HTTP_201_CREATED)
def refresh_insights(db: DB) -> JobOut:
    """Fetch the numbers now (also happens by itself every few hours)."""
    try:
        return JobOut.model_validate(ins.start_refresh(db))
    except ins.InsightsError as e:
        raise _bad(e, status.HTTP_409_CONFLICT) from None


@router.post("/insights/posts", response_model=InsightsOut, status_code=status.HTTP_201_CREATED)
def link_post(body: LinkIn, db: DB) -> InsightsOut:
    """A Short posted by hand: add its link so it gets numbers."""
    try:
        ins.link_post(
            db, body.short_id, body.url, body.platform, body.posted_at, body.timezone, _now()
        )
    except ins.InsightsError as e:
        raise _bad(e) from None
    if body.platform == Platform.youtube and integ.view(integ.youtube_row(db))["connected"]:
        ins.start_refresh(db)
    return InsightsOut.model_validate(ins.overview(db, _now()))


@router.delete("/insights/posts/{entry_id}", response_model=InsightsOut)
def unlink_post(entry_id: uuid.UUID, db: DB) -> InsightsOut:
    try:
        ins.unlink_post(db, entry_id)
    except ins.InsightsError as e:
        raise _bad(e, status.HTTP_404_NOT_FOUND) from None
    return InsightsOut.model_validate(ins.overview(db, _now()))


@router.put("/insights/posts/{entry_id}/numbers", response_model=InsightsOut)
def set_numbers(entry_id: uuid.UUID, body: NumbersIn, db: DB) -> InsightsOut:
    """Numbers typed in by hand (TikTok, Instagram, … or a correction)."""
    try:
        ins.set_numbers(db, entry_id, **body.model_dump(), now=_now())
    except ins.InsightsError as e:
        raise _bad(e, status.HTTP_404_NOT_FOUND) from None
    ins.learn(db, _now())
    return InsightsOut.model_validate(ins.overview(db, _now()))


@router.post("/insights/posts/{entry_id}/diagnose", response_model=DiagnosisOut)
def diagnose(entry_id: uuid.UUID, db: DB) -> DiagnosisOut:
    """Why it did well or not: findings from the numbers, plus the AI's view if set up."""
    provider = make_provider(settings_store.effective(db))
    try:
        return DiagnosisOut.model_validate(ins.diagnose(db, entry_id, provider, _now()))
    except ins.InsightsError as e:
        raise _bad(e) from None


@router.put("/insights/rules/{rule_id}", response_model=InsightsOut)
def set_rule(rule_id: uuid.UUID, body: RuleIn, db: DB) -> InsightsOut:
    """On: new picks that match get their score nudged. Dismissed: hidden."""
    try:
        ins.set_rule(db, rule_id, body.status)
    except ins.InsightsError as e:
        raise _bad(e) from None
    return InsightsOut.model_validate(ins.overview(db, _now()))
