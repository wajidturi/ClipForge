"""Phase 9d: insights (numbers per post, learned rules, diagnosis)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from clipforge.ai.base import Usage
from clipforge.api import routes_insights
from clipforge.core import secrets
from clipforge.db.enums import ShortStatus
from clipforge.db.models import LearnedRule, PostMetric, Short
from clipforge.db.session import get_sessionmaker
from clipforge.services import insights as ins
from clipforge.services import youtube as yt

from .test_publish import FakeGoogle, connect
from .test_render_flow import client, run_jobs
from .test_schedule import seed

__all__ = ["client"]


class StatsGoogle(FakeGoogle):
    """Adds video counts, channel counts and YouTube Analytics."""

    def __init__(self) -> None:
        super().__init__()
        self.views: dict[str, int] = {}
        self.analytics_calls = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(f"{yt.API}/videos"):
            ids = req.url.params["id"].split(",")
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": i,
                            "statistics": {
                                "viewCount": str(self.views[i]),
                                "likeCount": str(self.views[i] // 20),
                                "commentCount": "3",
                            },
                            "snippet": {"publishedAt": "2026-11-20T10:00:00Z"},
                        }
                        for i in ids
                        if i in self.views
                    ]
                },
            )
        if url.startswith(f"{yt.API}/channels") and req.url.params.get("part") == "statistics":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "statistics": {
                                "subscriberCount": "1200",
                                "viewCount": "99000",
                                "videoCount": "40",
                            }
                        }
                    ]
                },
            )
        if url.startswith(yt.ANALYTICS_URL):
            self.analytics_calls += 1
            assert req.url.params["ids"] == "channel==MINE"
            ids = req.url.params["filters"].removeprefix("video==").split(",")
            names = ["video", *yt.ANALYTICS_METRICS]
            return httpx.Response(
                200,
                json={
                    "columnHeaders": [{"name": n} for n in names],
                    "rows": [[i, self.views[i], 21, 70.5, 4, 2] for i in ids if i in self.views],
                },
            )
        return super().__call__(req)


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[StatsGoogle]:
    fake = StatsGoogle()
    monkeypatch.setattr(yt, "TRANSPORT", httpx.MockTransport(fake))
    secrets.clear_cache()
    yield fake
    secrets.clear_cache()


class FakeAI:
    name = "fake"
    model = "fake-1"

    def __init__(self) -> None:
        self.facts: str = ""

    def complete_json(self, system: str, user: str, schema: Any, *, timeout: float) -> Any:
        self.facts = user
        return schema(summary="It took off.", ideas=["Do more", "Start faster"]), Usage(
            "fake", "fake-1"
        )

    def health(self) -> tuple[bool, str]:
        return True, "ok"


def days_ago(n: float) -> str:
    return (datetime.now(UTC) - timedelta(days=n)).isoformat()


def test_links_and_features() -> None:
    v = "abcdefghijk"
    for url in (
        f"https://youtube.com/shorts/{v}",
        f"https://www.youtube.com/watch?feature=x&v={v}",
        f"https://youtu.be/{v}?si=1",
        v,
    ):
        assert yt.video_id(url) == v
    assert yt.video_id("https://example.com/video") is None
    assert ins.length_bucket(20) == "under 30 s"
    assert ins.length_bucket(45) == "30-60 s"
    assert ins.length_bucket(75) == "over 60 s"
    assert ins.hook_style("Did he really?") == "question"
    assert ins.hook_style("3 cops vs 1 car") == "number"
    assert ins.hook_style("NO WAY BRO") == "all caps"
    assert ins.hook_style("He steals the car") == "statement"
    assert ins.hour_bucket(9) == "morning" and ins.hour_bucket(23) == "night"


def test_link_refresh_and_overview(client: TestClient, google: StatsGoogle) -> None:
    c = client
    connect(c)
    assert c.get("/api/v1/integrations/youtube").json()["analytics"] is True
    a, b, d = seed(3)
    google.views = {"aaaaaaaaaaa": 5000, "bbbbbbbbbbb": 800}

    def link(short_id: str, url: str, **extra: Any) -> httpx.Response:
        body = {"short_id": short_id, "url": url, "posted_at": days_ago(5), **extra}
        return c.post("/api/v1/insights/posts", json=body)

    assert link(a, "https://youtube.com/shorts/aaaaaaaaaaa").status_code == 201
    assert link(b, "https://youtu.be/bbbbbbbbbbb").status_code == 201
    assert link(d, "https://youtube.com/shorts/ccccccccccc").status_code == 201  # private
    assert link(a, "https://youtube.com/shorts/aaaaaaaaaaa").status_code == 422  # twice
    assert link(a, "https://example.com/x").status_code == 422  # not YouTube
    r = link(b, "https://www.tiktok.com/@me/video/1", platform="tiktok")
    assert r.status_code == 201
    with get_sessionmaker()() as s:  # a posted Short counts as published
        sh = s.get(Short, uuid.UUID(a))
        assert sh is not None and sh.status == ShortStatus.published

    run_jobs()  # the refresh queued by linking
    out = c.get("/api/v1/insights").json()
    assert out["connected"] and out["analytics"]
    assert out["channel_stats"] == {"subscribers": 1200, "views": 99000, "videos": 40}
    assert out["refreshed_at"] is not None and out["refresh_job_id"] is None
    assert any("private, deleted" in w for w in out["warnings"])
    by_url = {p["url"]: p for p in out["posts"]}
    first = by_url["https://youtube.com/shorts/aaaaaaaaaaa"]
    assert first["views"] == 5000 and first["likes"] == 250 and first["comments"] == 3
    assert first["avg_view_pct"] == 70.5 and first["avg_view_s"] == 21
    assert first["subscribers"] == 2 and first["numbers_by"] == "youtube"
    assert 900 < first["views_per_day"] < 1100
    assert by_url["https://www.tiktok.com/@me/video/1"]["views"] is None
    assert out["totals"]["posts"] == 4 and out["totals"]["views"] == 5800

    # the same day again: numbers are updated, not added
    google.views["aaaaaaaaaaa"] = 6000
    assert c.post("/api/v1/insights/refresh").status_code == 201
    run_jobs()
    with get_sessionmaker()() as s:
        rows = s.scalars(select(PostMetric)).all()
        assert len(rows) == 2 and max(m.views or 0 for m in rows) == 6000

    # typed-in numbers for TikTok
    tiktok = by_url["https://www.tiktok.com/@me/video/1"]["entry_id"]
    r = c.put(f"/api/v1/insights/posts/{tiktok}/numbers", json={"views": 1500, "likes": 90})
    assert r.status_code == 200
    got = {p["entry_id"]: p for p in r.json()["posts"]}[tiktok]
    assert got["views"] == 1500 and got["numbers_by"] == "manual"

    # unlinking forgets the numbers
    r = c.delete(f"/api/v1/insights/posts/{tiktok}")
    assert r.status_code == 200 and len(r.json()["posts"]) == 3


def test_refresh_needs_a_connection(client: TestClient) -> None:
    assert client.post("/api/v1/insights/refresh").status_code == 409
    out = client.get("/api/v1/insights").json()
    assert out["connected"] is False and out["posts"] == []


def test_rules_are_suggested_then_nudge_new_picks(client: TestClient) -> None:
    c = client
    ids = seed(7)
    hooks = ["Did he get away?", "Who did this?", "Can he escape?"] + ["He drives off"] * 4
    with get_sessionmaker()() as s:
        for sid, hook in zip(ids, hooks, strict=True):
            sh = s.get(Short, uuid.UUID(sid))
            assert sh is not None
            sh.hook = hook
        s.commit()
    entries = []
    for i, sid in enumerate(ids):
        body = {
            "short_id": sid,
            "url": f"https://www.tiktok.com/@me/video/{i}",
            "platform": "tiktok",
            "posted_at": days_ago(5),
        }
        entries.append(c.post("/api/v1/insights/posts", json=body).json())
    out = entries[-1]
    by_short = {p["short_id"]: p["entry_id"] for p in out["posts"]}
    assert out["learning"]["posts_usable"] == 0  # no numbers yet
    for i, sid in enumerate(ids):
        views = 10000 if i < 3 else 1000
        r = c.put(f"/api/v1/insights/posts/{by_short[sid]}/numbers", json={"views": views})
        assert r.status_code == 200
    out = r.json()
    assert out["learning"]["posts_usable"] == 7
    rules = {(x["feature"], x["value"]): x for x in out["rules"]}
    q = rules[("hook", "question")]
    assert q["status"] == "suggested" and q["ranking"] is True and q["effect"] == 10
    assert "question hook get 900% more views" in q["text"]
    assert ("hook", "statement") not in rules  # as usual: no rule

    # suggested rules change nothing until turned on
    with get_sessionmaker()() as s:
        assert ins.rank_factor(s, length_s=40, hook="Why?", creator=None) == (1.0, [])
    r = c.put(f"/api/v1/insights/rules/{q['id']}", json={"status": "on"})
    assert r.status_code == 200
    with get_sessionmaker()() as s:
        factor, why = ins.rank_factor(s, length_s=40, hook="Why?", creator=None)
        assert factor == pytest.approx(1.2) and why and why[0].startswith("+20%")
        assert ins.rank_factor(s, length_s=40, hook="He runs", creator=None)[0] == 1.0
        tip = LearnedRule(feature="time", value="evening", effect=1.5, posts=3, evidence={})
        s.add(tip)
        s.commit()
        tip_id = tip.id
    assert c.put(f"/api/v1/insights/rules/{tip_id}", json={"status": "on"}).status_code == 422
    r = c.put(f"/api/v1/insights/rules/{tip_id}", json={"status": "dismissed"})
    assert all(x["id"] != str(tip_id) for x in r.json()["rules"])


def test_diagnosis(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    c = client
    ai = FakeAI()
    monkeypatch.setattr(routes_insights, "make_provider", lambda _s: ai)
    ids = seed(3)
    out: dict[str, Any] = {}
    for i, sid in enumerate(ids):
        body = {
            "short_id": sid,
            "url": f"https://www.tiktok.com/@me/video/{i}",
            "platform": "tiktok",
            "posted_at": days_ago(4),
        }
        out = c.post("/api/v1/insights/posts", json=body).json()
    by_short = {p["short_id"]: p["entry_id"] for p in out["posts"]}
    star = by_short[ids[0]]
    assert c.post(f"/api/v1/insights/posts/{star}/diagnose").status_code == 422  # no numbers
    for sid, views in zip(ids, (9000, 1000, 1200), strict=True):
        c.put(
            f"/api/v1/insights/posts/{by_short[sid]}/numbers",
            json={"views": views, "likes": views // 10, "avg_view_pct": 95 if views > 5000 else 60},
        )
    r = c.post(f"/api/v1/insights/posts/{star}/diagnose")
    assert r.status_code == 200, r.text
    d = r.json()
    assert any("8.2x the channel's usual views" in f for f in d["findings"])
    assert any("watched 95%" in f for f in d["findings"])
    assert d["ai"] == {"summary": "It took off.", "ideas": ["Do more", "Start faster"]}
    assert "9000" in ai.facts
    post = {p["entry_id"]: p for p in c.get("/api/v1/insights").json()["posts"]}[star]
    assert post["diagnosis"]["ai"]["summary"] == "It took off."

    monkeypatch.setattr(routes_insights, "make_provider", lambda _s: None)  # AI off
    d = c.post(f"/api/v1/insights/posts/{star}/diagnose").json()
    assert d["ai"] is None and d["findings"]


def test_a_rule_that_is_on_nudges_a_real_run(client: TestClient) -> None:
    from .test_runs_flow import seed_source, start

    with get_sessionmaker()() as s:  # free runs write all-caps hooks
        s.add(LearnedRule(feature="hook", value="all caps", effect=1.5, posts=4, evidence={}))
        s.commit()
    plain = start(client, [seed_source()], n=1, pick_mode="free")["shorts"][0]
    assert "Learned" not in (plain["ai_reason"] or "")  # suggested: no effect
    with get_sessionmaker()() as s:
        rule = s.scalars(select(LearnedRule)).one()
        rule.status = "on"
        s.commit()
    nudged = start(client, [seed_source(title="Other")], n=1, pick_mode="free")["shorts"][0]
    assert "Learned: +20%" in nudged["ai_reason"]
    assert nudged["score"] == pytest.approx(plain["score"] * 1.2, abs=0.2)
