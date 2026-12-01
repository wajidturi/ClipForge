"""Branding (8b): watermark, progress bar, end card, and the brand kit."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from clipforge.core import ffmpeg
from clipforge.pipeline.render import brand, compose
from clipforge.pipeline.render import scene as sc
from clipforge.pipeline.render.scene_render import CutPlan, build_graph

from .media import needs_ffmpeg
from .test_render_flow import client, media_path, offline_faces, render, seed_short

__all__ = ["client", "offline_faces"]
CTX = sc.Ctx(10.0, [3.0])


def _graph(s: sc.Scene, tmp: Path, image: Path | None = None) -> str:
    plan = CutPlan(1920, 1080, 10.0, None, [(0.0, 0.5)], [], [3.0])
    return build_graph(s, plan, tmp, words=[], keywords=[], values={"channel": "Chan"},
                       image_path=lambda _: image).graph  # fmt: skip


def _eval(expr: str, t: float) -> float:
    """Evaluate a watermark position expression the way FFmpeg would."""
    m = re.fullmatch(r"(\d+)\+\(([\d.]+)-abs\(mod\(t\*([\d.]+),([\d.]+)\)-([\d.]+)\)\)", expr)
    assert m, expr
    base, span, v, period, _ = (float(g) for g in m.groups())
    return base + span - abs((t * v) % period - span)


# ------------------------------------------------------------------ geometry
def test_watermark_corners_keep_the_margin() -> None:
    w, h, cw, ch = 200, 60, 1080, 1920
    m = brand.MARGIN
    assert brand.watermark_xy("top_left", w, h, cw, ch) == (str(m), str(m))
    assert brand.watermark_xy("top_right", w, h, cw, ch) == (str(cw - w - m), str(m))
    assert brand.watermark_xy("bottom_left", w, h, cw, ch) == (str(m), str(ch - h - m))
    assert brand.watermark_xy("bottom_right", w, h, cw, ch) == (
        str(cw - w - m),
        str(ch - h - m),
    )
    assert brand.watermark_xy("top", w, h, cw, ch)[0] == str((cw - w) // 2)


def test_bounce_stays_inside_and_turns_at_the_edges() -> None:
    w, h, cw, ch = 200, 60, 1080, 1920
    ex, ey = brand.watermark_xy("bounce", w, h, cw, ch)
    xs = [_eval(ex, t / 10) for t in range(0, 600)]
    ys = [_eval(ey, t / 10) for t in range(0, 600)]
    m = brand.MARGIN
    assert xs[0] == m and ys[0] == m  # starts in the top-left corner
    assert min(xs) >= m and max(xs) <= cw - w - m
    assert min(ys) >= m and max(ys) <= ch - h - m
    assert max(xs) == pytest.approx(cw - w - m, abs=brand.BOUNCE_V[0] / 10)  # reaches the edge
    span = cw - w - 2 * m
    assert _eval(ex, span / brand.BOUNCE_V[0]) == pytest.approx(cw - w - m)
    assert _eval(ex, 2 * span / brand.BOUNCE_V[0]) == pytest.approx(m)  # and comes back


def test_watermark_layer_needs_text_or_a_logo() -> None:
    assert brand.watermark_layer(sc.Watermark()) is None
    assert brand.watermark_layer(sc.Watermark(kind="text", text="  ")) is None
    assert brand.watermark_layer(sc.Watermark(kind="image")) is None
    t = brand.watermark_layer(sc.Watermark(kind="text", text="@me", size=1.5, opacity=0.5))
    assert t is not None and t.size == 60 and t.opacity == 0.5 and not t.upper
    i = brand.watermark_layer(sc.Watermark(kind="image", asset_id="x", size=2))
    assert i is not None and i.kind == "image" and i.width == pytest.approx(0.32)


def test_end_card_lines_start_before_the_end() -> None:
    ec = sc.EndCard(visible=True, text="Follow!", subtext="@me", seconds=3)
    lines = brand.end_card_layers(ec, 10.0)
    assert [ly.id for ly in lines] == ["brand_end_text", "brand_end_sub"]
    assert lines[0].start == 7.0 and lines[1].start == 7.15
    assert brand.end_card_layers(sc.EndCard(visible=True, text="", subtext=""), 10.0) == []
    assert brand.end_card_start(sc.EndCard(seconds=6), 4.0) == 0.0  # short clip: whole clip


# ------------------------------------------------------------------ the scene
def test_old_scenes_have_no_branding() -> None:
    s = sc.Scene.model_validate({"template": "cinematic"})
    assert s.brand == sc.Brand()
    assert s.brand.watermark.kind == "none"
    assert not s.brand.progress.visible and not s.brand.end_card.visible


def test_template_switch_keeps_the_branding() -> None:
    s = sc.default_scene("streamer_first", CTX)
    s.brand.watermark = sc.Watermark(kind="text", text="@me")
    s.brand.progress.visible = True
    new = sc.switch_template(s, "cinematic", CTX)
    assert new.brand == s.brand and new.brand is not s.brand


def test_unknown_font_falls_back() -> None:
    assert sc.Watermark(font="nope").font == "segoe_black"
    assert sc.EndCard(font="nope").font == "segoe_black"


# ------------------------------------------------------------------ the graph
def test_no_branding_adds_nothing(tmp_path: Path) -> None:
    g = _graph(sc.default_scene("cinematic", CTX), tmp_path)
    assert "[wm]" not in g and "[pbar]" not in g and "[ecd]" not in g


def test_branding_is_drawn_last_in_order(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.brand = sc.Brand(
        watermark=sc.Watermark(kind="text", text="@{channel}", position="bounce"),
        progress=sc.ProgressBar(visible=True, color="#FF0000", height=12, position="top"),
        end_card=sc.EndCard(visible=True, text="Follow", subtext="for more", seconds=2),
    )
    g = _graph(s, tmp_path)
    i_wm, i_ec, i_pb = g.index("[bwm]"), g.index("[bec]"), g.index("[bpb]")
    assert i_wm < i_ec < i_pb
    assert "drawbox=x=0:y=0:w=1080:h=12:color=black@0.35" in g
    assert "color=c=0xFF0000:s=1080x12" in g and "x='-w+W*t/10.000'" in g
    assert "enable='gte(t,8.000)'" in g and "color=c=black@0.55" in g
    assert "[le0]" in g and "[le1]" in g
    assert (tmp_path / "layer_e0.png").exists() and (tmp_path / "layer_e1.png").exists()
    assert re.search(r"overlay=x='36\+\(\d+-abs\(mod\(t\*120", g)  # bounce
    assert (tmp_path / "watermark.png").exists()


def test_logo_watermark(tmp_path: Path) -> None:
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (400, 200), (255, 0, 0, 255)).save(logo)
    s = sc.default_scene("cinematic", CTX)
    s.brand.watermark = sc.Watermark(kind="image", asset_id="a", position="bottom_right")
    g = _graph(s, tmp_path, image=logo)
    with Image.open(tmp_path / "watermark.png") as wm:
        assert wm.size == (173, 86)  # 16 % of 1080 wide
        x, y = 1080 - 173 - brand.MARGIN, 1920 - 86 - brand.MARGIN
    assert f"overlay=x='{x}':y='{y}'" in g
    # a logo that was deleted: no watermark, still renders
    assert "[wm]" not in _graph(s, tmp_path, image=None)


def test_landscape_progress_bar_spans_the_width(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", CTX)
    s.canvas = sc.Canvas(preset="16:9")
    s.brand.progress = sc.ProgressBar(visible=True, height=8)
    g = _graph(s, tmp_path)
    assert "drawbox=x=0:y=1072:w=1920:h=8" in g and "s=1920x8" in g


# ------------------------------------------------------------------ the kit
def test_brand_kit_round_trip(client: TestClient) -> None:
    r = client.get("/api/v1/brand")
    assert r.status_code == 200 and r.json()["watermark"]["kind"] == "none"
    kit = r.json()
    kit["watermark"] = {"kind": "text", "text": "@me", "position": "bottom_left"}
    kit["progress"]["visible"] = True
    r = client.put("/api/v1/brand", json=kit)
    assert r.status_code == 200, r.text
    got = client.get("/api/v1/brand").json()
    assert got["watermark"]["text"] == "@me" and got["progress"]["visible"] is True
    assert got["watermark"]["opacity"] == 0.7  # filled defaults
    bad = {**kit, "progress": {"height": 99}}
    assert client.put("/api/v1/brand", json=bad).status_code == 422
    missing = {**kit, "watermark": {"kind": "image", "asset_id": "nope"}}
    assert client.put("/api/v1/brand", json=missing).status_code == 422
    client.put("/api/v1/brand", json=sc.Brand().model_dump())


@needs_ffmpeg
def test_new_shorts_start_with_the_kit_and_render_it(client: TestClient, tmp_path: Path) -> None:
    kit = sc.Brand(
        watermark=sc.Watermark(kind="text", text="@brand", position="top_left"),
        progress=sc.ProgressBar(visible=True, color="#FF0000", height=24, track=False),
        end_card=sc.EndCard(visible=True, text="Follow!", seconds=2, dim=0.9),
    )
    assert client.put("/api/v1/brand", json=kit.model_dump()).status_code == 200
    try:
        sid = seed_short(video_s=16, start=3, end=12)
        before = client.get(f"/api/v1/shorts/{sid}/studio").json()
        assert before["scene"]["brand"] == kit.model_dump()  # the preview shows the kit
        short = render(client, sid, template="cinematic")
        assert short["status"] == "review", short["versions"][0]["qc_reasons"]
        studio = client.get(f"/api/v1/shorts/{sid}/studio").json()
        assert studio["scene"]["brand"] == kit.model_dump()
        mp4 = media_path(short["active"]["mp4_asset_id"])
        d = ffmpeg.probe(mp4).duration_s or 9.0

        def frame(t: float) -> np.ndarray:
            p = compose.extract_frame(mp4, t, tmp_path / f"f{t:.2f}.png")
            with Image.open(p) as im:
                return np.asarray(im.convert("RGB")).astype(int)

        early, mid, late = frame(1.0), frame(d / 2), frame(d - 0.25)
        bar_row = lambda f: f[-12, :, :]  # noqa: E731
        red = lambda px: (px[:, 0] > 180) & (px[:, 1] < 90) & (px[:, 2] < 90)  # noqa: E731
        assert 0.05 < red(bar_row(early)).mean() < 0.25  # ~1 s of ~9 s
        assert red(bar_row(late)).mean() > 0.9
        # the end card dims the picture (the pill and text are a small part)
        assert late[:1500].mean() < mid[:1500].mean() * 0.6
        # editing the kit later does not change this Short
        client.put("/api/v1/brand", json=sc.Brand().model_dump())
        again = client.get(f"/api/v1/shorts/{sid}/studio").json()
        assert again["scene"]["brand"] == kit.model_dump()
    finally:
        client.put("/api/v1/brand", json=sc.Brand().model_dump())
