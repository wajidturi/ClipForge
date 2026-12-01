"""Voice-over takes (8e): the mix graph, the upload API and a real render."""

from __future__ import annotations

import io
import subprocess
import wave
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from clipforge.core import ffmpeg
from clipforge.pipeline.render import scene as sc
from clipforge.pipeline.render.scene_render import (
    VOICE_RAMP_S,
    CutPlan,
    audio_graph,
    voice_gain_expr,
)

from .media import needs_ffmpeg
from .test_render_flow import client, media_path, offline_faces, render, run_jobs, seed_short

__all__ = ["client", "offline_faces"]
CTX = sc.Ctx(10.0, [3.0])
PLAN = CutPlan(1920, 1080, 10.0, None, [(0.0, 0.5)], [], [3.0])


def _tone_wav(seconds: float = 2.0, hz: float = 1500.0, amp: float = 0.3) -> bytes:
    t = np.arange(int(48000 * seconds)) / 48000
    x = (amp * np.sin(2 * np.pi * hz * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(x.tobytes())
    return buf.getvalue()


# ------------------------------------------------------------------ graph
def test_gain_curve_dips_with_ramps() -> None:
    e = voice_gain_expr([(2.0, 4.0)], -12.0)
    r = VOICE_RAMP_S
    assert e == f"1-0.7488*clip(min((t-{2 - r:.3f})/{r},({4 + r:.3f}-t)/{r}),0,1)"
    two = voice_gain_expr([(1.0, 2.0), (5.0, 6.0)], -6.0)
    assert two.startswith("1-0.4988*max(clip(") and two.count("clip(") == 2


def test_takes_are_mixed_and_the_clip_dips(tmp_path: Path) -> None:
    take = tmp_path / "take.wav"
    take.write_bytes(_tone_wav())
    s = sc.default_scene("cinematic", CTX)
    s.audio.voices = [
        sc.Voice(asset_id="a1", t=2.5, seconds=2.0, volume=-3),
        sc.Voice(asset_id="gone", t=5.0, seconds=1.0),  # file missing: left out
        sc.Voice(asset_id="a1", t=11.0, seconds=1.0),  # after the end: left out
    ]
    s.audio.voice_duck = -18

    def path(a: str) -> Path | None:
        return take if a == "a1" else None

    g = "\n".join(audio_graph(s, PLAN, 10.0, tmp_path, lambda p: "[9:a]", path))
    assert "[sp]volume='1-0.8741*clip(" in g and "':eval=frame[clip]" in g
    assert "adelay=2500:all=1,volume=-3dB[vo0]" in g and "[vo1]" not in g
    assert "[9:a]pan=stereo|c0=c0|c1=c0,aformat" in g  # both sides, full level
    assert "[clip][vo0]amix=inputs=2:duration=first:normalize=0" in g


def test_takes_dip_music_and_speech_together(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.audio.music = sc.Music(bed="chill")
    s.audio.memes = [sc.Meme(t=1.0)]
    s.audio.voices = [sc.Voice(asset_id="a1", t=2.0, seconds=1.0)]
    g = "\n".join(audio_graph(s, PLAN, 10.0, tmp_path, lambda p: "[9:a]", lambda a: tmp_path))
    assert "[sp1][musd]amix=inputs=2:duration=first:normalize=0,volume='1-" in g
    assert "[clip][sx0][vo0]amix=inputs=3" in g  # memes are not dipped


def test_no_takes_keep_the_old_chain(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.audio.voices = [sc.Voice(asset_id="gone", t=1.0, seconds=1.0)]
    g = audio_graph(s, PLAN, 10.0, tmp_path, lambda p: "[9:a]", lambda a: None)
    assert len(g) == 1 and g[0].endswith("[a]")


def test_old_scenes_have_no_takes() -> None:
    a = sc.Audio.model_validate({"memes": [], "music": {"bed": "none"}})
    assert a.voices == [] and a.voice_duck == -12


# ------------------------------------------------------------------ API + render
@needs_ffmpeg
def test_upload_play_and_refuse(client: TestClient) -> None:
    sid = seed_short()
    r = client.post(
        f"/api/v1/shorts/{sid}/voice", files={"file": ("take.wav", _tone_wav(), "audio/wav")}
    )
    assert r.status_code == 201, r.text
    take = r.json()
    assert abs(take["seconds"] - 2.0) < 0.1
    wav = client.get(f"/api/v1/audio/voice/{take['asset_id']}.wav")
    assert wav.status_code == 200 and wav.headers["content-type"] == "audio/wav"
    with wave.open(io.BytesIO(wav.content)) as w:
        assert (w.getframerate(), w.getnchannels()) == (48000, 1)
    bad = client.post(
        f"/api/v1/shorts/{sid}/voice", files={"file": ("x.webm", b"not audio" * 20, "audio/webm")}
    )
    assert bad.status_code == 422
    missing = "00000000-0000-0000-0000-000000000001"
    assert client.post(
        f"/api/v1/shorts/{missing}/voice", files={"file": ("t.wav", _tone_wav(), "audio/wav")}
    ).status_code == 404  # fmt: skip
    assert client.get(f"/api/v1/audio/voice/{missing}.wav").status_code == 404


def _band_db(mp4: Path, start: float, dur: float, hz: int) -> float:
    out = subprocess.run(
        [ffmpeg._exe("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{start}", "-t", f"{dur}",
         "-i", str(mp4), "-af", f"bandpass=f={hz}:width_type=q:w=4,volumedetect", "-f", "null",
         "-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    line = next(ln for ln in out.stderr.splitlines() if "mean_volume" in ln)
    return float(line.split("mean_volume:")[1].split("dB")[0])


@needs_ffmpeg
def test_render_with_a_voice_over(client: TestClient) -> None:
    sid = seed_short(video_s=40, start=10, end=30)
    plain = render(client, sid, template="cinematic")
    assert plain["status"] == "review"
    take = client.post(
        f"/api/v1/shorts/{sid}/voice", files={"file": ("t.wav", _tone_wav(), "audio/wav")}
    ).json()
    scene = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    scene["audio"]["voices"] = [
        {"asset_id": take["asset_id"], "t": 4.0, "seconds": take["seconds"], "volume": 0}
    ]
    r = client.post(f"/api/v1/shorts/{sid}/render", json={"scene": scene})
    assert r.status_code == 202
    run_jobs()
    short = client.get(f"/api/v1/shorts/{sid}").json()
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    before = media_path(plain["active"]["mp4_asset_id"])
    after = media_path(short["active"]["mp4_asset_id"])
    # the take is heard where it was placed ...
    assert _band_db(after, 4.4, 1.2, 1500) > _band_db(before, 4.4, 1.2, 1500) + 10
    # ... the clip (a 440 Hz tone) dips under it by about 12 dB ...
    dip = _band_db(before, 4.4, 1.2, 440) - _band_db(after, 4.4, 1.2, 440)
    assert 8 < dip < 16, dip
    # ... and is back to normal well after it
    assert abs(_band_db(after, 8.0, 1.0, 440) - _band_db(before, 8.0, 1.0, 440)) < 1.5
    studio = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    assert studio["audio"]["voices"][0]["asset_id"] == take["asset_id"]


def test_mix_keeps_the_clips_layout(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.audio.memes = [sc.Meme(t=1.0)]
    stereo = "\n".join(audio_graph(s, PLAN, 10.0, tmp_path, lambda p: "[9:a]"))
    mono = "\n".join(audio_graph(s, PLAN, 10.0, tmp_path, lambda p: "[9:a]", mono=True))
    assert "channel_layouts=stereo" in stereo and "channel_layouts=mono" not in stereo
    assert "channel_layouts=mono" in mono and "channel_layouts=stereo" not in mono
