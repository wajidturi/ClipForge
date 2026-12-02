"""Phase 9a: the posting schedule (plan, move, cancel, auto-plan, CSV)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from clipforge.db.enums import (
    AssetKind,
    AssetOwner,
    Platform,
    ScheduleStatus,
    ShortStatus,
    SourceStatus,
    VersionOrigin,
    VersionStatus,
)
from clipforge.db.models import MediaAsset, ScheduleEntry, Short, ShortVersion, Source
from clipforge.db.session import get_sessionmaker
from clipforge.services import schedule as sched

from .test_render_flow import client

__all__ = ["client"]

KHI = "Asia/Karachi"  # UTC+5, no daylight saving


def seed(n: int = 1, status: ShortStatus = ShortStatus.approved) -> list[str]:
    """Rendered Shorts (no real video needed) in `status`, best score first."""
    ids = []
    with get_sessionmaker()() as s:
        src = Source(
            platform=Platform.file,
            external_id=uuid.uuid4().hex,
            url="file:x.mp4",
            title="clip",
            status=SourceStatus.ready,
        )
        s.add(src)
        s.flush()
        for i in range(n):
            sh = Short(
                source_id=src.id,
                hook=f"HOOK {i}",
                title=f"Title {i}",
                hashtags=["gaming", "#shorts"],
                score=10 - i,
                status=status,
            )
            s.add(sh)
            s.flush()
            v = ShortVersion(
                short_id=sh.id,
                version_no=1,
                origin=VersionOrigin.render,
                status=VersionStatus.ready,
            )
            s.add(v)
            s.flush()
            s.add(
                MediaAsset(
                    owner_type=AssetOwner.short_version,
                    owner_id=v.id,
                    kind=AssetKind.mp4,
                    path=f"renders/{sh.id}/v1.mp4",
                )
            )
            sh.active_version_id = v.id
            ids.append(str(sh.id))
        s.commit()
    return ids


def status_of(short_id: str) -> ShortStatus:
    with get_sessionmaker()() as s:
        sh = s.get(Short, uuid.UUID(short_id))
        assert sh is not None
        return sh.status


def soon(hours: float = 24) -> str:
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(microsecond=0).isoformat()


def week(c: TestClient) -> dict:
    now = datetime.now(UTC)
    r = c.get(
        "/api/v1/schedule",
        params={
            "start": (now - timedelta(days=1)).isoformat(),
            "end": (now + timedelta(days=30)).isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_day_slots_are_spread_in_the_users_timezone() -> None:
    p = sched.AutoPlan(start=date(2026, 12, 7), per_day=3, first=time(12), last=time(20), tz=KHI)
    slots = sched.day_slots(date(2026, 12, 7), p)
    assert [s.strftime("%H:%M") for s in slots] == ["07:00", "11:00", "15:00"]  # UTC
    one = sched.AutoPlan(start=date(2026, 12, 7), per_day=1, first=time(9, 30), tz=KHI)
    assert sched.day_slots(date(2026, 12, 7), one)[0] == datetime(2026, 12, 7, 4, 30, tzinfo=UTC)
    with pytest.raises(sched.ScheduleError):
        sched.zone("Mars/Base")


def test_auto_plan_skips_the_past_busy_times_and_off_days(client: TestClient) -> None:
    ids = [uuid.UUID(i) for i in seed(4)]
    # Monday 7 Dec 2026, 13:00 in Karachi: the 12:00 slot has passed
    now = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
    with get_sessionmaker()() as s:
        # someone already posts at 16:10 Karachi on Monday
        busy = s.get(Short, ids[3])
        assert busy is not None
        s.add(
            ScheduleEntry(
                short_id=busy.id,
                short_version_id=busy.active_version_id,
                platform=Platform.youtube,
                scheduled_at_utc=datetime(2026, 12, 7, 11, 10, tzinfo=UTC),
                timezone=KHI,
            )
        )
        s.commit()
        p = sched.AutoPlan(
            start=date(2026, 12, 7),
            per_day=3,
            first=time(12),
            last=time(20),
            tz=KHI,
            weekdays=(0, 2),  # Mondays and Wednesdays
        )
        got = sched.auto_plan(s, ids[:3], p, now=now)
    assert [sid for sid, _ in got] == ids[:3]
    assert [a.astimezone(sched.zone(KHI)).strftime("%a %H:%M") for _, a in got] == [
        "Mon 20:00",  # 12:00 has passed, 16:00 is 10 min from the busy post
        "Wed 12:00",
        "Wed 16:00",
    ]
    with pytest.raises(sched.ScheduleError):
        sched.auto_plan(
            get_sessionmaker()(), ids, sched.AutoPlan(start=date(2026, 12, 7), per_day=0)
        )


def test_schedule_move_cancel_and_review(client: TestClient) -> None:
    a, b = seed(2)
    (picked,) = seed(1, ShortStatus.review)
    view = week(client)
    assert [s["id"] for s in view["unscheduled"]] == [a, b]

    r = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(), "timezone": KHI})
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["status"] == "planned" and e["platform"] == "youtube"
    assert e["caption_text"] == "Title 0\n\n#gaming #shorts"
    assert e["short"]["status"] == "scheduled"
    assert status_of(a) == ShortStatus.scheduled

    # refused: twice on one platform, not approved, in the past, no timezone, bad zone
    for body, why in [
        ({"short_id": a, "at": soon(30)}, "already scheduled"),
        ({"short_id": picked, "at": soon()}, "approve"),
        ({"short_id": b, "at": soon(-1)}, "future"),
        ({"short_id": b, "at": "2027-01-01T10:00:00"}, "timezone"),
        ({"short_id": b, "at": soon(), "timezone": "Nowhere/X"}, "timezone"),
    ]:
        r = client.post("/api/v1/schedule", json=body)
        assert r.status_code == 409 and why in r.json()["detail"], (body, r.text)
    # a second platform is fine
    r = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(2), "platform": "tiktok"})
    assert r.status_code == 201
    tiktok = r.json()["id"]

    view = week(client)
    assert [x["short_id"] for x in view["entries"]] == [a, a]
    assert [s["id"] for s in view["unscheduled"]] == [b]

    later = soon(48)
    r = client.patch(f"/api/v1/schedule/{e['id']}", json={"at": later, "caption": "new"})
    assert r.status_code == 200
    assert r.json()["caption_text"] == "new"
    assert datetime.fromisoformat(r.json()["scheduled_at_utc"]) == datetime.fromisoformat(later)

    # cancelling one post keeps the Short scheduled; the last one returns it to approved
    assert client.post(f"/api/v1/schedule/{tiktok}/cancel").json()["status"] == "cancelled"
    assert status_of(a) == ShortStatus.scheduled
    assert client.post(f"/api/v1/schedule/{tiktok}/cancel").status_code == 409
    assert client.post(f"/api/v1/schedule/{e['id']}/cancel").status_code == 200
    assert status_of(a) == ShortStatus.approved

    # re-opening a scheduled Short takes it off the schedule
    e2 = client.post("/api/v1/schedule", json={"short_id": b, "at": soon()}).json()
    r = client.post(f"/api/v1/shorts/{b}/review", json={"action": "reopen"})
    assert r.status_code == 200, r.text
    assert status_of(b) == ShortStatus.review
    with get_sessionmaker()() as s:
        row = s.get(ScheduleEntry, uuid.UUID(e2["id"]))
        assert row is not None and row.status == ScheduleStatus.cancelled
    assert week(client)["entries"] == []


def test_a_rerendered_short_is_scheduled_again_once_approved(client: TestClient) -> None:
    (a,) = seed(1)
    client.post("/api/v1/schedule", json={"short_id": a, "at": soon()})
    with get_sessionmaker()() as s:  # what a finished re-render leaves behind
        sh = s.get(Short, uuid.UUID(a))
        assert sh is not None
        sh.status = ShortStatus.review
        s.commit()
    assert week(client)["entries"][0]["short"]["status"] == "review"
    client.post(f"/api/v1/shorts/{a}/review", json={"action": "approve"})
    assert status_of(a) == ShortStatus.scheduled


def test_auto_plan_previews_then_creates(client: TestClient) -> None:
    ids = seed(3)
    tomorrow = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
    body = {"start": tomorrow, "per_day": 2, "first": "10:00", "last": "18:00", "timezone": "UTC"}
    r = client.post("/api/v1/schedule/auto-plan", json=body)
    assert r.status_code == 200, r.text
    slots = r.json()["slots"]
    assert [s["short_id"] for s in slots] == ids  # best first
    assert [s["at"][11:16] for s in slots] == ["10:00", "18:00", "10:00"]
    assert r.json()["created"] == [] and week(client)["entries"] == []

    r = client.post("/api/v1/schedule/auto-plan", json={**body, "dry_run": False})
    assert len(r.json()["created"]) == 3
    assert all(status_of(i) == ShortStatus.scheduled for i in ids)
    # nothing left to plan
    assert client.post("/api/v1/schedule/auto-plan", json=body).json()["slots"] == []


def test_csv_export(client: TestClient) -> None:
    (a,) = seed(1)
    at = (datetime.now(UTC) + timedelta(days=2)).replace(hour=15, minute=0, second=0, microsecond=0)
    client.post(
        "/api/v1/schedule",
        json={"short_id": a, "at": at.isoformat(), "timezone": KHI, "caption": 'a, "b"\nc'},
    )
    now = datetime.now(UTC)
    r = client.get(
        "/api/v1/schedule.csv",
        params={"start": now.isoformat(), "end": (now + timedelta(days=7)).isoformat()},
    )
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")  # BOM: Excel opens it as UTF-8
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert len(rows) == 1
    row = rows[0]
    assert row["local_time"].endswith("20:00") and row["timezone"] == KHI
    assert row["utc_time"].endswith("T15:00:00Z")
    assert row["caption"] == 'a, "b"\nc' and row["title"] == "Title 0"
    assert row["video"].replace("\\", "/").endswith(f"renders/{a}/v1.mp4")
    bad = client.get(
        "/api/v1/schedule.csv", params={"start": now.isoformat(), "end": now.isoformat()}
    )
    assert bad.status_code == 422
