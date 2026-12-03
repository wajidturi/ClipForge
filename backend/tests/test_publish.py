"""Phase 9b: secrets, the YouTube connection and sending a post (Google is faked)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from cutify.core import secrets
from cutify.core.config import get_settings
from cutify.db.enums import ScheduleStatus, ShortStatus
from cutify.db.models import Integration, ScheduleEntry, Short
from cutify.db.session import get_sessionmaker
from cutify.services import youtube as yt

from .test_render_flow import client, run_jobs
from .test_schedule import seed, soon, status_of

__all__ = ["client"]

CLIENT_ID = "123-abc.apps.googleusercontent.com"
VIDEO = b"\x00" * (yt.CHUNK + 1000)  # two chunks


class FakeGoogle:
    """Google's OAuth, channel and resumable-upload endpoints."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.metadata: dict[str, Any] | None = None
        self.received = 0
        self.refreshes = 0
        self.revoked: list[str] = []
        self.quota_exceeded = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        url = str(req.url)
        if url.startswith(yt.TOKEN_URL):
            form = parse_qs(req.content.decode())
            assert form["client_secret"] == ["s3cret"]
            if form["grant_type"] == ["authorization_code"]:
                assert form["code"] == ["the-code"] and form["code_verifier"][0]
                return httpx.Response(
                    200,
                    json={
                        "access_token": "at-1",
                        "refresh_token": "rt-1",
                        "expires_in": 3599,
                        "scope": " ".join(yt.SCOPES),
                    },
                )
            self.refreshes += 1
            return httpx.Response(
                200, json={"access_token": f"at-r{self.refreshes}", "expires_in": 3599}
            )
        if url.startswith(yt.REVOKE_URL):
            self.revoked.append(req.url.params["token"])
            return httpx.Response(200)
        if url.startswith(f"{yt.API}/channels"):
            return httpx.Response(
                200,
                json={
                    "items": [{"id": "UC1", "snippet": {"title": "Test Chan", "customUrl": "@t"}}]
                },
            )
        if url.startswith(yt.UPLOAD_URL):
            assert req.headers["authorization"].startswith("Bearer at-")
            if self.quota_exceeded:
                return httpx.Response(
                    403, json={"error": {"message": "q", "errors": [{"reason": "quotaExceeded"}]}}
                )
            self.metadata = json.loads(req.content)
            assert req.headers["x-upload-content-length"] == str(len(VIDEO))
            return httpx.Response(200, headers={"Location": "https://upload.test/session/1"})
        if url.startswith("https://upload.test/session/1"):
            start, end_total = req.headers["content-range"].removeprefix("bytes ").split("-")
            end, total = (int(x) for x in end_total.split("/"))
            assert int(start) == self.received and len(req.content) == end - int(start) + 1
            self.received = end + 1
            if self.received < total:
                return httpx.Response(308, headers={"Range": f"bytes=0-{end}"})
            return httpx.Response(
                200,
                json={
                    "id": "vid123",
                    "status": {
                        "privacyStatus": self.metadata["status"]["privacyStatus"],
                        "publishAt": self.metadata["status"].get("publishAt"),
                    },
                },
            )
        raise AssertionError(f"unexpected call {req.method} {url}")


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGoogle]:
    fake = FakeGoogle()
    monkeypatch.setattr(yt, "TRANSPORT", httpx.MockTransport(fake))
    secrets.clear_cache()
    yield fake
    secrets.clear_cache()


def connect(c: TestClient) -> None:
    r = c.put(
        "/api/v1/integrations/youtube/client",
        json={"client_id": CLIENT_ID, "client_secret": "s3cret"},
    )
    assert r.status_code == 200, r.text
    url = c.post("/api/v1/integrations/youtube/connect").json()["url"]
    q = parse_qs(urlparse(url).query)
    assert q["client_id"] == [CLIENT_ID] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == ["http://testserver/api/v1/integrations/youtube/callback"]
    assert q["access_type"] == ["offline"]
    r = c.get(
        "/api/v1/integrations/youtube/callback",
        params={"state": q["state"][0], "code": "the-code"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "youtube=connected" in r.headers["location"]


def with_video(short_id: str) -> Path:
    from cutify.db.models import MediaAsset

    with get_sessionmaker()() as s:
        sh = s.get(Short, uuid.UUID(short_id))
        assert sh is not None
        a = s.query(MediaAsset).filter(MediaAsset.owner_id == sh.active_version_id).one()
        p = get_settings().resolved_data_dir / a.path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(VIDEO)
    return p


def test_secrets_are_encrypted_with_a_key_file() -> None:
    secrets.clear_cache()
    blob = secrets.seal({"refresh_token": "rt-xyz"})
    assert b"rt-xyz" not in blob
    assert secrets.unseal(blob) == {"refresh_token": "rt-xyz"}
    key = get_settings().resolved_data_dir / secrets.KEY_FILE
    assert key.exists()
    key.write_bytes(b"0" * 43 + b"=")  # another key: old blobs can't be read
    secrets.clear_cache()
    with pytest.raises(secrets.SecretError):
        secrets.unseal(blob)
    secrets.clear_cache()


def test_connect_test_and_disconnect(client: TestClient, google: FakeGoogle) -> None:
    r = client.get("/api/v1/integrations/youtube")
    assert r.json()["connected"] is False and r.json()["client_id"] is None
    assert client.post("/api/v1/integrations/youtube/connect").status_code == 409
    bad = client.put(
        "/api/v1/integrations/youtube/client",
        json={"client_id": "nope-not-google", "client_secret": "x"},
    )
    assert bad.status_code == 409

    connect(client)
    yt_view = client.get("/api/v1/integrations/youtube").json()
    assert yt_view["connected"] and yt_view["status"] == "ok"
    assert yt_view["channel"] == {"id": "UC1", "title": "Test Chan", "handle": "@t"}
    with get_sessionmaker()() as s:
        row = s.query(Integration).one()
        assert b"rt-1" not in (row.secret_enc or b"") and b"s3cret" not in (row.secret_enc or b"")
        assert "s3cret" not in json.dumps(row.config)

    # a stale state is refused
    r = client.get(
        "/api/v1/integrations/youtube/callback",
        params={"state": "made-up", "code": "x"},
        follow_redirects=False,
    )
    assert "youtube_error" in r.headers["location"]
    r = client.get(
        "/api/v1/integrations/youtube/callback",
        params={"error": "access_denied"},
        follow_redirects=False,
    )
    assert "youtube_error=access_denied" in r.headers["location"]

    assert client.post("/api/v1/integrations/youtube/test").json()["status"] == "ok"
    # saving the same client without a secret keeps the connection
    r = client.put("/api/v1/integrations/youtube/client", json={"client_id": CLIENT_ID})
    assert r.json()["connected"] is True

    r = client.post("/api/v1/integrations/youtube/disconnect")
    assert r.json()["connected"] is False and google.revoked == ["rt-1"]


def test_video_metadata() -> None:
    now = datetime(2026, 12, 7, 10, tzinfo=UTC)
    m = yt.video_metadata(
        "Big <win>",
        "line\n#gaming",
        ["#gaming", "Gaming", "gta 6", "#shorts"],
        now + timedelta(hours=3),
        now,
    )
    assert m["snippet"]["title"] == "Big win"
    assert m["snippet"]["tags"] == ["gaming", "gta 6", "shorts"]
    assert m["snippet"]["categoryId"] == "20"
    assert m["status"] == {
        "selfDeclaredMadeForKids": False,
        "privacyStatus": "private",
        "publishAt": "2026-12-07T13:00:00.000Z",
    }
    # a time that has (almost) come: public right away
    late = yt.video_metadata("t", "", [], now + timedelta(minutes=1), now)
    assert late["status"]["privacyStatus"] == "public" and "publishAt" not in late["status"]


def test_send_needs_a_confirm_and_uploads(client: TestClient, google: FakeGoogle) -> None:
    (a,) = seed(1)
    e = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(24)}).json()

    p = client.get(f"/api/v1/schedule/{e['id']}/send").json()
    assert "connect your YouTube channel in Settings first" in p["problems"]
    assert "the Short has no rendered video" in p["problems"]
    assert (
        client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True}).status_code == 409
    )

    connect(client)
    with_video(a)
    p = client.get(f"/api/v1/schedule/{e['id']}/send").json()
    assert p["problems"] == []
    assert p["privacy"] == "private" and p["publish_at"]
    assert p["channel"]["title"] == "Test Chan" and p["video_bytes"] == len(VIDEO)
    assert p["title"] == "Title 0" and p["tags"] == ["gaming", "shorts"]
    assert google.metadata is None  # nothing has gone out

    # no confirm, nothing sent
    assert client.post(f"/api/v1/schedule/{e['id']}/send", json={}).status_code == 422
    r = client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True})
    assert r.status_code == 201, r.text
    assert r.json()["type"] == "schedule.publish"
    # while it is being sent, the post can't be moved or removed
    assert client.post(f"/api/v1/schedule/{e['id']}/cancel").status_code == 409
    assert (
        client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True}).status_code == 409
    )

    run_jobs()
    assert google.received == len(VIDEO)
    assert google.metadata is not None
    assert google.metadata["status"]["privacyStatus"] == "private"
    assert google.metadata["status"]["publishAt"].endswith("Z")
    with get_sessionmaker()() as s:
        row = s.get(ScheduleEntry, uuid.UUID(e["id"]))
        assert row is not None
        assert row.status == ScheduleStatus.sent and row.external_post_id == "vid123"
        assert row.external_url == "https://youtube.com/shorts/vid123"
    assert status_of(a) == ShortStatus.published
    entry = client.get(
        "/api/v1/schedule",
        params={
            "start": datetime.now(UTC).isoformat(),
            "end": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
    ).json()["entries"][0]
    assert entry["status"] == "sent" and entry["send_job_id"] == r.json()["id"]
    # a sent post is final
    assert (
        client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True}).status_code == 409
    )


def test_a_failed_send_can_be_sent_again(client: TestClient, google: FakeGoogle) -> None:
    (a,) = seed(1)
    connect(client)
    with_video(a)
    e = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(24)}).json()
    google.quota_exceeded = True
    client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True})
    run_jobs()
    with get_sessionmaker()() as s:
        row = s.get(ScheduleEntry, uuid.UUID(e["id"]))
        assert row is not None and row.status == ScheduleStatus.failed
        assert row.error and "quota" in row.error
    assert status_of(a) == ShortStatus.scheduled  # still meant to go out

    google.quota_exceeded = False
    assert (
        client.post(f"/api/v1/schedule/{e['id']}/send", json={"confirm": True}).status_code == 201
    )
    run_jobs()
    assert status_of(a) == ShortStatus.published


def test_only_youtube_is_sent_and_only_approved_shorts(
    client: TestClient, google: FakeGoogle
) -> None:
    (a,) = seed(1)
    connect(client)
    with_video(a)
    tt = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(), "platform": "tiktok"})
    p = client.get(f"/api/v1/schedule/{tt.json()['id']}/send").json()
    assert any("tiktok" in x for x in p["problems"])

    y = client.post("/api/v1/schedule", json={"short_id": a, "at": soon(5)}).json()
    with get_sessionmaker()() as s:  # a re-render put it back in review
        sh = s.get(Short, uuid.UUID(a))
        assert sh is not None
        sh.status = ShortStatus.review
        s.commit()
    p = client.get(f"/api/v1/schedule/{y['id']}/send").json()
    assert any("approve the Short again" in x for x in p["problems"])


def test_post_helper_download_and_mark_posted(client: TestClient) -> None:
    c = client
    (a,) = seed(1)
    with get_sessionmaker()() as s:
        sh = s.get(Short, uuid.UUID(a))
        assert sh is not None
        sh.title = "Typical Gamer: <Big> Escape!"
        s.commit()
    with_video(a)
    tt = c.post("/api/v1/schedule", json={"short_id": a, "at": soon(), "platform": "tiktok"})
    ig = c.post("/api/v1/schedule", json={"short_id": a, "at": soon(5), "platform": "instagram"})
    tid, iid = tt.json()["id"], ig.json()["id"]
    assert status_of(a) == ShortStatus.scheduled

    r = c.get(f"/api/v1/schedule/{tid}/video")
    assert r.status_code == 200 and r.content == VIDEO
    assert r.headers["content-type"] == "video/mp4"
    assert r.headers["content-disposition"].endswith("Typical%20Gamer%20Big%20Escape.mp4")

    bad = c.post(f"/api/v1/schedule/{tid}/posted", json={"url": "tiktok.com/x"})
    assert bad.status_code == 409
    url = "https://www.tiktok.com/@me/video/123"
    r = c.post(f"/api/v1/schedule/{tid}/posted", json={"url": url})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "sent" and r.json()["external_url"] == url
    assert status_of(a) == ShortStatus.scheduled  # Instagram is still open
    assert c.post(f"/api/v1/schedule/{tid}/posted", json={}).status_code == 409  # twice

    r = c.post(f"/api/v1/schedule/{iid}/posted", json={})  # no link is fine
    assert r.json()["status"] == "sent" and r.json()["external_url"] is None
    assert status_of(a) == ShortStatus.published
    posts = c.get("/api/v1/insights").json()["posts"]  # both show up in Insights
    assert {p["platform"] for p in posts} == {"tiktok", "instagram"}


def test_connecting_again_keeps_the_grant_and_test_recovers(
    client: TestClient, google: FakeGoogle
) -> None:
    connect(client)
    connect(client)  # "Connect again" for the same account
    assert google.revoked == []  # revoking the old token would end the new grant too

    real = google.__call__
    turned_down: list[str] = []

    def picky(req: httpx.Request) -> httpx.Response:
        auth = req.headers.get("authorization", "")
        if str(req.url).startswith(f"{yt.API}/channels") and auth == "Bearer at-1":
            turned_down.append(auth)  # the stored access token no longer works
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        return real(req)

    yt.TRANSPORT = httpx.MockTransport(picky)
    r = client.post("/api/v1/integrations/youtube/test")
    assert r.status_code == 200, r.text
    assert turned_down and google.refreshes == 1
    assert client.get("/api/v1/integrations/youtube").json()["error"] is None
