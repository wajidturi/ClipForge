"""Phase 9c: autopilot (schedule, which videos it takes, one full round)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from clipforge.db.enums import ClipPolicy, JobStatus, Platform, RunTrigger, SourceStatus
from clipforge.db.models import AutopilotConfig, Creator, Job, Run, Source
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.ingest.channels import ChannelVideo
from clipforge.services import autopilot as ap
from clipforge.services import creators as creators_svc

from .test_render_flow import client

__all__ = ["client"]

KHI = "Asia/Karachi"  # UTC+5, no daylight saving
MON = datetime(2026, 11, 30, tzinfo=UTC)  # a Monday


def vid(n: str, live: bool = False) -> ChannelVideo:
    return ChannelVideo(
        url=f"https://www.youtube.com/watch?v={n:0>11}",
        title=f"video {n}",
        duration_s=3600,
        views=None,
        thumbnail=None,
        live=live,
    )


@pytest.fixture
def channels(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[ChannelVideo]]:
    """Each creator's listed videos by handle; a list holding None makes it fail."""
    lists: dict[str, list[ChannelVideo]] = {}

    def fake(db: Any, c: Creator, kind: str, refresh: bool = False) -> list[Any]:
        items = lists.get(c.handle, [])
        if items and items[0] is None:
            raise RuntimeError("channel not found")
        have = {s.url for s in db.scalars(select(Source)).all()}
        return [(v, uuid.uuid4() if v.url in have else None) for v in items]

    monkeypatch.setattr(creators_svc, "videos", fake)
    return lists


def creator(handle: str, policy: ClipPolicy = ClipPolicy.allowed) -> None:
    with get_sessionmaker()() as s:
        s.add(
            Creator(
                platform=Platform.youtube, handle=handle, display_name=handle, clip_policy=policy
            )
        )
        s.commit()


class Ctx:
    def progress(self, pct: float | None, step: str | None = None) -> None:
        pass

    def check_cancelled(self) -> None:
        pass


def test_next_runs_follow_the_days_and_the_local_time() -> None:
    # Mon & Wed at 09:00 Karachi = 04:00 UTC
    assert ap.next_runs([0, 2], "09:00", KHI, MON + timedelta(hours=3)) == [
        MON + timedelta(hours=4)
    ]
    after = MON + timedelta(hours=5)
    assert ap.next_runs([0, 2], "09:00", KHI, after, 3) == [
        MON + timedelta(days=2, hours=4),
        MON + timedelta(days=7, hours=4),
        MON + timedelta(days=9, hours=4),
    ]
    assert ap.next_runs([], "09:00", KHI, after) == []


def test_settings_are_checked_and_set_the_next_run(client: TestClient) -> None:
    c = client
    got = c.get("/api/v1/autopilot").json()
    assert got["enabled"] is False and got["phase"] is None and got["next_run_at"] is None

    body: dict[str, Any] = {"enabled": True, "days": [], "time_local": "09:00", "timezone": KHI}
    assert c.put("/api/v1/autopilot", json=body).status_code == 422  # no day
    body["days"] = [6, 0, 0]
    body["timezone"] = "Mars/Base"
    assert c.put("/api/v1/autopilot", json=body).status_code == 422
    body["timezone"] = KHI
    body["params"] = {"n": 50}
    assert c.put("/api/v1/autopilot", json=body).status_code == 422  # too many Shorts
    body["params"] = {"n": 4, "pick_mode": "deep", "kind": "videos"}
    r = c.put("/api/v1/autopilot", json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["days"] == [0, 6]
    assert out["params"]["n"] == 4 and out["params"]["per_creator"] == 1
    nxt = datetime.fromisoformat(out["next_run_at"])
    assert nxt > datetime.now(UTC)
    assert nxt.astimezone(ap.zone(KHI)).strftime("%H:%M") == "09:00"
    assert nxt.astimezone(ap.zone(KHI)).weekday() in (0, 6)

    body["enabled"] = False
    assert c.put("/api/v1/autopilot", json=body).json()["next_run_at"] is None


def test_preview_takes_new_videos_from_creators_who_allow_it(
    client: TestClient, channels: dict[str, list[Any]]
) -> None:
    creator("alpha")
    creator("beta")
    creator("gamma", ClipPolicy.ask)  # skipped: not allowed
    creator("delta")
    channels["alpha"] = [vid("a1", live=True), vid("a2"), vid("a3")]
    channels["beta"] = [vid("b1"), vid("b2")]
    channels["gamma"] = [vid("g1")]
    channels["delta"] = [None]
    with get_sessionmaker()() as s:  # b1 is already a source
        s.add(
            Source(
                platform=Platform.youtube,
                external_id="b1",
                url=vid("b1").url,
                status=SourceStatus.ready,
            )
        )
        s.commit()
    body = {"enabled": False, "days": [0], "time_local": "09:00", "timezone": KHI}
    body["params"] = {"per_creator": 2, "max_videos": 3}  # type: ignore[assignment]
    assert client.put("/api/v1/autopilot", json=body).status_code == 200

    r = client.post("/api/v1/autopilot/preview")
    assert r.status_code == 200, r.text
    p = r.json()
    # newest first per creator, in turns: alpha's a2, beta's b2, then alpha's a3
    assert [v["title"] for v in p["videos"]] == ["video a2", "video b2", "video a3"]
    assert p["creators"] == {"allowed": 3, "other": 1}
    assert len(p["problems"]) == 1 and p["problems"][0].startswith("delta:")
    assert len(p["next_runs"]) == 5
    # the form before saving: its own days, time and limits
    body["days"] = [2]
    body["time_local"] = "18:30"
    body["params"] = {"per_creator": 1, "max_videos": 3}  # type: ignore[assignment]
    p2 = client.post("/api/v1/autopilot/preview", json=body).json()
    assert [v["title"] for v in p2["videos"]] == ["video a2", "video b2"]
    local = [datetime.fromisoformat(x).astimezone(ap.zone(KHI)) for x in p2["next_runs"]]
    assert all(w.weekday() == 2 and w.strftime("%H:%M") == "18:30" for w in local)
    with get_sessionmaker()() as s:  # nothing was added
        assert len(s.scalars(select(Source)).all()) == 1


def test_a_round_adds_videos_waits_for_analysis_then_makes_a_run(
    client: TestClient, channels: dict[str, list[Any]]
) -> None:
    creator("alpha")
    channels["alpha"] = [vid("a1"), vid("a2")]
    body = {"enabled": True, "days": [0, 1, 2, 3, 4, 5, 6], "time_local": "09:00"}
    body |= {"timezone": KHI, "params": {"per_creator": 2, "n": 3}}  # type: ignore[dict-item]
    assert client.put("/api/v1/autopilot", json=body).status_code == 200

    db = get_sessionmaker()()
    cfg = ap.config(db)
    due = ap._utc(cfg.next_run_at)
    assert due is not None
    now = due + timedelta(seconds=30)
    assert ap.tick(db, due - timedelta(minutes=1)) is None  # not yet
    assert ap.tick(db, now) == "started"
    db.expire_all()
    cfg = ap.config(db)
    assert cfg.state["phase"] == "finding"
    assert ap._utc(cfg.next_run_at) == due + timedelta(days=1)  # claimed: never twice
    assert client.post("/api/v1/autopilot/run").status_code == 409  # busy
    assert ap.tick(db, now) == "finding"  # the job is still queued

    found = ap.discover(Ctx(), db, now)  # type: ignore[arg-type]
    assert found["videos"] == 2
    db.expire_all()
    cfg = ap.config(db)
    assert cfg.state["phase"] == "waiting"
    srcs = db.scalars(select(Source)).all()
    assert len(srcs) == 2 and all(s.status == SourceStatus.new for s in srcs)
    assert client.get("/api/v1/autopilot").json()["waiting_for"] == 2

    assert ap.tick(db, now) == "waiting"  # still downloading
    srcs[0].status = SourceStatus.ready
    srcs[1].status = SourceStatus.failed
    db.commit()
    ap.tick(db, now + timedelta(minutes=1))
    db.expire_all()
    run = db.scalars(select(Run)).one()
    assert run.trigger == RunTrigger.autopilot
    assert run.params["source_ids"] == [str(srcs[0].id)]
    assert run.params["n"] == 3 and run.params["render"] == {}
    got = client.get("/api/v1/autopilot").json()
    assert got["phase"] is None and got["last_run_id"] == str(run.id)
    assert got["last"]["outcome"] == "run"
    assert "1 could not be analysed" in got["last"]["message"]

    # the next round finds nothing new
    assert ap.tick(db, now + timedelta(days=1)) == "started"
    ap.discover(Ctx(), db, now + timedelta(days=1))  # type: ignore[arg-type]
    last = client.get("/api/v1/autopilot").json()
    assert last["phase"] is None and last["last"]["outcome"] == "nothing"
    db.close()


def test_run_now_and_a_failed_find(client: TestClient, channels: dict[str, list[Any]]) -> None:
    r = client.post("/api/v1/autopilot/run")
    assert r.status_code == 201, r.text
    with get_sessionmaker()() as s:
        job = s.get(Job, uuid.UUID(r.json()["id"]))
        assert job is not None and job.type == ap.JOB
        job.status = JobStatus.failed
        job.error = "network down"
        s.commit()
        assert ap.tick(s, datetime.now(UTC)) == "failed"
        cfg = s.scalars(select(AutopilotConfig)).one()
        assert cfg.state["last"]["message"] == "network down"
        assert "phase" not in cfg.state
