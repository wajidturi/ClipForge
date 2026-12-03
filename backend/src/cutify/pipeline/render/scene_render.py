"""Render a scene on top of a cut (the fast "compose" stage).

Draw order (the browser preview uses the same order):
panels (game, facecam) -> zoom punch -> colour -> frame graphics -> speed lines ->
captions -> layers (list order) -> watermark -> end card -> progress bar ->
shake -> flash -> glitch.

Layer animation formulas (u = t - start):
- pop  : scale 0.3 -> 1.15 in 0.22 s, back to 1.0 by 0.37 s; alpha fades in 0.12 s
- zoom : scale 1.8 -> 1.0 in 0.3 s; alpha 0.2 s
- fade : alpha 0.3 s
- slide_*: offset eased (1-(1-x)^3) over 0.35 s from 220 px (up/down) or 700 px
- pulse: scale x (1 + 0.06 sin(2pi 1.6 u)); shake: +-6/4 px; float: +-10 px vertical
- anim_out fade: alpha -> 0 over the last 0.25 s
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cutify.core import ffmpeg
from cutify.pipeline.render import audiofx, brand, captions, compose, podtrack, raster
from cutify.pipeline.render.camhd import HDRegion, hd_crop
from cutify.pipeline.render.edl import CaptionWord
from cutify.pipeline.render.effects import audio_chain, zoom_expression
from cutify.pipeline.render.matte import matte_crop
from cutify.pipeline.render.reframe import Box, track_targets, x_expression
from cutify.pipeline.render.scene import (
    BLUR_BACKGROUNDS,
    CAM_MAX_GROW,
    FIT_TEMPLATES,
    PODCAST_TEMPLATES,
    Layer,
    Rect,
    Scene,
    View,
    cover_crop,
    design_size,
    fill_text,
    panels,
    tiles,
    view_crop,
)

FPS = compose.FPS
MEME_ZOOM = 0.15  # push-in of a meme's "zoom" visual
MEME_VIGNETTE_S = 1.4
MEME_SHAKE_S = 0.5
MEME_FLASH_S = 0.2
SFX_DB = -6.0  # meme sounds under full scale (their peaks are at -3 dBFS)
VOICE_RAMP_S = 0.15  # the clip fades down / back up this fast around a voice-over
IN_DUR = {"pop": 0.37, "zoom": 0.3, "fade": 0.3, "none": 0.0}
ALPHA_IN = {"pop": 0.12, "zoom": 0.2, "fade": 0.3, "none": 0.0}
SLIDE = {
    "slide_up": (0, 220),
    "slide_down": (0, -220),
    "slide_left": (700, 0),
    "slide_right": (-700, 0),
}


@dataclass
class CutPlan:
    src_w: int
    src_h: int
    duration: float
    cam: Box | None
    targets: list[tuple[float, float | None]]
    cuts: list[float]
    zoom_peaks: list[float]
    measured: dict[str, str] | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    cams: list[Box] = field(default_factory=list)  # every facecam / person, left to right
    cam_kind: str = "overlay"
    # podcast analysis (speakers.py): people, shots, who talks when, what each frame shows
    pod: dict[str, Any] | None = None
    matte: Path | None = None  # person cut-out video (pipeline/render/matte.py)
    matte_size: tuple[int, int] = (0, 0)
    # per entry of `cams`: the AI-upscaled facecam video and its region (camhd.py)
    camhd: list[tuple[Path, HDRegion] | None] = field(default_factory=list)

    def hd_for(self, cam: Box) -> tuple[Path, HDRegion] | None:
        if cam not in self.cams:
            return None
        i = self.cams.index(cam)
        return self.camhd[i] if i < len(self.camhd) else None

    def cam_list(self, template: str) -> list[Box]:
        """What the facecam panel shows: everyone side by side in stacked templates,
        the main person in the floating bubble; podcast layouts have their own frames
        (``pod_frames``), not a facecam panel."""
        cams = self.cams or ([self.cam] if self.cam else [])
        if template == "floating_facecam":
            main = self.cam if self.cam in cams else (cams[0] if cams else None)
            return [main] if main else []
        if template in PODCAST_TEMPLATES:
            return []
        return cams

    def pod_data(self) -> dict[str, Any]:
        """The podcast analysis, or a simple stand-in (one shot, the people found)."""
        if self.pod:
            if any(len(pc) < 6 for tr in self.pod.get("tracks", []) for pc in tr):
                self.pod = {  # made before borrowed footage could come from around the clip
                    **self.pod,
                    "tracks": [[[*pc[:4], 0, 0] for pc in tr] for tr in self.pod["tracks"]],
                }
            return self.pod
        from cutify.pipeline.render.speakers import fallback_pod

        primary = self.cams.index(self.cam) if self.cam in self.cams else 0
        return fallback_pod(self.duration, self.cams, self.cam_kind, primary)

    def pod_frames(self, scene: Scene) -> list[podtrack.FrameSpec]:
        return podtrack.frame_specs(scene, self.pod_data(), self.src_w, self.src_h)


# ------------------------------------------------------------------ animation exprs
def _scale_expr(ly: Layer) -> tuple[str | None, float]:
    u = f"max(0,t-{ly.start:.3f})"
    parts, mx = [], 1.0
    if ly.anim_in == "pop":
        parts.append(
            f"if(lt({u},0.22),0.3+0.85*{u}/0.22,if(lt({u},0.37),1.15-0.15*({u}-0.22)/0.15,1))"
        )
        mx = 1.15
    elif ly.anim_in == "zoom":
        parts.append(f"if(lt({u},0.3),1.8-0.8*{u}/0.3,1)")
        mx = 1.8
    if ly.loop == "pulse":
        parts.append(f"(1+0.06*sin(2*PI*1.6*{u}))")
        mx *= 1.06
    return ("*".join(parts) if parts else None), mx


def _offset_exprs(ly: Layer) -> tuple[str, str]:
    u = f"max(0,t-{ly.start:.3f})"
    dx, dy = ["0"], ["0"]
    if ly.anim_in in SLIDE:
        ox, oy = SLIDE[ly.anim_in]
        ease = f"(1-pow(1-clip({u}/0.35,0,1),3))"
        if ox:
            dx.append(f"{ox}*(1-{ease})")
        if oy:
            dy.append(f"{oy}*(1-{ease})")
    if ly.loop == "shake":
        dx.append(f"6*sin(2*PI*9*{u})")
        dy.append(f"4*sin(2*PI*13*{u}+1)")
    elif ly.loop == "float":
        dy.append(f"10*sin(2*PI*0.8*{u})")
    return "+".join(dx), "+".join(dy)


def _windows(moments: list[float], length: float) -> str:
    return "+".join(f"between(t,{m:.3f},{m + length:.3f})" for m in moments) or "0"


def _decay(moments: list[float], length: float) -> str:
    return (
        "+".join(f"between(t,{m:.3f},{m + length:.3f})*(1-(t-{m:.3f})/{length})" for m in moments)
        or "0"
    )


# ------------------------------------------------------------------ graph
@dataclass
class Built:
    graph: str
    inputs: list[list[str]]  # extra ffmpeg input args, in order (input 1, 2, ...)


def _game_chain(
    plan: CutPlan, rect: Rect, fit: str, label: str, src: str, view: View | None = None
) -> list[str]:
    if fit == "blur" and view is None:
        return [
            f"{src}split[gb{label}][gf{label}]",
            f"[gb{label}]scale={rect.w}:{rect.h}:force_original_aspect_ratio=increase,"
            f"crop={rect.w}:{rect.h},boxblur=24:2,eq=brightness=-0.14[gbb{label}]",
            f"[gf{label}]scale={rect.w}:{rect.h}:force_original_aspect_ratio=decrease,setsar=1[gff{label}]",
            f"[gbb{label}][gff{label}]overlay=(W-w)/2:(H-h)/2[{label}]",
        ]
    ar = rect.w / rect.h
    ch = plan.src_h
    cw = compose._even(ch * ar)
    if cw > plan.src_w:
        cw = compose._even(plan.src_w)
        ch = compose._even(cw / ar)
    if view is not None:  # framed by hand in the studio: a fixed crop
        vx, vy, vw, vh = view_crop(cw, ch, view, plan.src_w, plan.src_h, min_zoom=1.0)
        return [f"{src}crop={vw}:{vh}:{vx}:{vy},scale={rect.w}:{rect.h},setsar=1[{label}]"]
    keys = track_targets(plan.targets, plan.cuts, min(1.0, cw / plan.src_w))
    x = x_expression(keys, float(plan.src_w))
    y = (plan.src_h - ch) // 2
    return [f"{src}crop={cw}:{ch}:'{x}':{y},scale={rect.w}:{rect.h},setsar=1[{label}]"]


# HDR look (Instagram-style pop): more local contrast, richer colour, a touch of clarity.
# Studio preview approximation: compositor.ts COLOR_FILTERS.hdr
HDR = "eq=contrast=1.1:saturation=1.3:gamma=0.96:brightness=0.015,unsharp=7:7:0.55:5:5:0"


def hd_look(w: int, h: int) -> str:
    """The AI-upscaled cam already has its detail: fit it and finish lightly."""
    return (
        f"scale={w}:{h}:flags=lanczos,setsar=1,"
        "unsharp=5:5:0.35:3:3:0,eq=contrast=1.04:saturation=1.06"
    )


def cam_look(w: int, h: int, enhance: bool) -> str:
    """Facecam crop -> tile: the cam is small in the source and gets enlarged a lot, so
    remove noise first, scale with a sharp filter, then restore detail and contrast."""
    if not enhance:
        return f"scale={w}:{h},setsar=1"
    return (
        f"hqdn3d=1.5:1.5:6:6,scale={w}:{h}:flags=lanczos,setsar=1,"
        "unsharp=5:5:0.9:3:3:0,unsharp=11:11:0.35:5:5:0,eq=contrast=1.06:saturation=1.08"
    )


HIDE_GROW = 1.15  # cam boxes come from the face, so cover a little more of the overlay


def hide_rects(cams: list[Box], src_w: int, src_h: int) -> list[tuple[int, int, int, int]]:
    """Source pixels (x, y, w, h) of each facecam overlay, slightly enlarged."""
    out = []
    for c in cams:
        b = c.expand(HIDE_GROW, HIDE_GROW)
        x, y = int(b.x * src_w), int(b.y * src_h)
        w = compose._even(min(b.w * src_w, src_w - x))
        h = compose._even(min(b.h * src_h, src_h - y))
        if w >= 8 and h >= 8:
            out.append((x, y, w, h))
    return out


def hide_cams(cams: list[Box], src_w: int, src_h: int, src: str, out: str) -> list[str]:
    """Blur the facecam overlays inside the gameplay, so a game crop that reaches a
    corner does not show a second, cut-off copy of the streamer."""
    rects = hide_rects(cams, src_w, src_h)
    if not rects:
        return [f"{src}copy{out}"]
    g = [f"{src}split={len(rects) + 1}[hb]" + "".join(f"[hc{i}]" for i in range(len(rects)))]
    base = "[hb]"
    for i, (x, y, w, h) in enumerate(rects):
        r = max(2, min(20, w // 8, h // 8))
        g.append(f"[hc{i}]crop={w}:{h}:{x}:{y},boxblur={r}:3,eq=brightness=-0.08[hz{i}]")
        nxt = out if i == len(rects) - 1 else f"[hd{i}]"
        g.append(f"{base}[hz{i}]overlay={x}:{y}{nxt}")
        base = nxt
    return g


def _pod_panels(
    scene: Scene,
    plan: CutPlan,
    frames: list[Path],
    add_input: Callable[[list[str]], str],
    size: tuple[int, int],
) -> tuple[list[str], str, int]:
    """Podcast layouts: the background, then each frame's video (podtrack.py) in its
    place. Single Screen gets the gentle push-in on the loud moments."""
    specs = plan.pod_frames(scene)
    if len(frames) != len(specs):
        raise ValueError("the podcast frames were not rendered")
    W, H = size  # noqa: N806
    d, fx = plan.duration, scene.effects
    bg = scene.regions.frame.background.lstrip("#")[:6]
    g = [f"color=c=0x{bg}:s={W}x{H}:r={FPS}:d={d:.3f}[pcv]"]
    base = "[pcv]"
    z = (
        zoom_expression(plan.zoom_peaks, amount=fx.zoom_amount)
        if fx.zoom_punch and scene.template == "pod_single"
        else "1"
    )
    for i, (spec, path) in enumerate(zip(specs, frames, strict=True)):
        r = spec.rect
        chain = f"{add_input(['-i', str(path)])}fps={FPS},setpts=PTS-STARTPTS,"
        chain += f"scale={r.w}:{r.h},setsar=1"
        if z != "1":
            chain += (
                f",scale=w='2*trunc({r.w / 2}*({z}))':h='2*trunc({r.h / 2}*({z}))':"
                f"eval=frame,crop={r.w}:{r.h}"
            )
        g.append(f"{chain}[pf{i}]")
        g.append(f"{base}[pf{i}]overlay={r.x}:{r.y}:eof_action=repeat[pb{i}]")
        base = f"[pb{i}]"
    return g, base, len(specs)


def _pod_rings(
    scene: Scene,
    plan: CutPlan,
    base: str,
    workdir: Path,
    add_image: Callable[[Path], str],
) -> tuple[list[str], str]:
    """A ring lights up around the frame of whoever is talking (2+ frames)."""
    specs = plan.pod_frames(scene)
    if not scene.regions.active_ring or len(specs) < 2:
        return [], base
    g: list[str] = []
    m = raster.RING_MARGIN
    for i, spec in enumerate(specs):
        spans = podtrack.active_spans(plan.pod_data(), spec.person)
        if not spans:
            continue
        path = workdir / f"ring_{i}.png"
        raster.ring_image(scene, spec.rect).save(path)
        on = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in spans)
        g.append(f"{add_image(path)}format=rgba[rg{i}]")
        g.append(
            f"{base}[rg{i}]overlay={spec.rect.x - m}:{spec.rect.y - m}:enable='{on}':"
            f"shortest=1[pr{i}]"
        )
        base = f"[pr{i}]"
    return g, base


def build_graph(
    scene: Scene,
    plan: CutPlan,
    workdir: Path,
    *,
    words: list[CaptionWord],
    keywords: list[str],
    values: dict[str, str | None],
    image_path: Callable[[str], Path | None],
    voice_path: Callable[[str], Path | None] = lambda _: None,
    mono: bool = False,
    pod_frames: list[Path] | None = None,
) -> Built:
    """``pod_frames``: the rendered video of each frame of a podcast layout
    (``podtrack.ensure_frames`` of ``plan.pod_frames(scene)``)."""
    d = plan.duration
    inputs: list[list[str]] = []

    def add_input(args: list[str]) -> str:
        inputs.append(args)
        return f"[{len(inputs)}:v]"

    def add_image(path: Path) -> str:
        return add_input(["-loop", "1", "-framerate", str(FPS), "-t", f"{d:.3f}", "-i", str(path)])

    def add_audio(path: Path) -> str:
        inputs.append(["-i", str(path)])
        return f"[{len(inputs)}:a]"

    W, H = design_size(scene)  # noqa: N806  (drawn at this size, scaled to the canvas at the end)
    fx = scene.effects
    pod = scene.template in PODCAST_TEMPLATES
    if pod:
        g, base, n_frame = _pod_panels(scene, plan, pod_frames or [], add_input, (W, H))
    else:
        all_cams = plan.cam_list(scene.template)
        p = panels(scene, len(all_cams))
        fit = scene.regions.fit if scene.template in FIT_TEMPLATES else "fill"
        cams = all_cams if "cam" in p else []
        cam_rects = tiles(scene, p["cam"], len(cams)) if cams else []
        g = [
            f"[0:v]fps={FPS},split={1 + len(cams)}[sg]"
            + "".join(f"[sc{i}]" for i in range(len(cams)))
        ]
        game_src = "[sg]"
        if cams and plan.cam_kind == "overlay":  # the cams have their own panel: blur them here
            g += hide_cams(plan.cams, plan.src_w, plan.src_h, "[sg]", "[sgh]")
            game_src = "[sgh]"
        gr = p["game"]
        z = zoom_expression(plan.zoom_peaks, amount=fx.zoom_amount) if fx.zoom_punch else "1"
        if z != "1":  # punch-in on the gameplay only (frames and the facecam stay put)
            g += _game_chain(plan, gr, fit, "game0", game_src, scene.regions.views.get("game"))
            g.append(
                f"[game0]scale=w='2*trunc({gr.w / 2}*({z}))':h='2*trunc({gr.h / 2}*({z}))':"
                f"eval=frame,crop={gr.w}:{gr.h}[game]"
            )
        else:
            g += _game_chain(plan, gr, fit, "game", game_src, scene.regions.views.get("game"))
        full = p["game"] == Rect(0, 0, W, H)
        if full:
            base = "[game]"
        else:
            bg = scene.regions.frame.background.lstrip("#")[:6]
            g.append(f"color=c=0x{bg}:s={W}x{H}:r={FPS}:d={d:.3f}[canvas]")
            g.append(f"[canvas][game]overlay={p['game'].x}:{p['game'].y}:shortest=1[b0]")
            base = "[b0]"
        reg = scene.regions
        swap = (
            reg.cam_bg != "original"
            and plan.matte is not None
            and plan.cam_kind in ("overlay", "camera")
            and bool(cams)
        )
        if swap:
            assert plan.matte is not None
            mt = add_input(["-i", str(plan.matte)])
            labels = "".join(f"[mt{i}]" for i in range(len(cams)))
            g.append(f"{mt}fps={FPS},format=gray,split={len(cams)}{labels}")
        for i, (cam, r) in enumerate(zip(cams, cam_rects, strict=True)):
            rect = cover_crop(
                (cam.x, cam.y, cam.w, cam.h), r.w / r.h, plan.src_w, plan.src_h, CAM_MAX_GROW
            )
            if (cv := reg.views.get(f"cam{i}")) is not None:  # type: ignore[call-overload]
                rect = view_crop(rect[2], rect[3], cv, plan.src_w, plan.src_h)
            x, y, cw, ch = rect
            hd = plan.hd_for(cam) if reg.cam_enhance else None
            hq = hd_crop(rect, hd[1]) if hd else None
            if hd and hq:
                hd_in = add_input(["-i", str(hd[0])])
                hx, hy, hw, hh = hq
                g.append(f"[sc{i}]nullsink")
                g.append(f"{hd_in}fps={FPS},crop={hw}:{hh}:{hx}:{hy},{hd_look(r.w, r.h)}[cc{i}]")
            else:
                look = cam_look(r.w, r.h, reg.cam_enhance)
                g.append(f"[sc{i}]crop={cw}:{ch}:{x}:{y},{look}[cc{i}]")
            if swap:
                qx, qy, qw, qh = matte_crop(rect, plan.src_w, plan.src_h, *plan.matte_size)
                g.append(
                    f"[mt{i}]crop={qw}:{qh}:{qx}:{qy},scale={r.w}:{r.h}:flags=bilinear,"
                    f"boxblur=1:1[mk{i}]"
                )
                if reg.cam_bg in BLUR_BACKGROUNDS:
                    rad = max(
                        2, min(BLUR_BACKGROUNDS[reg.cam_bg] * r.w // 1080, r.w // 8, r.h // 8)
                    )
                    g.append(f"[cc{i}]split[cp{i}][cb{i}]")
                    g.append(f"[cb{i}]boxblur={rad}:3,eq=brightness=-0.03[bg{i}]")
                    person = f"[cp{i}]"
                else:
                    pic = workdir / f"cam_bg_{reg.cam_bg}_{r.w}x{r.h}.png"
                    raster.cam_background(reg.cam_bg, r.w, r.h).save(pic)
                    g.append(f"{add_image(pic)}format=yuv420p,setsar=1[bg{i}]")
                    person = f"[cc{i}]"
                g.append(f"{person}format=rgba[cr{i}]")
                g.append(f"[cr{i}][mk{i}]alphamerge[pa{i}]")
                g.append(f"[bg{i}][pa{i}]overlay=0:0:shortest=1,format=yuv420p[camraw{i}]")
            else:
                g.append(f"[cc{i}]copy[camraw{i}]")
            if scene.template == "floating_facecam":
                mask = workdir / "cam_mask.png"
                raster.cam_mask(r.w, scene.regions.cam.shape).save(mask)
                m = add_image(mask)
                g.append(f"{m}format=gray[cm{i}]")
                g.append(f"[camraw{i}]format=rgba[camrgba{i}]")
                g.append(f"[camrgba{i}][cm{i}]alphamerge[cam{i}]")
            else:
                g.append(f"[camraw{i}]copy[cam{i}]")
            g.append(f"{base}[cam{i}]overlay={r.x}:{r.y}:shortest=1[b1_{i}]")
            base = f"[b1_{i}]"

        n_frame = len(cams)
    moments = [m for m in fx.moments if 0 <= m < d]
    chain = []
    if fx.color == "vivid":
        chain.append("eq=saturation=1.22:contrast=1.05")
    elif fx.color == "hdr":
        chain.append(HDR)
    elif fx.color == "cinematic":
        chain.append("eq=saturation=1.1:contrast=1.12:brightness=-0.02")
        chain.append("colorbalance=rs=-0.04:bs=0.06:rh=0.06:bh=-0.05")
    if chain:
        g.append(f"{base}{','.join(chain)}[graded]")
        base = "[graded]"

    frame = raster.frame_image(scene, n_frame)
    if frame is not None:
        fpath = workdir / "frame.png"
        frame.save(fpath)
        f = add_image(fpath)
        g.append(f"{base}{f}overlay=0:0:shortest=1[framed]")
        base = "[framed]"
    if pod:
        rings, base = _pod_rings(scene, plan, base, workdir, add_image)
        g += rings
    if fx.speed_lines and moments:
        spath = workdir / "speed_lines.png"
        raster.speed_lines(W, H).save(spath)
        s = add_image(spath)
        g.append(f"{base}{s}overlay=0:0:enable='{_windows(moments, 0.45)}':shortest=1[speed]")
        base = "[speed]"

    if scene.captions.visible and words:
        ass = workdir / "captions.ass"
        ass.write_text(
            captions.build_ass(
                words,
                settings=scene.captions.model_dump(),
                keywords=keywords,
                duration=d,
                size=(W, H),
            ),
            encoding="utf-8",
        )
        g.append(f"{base}subtitles=filename={ass.name}[capt]")
        base = "[capt]"

    def raster_layer(ly: Layer) -> Any:
        if ly.kind == "image":
            src = image_path(ly.asset_id or "")
            return raster.render_image_layer(ly, src, W) if src is not None else None
        text = fill_text(ly.text, values)
        return raster.render_text_layer(ly, text, W) if text else None

    def overlay_layer(ly: Layer, tag: str) -> None:
        nonlocal base
        if not ly.visible or ly.start >= d:
            return
        end = min(d, ly.end) if ly.end is not None else d
        if end - ly.start < 0.05:
            return
        if ly.kind == "bar":  # track + a fill that grows from start to end
            bw, bh = compose._even(ly.max_width * W), compose._even(ly.size)
            bx, by = round(ly.x * W - bw / 2), round(ly.y * H - bh / 2)
            track = ly.shape_color.lstrip("#")
            track = f"0x{track[:6]}@{int(track[6:8] or 'FF', 16) / 255:.2f}"
            fill = f"0x{ly.color.lstrip('#')[:6]}"
            span = max(0.05, end - ly.start)
            g.append(f"color=c={track}:s={bw}x{bh}:r={FPS}:d={d:.3f},format=rgba[bt{tag}]")
            g.append(f"color=c={fill}:s={bw}x{bh}:r={FPS}:d={d:.3f},format=rgba[bf{tag}]")
            g.append(
                f"[bt{tag}][bf{tag}]overlay=x='-w+w*clip((t-{ly.start:.3f})/{span:.3f},0,1)':"
                f"y=0:eval=frame[l{tag}]"
            )
            g.append(
                f"{base}[l{tag}]overlay=x={bx}:y={by}:"
                f"enable='between(t,{ly.start:.3f},{end:.3f})':shortest=1[o{tag}]"
            )
            base = f"[o{tag}]"
            return
        img = raster_layer(ly)
        if img is None:
            return
        lpath = workdir / f"layer_{tag}.png"
        img.save(lpath)
        inp = add_image(lpath)
        f_chain = ["format=rgba"]
        a_in = ALPHA_IN.get(ly.anim_in, 0.2)  # slides fade in over 0.2 s
        if a_in > 0:
            f_chain.append(f"fade=t=in:st={ly.start:.3f}:d={a_in}:alpha=1")
        if ly.anim_out == "fade" and ly.end is not None and end - ly.start > 0.4:
            f_chain.append(f"fade=t=out:st={end - 0.25:.3f}:d=0.25:alpha=1")
        sexpr, mx = _scale_expr(ly)
        pw, ph = img.width, img.height
        if sexpr:
            pw, ph = compose._even(img.width * mx + 4), compose._even(img.height * mx + 4)
            f_chain.append(
                f"scale=w='max(2,trunc(iw*({sexpr})/2)*2)':h='max(2,trunc(ih*({sexpr})/2)*2)'"
                ":eval=frame"
            )
            f_chain.append(
                f"pad=w={pw}:h={ph}:x='(ow-iw)/2':y='(oh-ih)/2':color=0x00000000:eval=frame"
            )
        g.append(f"{inp}{','.join(f_chain)}[l{tag}]")
        dx, dy = _offset_exprs(ly)
        cx, cy = round(ly.x * W - pw / 2), round(ly.y * H - ph / 2)
        g.append(
            f"{base}[l{tag}]overlay=x='{cx}+{dx}':y='{cy}+{dy}':eval=frame:"
            f"enable='between(t,{ly.start:.3f},{end:.3f})':shortest=1[o{tag}]"
        )
        base = f"[o{tag}]"

    for i, ly in enumerate(scene.layers):
        overlay_layer(ly, f"{i:02d}")

    # ---- meme visuals that change the picture (before branding: the watermark
    # and the progress bar stay put)
    memes = [m for m in scene.audio.memes if 0 <= m.t < d]
    mz = [m.t for m in memes if m.visual == "zoom"]
    if mz:
        z = zoom_expression(mz, amount=MEME_ZOOM, rise=0.12, hold=0.7, fall=0.3)
        g.append(
            f"{base}scale=w='2*trunc({W / 2}*({z}))':h='2*trunc({H / 2}*({z}))':eval=frame,"
            f"crop={W}:{H}[mz]"
        )
        base = "[mz]"
    mv = [m.t for m in memes if m.visual == "vignette"]
    if mv:
        vpath = workdir / "meme_vignette.png"
        raster.meme_vignette(W, H).save(vpath)
        g.append(f"{add_image(vpath)}format=rgba[mvg]")
        g.append(f"{base}[mvg]overlay=0:0:enable='{_windows(mv, MEME_VIGNETTE_S)}':shortest=1[mvo]")
        base = "[mvo]"

    # ---- branding (brand.py): watermark -> end card -> progress bar
    bd = scene.brand
    wm = brand.watermark_layer(bd.watermark)
    wm_img = raster_layer(wm) if wm is not None else None
    if wm_img is not None:
        wpath = workdir / "watermark.png"
        wm_img.save(wpath)
        wx, wy = brand.watermark_xy(bd.watermark.position, wm_img.width, wm_img.height, W, H)
        g.append(f"{add_image(wpath)}format=rgba[wm]")
        g.append(f"{base}[wm]overlay=x='{wx}':y='{wy}':eval=frame:shortest=1[bwm]")
        base = "[bwm]"
    ec = bd.end_card
    if ec.visible:
        t0 = brand.end_card_start(ec, d)
        if ec.dim > 0:
            g.append(
                f"color=c=black@{ec.dim:g}:s={W}x{H}:r={FPS}:d={d:.3f},format=rgba,"
                f"fade=t=in:st={t0:.3f}:d={brand.FADE_S}:alpha=1[ecd]"
            )
            g.append(f"{base}[ecd]overlay=0:0:enable='gte(t,{t0:.3f})':shortest=1[bec]")
            base = "[bec]"
        for j, ly in enumerate(brand.end_card_layers(ec, d)):
            overlay_layer(ly, f"e{j}")
    pb = bd.progress
    if pb.visible:
        y = 0 if pb.position == "top" else H - pb.height
        if pb.track:
            g.append(
                f"{base}drawbox=x=0:y={y}:w={W}:h={pb.height}:"
                f"color=black@{brand.TRACK_ALPHA}:t=fill[bpt]"
            )
            base = "[bpt]"
        col = pb.color.lstrip("#")[:6]
        g.append(f"color=c=0x{col}:s={W}x{pb.height}:r={FPS}:d={d:.3f}[pbar]")
        g.append(f"{base}[pbar]overlay=x='-w+W*t/{d:.3f}':y={y}:eval=frame:shortest=1[bpb]")
        base = "[bpb]"

    post = []
    shakes = [_decay(moments, 0.35)] if fx.shake and moments else []
    if ms := [m.t for m in memes if m.visual == "shake"]:
        shakes.append(_decay(ms, MEME_SHAKE_S))
    if shakes:
        k = "+".join(shakes)
        post.append(
            f"crop=w={W - 48}:h={H - 48}:x='24+18*sin(75*t)*min(1,{k})':"
            f"y='24+14*sin(61*t+1)*min(1,{k})',scale={W}:{H}"
        )
    flashes = [_decay(moments, 0.15)] if fx.flash and moments else []
    if mf := [m.t for m in memes if m.visual == "flash"]:
        flashes.append(_decay(mf, MEME_FLASH_S))
    if flashes:
        post.append(f"eq=brightness='0.3*min(2,{'+'.join(flashes)})':eval=frame")
    if fx.glitch and moments:
        post.append(f"rgbashift=rh=14:bh=-14:enable='{_windows(moments, 0.12)}'")
    out_w, out_h = scene.canvas.w, scene.canvas.h
    if (out_w, out_h) != (W, H):  # the chosen size (custom or a preset != design size)
        post.append(f"scale={out_w}:{out_h}:flags=lanczos,setsar=1")
    post.append("format=yuv420p")
    g.append(f"{base}{','.join(post)}[v]")
    g += audio_graph(scene, plan, d, workdir, add_audio, voice_path, mono)
    return Built(";\n".join(g), inputs)


def voice_gain_expr(spans: list[tuple[float, float]], duck_db: float) -> str:
    """ffmpeg volume expression: 1 outside the voice-overs, ``duck_db`` inside, with
    VOICE_RAMP_S fades. The studio preview uses the same curve (voiceGainAt)."""
    g = 10 ** (duck_db / 20)
    r = VOICE_RAMP_S
    ins = [f"clip(min((t-{a - r:.3f})/{r},({b + r:.3f}-t)/{r}),0,1)" for a, b in spans]
    inside = ins[0]
    for e in ins[1:]:
        inside = f"max({inside},{e})"
    return f"1-{1 - g:.4f}*{inside}"


def audio_graph(
    scene: Scene,
    plan: CutPlan,
    d: float,
    workdir: Path,
    add_audio: Callable[[Path], str],
    voice_path: Callable[[str], Path | None] = lambda _: None,
    mono: bool = False,
) -> list[str]:
    """Speech (cleaned, -14 LUFS) -> music bed ducked under the speech -> both dip
    under the voice-over takes -> meme sounds and the takes at their times -> one
    -1 dBFS limiter. Without music, memes or takes this is the plain speech chain,
    exactly as before."""
    speech = f"[0:a]{audio_chain(plan.measured)}"
    a = scene.audio
    # a sound file the user has since removed is left out, not a failed render
    memes = [m for m in a.memes if 0 <= m.t < d and audiofx.has_sfx(m.sfx)]
    voices = [(v, p) for v in a.voices if 0 <= v.t < d and (p := voice_path(v.asset_id))]
    mu = a.music
    if not memes and not voices and mu.bed == "none":
        return [f"{speech}[a]"]
    # the clip's own layout: a mono clip stays mono (an upmix would make the streamer 3 dB
    # quieter), a stereo one keeps its stereo
    layout = "mono" if mono else "stereo"
    fmt = f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts={layout}"
    g = [f"{speech},{fmt}[sp]"]
    clip = ["[sp]"]  # what the streamer's video sounds like (speech + music)
    if mu.bed != "none":
        path = audiofx.write_wav(audiofx.bed(mu.bed, d), workdir / f"music_{mu.bed}.wav")
        g.append(f"{add_audio(path)}{fmt},volume={mu.volume:g}dB[mus]")
        if mu.duck:
            g.append("[sp]asplit=2[sp1][spk]")
            g.append(
                "[mus][spk]sidechaincompress=threshold=0.015:ratio=8:attack=20:release=400[musd]"
            )
            clip = ["[sp1]", "[musd]"]
        else:
            clip.append("[mus]")
    mix = clip
    if voices:
        spans = [(v.t, min(d, v.t + v.seconds)) for v, _ in voices]
        joined = (
            f"{''.join(clip)}amix=inputs={len(clip)}:duration=first:normalize=0,"
            if len(clip) > 1
            else f"{clip[0]}"
        )
        g.append(f"{joined}volume='{voice_gain_expr(spans, a.voice_duck)}':eval=frame[clip]")
        mix = ["[clip]"]
    for i, m in enumerate(memes):
        path = workdir / f"sfx_{m.sfx}.wav"
        if not path.exists():
            audiofx.write_wav(audiofx.sfx(m.sfx), path)
        hit = audiofx.sfx_hit(m.sfx)
        trim = f"atrim=start={hit - m.t:.3f},asetpts=PTS-STARTPTS," if m.t < hit else ""
        ms = max(0, round((m.t - hit) * 1000))
        g.append(
            f"{add_audio(path)}{fmt},{trim}adelay={ms}:all=1,volume={SFX_DB + m.volume:g}dB[sx{i}]"
        )
        mix.append(f"[sx{i}]")
    # a take is mono: in a stereo mix it goes to both sides at full level (an upmix
    # would take 3 dB off and leave the voice under the clip)
    up = "" if mono else "pan=stereo|c0=c0|c1=c0,"
    for i, (v, path) in enumerate(voices):
        ms = round(v.t * 1000)
        g.append(f"{add_audio(path)}{up}{fmt},adelay={ms}:all=1,volume={v.volume:g}dB[vo{i}]")
        mix.append(f"[vo{i}]")
    g.append(
        f"{''.join(mix)}amix=inputs={len(mix)}:duration=first:normalize=0:dropout_transition=0,"
        "alimiter=limit=0.891:level=false,aresample=48000[a]"
    )
    return g


def render_scene(
    edited: Path,
    scene: Scene,
    plan: CutPlan,
    out: Path,
    *,
    words: list[CaptionWord],
    keywords: list[str],
    values: dict[str, str | None],
    image_path: Callable[[str], Path | None],
    voice_path: Callable[[str], Path | None] = lambda _: None,
    on_progress: Callable[[float], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    workdir = out.parent
    # keep the clip's own layout: a mono clip stays mono (an upmix would cost 3 dB)
    mono = next(
        (s.channels == 1 for s in ffmpeg.probe(edited).streams if s.codec_type == "audio"), False
    )
    frames = None
    if scene.template in PODCAST_TEMPLATES:  # each frame's video first (podtrack.py)
        frames = podtrack.ensure_frames(
            edited,
            plan.pod_frames(scene),
            edited.parent / "frames",
            is_cancelled=is_cancelled,
        )
    built = build_graph(
        scene,
        plan,
        workdir,
        words=words,
        keywords=keywords,
        values=values,
        image_path=image_path,
        voice_path=voice_path,
        mono=mono,
        pod_frames=frames,
    )
    gfile = workdir / f"{out.stem}.graph.txt"
    gfile.write_text(built.graph, encoding="utf-8")
    ffmpeg.run_ffmpeg(
        [
            "-i",
            str(edited),
            *[a for inp in built.inputs for a in inp],
            "-/filter_complex",
            gfile.name,
            "-map",
            "[v]",
            "-map",
            "[a]",
            *compose.video_encoder(),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            "-t",
            f"{plan.duration:.3f}",
            out.name,
        ],
        duration_s=plan.duration,
        on_progress=on_progress,
        is_cancelled=is_cancelled,
        cwd=workdir,
    )


def peak_time(plan: CutPlan) -> float:
    return plan.zoom_peaks[0] if plan.zoom_peaks else plan.duration / 2
