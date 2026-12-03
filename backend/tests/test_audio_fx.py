"""Meme sounds, moods and music beds (8d): synthesis, graph, API and a real render."""

from __future__ import annotations

import io
import json
import os
import subprocess
import uuid
import wave
from pathlib import Path
from typing import get_args

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cutify.core import ffmpeg
from cutify.pipeline.render import audiofx
from cutify.pipeline.render import scene as sc
from cutify.pipeline.render.scene_render import CutPlan, audio_graph, build_graph

from .media import needs_ffmpeg
from .test_render_flow import client, media_path, offline_faces, render, seed_short

__all__ = ["client", "offline_faces"]
GOLDEN = Path(__file__).parent / "golden" / "audio" / "fingerprints.json"
CTX = sc.Ctx(10.0, [3.0])


# ------------------------------------------------------------------ catalogue
def test_catalogue_matches_the_scene_model() -> None:
    assert set(get_args(sc.MoodId)) == set(audiofx.MOODS)
    assert set(get_args(sc.BuiltinSfx)) == set(audiofx.SFX)
    for m in audiofx.MOODS.values():
        assert m.sfx in audiofx.SFX and m.visual in audiofx.VISUALS
    for mood in audiofx.REACTION_MOODS.values():
        assert mood in audiofx.MOODS
    assert len(audiofx.MOODS) == 9  # the nine moods of the feature list (D13)


@pytest.mark.parametrize("sid", list(audiofx.SFX))
def test_every_sound_is_audible_and_safe(sid: str) -> None:
    x = audiofx.sfx(sid)
    assert 0.5 <= len(x) / audiofx.SR <= 3
    assert np.max(np.abs(x)) <= 10 ** (-3 / 20) + 1e-6  # peaks at most -3 dBFS
    assert np.sqrt(np.mean(x**2)) > 0.01  # not silent
    assert 0 <= audiofx.SFX[sid].hit < len(x) / audiofx.SR
    assert np.array_equal(x, audiofx.SFX[sid].make())  # deterministic


def test_bed_is_tiled_to_length_and_fades_out() -> None:
    x = audiofx.bed("hype", 20.0)
    assert len(x) == 20 * audiofx.SR
    assert np.max(np.abs(x[-100:])) < 0.01  # faded out
    assert np.max(np.abs(x[: audiofx.SR])) > 0.3


def _all_fingerprints() -> dict[str, dict[str, float]]:
    out = {f"sfx/{k}": audiofx.fingerprint(audiofx.sfx(k)) for k in audiofx.SFX}
    out |= {f"bed/{k}": audiofx.fingerprint(audiofx.bed_loop(k)) for k in audiofx.BEDS}
    return out


def test_sounds_match_golden_fingerprints() -> None:
    """Each sound keeps its length, level and brightness (rounded, with tolerance so
    tiny float differences between machines do not matter)."""
    got = _all_fingerprints()
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8", newline="\n")
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(got) == set(want)
    for k, g in got.items():
        w = want[k]
        assert g["seconds"] == w["seconds"], k
        assert abs(g["peak_db"] - w["peak_db"]) <= 0.3, k
        assert abs(g["rms_db"] - w["rms_db"]) <= 1, k
        assert abs(g["centroid_hz"] - w["centroid_hz"]) <= max(200, 0.05 * w["centroid_hz"]), k


def test_wav_is_48k_mono_16bit() -> None:
    with wave.open(io.BytesIO(audiofx.wav_bytes(audiofx.sfx("ding")))) as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (48000, 1, 2)


# ------------------------------------------------------------------ graph
def _graph(s: sc.Scene, tmp: Path) -> str:
    plan = CutPlan(1920, 1080, 10.0, None, [(0.0, 0.5)], [], [3.0])
    return build_graph(s, plan, tmp, words=[], keywords=[], values={},
                       image_path=lambda _: None).graph  # fmt: skip


def test_no_audio_settings_keep_the_old_chain(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    plan = CutPlan(1920, 1080, 10.0, None, [(0.0, 0.5)], [], [3.0])
    g = audio_graph(s, plan, 10.0, tmp_path, lambda p: "[9:a]")
    assert len(g) == 1 and g[0].startswith("[0:a]afftdn") and g[0].endswith("[a]")


def test_music_and_memes_are_mixed(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.audio = sc.Audio(
        music=sc.Music(bed="chill", volume=-18),
        memes=[
            sc.Meme(t=3.0, mood="shock", sfx="boom", visual="zoom", volume=-2),
            sc.Meme(t=1.0, mood="suspense", sfx="drumroll", visual="vignette"),
            sc.Meme(t=6.0, mood="hype", sfx="airhorn", visual="shake"),
            sc.Meme(t=8.0, mood="win", sfx="fanfare", visual="flash"),
            sc.Meme(t=12.0, sfx="ding"),  # after the end: left out
        ],
    )
    g = _graph(s, tmp_path)
    assert "volume=-18dB[mus]" in g and "sidechaincompress" in g
    assert "adelay=3000:all=1,volume=-8dB[sx0]" in g
    assert "atrim=start=0.800" in g and "adelay=0:all=1" in g  # drum roll builds up before 1 s
    assert "amix=inputs=6:duration=first:normalize=0" in g  # speech, music, 4 sounds
    assert "[mz]" in g and "[mvo]" in g  # zoom push-in, vignette
    assert "sin(75*t)*min(1," in g and "eq=brightness=" in g  # shake, flash
    assert (tmp_path / "music_chill.wav").exists() and (tmp_path / "sfx_boom.wav").exists()
    s.audio.music.duck = False
    assert "sidechaincompress" not in _graph(s, tmp_path)


def test_template_switch_keeps_the_audio() -> None:
    s = sc.default_scene("cinematic", CTX)
    s.audio.music.bed = "funny"
    s.audio.memes.append(sc.Meme(t=2.0))
    new = sc.switch_template(s, "streamer_first", CTX)
    assert new.audio == s.audio


# ------------------------------------------------------------------ API + render
def test_audio_api(client: TestClient) -> None:
    cat = client.get("/api/v1/audio").json()
    assert [m["id"] for m in cat["moods"]] == list(audiofx.MOODS)
    assert {b["id"] for b in cat["beds"]} == set(audiofx.BEDS)
    r = client.get("/api/v1/audio/sfx/boom.wav")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert client.get("/api/v1/audio/music/chill.wav").status_code == 200
    assert client.get("/api/v1/audio/sfx/nope.wav").status_code == 404


def _volume(mp4: Path, start: float, dur: float) -> float:
    out = subprocess.run(
        [ffmpeg._exe("ffmpeg"), "-hide_banner", "-nostdin", "-ss", f"{start}", "-t", f"{dur}",
         "-i", str(mp4), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    line = next(ln for ln in out.stderr.splitlines() if "mean_volume" in ln)
    return float(line.split("mean_volume:")[1].split("dB")[0])


@needs_ffmpeg
def test_render_with_music_and_a_meme(client: TestClient) -> None:
    sid = seed_short(video_s=40, start=10, end=30)
    plain = render(client, sid, template="cinematic", aspects=["4:5"])
    assert plain["status"] == "review"
    scene = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    scene["audio"] = {
        "music": {"bed": "hype", "volume": -10, "duck": False},
        "memes": [{"t": 4.0, "mood": "shock", "sfx": "boom", "visual": "zoom", "volume": 6}],
    }
    r = client.post(f"/api/v1/shorts/{sid}/render", json={"scene": scene, "aspects": ["4:5"]})
    assert r.status_code == 202
    from .test_render_flow import run_jobs

    run_jobs()
    short = client.get(f"/api/v1/shorts/{sid}").json()
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    before = media_path(plain["active"]["mp4_asset_id"])
    after = media_path(short["active"]["mp4_asset_id"])
    # the boom makes the moment louder than the same moment without it
    assert _volume(after, 4.0, 0.5) > _volume(before, 4.0, 0.5) + 2
    studio = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    assert studio["audio"]["music"]["bed"] == "hype" and len(studio["audio"]["memes"]) == 1
    # the 4:5 copy carries the very same mixed audio (copied, not rebuilt)
    from sqlalchemy import select

    from cutify.db.enums import AssetKind
    from cutify.db.models import MediaAsset
    from cutify.db.session import get_sessionmaker

    with get_sessionmaker()() as s:
        p45 = s.scalar(
            select(MediaAsset.path).where(
                MediaAsset.owner_id == uuid.UUID(short["active"]["id"]),
                MediaAsset.kind == AssetKind.aspect_4x5,
            )
        )
    assert p45 is not None
    four_five = media_path_of(p45)
    assert _audio_md5(four_five) == _audio_md5(after)


def media_path_of(rel: str) -> Path:
    from cutify.core.config import get_settings

    return get_settings().resolved_data_dir / rel


def _audio_md5(mp4: Path) -> str:
    out = subprocess.run(
        [ffmpeg._exe("ffmpeg"), "-v", "error", "-nostdin", "-i", str(mp4), "-map", "0:a",
         "-c", "copy", "-f", "md5", "-"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return out.stdout.strip()


# ------------------------------------------------------------------ my sounds
@needs_ffmpeg
def test_my_sounds_folder_adds_meme_sounds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "sounds"
    folder.mkdir()
    silence = np.zeros(audiofx.SR // 4)
    audiofx.write_wav(np.concatenate([silence, audiofx.sfx("ding")]), folder / "My Bonk-Sound.wav")
    (folder / "notes.txt").write_text("not a sound")
    monkeypatch.setattr(audiofx, "sounds_dir", lambda: folder)
    audiofx.sfx.cache_clear()

    mine = audiofx.my_sounds()
    assert list(mine) == ["mine_my_bonk_sound"]
    assert mine["mine_my_bonk_sound"].name == "My bonk sound"
    assert audiofx.has_sfx("mine_my_bonk_sound") and not audiofx.has_sfx("mine_nope")
    x = audiofx.sfx("mine_my_bonk_sound")
    assert abs(x[: audiofx.SR // 100]).max() > 0.05  # leading silence cut: the hit is at 0
    assert len(x) < len(audiofx.sfx("ding")) + audiofx.SR // 8

    assert sc.Meme(t=1.0, sfx="mine_my_bonk_sound").sfx == "mine_my_bonk_sound"
    with pytest.raises(ValueError):
        sc.Meme(t=1.0, sfx="../etc/passwd")
    audiofx.sfx.cache_clear()
