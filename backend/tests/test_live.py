"""Live recording: ring buffer, recorder restarts/stop, sessions API and clips.

A local video stands in for the live stream (ffmpeg reads it like an HLS address),
so these run without network."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from clipforge.api.app import create_app
from clipforge.core import ffmpeg
from clipforge.core.config import get_settings
from clipforge.db.enums import Platform, SourceStatus
from clipforge.db.models import Run, Source
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.live import recorder as rec_mod
from clipforge.pipeline.live.chat import ChatMessage, Spike
from clipforge.pipeline.live.recorder import Buffer, Recorder, StreamInfo, StreamOfflineError
from clipforge.services import live as live_svc

from .media import make_video, needs_ffmpeg


def test_buffer_times_prune_and_index(tmp_path: Path) -> None:
    buf = Buffer(tmp_path, keep_s=25)
    for i in range(4):
        (tmp_path / f"seg_{i:06d}.ts").write_bytes(b"x" * 10)
    (tmp_path / "list.csv").write_text(
        "".join(f"seg_{i:06d}.ts,{i * 10}.0,{i * 10 + 10}.0\n" for i in range(4))
    )
    known: set[str] = set()
    assert buf.add_from_csv(tmp_path / "list.csv", 1000.0, known) == 4
    assert buf.add_from_csv(tmp_path / "list.csv", 1000.0, known) == 0  # once only
    assert buf.span == (1000.0, 1040.0) and buf.next_number() == 4
    assert buf.prune(now=1050.0) == 2  # pieces ending before 1025 go
    assert sorted(p.name for p in tmp_path.glob("seg_*.ts")) == ["seg_000002.ts", "seg_000003.ts"]
    again = Buffer(tmp_path, keep_s=25)  # the index survives a restart
    assert again.span == (1020.0, 1040.0)


@pytest.fixture
def stream_file(tmp_path: Path) -> Path:
    return make_video(tmp_path / "stream.mp4", 25)


@needs_ffmpeg
def test_recorder_records_restarts_and_stops(tmp_path: Path, stream_file: Path) -> None:
    calls: list[str] = []

    def resolve(url: str) -> StreamInfo:
        calls.append(url)
        if len(calls) > 2:  # live twice (ffmpeg "drops" once), then the stream ends
            raise StreamOfflineError("ended")
        return StreamInfo([str(stream_file)], "Test stream", {}, 360)

    states: list[str] = []
    buf = Buffer(tmp_path / "buf", keep_s=3600)
    r = Recorder(
        "https://twitch.tv/x",
        buf,
        resolve=resolve,
        min_free_bytes=0,
        on_change=lambda st: states.append(st.state),
        poll_s=0.2,
    )
    r.start()
    r.thread.join(timeout=60)
    assert not r.running and r.status.state == "stopped" and r.status.restarts == 2
    assert states[:2] == ["recording", "reconnecting"] and states[-1] == "stopped"
    # pieces of both runs, numbered on (no overwrite)
    names = [s.file for s in buf.segments]
    assert len(names) == len(set(names)) >= 5 and names == sorted(names)
    _, b = buf.span  # type: ignore[misc]
    out = tmp_path / "clip.mp4"
    got = buf.cut(b - 12, b, out)
    info = ffmpeg.probe(out)
    assert info.video and info.has_audio
    assert abs((info.duration_s or 0) - (got[1] - got[0])) < 1.5
    # video and audio both start at the clip's start (on a keyframe) and run as long
    streams = _streams(out)
    assert all(st["start"] < 0.1 for st in streams), streams
    assert abs(streams[0]["dur"] - streams[1]["dur"]) < 0.3, streams
    assert got[0] <= b - 12  # snapped back to a keyframe, never later


def _streams(path: Path) -> list[dict[str, float]]:
    import subprocess

    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=start_time,duration", "-of", "json",
         str(path)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return [
        {"start": float(st["start_time"]), "dur": float(st["duration"])}
        for st in json.loads(r.stdout)["streams"]
    ]


@needs_ffmpeg
def test_disk_guard_stops_recording(tmp_path: Path, stream_file: Path) -> None:
    r = Recorder(
        "https://twitch.tv/x",
        Buffer(tmp_path / "buf", keep_s=60),
        resolve=lambda u: StreamInfo([str(stream_file)], None),
        min_free_bytes=1 << 62,  # more than any disk
    )
    r.start()
    r.thread.join(timeout=20)
    assert r.status.state == "failed" and "disk" in (r.status.error or "")


# ---------------------------------------------------------------- API
@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, stream_file: Path) -> Iterator[TestClient]:
    seen: dict[str, int] = {}

    def resolve(url: str) -> StreamInfo:
        seen[url] = seen.get(url, 0) + 1
        if seen[url] > 1:
            raise StreamOfflineError("ended")
        return StreamInfo([str(stream_file)], "GTA 6 LIVE", {}, 360)

    def chat(url: str, stop: Any, folder: Path) -> Iterator[ChatMessage | None]:
        for i in range(5):
            yield ChatMessage(time.time(), f"u{i}", "W")
        while not stop.is_set():
            yield None
            stop.wait(0.1)

    monkeypatch.setattr(live_svc, "resolve", resolve)
    monkeypatch.setattr(live_svc, "chat_reader", chat)
    monkeypatch.setattr(rec_mod.Recorder, "__init__", _fast_poll(rec_mod.Recorder.__init__))
    monkeypatch.setattr(get_settings(), "live_min_free_gb", 0.0)
    with TestClient(create_app()) as c:
        yield c
    live_svc.shutdown()


def _fast_poll(init: Any) -> Any:
    def wrapped(self: Recorder, *a: Any, **kw: Any) -> None:
        kw["poll_s"] = 0.2
        init(self, *a, **kw)

    return wrapped


def _wait(client: TestClient, sid: str, cond: Any, timeout: float = 60) -> dict[str, Any]:
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/v1/live/{sid}").json()
        if cond(s):
            return s
        time.sleep(0.3)
    raise AssertionError(f"timed out: {s}")


@needs_ffmpeg
def test_live_session_api(client: TestClient) -> None:
    r = client.post("/api/v1/live", json={"url": "https://www.twitch.tv/kaicenat"})
    assert r.status_code == 201, r.text
    ses = r.json()
    assert ses["url"] == "https://www.twitch.tv/kaicenat"
    live_now = _wait(client, ses["id"], lambda s: (s["chat"] or {}).get("messages") == 5)
    assert live_now["chat"]["state"] == "reading"
    busy = client.post("/api/v1/live", json={"url": "https://www.twitch.tv/other"})
    assert busy.status_code == 422 and "stop one first" in busy.json()["detail"]
    # the test "stream" is 25 s and ends: the session stops by itself
    done = _wait(client, ses["id"], lambda s: s["status"] == "stopped")
    assert done["title"] == "GTA 6 LIVE" and done["buffered_s"] >= 20 and not done["running"]
    assert done["buffer_bytes"] > 0
    # clip the last 15 s into a source
    c = client.post(f"/api/v1/live/{ses['id']}/clip", json={"before_s": 15})
    assert c.status_code == 201, c.text
    src = client.get(f"/api/v1/sources/{c.json()['source_id']}").json()
    assert src["platform"] == "file" and src["title"].startswith("Live 20")
    assert src["title"].endswith("· GTA 6 LIVE")
    # a chat spike: list it and clip its moment
    sid = uuid.UUID(ses["id"])
    end = datetime.fromisoformat(done["buffer_end"]).timestamp()
    live_svc._save_spike(sid, Spike(end - 11, 240.0, 40.0, 6.0, [("w", 30), ("lmaoo", 9)]))
    spikes = client.get(f"/api/v1/live/{ses['id']}/spikes").json()
    assert len(spikes) == 1 and spikes[0]["top_lines"][0] == {"text": "w", "count": 30}
    assert client.get(f"/api/v1/live/{ses['id']}").json()["spikes"] == 1
    sc = client.post(f"/api/v1/live/{ses['id']}/spikes/{spikes[0]['id']}/clip")
    assert sc.status_code == 201, sc.text
    assert (
        client.get(f"/api/v1/live/{ses['id']}/spikes").json()[0]["source_id"]
        == (sc.json()["source_id"])
    )
    # Auto Shorts: the next spike is clipped by itself, marked to become a Short
    p = client.patch(
        f"/api/v1/live/{ses['id']}", json={"auto_shorts": True, "template": "cinematic"}
    )
    assert p.json()["auto_shorts"] and p.json()["template"] == "cinematic"
    live_svc._save_spike(sid, Spike(end - 3, 300.0, 40.0, 7.5, [("omg", 50)]), get_settings())
    deadline = time.time() + 30
    while time.time() < deadline:
        auto = client.get(f"/api/v1/live/{ses['id']}/spikes").json()[0]
        if auto["source_id"]:
            break
        time.sleep(0.3)
    assert auto["auto"] and auto["source_status"] and auto["run_id"] is None
    with get_sessionmaker()() as db:
        meta = db.get(Source, uuid.UUID(auto["source_id"])).meta  # type: ignore[union-attr]
    assert meta["auto_short"] == {"template": "cinematic"}
    assert meta["chat_lines"] == [["omg", 50]]
    folder = get_settings().resolved_data_dir / "live" / ses["id"]
    index = json.loads((folder / "segments.json").read_text())
    assert index
    assert client.delete(f"/api/v1/live/{ses['id']}").status_code == 204
    assert not folder.exists()
    assert client.get(f"/api/v1/live/{ses['id']}").status_code == 404
    # the clip stays a source
    assert client.get(f"/api/v1/sources/{c.json()['source_id']}").status_code == 200


def test_live_start_errors(client: TestClient) -> None:
    assert client.post("/api/v1/live", json={}).status_code == 422
    bad = client.post("/api/v1/live", json={"url": "not a link"})
    assert bad.status_code == 422
    missing = client.post("/api/v1/live", json={"creator_id": str(uuid.uuid4())})
    assert missing.status_code == 422 and "creator" in missing.json()["detail"]


def test_auto_short_run_after_analysis(client: TestClient) -> None:
    sid = uuid.uuid4()
    with get_sessionmaker()() as db:
        db.add(
            Source(
                id=sid,
                platform=Platform.file,
                external_id=sid.hex,
                url="file:live.mp4",
                title="Live clip",
                status=SourceStatus.ready,
                duration_s=35.2,
                meta={"auto_short": {"template": "streamer_first"}},
            )
        )
        db.commit()
    run_id = live_svc.after_analysis(sid)
    assert run_id is not None
    assert live_svc.after_analysis(sid) is None  # once only
    with get_sessionmaker()() as db:
        run = db.get(Run, run_id)
        assert run is not None and run.params["pick_mode"] == "custom"
        assert run.params["range"] == [0.0, 35.2]
        assert run.params["render"]["template"] == "streamer_first"
        src = db.get(Source, sid)
        assert src is not None and src.meta["auto_short"]["run_id"] == str(run_id)
    # an ordinary upload makes no run
    other = uuid.uuid4()
    with get_sessionmaker()() as db:
        db.add(Source(id=other, platform=Platform.file, external_id=other.hex, url="file:x.mp4",
                      status=SourceStatus.ready, duration_s=60))  # fmt: skip
        db.commit()
    assert live_svc.after_analysis(other) is None


# ---------------------------------------------------------------- auto-start (7h)
@needs_ffmpeg
def test_creator_going_live_starts_recording(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clipforge.db.enums import ClipPolicy
    from clipforge.db.models import Creator
    from clipforge.pipeline.ingest import channels
    from clipforge.services import creators

    is_live = [False]
    monkeypatch.setattr(channels, "live_status", lambda ch: channels.LiveInfo(is_live[0]))
    live_svc._auto_started.clear()
    with get_sessionmaker()() as s:
        kai = Creator(platform=Platform.twitch, handle="kai", clip_policy=ClipPolicy.allowed)
        s.add(kai)
        s.commit()
        cid = str(kai.id)

    p = client.patch(
        f"/api/v1/creators/{cid}",
        json={"auto_record": True, "auto_shorts": True, "auto_template": "cinematic"},
    )
    assert p.status_code == 200, p.text
    assert p.json()["auto_record"] and p.json()["auto_template"] == "cinematic"
    assert (
        client.patch(f"/api/v1/creators/{cid}", json={"auto_shorts": False}).json()["auto_template"]
        == "cinematic"
    )  # the other choices stay

    def check() -> list[dict[str, Any]]:
        with get_sessionmaker()() as s:
            creators.check_all_live(s)
        return [x for x in client.get("/api/v1/live").json() if x["creator_id"] == cid]

    assert check() == []  # offline: nothing
    is_live[0] = True
    [ses] = check()
    assert ses["auto_started"] and not ses["auto_shorts"] and ses["template"] == "cinematic"
    assert ses["url"] == "https://www.twitch.tv/kai"
    assert len(check()) == 1  # still live: not a second session
    client.post(f"/api/v1/live/{ses['id']}/stop")
    assert len(check()) == 1  # stopped by hand: stays stopped for this stream
    is_live[0] = False
    check()
    is_live[0] = True
    assert len(check()) == 2  # a new stream: recording again

    # not for creators who said no, or without the switch
    with get_sessionmaker()() as s:
        c = s.get(Creator, uuid.UUID(cid))
        assert c is not None
        c.clip_policy = ClipPolicy.denied
        s.commit()
    live_svc._auto_started.clear()
    for x in client.get("/api/v1/live").json():
        client.post(f"/api/v1/live/{x['id']}/stop")
    live_svc._auto_started.clear()
    assert len(check()) == 2
