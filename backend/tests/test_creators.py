"""Creators: channel links, name/picture, recent streams, live status (no network)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import yt_dlp
from fastapi.testclient import TestClient

from clipforge.api.app import create_app
from clipforge.db.enums import Platform, SourceStatus
from clipforge.db.models import Source
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.ingest import channels
from clipforge.pipeline.ingest.resolver import InvalidSourceError
from clipforge.services import creators as creators_svc


@pytest.mark.parametrize(
    ("url", "platform", "handle"),
    [
        ("https://www.youtube.com/@IShowSpeed", Platform.youtube, "@IShowSpeed"),
        ("youtube.com/@IShowSpeed/streams", Platform.youtube, "@IShowSpeed"),
        ("@lofigirl", Platform.youtube, "@lofigirl"),
        (
            "https://www.youtube.com/channel/UCWsDFcIhY2DBi3GB5uykGXA",
            Platform.youtube,
            "channel/UCWsDFcIhY2DBi3GB5uykGXA",
        ),
        ("https://www.twitch.tv/KaiCenat", Platform.twitch, "kaicenat"),
        ("twitch.tv/kaicenat/videos", Platform.twitch, "kaicenat"),
        ("https://kick.com/adinross", Platform.kick, "adinross"),
    ],
)
def test_channel_links(url: str, platform: Platform, handle: str) -> None:
    ch = channels.parse_channel(url)
    assert (ch.platform, ch.handle) == (platform, handle)


@pytest.mark.parametrize(
    "url",
    ["", "https://www.youtube.com/watch?v=abc", "https://twitch.tv/videos/123", "hello"],
)
def test_not_channel_links(url: str) -> None:
    with pytest.raises(InvalidSourceError):
        channels.parse_channel(url)


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL: answers per URL."""

    answers: dict[str, Any] = {}
    seen: list[str] = []

    def __init__(self, opts: dict[str, Any]) -> None:
        self.opts = opts

    def __enter__(self) -> FakeYDL:
        return self

    def __exit__(self, *a: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> Any:
        FakeYDL.seen.append(url)
        a = FakeYDL.answers.get(url)
        if isinstance(a, Exception):
            raise a
        if a is None:
            raise yt_dlp.utils.DownloadError(f"ERROR: no answer for {url}")
        return a

    def sanitize_info(self, info: Any) -> Any:
        return info


SPEED_STREAMS = {
    "channel": "IShowSpeed",
    "channel_follower_count": 63_400_000,
    "thumbnails": [
        {"id": "0", "url": "https://b/banner", "width": 1060, "height": 175},
        {"id": "7", "url": "https://a/avatar900", "width": 900, "height": 900},
    ],
    "entries": [
        {
            "url": "https://www.youtube.com/watch?v=91c96JtcIFg",
            "title": "FIRST TO MAKE $1 MILLION",
            "duration": 17551,
            "live_status": "was_live",
            "view_count": 6_300_000,
            "thumbnails": [{"url": "https://i/1.jpg"}],
        },
        {
            "url": "https://www.youtube.com/watch?v=izXcd-bU72k",
            "title": "EXPLORING VICE CITY",
            "duration": 20702,
            "live_status": "is_live",
        },
    ],
}


@pytest.fixture
def fake_ydl(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[FakeYDL]]:
    FakeYDL.answers = {
        "https://www.youtube.com/@IShowSpeed/streams": SPEED_STREAMS,
        "https://www.youtube.com/@IShowSpeed/live": yt_dlp.utils.DownloadError(
            "ERROR: [youtube:tab] @IShowSpeed: The channel is not currently live"
        ),
        "https://www.twitch.tv/kaicenat/videos": {"entries": []},
        "https://www.twitch.tv/kaicenat": {
            "is_live": True,
            "title": "GTA 6 WITH SPEED",
            "concurrent_view_count": 120_000,
            "webpage_url": "https://www.twitch.tv/kaicenat",
        },
    }
    FakeYDL.seen = []
    monkeypatch.setattr(channels, "_default_factory", FakeYDL)
    creators_svc._live.clear()
    creators_svc._videos.clear()
    yield FakeYDL


def test_meta_videos_and_live(fake_ydl: type[FakeYDL]) -> None:
    speed = channels.parse_channel("@IShowSpeed")
    meta = channels.channel_meta(speed)
    assert meta.name == "IShowSpeed" and meta.avatar_url == "https://a/avatar900"
    vids = channels.list_videos(speed)
    assert [v.title for v in vids] == ["FIRST TO MAKE $1 MILLION", "EXPLORING VICE CITY"]
    assert vids[0].thumbnail == "https://i/1.jpg" and vids[1].live
    assert channels.live_status(speed).live is False  # offline is an answer, not an error
    kai = channels.live_status(channels.parse_channel("twitch.tv/kaicenat"))
    assert kai.live and kai.viewers == 120_000 and kai.title == "GTA 6 WITH SPEED"
    broken = channels.live_status(channels.parse_channel("@nobody"))
    assert broken.live is False and broken.error


@pytest.fixture
def client(fake_ydl: type[FakeYDL]) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def test_creators_api(client: TestClient) -> None:
    r = client.post("/api/v1/creators", json={"url": "https://www.youtube.com/@IShowSpeed"})
    assert r.status_code == 201, r.text
    speed = r.json()
    assert speed["display_name"] == "IShowSpeed" and speed["avatar_url"] == "https://a/avatar900"
    assert speed["live"]["live"] is False  # checked right away
    dup = client.post("/api/v1/creators", json={"url": "youtube.com/@IShowSpeed"})
    assert dup.status_code == 422 and "already" in dup.json()["detail"]
    bad = client.post("/api/v1/creators", json={"url": "https://www.youtube.com/watch?v=x"})
    assert bad.status_code == 422

    kai = client.post(
        "/api/v1/creators", json={"url": "twitch.tv/kaicenat", "clip_policy": "allowed"}
    ).json()
    assert kai["live"]["live"] is True and kai["clip_policy"] == "allowed"
    listed = client.get("/api/v1/creators").json()
    assert [c["handle"] for c in listed] == ["@IShowSpeed", "kaicenat"]

    p = client.patch(
        f"/api/v1/creators/{speed['id']}", json={"enabled": False, "clip_policy": "ask"}
    ).json()
    assert p["enabled"] is False and p["clip_policy"] == "ask"

    # recent streams, marking the one already added as a source
    with get_sessionmaker()() as s:
        s.add(
            Source(
                platform=Platform.youtube,
                external_id="91c96JtcIFg",
                url="https://www.youtube.com/watch?v=91c96JtcIFg",
                status=SourceStatus.ready,
            )
        )
        s.commit()
    vids = client.get(f"/api/v1/creators/{speed['id']}/videos").json()
    assert [bool(v["source_id"]) for v in vids] == [True, False]
    calls = len(FakeYDL.seen)
    client.get(f"/api/v1/creators/{speed['id']}/videos")
    assert len(FakeYDL.seen) == calls  # cached
    client.get(f"/api/v1/creators/{speed['id']}/videos", params={"refresh": True})
    assert len(FakeYDL.seen) == calls + 1

    assert client.post(f"/api/v1/creators/{kai['id']}/check-live").json()["live"]["live"]
    assert client.delete(f"/api/v1/creators/{kai['id']}").status_code == 204
    assert len(client.get("/api/v1/creators").json()) == 1
    assert client.get(f"/api/v1/creators/{kai['id']}/videos").status_code == 404
