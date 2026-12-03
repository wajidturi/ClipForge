"""Podcast frames: what each frame of a podcast layout shows, piece by piece, and
the frame videos rendered from that.

A *piece* is a stretch of the Short shown from one place of the edited clip (or of
the footage around it, ``context.mp4``: people listening): output time [t0, t1),
source time src0 at t0 (backwards pieces count down from src0 + their length), and
the crop of the source around a face (or no crop: the whole picture, fitted on a
blurred copy, for shots with nobody in them).

- Single Screen: one frame, the pieces of ``pod["single"]``. Inside a shot the crop
  keeps one size, so a change of speaker is a smooth camera move (PAN_S, eased); a
  cut in the source stays a cut.
- Double / Triple Screen: one frame per person, the pieces of ``pod["tracks"][p]``.

Every person's crop can be adjusted in the studio (``regions.views["cam<k>"]``): the
offset moves the picture inside the frame, the zoom brings it closer or further. The
frames themselves never move.

The browser preview (frontend studio/podcast.ts) has a line-by-line port of
``face_crop``, ``single_pieces``, ``person_pieces`` and ``frame_people``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cutify.core import ffmpeg
from cutify.pipeline.render.reframe import Box
from cutify.pipeline.render.scene import POD_PANELS, Rect, Scene, View, even, pod_rects

FPS = 30
FACE_ROOM = 3.2  # crop height in face heights: head and shoulders
FACE_AT = 0.42  # the face centre sits this far down the crop
MAX_UPSCALE = 2.0  # never enlarge the source more than this (sharper, if wider)
MIN_CROP = 0.35  # nor crop less than this share of the source height
PAN_S = 0.5  # Single Screen: a change of speaker inside a shot is a move this long
KEEP_FILES = 12  # frame videos kept per cut (other templates, other crops)
CONTEXT_NAME = "context.mp4"  # the footage around the clip, next to edited.mkv

Crop = tuple[int, int, int, int]


@dataclass(frozen=True)
class Piece:
    t0: float
    t1: float
    src0: float
    crop: Crop | None  # None: the whole picture, fitted on a blur
    pan_from: Crop | None = None  # Single Screen: eased move from this crop
    file: int = 0  # 0: the clip, 1: the footage around it (speakers.py ``ctx``)
    rev: bool = False  # plays backwards, from src0 + its length to src0


# ------------------------------------------------------------------ crops
def face_of(pod: dict[str, Any], shot: int, person: int, file: int = 0) -> Box | None:
    faces = pod.get("faces", []) if file == 0 else (pod.get("ctx") or {}).get("faces", [])
    for s, p, x, y, w, h in faces:
        if s == shot and p == person:
            return Box(x, y, w, h)
    return None


def shot_face_h(pod: dict[str, Any], shot: int) -> float | None:
    """The size of faces in a shot (the biggest): Single Screen keeps one crop size
    per shot, so moving from one person to the other is a pan, not a zoom."""
    hs = [h for s, _, _, _, _, h in pod.get("faces", []) if s == shot]
    return max(hs) if hs else None


def face_crop(
    box: Box,
    aspect: float,
    src_w: int,
    src_h: int,
    out_h: int,
    view: View | None = None,
    face_h: float | None = None,
) -> Crop:
    """Source crop (x, y, w, h px) of aspect w/h framing a face: head and shoulders,
    the face a little above the middle; never enlarged more than MAX_UPSCALE (small
    faces get a wider shot instead of a blurry one). ``view`` (studio): offset
    (x/y - 0.5, fractions of the source) and zoom of this person's picture."""
    ch = (face_h or box.h) * src_h * FACE_ROOM
    floor = min(src_h, max(MIN_CROP * src_h, out_h / MAX_UPSCALE))
    ch = min(max(ch, floor), src_h)
    cw = ch * aspect
    if cw > src_w:
        cw, ch = src_w, src_w / aspect
    if view is not None and view.zoom != 1:
        cw, ch = cw / view.zoom, ch / view.zoom
        if cw > src_w:
            cw, ch = src_w, src_w / aspect
        if ch > src_h:
            cw, ch = src_h * aspect, src_h
    dx = (view.x - 0.5) if view else 0.0
    dy = (view.y - 0.5) if view else 0.0
    cx = (box.x + box.w / 2 + dx) * src_w
    cy = (box.y + box.h / 2 + dy) * src_h + (0.5 - FACE_AT) * ch
    w, h = even(cw), even(ch)
    x = min(max(cx - w / 2, 0.0), src_w - w)
    y = min(max(cy - h / 2, 0.0), src_h - h)
    return int(x), int(y), w, h


def _view(views: dict[str, View], person: int) -> View | None:
    return views.get(f"cam{person}")


# ------------------------------------------------------------------ pieces
def single_pieces(
    pod: dict[str, Any], rect: Rect, src_w: int, src_h: int, views: dict[str, View]
) -> list[Piece]:
    out: list[Piece] = []
    aspect = rect.w / rect.h
    for t0, t1, person, shot in pod.get("single", []):
        box = face_of(pod, shot, person) if person >= 0 else None
        if box is None:
            out.append(Piece(t0, t1, t0, None))
            continue
        crop = face_crop(
            box, aspect, src_w, src_h, rect.h, _view(views, person), shot_face_h(pod, shot)
        )
        prev = out[-1] if out else None
        pan = None
        if (
            prev is not None
            and prev.crop is not None
            and abs(prev.t1 - t0) < 1e-3
            and abs(prev.src0 + (prev.t1 - prev.t0) - t0) < 1e-3  # same shot, live
            and prev.crop[2:] == crop[2:]
            and prev.crop != crop
            and _same_shot(pod, prev.t0, t0)
        ):
            pan = prev.crop
        out.append(Piece(t0, t1, t0, crop, pan))
    return out


def _same_shot(pod: dict[str, Any], a: float, b: float) -> bool:
    for s0, s1 in pod.get("shots", []):
        if s0 <= a < s1:
            return bool(s0 <= b < s1)
    return False


def person_pieces(
    pod: dict[str, Any],
    person: int,
    rect: Rect,
    src_w: int,
    src_h: int,
    views: dict[str, View],
) -> list[Piece]:
    tracks = pod.get("tracks", [])
    if not 0 <= person < len(tracks):
        return []
    out = []
    for t0, t1, src0, shot, *more in tracks[person]:
        file, rev = (int(more[0]), bool(more[1])) if len(more) >= 2 else (0, False)
        box = face_of(pod, shot, person, file)
        crop = (
            face_crop(box, rect.w / rect.h, src_w, src_h, rect.h, _view(views, person))
            if box is not None
            else None
        )
        if round(t1 * FPS) > round(t0 * FPS):  # a sliver adds no frame
            out.append(Piece(t0, t1, src0, crop, file=file, rev=rev))
    return out


def frame_people(scene: Scene, pod: dict[str, Any]) -> list[int]:
    """Who is in each frame of a Double / Triple Screen: the user's choice
    (``regions.people``), else the people who matter most in this clip - talking
    counts double, being on screen (real footage instead of borrowed) counts too -
    in the order of how much they talk."""
    people = pod.get("people", [])
    n = len(people)
    want = min(POD_PANELS.get(scene.template, 1), n)
    chosen: list[int] = []
    for p in scene.regions.people:
        if 0 <= p < n and p not in chosen:
            chosen.append(p)
    weight = sorted(range(n), key=lambda p: -(people[p]["talk"] + 0.5 * people[p]["seen"]))
    auto = sorted([q for q in weight if q not in chosen][: max(0, want - len(chosen))])
    return (chosen + auto)[:want]


@dataclass(frozen=True)
class FrameSpec:
    rect: Rect
    person: int  # -1: Single Screen (whoever talks)
    pieces: list[Piece]


def frame_specs(scene: Scene, pod: dict[str, Any], src_w: int, src_h: int) -> list[FrameSpec]:
    views: dict[str, View] = {str(k): v for k, v in scene.regions.views.items()}
    if scene.template == "pod_single":
        rect = pod_rects(scene, 1)[0]
        return [FrameSpec(rect, -1, single_pieces(pod, rect, src_w, src_h, views))]
    people = frame_people(scene, pod)
    if not people:  # nobody found: one frame with the whole picture
        rect = pod_rects(scene, 1)[0]
        d = pod["shots"][-1][1] if pod.get("shots") else 0.0
        return [FrameSpec(rect, -1, [Piece(0.0, d, 0.0, None)])]
    rects = pod_rects(scene, len(people))
    return [
        FrameSpec(r, p, person_pieces(pod, p, r, src_w, src_h, views))
        for r, p in zip(rects, people, strict=True)
    ]


def active_spans(pod: dict[str, Any], person: int) -> list[tuple[float, float]]:
    """When person p talks (the ring around their frame)."""
    return [(a, b) for a, b, p in pod.get("turns", []) if p == person and b - a > 0.05]


# ------------------------------------------------------------------ rendering
def _crop_filter(pc: Piece) -> str:
    assert pc.crop is not None
    x, y, w, h = pc.crop
    if pc.pan_from is None:
        return f"crop={w}:{h}:{x}:{y}"
    ax, ay = pc.pan_from[0], pc.pan_from[1]
    e = f"(clip(t/{PAN_S},0,1)*clip(t/{PAN_S},0,1)*(3-2*clip(t/{PAN_S},0,1)))"
    return f"crop={w}:{h}:'{ax}+({x - ax})*{e}':'{ay}+({y - ay})*{e}'"


def piece_graph(pc: Piece, w: int, h: int) -> str:
    head = "[0:v]setpts=PTS-STARTPTS,fps=30"
    if pc.rev and pc.crop is not None:  # only its frames, small, then backwards
        n = frames_of(pc.t0, pc.t1)
        return (
            f"{head},trim=end_frame={n},{_crop_filter(pc)},scale={w}:{h}:flags=lanczos,"
            "setsar=1,format=yuv420p,reverse,setpts=PTS-STARTPTS[v]"
        )
    if pc.crop is None:
        return (
            f"{head},split[a][b];"
            f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            "boxblur=24:2,eq=brightness=-0.14[bg];"
            f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[fg];"
            "[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]"
        )
    return f"{head},{_crop_filter(pc)},scale={w}:{h}:flags=lanczos,setsar=1,format=yuv420p[v]"


def frames_of(t0: float, t1: float) -> int:
    return max(1, round(t1 * FPS) - round(t0 * FPS))


def spec_key(spec: FrameSpec, sources: list[Path]) -> str:
    files = [(p.name, p.stat().st_size, int(p.stat().st_mtime)) for p in sources if p.exists()]
    raw = json.dumps([asdict(spec), files], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:16]


def sources_of(edited: Path) -> list[Path]:
    """The videos pieces come from: the clip, and the footage around it if made."""
    ctx = edited.parent / CONTEXT_NAME
    return [edited, ctx] if ctx.exists() else [edited]


def render_frame(
    sources: list[Path],
    spec: FrameSpec,
    out: Path,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    """One video for a frame: each piece cut, cropped and scaled on its own (the
    pieces jump around in the source), then joined without re-encoding."""
    work = out.with_suffix(".parts")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    w, h = spec.rect.w, spec.rect.h

    def one(i: int, pc: Piece) -> Path:
        dst = work / f"{i:03d}.mp4"
        ffmpeg.run_ffmpeg(
            [
                "-ss",
                f"{max(0.0, pc.src0):.3f}",
                "-i",
                str(sources[pc.file if pc.file < len(sources) else 0]),
                "-/filter_complex",
                str(_graph_file(work, i, piece_graph(pc, w, h))),
                "-map",
                "[v]",
                "-frames:v",
                str(frames_of(pc.t0, pc.t1)),
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                "-r",
                str(FPS),
                "-video_track_timescale",
                "15360",
                str(dst),
            ],
            is_cancelled=is_cancelled,
        )
        return dst

    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            parts = list(pool.map(lambda a: one(*a), enumerate(spec.pieces)))
        lst = work / "list.txt"
        lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), "utf-8")
        tmp = out.with_suffix(".tmp.mp4")
        ffmpeg.run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(tmp)])
        tmp.replace(out)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _graph_file(work: Path, i: int, graph: str) -> Path:
    p = work / f"{i:03d}.graph.txt"
    p.write_text(graph, encoding="utf-8")
    return p


def ensure_frames(
    edited: Path,
    specs: list[FrameSpec],
    cache: Path,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Path]:
    """The video of every frame, rendered once per crop setup (kept in ``cache``)."""
    cache.mkdir(parents=True, exist_ok=True)
    sources = sources_of(edited)
    out = []
    for i, spec in enumerate(specs):
        path = cache / f"{spec_key(spec, sources)}.mp4"
        if not path.exists():
            if on_progress:
                on_progress(i, len(specs))
            render_frame(sources, spec, path, is_cancelled=is_cancelled)
        path.touch()
        out.append(path)
    old = sorted(cache.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in old[KEEP_FILES:]:
        if p not in out:
            p.unlink(missing_ok=True)
    return out
