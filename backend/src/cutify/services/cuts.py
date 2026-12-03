"""The *cut*: the slow, template-independent half of a render, cached on disk.

segment -> EDL edit (pauses out) -> face/facecam/motion analysis -> loudness ->
browser preview proxy. Stored in ``renders/<short>/cuts/<key>/`` where the key
hashes the source, the range and the EDL, so any number of re-renders with other
templates, captions or stickers reuse it and only run the fast compose stage.

``cut.json`` holds everything the compose stage and the studio's live preview
need: source size, duration, facecam box, per-sample tracking targets, scene cuts,
zoom peaks, loudness, caption words (output time, with their stable keys) and a
suggested reaction phrase.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete

from cutify.core import ffmpeg, gpu
from cutify.core.config import get_settings
from cutify.core.hashing import sha256_file
from cutify.core.logging import get_logger
from cutify.db.enums import AssetKind, AssetOwner
from cutify.db.models import MediaAsset
from cutify.db.session import get_sessionmaker
from cutify.jobs.registry import JobContext
from cutify.pipeline.render import camhd, compose, matte, podtrack, reframe, speakers
from cutify.pipeline.render import scene as sc
from cutify.pipeline.render.edl import (
    CaptionWord,
    Edl,
    Span,
    build_edl,
    keyed_words_parts,
    map_parts,
    part_bounds,
)
from cutify.pipeline.render.effects import audio_chain, measure_loudness, pick_peaks
from cutify.pipeline.render.reframe import Box
from cutify.pipeline.render.scene_render import CutPlan
from cutify.pipeline.signals import vision as vision_sig
from cutify.services import segments

log = get_logger(__name__)
CUT_VERSION = 4  # 2: 1080p preview; 3: every person / facecam; 4: person cut-out (matte)
KEEP_CUTS = 2
PAD_S = 2.0
REACTIONS = [
    "oh my god",
    "oh my gosh",
    "no way",
    "let's go",
    "lets go",
    "what the",
    "holy",
    "are you kidding",
    "insane",
    "unbelievable",
    "bro",
    "wow",
    "yes",
    "what",
]


@dataclass
class Cut:
    key: str
    dir: Path
    edited: Path
    preview: Path
    data: dict[str, Any]

    @property
    def plan(self) -> CutPlan:
        d = self.data
        cams, primary, kind = cam_boxes(d)
        return CutPlan(
            d["src_w"],
            d["src_h"],
            d["duration"],
            cams[primary],
            [(t, x) for t, x in d["targets"]],
            d["cuts"],
            d["zoom_peaks"],
            d.get("measured"),
            cams=cams,
            cam_kind=kind,
            pod=d.get("pod"),
            matte=self.dir / "matte.mp4" if d.get("matte") else None,
            matte_size=tuple(d["matte"]["size"]) if d.get("matte") else (0, 0),
            camhd=[
                (self.dir / e["file"], camhd.HDRegion(*e["region"], *e["size"])) if e else None
                for e in d.get("camhd") or []
            ],
        )

    def keyed(self) -> list[tuple[CaptionWord, str]]:
        return [(CaptionWord(a, b, t), k) for a, b, t, k in self.data["words"]]


def cam_boxes(d: dict[str, Any]) -> tuple[list[Box], int, str]:
    """What a facecam panel shows: (boxes left to right, main one, kind).

    kind: ``overlay`` (streamer facecams), ``camera`` (people on the main camera) or
    ``action`` (nobody found: a close-up of the action, so every template still works).
    Cuts made before v3 only know one facecam box."""
    if d.get("cams"):
        cams = [Box(*b) for b in d["cams"]]
        return cams, min(int(d.get("primary") or 0), len(cams) - 1), d.get("cam_kind") or "overlay"
    if d.get("cam"):
        return [Box(*d["cam"])], 0, "overlay"
    targets = [(t, x) for t, x in d.get("targets") or []]
    return [reframe.action_box(targets)], 0, "action"


def has_people(d: dict[str, Any]) -> bool:
    return cam_boxes(d)[2] != "action"


def scene_ctx(d: dict[str, Any], content: str = "gaming") -> sc.Ctx:
    """Facts about this cut for picking and filling a template."""
    cams, _, kind = cam_boxes(d)
    pod = d.get("pod")
    return sc.Ctx(
        d["duration"],
        d["zoom_peaks"],
        has_cam=kind != "action",
        cam_kind=kind,
        people=len(pod["people"]) if pod else 0 if kind == "action" else len(cams),
        content=content,
    )


def cut_key(source_id: uuid.UUID, start: float, end: float, edl_json: list[Any]) -> str:
    raw = json.dumps([str(source_id), round(start, 3), round(end, 3), edl_json, CUT_VERSION])
    return hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:16]


def cuts_root(short_id: uuid.UUID) -> Path:
    return get_settings().resolved_data_dir / "renders" / str(short_id) / "cuts"


def load_cut(short_id: uuid.UUID, key: str) -> Cut | None:
    d = cuts_root(short_id) / key
    meta = d / "cut.json"
    if not (meta.exists() and (d / "edited.mkv").exists() and (d / "preview.mp4").exists()):
        return None
    return Cut(key, d, d / "edited.mkv", d / "preview.mp4", json.loads(meta.read_text("utf-8")))


def find_reaction(words: list[CaptionWord], near: float | None) -> str | None:
    """A short exclamation the streamer actually said ("NO WAY!"), closest to the peak."""
    text = [(w.start, re.sub(r"[^\w' ]", "", w.text.lower()).strip()) for w in words]
    found: list[tuple[float, str]] = []
    for i, (t, _) in enumerate(text):
        window = " ".join(x for _, x in text[i : i + 4])
        for phrase in REACTIONS:
            if window.startswith(phrase + " ") or window == phrase:
                found.append((t, phrase))
                break
    if not found:
        return None
    t, phrase = min(found, key=lambda f: abs(f[0] - (near if near is not None else f[0])))
    return phrase.upper().replace("LETS", "LET'S") + "!"


def cut_edl(info: dict[str, Any], start: float, end: float) -> Edl:
    """What of [start, end] the Short shows. A range the user typed (Custom) is kept
    whole, second for second; picked moments lose dead air and filler words."""
    if info.get("exact"):
        return Edl((Span(start, end),))
    return build_edl(info["words"], start, end)


def ensure_cut(
    job: JobContext,
    info: dict[str, Any],
    start: float,
    end: float,
    edls: list[Edl] | None = None,
) -> Cut:
    """The cut of [start, end], or of several parts played one after another
    (``edls``, one per part: formats)."""
    short_id = info["short"]["id"]
    source_id = info["short"]["source_id"]
    edls = edls or [cut_edl(info, start, end)]
    edl = edls[0]
    total = sum(e.duration for e in edls)
    key = cut_key(
        source_id, start, end, edl.to_json() if len(edls) == 1 else [e.to_json() for e in edls]
    )
    if (hit := load_cut(short_id, key)) is not None:
        job.progress(40, "reusing the prepared cut")
        if info.get("content") == "podcast":
            ensure_pod(job, hit, info)
        else:
            ensure_camhd(job, hit)  # cuts made before the HD facecam get it now
        return hit
    settings = get_settings()
    d = cuts_root(short_id) / key
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)

    edited = d / "edited.mkv"
    pieces: list[Path] = []
    for i, e in enumerate(edls):
        lo, hi = 2 + 20 * i / len(edls), 2 + 20 * (i + 1) / len(edls)
        what = "this moment" if len(edls) == 1 else f"part {i + 1} of {len(edls)}"
        job.progress(lo, f"fetching the video for {what}")
        seg_start = max(0.0, e.start - PAD_S)

        def fetched(p: float, st: str, lo: float = lo, hi: float = hi) -> None:
            job.progress(None if p < 0 else lo + p / 100 * (hi - lo) * 0.9, st)

        seg = segments.ensure_segment(
            source_id,
            seg_start,
            e.end + PAD_S,
            is_cancelled=lambda: job.cancelled,
            progress=fetched,
        )
        job.check_cancelled()
        job.progress(hi, "cutting pauses")
        piece = edited if len(edls) == 1 else d / f"part{i}.mkv"
        compose.edit_pass(
            settings.resolved_data_dir / seg.path,
            seg_start,
            e,
            piece,
            is_cancelled=lambda: job.cancelled,
        )
        pieces.append(piece)
    if len(pieces) > 1:
        compose.join(pieces, edited)
        for piece in pieces:
            piece.unlink(missing_ok=True)
    job.progress(30, "finding faces and the facecam")
    try:
        face_model: Path | None = vision_sig.ensure_face_model(
            settings.resolved_data_dir / "models"
        )
    except Exception:
        face_model = None
    a = reframe.analyze(edited, face_model=face_model)
    people = reframe.find_people(a.samples)
    cam = people.cams[people.primary] if people.kind == "overlay" else None
    job.check_cancelled()
    peaks_src = ([info["hottest"]] if info["hottest"] is not None else []) + info["loud"]
    mapped = [map_parts(edls, t) for t in peaks_src]
    zoom_peaks = pick_peaks([t for t in mapped if t is not None], total)
    matte_info = _make_matte(job, edited, d / "matte.mp4", people, a)
    job.check_cancelled()
    job.progress(36, "measuring loudness")
    measured = measure_loudness(edited)
    preview = d / "preview.mp4"
    job.progress(38, "preparing the editor preview")
    ffmpeg.run_ffmpeg(
        [
            "-i",
            str(edited),
            "-vf",
            "scale='min(1920,iw)':-2,fps=30",  # 1080p for 16:9
            "-af",
            audio_chain(measured),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
            "-g",
            "15",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(preview),
        ],
        duration_s=total,
        is_cancelled=lambda: job.cancelled,
    )
    keyed = keyed_words_parts(info["words"], edls)
    data = {
        "v": CUT_VERSION,
        "range": [start, end],
        "src_w": a.width,
        "src_h": a.height,
        "duration": total,
        "parts": part_bounds(edls),  # each played part (output seconds)
        "cam": [cam.x, cam.y, cam.w, cam.h] if cam else None,
        "cams": [[b.x, b.y, b.w, b.h] for b in people.cams],
        "cam_kind": people.kind if people.cams else "none",
        "primary": people.primary,
        # gaming: follow the action with the facecams masked out; people on camera:
        # keep the group in the shot, or follow whoever is talking
        "targets": reframe.sample_targets(a, people),
        "cuts": a.cuts,
        "zoom_peaks": zoom_peaks,
        "measured": measured,
        "words": [[w.start, w.end, w.text, k] for w, k in keyed],
        "reaction": find_reaction([w for w, _ in keyed], zoom_peaks[0] if zoom_peaks else None),
        "preview_asset_id": None,
    }
    data["preview_asset_id"] = str(_register_preview(short_id, preview, total))
    if matte_info is not None:
        matte_info["asset_id"] = str(_register_preview(short_id, d / "matte.mp4", total))
    data["matte"] = matte_info
    (d / "cut.json").write_text(json.dumps(data), encoding="utf-8")
    _prune(short_id, keep=key)
    cut = Cut(key, d, edited, preview, data)
    if info.get("content") == "podcast":  # podcast layouts frame faces, no facecam
        ensure_pod(job, cut, info)
    else:
        ensure_camhd(job, cut)
    return cut


CONTEXT_PART_MIN = 5.0  # seconds: shorter stretches before / after the clip are skipped


def _context_video(job: JobContext, info: dict[str, Any], cut: Cut) -> speakers.ContextVideo | None:
    """The footage around the clip (up to speakers.CONTEXT_S each side, the clip left
    out), the size of the edited clip: where podcast layouts find people listening
    when the clip itself never shows them listening."""
    d = cut.data
    s0, s1 = (float(x) for x in d["range"])
    words = info.get("words") or []
    last = max((w.end for w in words), default=s1)
    parts = [
        (a, b)
        for a, b in (
            (max(0.0, s0 - speakers.CONTEXT_S), s0),
            (s1, min(last + 2.0, s1 + speakers.CONTEXT_S)),
        )
        if b - a >= CONTEXT_PART_MIN
    ]
    if not parts:
        return None
    job.progress(41, "finding people listening around the clip")
    lo, hi = parts[0][0], parts[-1][1]
    seg = segments.ensure_segment(
        info["short"]["source_id"], lo, hi, is_cancelled=lambda: job.cancelled
    )
    out = cut.dir / podtrack.CONTEXT_NAME
    g = [
        f"[0:v]trim=start={a - lo:.3f}:end={b - lo:.3f},setpts=PTS-STARTPTS[c{i}]"
        for i, (a, b) in enumerate(parts)
    ]
    g.append(
        "".join(f"[c{i}]" for i in range(len(parts)))
        + f"concat=n={len(parts)}:v=1:a=0,scale={d['src_w']}:{d['src_h']}:flags=lanczos,"
        "fps=30,format=yuv420p[v]"
    )
    gfile = cut.dir / "context.graph.txt"
    gfile.write_text(";".join(g), encoding="utf-8")
    tmp = out.with_suffix(".tmp.mp4")
    ffmpeg.run_ffmpeg(
        ["-i", str(get_settings().resolved_data_dir / seg.path), "-/filter_complex", str(gfile),
         "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
         "-g", "15", "-movflags", "+faststart", str(tmp)],
        duration_s=sum(b - a for a, b in parts),
        is_cancelled=lambda: job.cancelled,
    )  # fmt: skip
    tmp.replace(out)
    gfile.unlink(missing_ok=True)
    ctx_words: list[list[Any]] = []
    joins: list[float] = []
    at = 0.0
    for a, b in parts:
        ctx_words += [[w.start - a + at, w.end - a + at, w.text] for w in words if a <= w.start < b]
        at += b - a
        joins.append(at)
    return speakers.ContextVideo(out, ctx_words, joins[:-1])


def ensure_pod(job: JobContext, cut: Cut, info: dict[str, Any] | None = None) -> None:
    """Podcasts: who is who across the camera angles and who talks when
    (speakers.py), once per cut. Without it the podcast layouts fall back to the
    people found on the main camera. ``info`` (render info): lets it look at the
    footage around the clip for people listening."""
    d = cut.data
    if (d.get("pod") or {}).get("v") == speakers.POD_VERSION:
        return
    job.progress(41, "finding who talks when")
    models = get_settings().resolved_data_dir / "models"
    try:
        face_model: Path | None = vision_sig.ensure_face_model(models)
    except Exception:  # like ensure_cut: the simpler face finder
        face_model = None
    try:
        face_id: Path | None = vision_sig.ensure_face_id_model(models)
    except Exception as e:  # offline: colours alone tell people apart
        log.warning("cut.face_id_unavailable", error=str(e)[:200])
        face_id = None
    try:
        pod = speakers.run(
            cut.edited,
            face_model=face_model,
            face_id_model=face_id,
            cuts=d["cuts"],
            duration=d["duration"],
            words=d["words"],
            context=(lambda: _context_video(job, info, cut)) if info else None,
        )
    except Exception as e:  # a smarter layout is a nice-to-have, never a failed render
        if isinstance(e, ffmpeg.FFmpegCancelledError):
            raise
        log.warning("cut.pod_failed", error=str(e)[:300])
        return
    job.check_cancelled()
    ctx_file = cut.dir / podtrack.CONTEXT_NAME
    if info and pod.get("ctx") and ctx_file.exists():
        pod["ctx"]["asset"] = str(_register_preview(info["short"]["id"], ctx_file, 0.0))
    else:
        ctx_file.unlink(missing_ok=True)
        pod["ctx"] = None
    d["pod"] = pod
    log.info("cut.pod", people=len(pod["people"]), turns=len(pod["turns"]))
    (cut.dir / "cut.json").write_text(json.dumps(d), encoding="utf-8")


def _hd_progress(job: JobContext, label: str, pct: float) -> None:
    job.progress(40, f"{label}: {pct:.0f}%")


def ensure_camhd(job: JobContext, cut: Cut) -> None:
    """Upscale small streamer facecams with the AI upscaler (camhd.py), once per cut.
    Optional like the matte: without the model or a usable runtime the renderer crops
    the source as before."""
    d = cut.data
    if "camhd" in d:
        return
    cams, _, kind = cam_boxes(d)
    regions = camhd.hd_regions(cams, d["src_w"], d["src_h"]) if kind == "overlay" else []
    entries: list[dict[str, Any] | None] = [None] * len(regions)
    if any(regions):

        def waiting(who: str) -> None:
            if job.cancelled:
                raise ffmpeg.FFmpegCancelledError("cancelled")
            job.progress(40, f"waiting for the GPU ({who} is using it)")

        # the upscaler runs on the GPU: one turn for all of this cut's cams
        with gpu.turn(gpu.CAMHD, on_wait=waiting):
            try:
                model = camhd.ensure_model(get_settings().resolved_data_dir / "models")
                up = camhd.Upscaler(model)
            except Exception as e:
                log.warning("cut.camhd_unavailable", error=str(e)[:200])
                up = None
            todo = [(i, r) for i, r in enumerate(regions) if r is not None]
            for n, (i, r) in enumerate(todo if up is not None else []):
                assert up is not None
                label = "making the streamer HD" + (
                    f" ({n + 1}/{len(todo)})" if len(todo) > 1 else ""
                )
                job.progress(40, label)
                out = cut.dir / f"camhd{i}.mp4"
                try:
                    camhd.build_hd(
                        cut.edited,
                        r,
                        out,
                        duration=d["duration"],
                        upscaler=up,
                        is_cancelled=lambda: job.cancelled,
                        on_progress=functools.partial(_hd_progress, job, label),
                    )
                except ffmpeg.FFmpegCancelledError:
                    raise
                except Exception as e:  # a sharper cam is a nice-to-have, never a failed render
                    log.warning("cut.camhd_failed", error=str(e)[:300])
                    out.unlink(missing_ok=True)
                    continue
                entries[i] = {
                    "file": out.name,
                    "region": [r.x, r.y, r.w, r.h],
                    "size": [r.out_w, r.out_h],
                }
                log.info("cut.camhd", region=[r.w, r.h], size=[r.out_w, r.out_h], gpu=up.on_gpu)
            up = None  # free the upscaler's GPU memory before giving the turn back
    d["camhd"] = entries
    (cut.dir / "cut.json").write_text(json.dumps(d), encoding="utf-8")


def _make_matte(
    job: JobContext, edited: Path, out: Path, people: reframe.People, a: reframe.Analysis
) -> dict[str, Any] | None:
    """Cut the streamer(s) out of the facecam panel, so templates can swap the
    background. Optional: without the model (offline) the original cam is used."""
    if people.kind not in ("overlay", "camera") or not people.cams:
        return None
    settings = get_settings()
    try:
        model = vision_sig.ensure_segment_model(settings.resolved_data_dir / "models")
    except Exception as e:
        log.warning("cut.matte_model_unavailable", error=str(e)[:200])
        return None
    job.progress(33, "cutting out the streamer")
    try:
        w, h = matte.build_matte(
            edited,
            people.cams,
            out,
            src_w=a.width,
            src_h=a.height,
            duration=a.duration,
            make_segmenter=lambda: matte.MediaPipeSegmenter(model),
            is_cancelled=lambda: job.cancelled,
            on_progress=lambda p: job.progress(33 + p * 0.03, "cutting out the streamer"),
        )
    except ffmpeg.FFmpegCancelledError:
        raise
    except Exception as e:  # a background swap is a nice-to-have, never a failed render
        log.warning("cut.matte_failed", error=str(e)[:300])
        out.unlink(missing_ok=True)
        return None
    return {"size": [w, h], "asset_id": None}


def _register_preview(short_id: uuid.UUID, path: Path, duration: float) -> uuid.UUID:
    root = get_settings().resolved_data_dir
    info = ffmpeg.probe(path)
    with get_sessionmaker()() as s:
        a = MediaAsset(
            owner_type=AssetOwner.short,
            owner_id=short_id,
            kind=AssetKind.proxy,
            path=path.relative_to(root).as_posix(),
            bytes=path.stat().st_size,
            sha256=sha256_file(path),
            duration_s=info.duration_s or duration,
            width=info.video.width if info.video else None,
            height=info.video.height if info.video else None,
            codec=info.video.codec_name if info.video else None,
        )
        s.add(a)
        s.commit()
        return a.id


def _prune(short_id: uuid.UUID, keep: str) -> None:
    """Keep the newest few cuts per Short (the intermediate files are large)."""
    root = cuts_root(short_id)
    dirs = sorted(
        (p for p in root.iterdir() if p.is_dir() and p.name != keep),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    data_root = get_settings().resolved_data_dir
    for old in dirs[KEEP_CUTS - 1 :]:
        rels = [(old / f).relative_to(data_root).as_posix() for f in ("preview.mp4", "matte.mp4")]
        with get_sessionmaker()() as s:
            s.execute(
                delete(MediaAsset).where(
                    MediaAsset.owner_type == AssetOwner.short, MediaAsset.path.in_(rels)
                )
            )
            s.commit()
        shutil.rmtree(old, ignore_errors=True)
