"""Podcasts: the three layouts, who is who and who talks when, picking moments by
what is said, the content type."""

from __future__ import annotations

import subprocess
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from cutify.core import ffmpeg
from cutify.pipeline.render import podtrack, raster, speakers
from cutify.pipeline.render import scene as sc
from cutify.pipeline.render.reframe import Box, Sample
from cutify.pipeline.render.scene_render import CutPlan, build_graph
from cutify.pipeline.selection import Pick, Sent, podcast
from cutify.pipeline.selection.validate import validate
from cutify.pipeline.selection.windows import build_candidates
from cutify.pipeline.signals import vision as vision_sig

from .media import make_video, needs_ffmpeg
from .test_render_flow import client, media_path, offline_faces, render, seed_short

__all__ = ["client", "offline_faces"]
CTX = sc.Ctx(20.0, [6.0], has_cam=True, cam_kind="camera", people=2, content="podcast")

# Two shots: 0-4 s a wide shot of persons 0 and 1, 4-8 s a close-up of person 2.
POD: dict[str, Any] = {
    "v": speakers.POD_VERSION,
    "ready": True,
    "people": [{"talk": 3, "seen": 8}, {"talk": 4, "seen": 4}, {"talk": 1, "seen": 1}],
    "shots": [[0, 4], [4, 8]],
    "faces": [[0, 0, 0.2, 0.2, 0.1, 0.15], [0, 1, 0.6, 0.2, 0.1, 0.15],
              [1, 2, 0.45, 0.2, 0.1, 0.15]],
    "turns": [[0, 2, 1], [2, 4, 0], [4, 8, 2]],
    "single": [[0, 2, 1, 0], [2, 4, 0, 0], [4, 8, 2, 1]],
    "tracks": [[[0, 8, 0, 0, 0, 0]], [[0, 8, 0, 0, 0, 0]],
               [[0, 4, 4, 1, 0, 0], [4, 8, 4, 1, 0, 0]]],
    "ctx": None,
}  # fmt: skip


def _inside(r: sc.Rect, w: int = sc.W, h: int = sc.H) -> bool:
    return r.x >= 0 and r.y >= 0 and r.x + r.w <= w and r.y + r.h <= h


def _overlap(a: sc.Rect, b: sc.Rect) -> bool:
    return a.x < b.x + b.w and b.x < a.x + a.w and a.y < b.y + b.h and b.y < a.y + a.h


def _scene(template: str, **regions: Any) -> sc.Scene:
    s = sc.default_scene(template, CTX)
    return s.model_copy(update={"regions": s.regions.model_copy(update=regions)})


# ------------------------------------------------------------------ layouts
def test_exactly_three_podcast_layouts() -> None:
    assert sc.PODCAST_TEMPLATES == ("pod_single", "pod_double", "pod_triple")
    names = [sc.TEMPLATES[t].name for t in sc.PODCAST_TEMPLATES]
    assert names == ["Single Screen", "Double Screen", "Triple Screen"]
    assert all(sc.TEMPLATES[t].kind == "podcast" for t in sc.PODCAST_TEMPLATES)


@pytest.mark.parametrize("template", sc.PODCAST_TEMPLATES)
def test_podcast_frames_are_inside_and_apart(template: str) -> None:
    s = sc.default_scene(template, CTX)
    rects = sc.pod_rects(s)
    assert len(rects) == sc.POD_PANELS[template]
    for a in rects:
        assert _inside(a) and a.w % 2 == 0 and a.h % 2 == 0
        assert all(not _overlap(a, b) for b in rects if b is not a)
    assert sc.frame_rects(s) == rects  # the frame graphic goes around them


def test_frame_numbers_match_the_studio() -> None:
    """Same numbers as podcast.test.ts (draw.podRects)."""
    double = _scene("pod_double", split=0.42, frame=sc.default_scene("pod_double", CTX)
                    .regions.frame.model_copy(update={"style": "solid", "gap": 16}))  # fmt: skip
    assert sc.pod_rects(double) == [sc.Rect(16, 16, 1048, 782), sc.Rect(16, 814, 1048, 1090)]
    assert len(sc.pod_rects(_scene("pod_triple"), 2)) == 2  # fewer people, fewer frames
    assert sc.pod_rects(_scene("pod_single")) == [sc.Rect(0, 0, sc.W, sc.H)]


def test_landscape_podcast_frames_become_columns() -> None:
    s = sc.default_scene("pod_triple", CTX)
    s = s.model_copy(update={"canvas": s.canvas.model_copy(update={"w": 1920, "h": 1080})})
    W, H = sc.design_size(s)  # noqa: N806
    rects = sc.pod_rects(s)
    assert len(rects) == 3 and all(r.h > r.w for r in rects)
    assert all(_inside(r, W, H) for r in rects)


@pytest.mark.parametrize(
    ("old", "new"),
    [("pod_solo", "pod_single"), ("pod_split", "pod_double"), ("pod_boxed", "pod_double"),
     ("pod_guest", "pod_double"), ("pod_multicam", "pod_double"), ("pod_trio", "pod_triple")],
)  # fmt: skip
def test_old_podcast_layouts_open_as_the_new_ones(old: str, new: str) -> None:
    data = sc.default_scene("pod_double", CTX).model_dump()
    data["template"] = old
    assert sc.Scene.model_validate(data).template == new


def test_auto_template_for_podcasts() -> None:
    assert CTX.resolve("auto")[0] == "pod_single"
    assert sc.Ctx(20.0, [], content="gaming").resolve("auto")[0] == "streamer_first"


# ------------------------------------------------------------------ who is who
def _track(shot: int, fid: list[float], n: int = 4, start: int = 0) -> speakers.ShotTrack:
    v = np.array(fid, float)
    v /= np.linalg.norm(v)
    st = speakers.ShotTrack(shot)
    for i in range(start, start + n):
        st.seen[i] = (Box(0.4, 0.2, 0.1, 0.15), 0.0, None, v)
    return st


def test_one_person_across_camera_angles_two_people_in_one_shot() -> None:
    a, b = [1.0, 0.1, 0.0], [0.0, 1.0, 0.1]
    # shot 0 shows both; shot 1 a close-up of A; shot 2 a close-up of B
    tracks = [_track(0, a), _track(0, b), _track(1, [1.0, 0.15, 0.05]), _track(2, b)]
    groups = sorted(sorted(g) for g in speakers.cluster(tracks))
    assert groups == [[0, 2], [1, 3]]
    # two faces of one shot are never one person, however alike
    assert len(speakers.cluster([_track(0, a), _track(0, a)])) == 2


def test_speaker_changes_need_real_evidence() -> None:
    # person 0 talks, one weak chunk for person 1, then person 1 clearly talks
    score = np.array([[1, 0], [1, 0], [0.4, 0.6], [1, 0], [0, 1], [0, 1], [0, 1]], float)
    assert speakers.viterbi(score) == [0, 0, 0, 0, 1, 1, 1]
    # a clear short reply still counts
    reply = np.array([[1, 0], [1, 0], [0, 1.5], [1, 0]], float)
    assert speakers.viterbi(reply) == [0, 0, 1, 0]


def test_turns_cover_the_clip_and_join_a_quick_yeah() -> None:
    chunks = [(0.5, 2.0), (2.2, 3.5), (3.6, 3.9), (4.0, 6.0)]
    turns = speakers.turns_from(chunks, [0, 0, 1, 0], 8.0)
    assert turns == [(0.0, 8.0, 0)]  # a 0.4 s "yeah" does not cut away
    turns = speakers.turns_from([(0.5, 2.0), (3.0, 6.0)], [0, 1], 8.0)
    assert turns == [(0.0, 3.0, 0), (3.0, 8.0, 1)]  # pauses keep the last speaker


def test_single_screen_follows_the_speaker_or_shows_a_reaction() -> None:
    shots = [(0.0, 4.0), (4.0, 8.0), (8.0, 10.0)]
    a, b = Box(0.2, 0.2, 0.1, 0.15), Box(0.6, 0.2, 0.1, 0.15)
    on = {0: {0: a, 1: b}, 1: {0: a}}  # shot 2 shows nobody (a slide)
    turns = [(0.0, 2.0, 0), (2.0, 6.0, 1), (6.0, 10.0, 0)]
    single = speakers.single_timeline(shots, on, turns)
    assert single == [
        (0.0, 2.0, 0, 0), (2.0, 4.0, 1, 0),  # both on screen: whoever talks
        (4.0, 8.0, 0, 1),  # B talks off-camera: A's reaction, no cut for it
        (8.0, 10.0, -1, 2),  # nobody: the whole picture
    ]  # fmt: skip


def test_person_track_is_live_when_seen_and_filled_when_not() -> None:
    shots = [(0.0, 4.0), (4.0, 8.0)]
    on = {0: {0: Box(0.4, 0.2, 0.15, 0.2)}, 1: {1: Box(0.4, 0.2, 0.15, 0.2)}}
    turns = [(0.0, 4.0, 0), (4.0, 8.0, 1)]
    t0 = speakers.person_track(0, shots, on, turns)
    assert t0[0] == (0.0, 4.0, 0.0, 0, 0, 0)  # live
    assert all(s == 0 for *_, s, _, _ in t0[1:])  # elsewhere: footage of them, never empty
    assert sum(b - a for a, b, *_ in t0) == pytest.approx(8.0)


def _contiguous(track: list[tuple[float, float, float, int, int, int]]) -> None:
    """Each piece starts where the one before ended, in time and in the source."""
    for (a0, a1, s0, *_, ra), (b0, b1, t0, *_, rb) in pairwise(track):
        assert a1 == pytest.approx(b0)
        left = s0 if ra else s0 + (a1 - a0)
        enters = t0 + (b1 - b0) if rb else t0
        assert left == pytest.approx(enters, abs=1e-6)


def test_listeners_get_listening_footage_that_loops_without_a_jump() -> None:
    """B is only on camera while talking (4-8 s); while A talks, B's frame shows a
    moment of B listening found around the clip, forward, back, forward..."""
    shots = [(0.0, 4.0), (4.0, 8.0)]
    on = {0: {0: Box(0.4, 0.2, 0.15, 0.2)}, 1: {1: Box(0.4, 0.2, 0.15, 0.2)}}
    turns = [(0.0, 4.0, 0), (4.0, 8.0, 1)]
    quiet = speakers.Listen(1, 20.0, 21.5, 3, True, 0.002)
    t1 = speakers.person_track(1, shots, on, turns, [quiet])
    borrowed = [pc for pc in t1 if pc[0] < 4.0]
    assert all(f == 1 and si == 3 for *_, si, f, _ in borrowed)  # footage of B listening
    assert [rev for *_, rev in borrowed] == [0, 1, 0]  # 1.5 s forward, back, forward
    assert all(s0 >= 20.0 - 1e-6 and s0 + (b - a) <= 21.5 + 1e-6 for a, b, s0, *_ in borrowed)
    assert t1[-1] == (4.0, 8.0, 4.0, 1, 0, 0)  # live while B talks
    _contiguous(borrowed)
    # without any listening moment: B's own footage (the old way), never empty
    plain = speakers.person_track(1, shots, on, turns)
    assert sum(b - a for a, b, *_ in plain) == pytest.approx(8.0)


def test_a_moment_of_off_camera_talk_keeps_the_listening_footage() -> None:
    shots = [(0.0, 4.0), (4.0, 8.0)]
    on = {0: {0: Box(0.4, 0.2, 0.15, 0.2)}, 1: {1: Box(0.4, 0.2, 0.15, 0.2)}}
    turns = [(0.0, 3.4, 0), (3.4, 8.0, 1)]  # B starts 0.6 s before the camera cuts to B
    quiet = speakers.Listen(1, 20.0, 24.0, 3, True, 0.002)
    t1 = speakers.person_track(1, shots, on, turns, [quiet])
    assert t1[0] == (0.0, 4.0, 20.0, 3, 1, 0)  # one listening stretch up to the cut
    long = speakers.person_track(1, shots, on, [(0.0, 2.0, 0), (2.0, 8.0, 1)], [quiet])
    assert long[1][4] == 0 and long[1][0] == pytest.approx(2.0)  # 2 s of talk: B talking


def _still_track(
    shot: int, times: range, talk_from: float, fid: list[float]
) -> tuple[speakers.ShotTrack, list[Sample]]:
    v = np.array(fid, float) / np.linalg.norm(fid)
    st = speakers.ShotTrack(shot)
    samples = []
    for i in times:
        t = i / 4
        mouth = 0.05 * (i % 2) if t >= talk_from else 0.01
        samples.append(Sample(t))
        st.seen[len(samples) - 1] = (Box(0.4, 0.2, 0.15, 0.2), mouth, None, v)
    st.person = 0
    return st, samples


def test_quiet_spans_are_still_mouths_while_others_talk() -> None:
    tr, samples = _still_track(0, range(40), 6.0, [1.0, 0.0, 0.0])  # still 0-6 s, then talks
    shots = [(0.0, 10.0)]
    turns = [(0.0, 6.0, 1), (6.0, 10.0, 0)]
    spans = speakers.quiet_spans([tr], samples, shots, turns, 0)
    assert len(spans) == 1
    q = spans[0]
    assert q.a == pytest.approx(0.0) and q.other and q.move < speakers.QUIET_MOVE
    assert 5.0 <= q.b <= 6.0 - speakers.LISTEN_EDGE + 0.25  # clear of their own turn
    assert speakers.quiet_spans([tr], samples, shots, [(0.0, 10.0, 0)], 0) == []  # own turn


def test_footage_around_the_clip_is_used_only_when_needed() -> None:
    A, B = [1.0, 0.1, 0.0], [0.0, 1.0, 0.1]  # noqa: N806
    la, lb = Box(0.2, 0.25, 0.1, 0.16), Box(0.65, 0.25, 0.1, 0.16)
    # the clip: a close-up of A talking, then of B talking (nobody seen listening)
    clip = [_sample(i / 6, [(la, 0.05 * (i % 2), A)]) if i < 24 else
            _sample(i / 6, [(lb, 0.05 * (i % 2), B)]) for i in range(48)]  # fmt: skip
    words = [[t, t + 0.3, "w"] for t in [*np.arange(0.2, 3.7, 0.4), *np.arange(4.3, 7.7, 0.4)]]
    # around it: a reaction shot of B, mouth still, while A talks off camera
    around = [_sample(i / 4, [(lb, 0.001, B)]) for i in range(24)]
    calls: list[int] = []

    def context() -> speakers.Context:
        calls.append(1)
        return speakers.Context(
            around, [], 6.0, [[t, t + 0.3, "w"] for t in np.arange(0.1, 5.9, 0.4)]
        )

    pod = speakers.analyze_pod(clip, [4.0], 8.0, words, None, context=context)
    assert calls == [1] and pod["ctx"] is not None
    b = next(p for s, p, *_ in pod["faces"] if s == 1)
    assert [p for s, p, *_ in pod["ctx"]["faces"]] == [b]  # the same person, by face
    lis = [pc for pc in pod["tracks"][b] if pc[1] <= 4.0]
    assert lis and all(f == 1 for *_, f, _ in lis)  # B listens with footage from around
    # each seen listening long enough in the clip itself: nothing else is fetched
    both = [
        _sample(i / 6, [(la, 0.05 * (i % 2) if i < 24 else 0.001, A),
                        (lb, 0.001 if i < 24 else 0.05 * (i % 2), B)])
        for i in range(48)
    ]  # fmt: skip
    calls.clear()
    pod = speakers.analyze_pod(both, [], 8.0, words, None, context=context)
    assert calls == [] and pod["ctx"] is None
    assert all(f == 0 for tr in pod["tracks"] for *_, f, _ in tr)


def _sample(t: float, faces: list[tuple[Box, float, list[float]]]) -> Sample:
    ids = [np.array(f, float) / np.linalg.norm(f) for _, _, f in faces]
    return Sample(t, faces=[b for b, _, _ in faces], mouths=[m for _, m, _ in faces], ids=ids)


def test_analysis_finds_people_and_who_talks() -> None:
    """A two-shot then a close-up: A talks for 3 s, then B, then A again on the close-up."""
    A, B = [1.0, 0.1, 0.0], [0.0, 1.0, 0.1]  # noqa: N806
    la, lb = Box(0.2, 0.25, 0.1, 0.16), Box(0.65, 0.25, 0.1, 0.16)
    samples = []
    for i in range(48):  # 6 fps, 8 s
        t = i / 6
        wave = 0.05 * (i % 2)  # a mouth opening and closing
        if t < 5:
            samples.append(_sample(t, [(la, wave if t < 3 else 0.0, A),
                                       (lb, wave if t >= 3 else 0.0, B)]))  # fmt: skip
        else:
            samples.append(_sample(t, [(Box(0.4, 0.15, 0.2, 0.32), wave, A)]))
    pause = [*np.arange(0.2, 2.7, 0.4), *np.arange(3.4, 4.7, 0.4), *np.arange(5.4, 7.7, 0.4)]
    words = [[t, t + 0.3, "w"] for t in pause]  # short pauses where the speaker changes
    pod = speakers.analyze_pod(samples, [5.0], 8.0, words, None)
    assert pod["ready"] and len(pod["people"]) == 2
    assert pod["shots"] == [[0.0, 5.0], [5.0, 8.0]]
    a = next(p for s, p, *_ in pod["faces"] if s == 1)  # the close-up is A
    who = [(round(x, 1), round(y, 1), p) for x, y, p in pod["turns"]]
    assert who == [(0, 3.4, a), (3.4, 5.4, 1 - a), (5.4, 8, a)]
    assert pod["people"][0]["talk"] >= pod["people"][1]["talk"]


# ------------------------------------------------------------------ framing
def test_face_crop_frames_head_and_shoulders_without_blur() -> None:
    face = Box(0.4, 0.2, 0.1, 0.15)
    x, y, w, h = podtrack.face_crop(face, 1048 / 936, 1920, 1080, 936)
    assert (x, y, w, h) == (574, 79, 580, 518)  # same numbers as podcast.test.ts
    tiny = podtrack.face_crop(Box(0.5, 0.3, 0.01, 0.02), 1080 / 1920, 1920, 1080, 1920)
    assert tiny[3] * podtrack.MAX_UPSCALE >= 1080 * 0.99 or tiny[3] == 1080  # never blown up


def test_person_view_moves_and_zooms_inside_the_frame() -> None:
    face = Box(0.4, 0.2, 0.1, 0.15)
    base = podtrack.face_crop(face, 1048 / 936, 1920, 1080, 936)
    moved = podtrack.face_crop(
        face, 1048 / 936, 1920, 1080, 936, view=sc.View(x=0.6, y=0.5, zoom=1.5)
    )
    assert moved == (863, 151, 386, 346)
    assert moved[2] < base[2] and moved[0] > base[0]  # zoomed in, moved right
    edge = podtrack.face_crop(face, 1048 / 936, 1920, 1080, 936, view=sc.View(x=1.0, y=0.0, zoom=1))
    assert edge[0] + edge[2] <= 1920 and edge[1] >= 0  # never past the picture


def test_frame_people_auto_or_chosen() -> None:
    assert podtrack.frame_people(_scene("pod_double"), POD) == [0, 1]
    assert podtrack.frame_people(_scene("pod_double", people=[2]), POD) == [2, 0]
    assert podtrack.frame_people(_scene("pod_triple"), POD) == [0, 1, 2]


def test_views_are_per_person() -> None:
    s = _scene("pod_triple", views={"cam1": sc.View(x=0.55, y=0.5, zoom=1.4)})
    specs = podtrack.frame_specs(s, POD, 1920, 1080)
    plain = podtrack.frame_specs(_scene("pod_triple"), POD, 1920, 1080)
    assert [f.person for f in specs] == [0, 1, 2]
    assert specs[0].pieces == plain[0].pieces and specs[2].pieces == plain[2].pieces
    assert specs[1].pieces != plain[1].pieces  # only person 1 changed
    assert [r.rect for r in specs] == [r.rect for r in plain]  # frames never move


def test_single_screen_eases_between_speakers_of_one_shot() -> None:
    pieces = podtrack.frame_specs(_scene("pod_single"), POD, 1920, 1080)[0].pieces
    assert len(pieces) == 3
    assert pieces[1].pan_from == pieces[0].crop  # same shot: a camera move
    assert pieces[2].pan_from is None  # a new shot: a cut


def test_podcast_graph_overlays_each_frame_and_a_ring(tmp_path: Path) -> None:
    for template in sc.PODCAST_TEMPLATES:
        s = sc.default_scene(template, CTX)
        plan = CutPlan(1920, 1080, 8.0, None, [(0.0, 0.5)], [4.0], [3.0], cam_kind="camera",
                       pod=POD)  # fmt: skip
        n = len(plan.pod_frames(s))
        frames = [tmp_path / f"f{i}.mp4" for i in range(n)]
        g = build_graph(s, plan, tmp_path, words=[], keywords=[], values={"hook": "HI"},
                        image_path=lambda _: None, pod_frames=frames).graph  # fmt: skip
        assert n == sc.POD_PANELS[template]
        assert all(f"[pf{i}]" in g for i in range(n)) and f"[pf{n}]" not in g
        assert ("ring_" in g or "[rg0]" in g) == (n >= 2)
        frame = raster.frame_image(s, n)
        if frame is not None:  # each person shows through the frame graphic
            for r in sc.pod_rects(s, n):
                assert frame.getpixel((r.x + r.w // 2, r.y + r.h // 2))[3] == 0  # type: ignore[index]


# ------------------------------------------------------------------ picking
def _sents(*texts: str, gap: float = 6.0) -> list[Sent]:
    return [Sent("s", i, i * gap, i * gap + gap - 0.5, t, 0.0) for i, t in enumerate(texts)]


def test_sentence_heat_rewards_hooks_emotion_and_facts() -> None:
    hook, _ = podcast.sentence_heat("The biggest mistake most people make is saving money.")
    fact, tags = podcast.sentence_heat("68% of millionaires own a business, and I was scared.")
    small, _ = podcast.sentence_heat("Yeah, um, you know, it was fine I guess.")
    ad, ad_tags = podcast.sentence_heat("This episode is brought to you by our sponsor.")
    assert hook > small and fact > small and {"FACT", "EMOTION"} <= set(tags)
    assert ad == 0 and ad_tags == ("AD",)


def test_podcast_windows_hold_a_complete_thought() -> None:
    sents = podcast.rescore(
        _sents(
            "and then we kept going on about it",
            "Here's the truth nobody tells you about money.",
            "Most people think you need a brilliant idea.",
            "You don't, you need to buy a boring business.",
            "68% of millionaires own a business.",
            "That's why I bought a laundromat and it changed my life.",
            "So anyway we went to",
        )
    )
    cands = build_candidates(sents, min_len=15, max_len=40, min_talk=10, k=3,
                             scorer=lambda w: podcast.window_score(w, min_talk=10))  # fmt: skip
    best = cands[0]
    assert best.text.startswith("Here's the truth")
    assert best.text.endswith("changed my life.")


def test_validate_grows_a_podcast_pick_to_whole_thoughts() -> None:
    sents = _sents(
        "Here's what nobody tells you.",
        "and that is the whole point of it.",
        "You need to ask better questions and",
        "the money follows the questions.",
        "Next topic.",
    )
    pick = Pick("s", sents[1].start, sents[2].end, "H", "T", [], [], None, 50, "r")
    ok, _ = validate([pick], {"s": sents}, n=1, min_talk=5, max_span=60, whole_thoughts=True)
    assert ok and ok[0].start == sents[0].start and ok[0].end == sents[3].end


# ------------------------------------------------------------------ real renders
def _lum(video: Path) -> list[float]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", "scale=32:18,format=gray",
         "-f", "rawvideo", "-"], capture_output=True, check=True,
    ).stdout  # fmt: skip
    return [float(v) for v in np.frombuffer(raw, np.uint8).reshape(-1, 18 * 32).mean(axis=1)]


@needs_ffmpeg
def test_frame_video_plays_footage_from_around_the_clip_backwards(tmp_path: Path) -> None:
    edited = make_video(tmp_path / "edited.mkv", 4, audio=False)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=640x360:r=30:d=4,geq=lum='min(250,T*50)':cb=128:cr=128",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "1",
            "-pix_fmt",
            "yuv420p",
            str(tmp_path / podtrack.CONTEXT_NAME),
        ],
        check=True,
    )  # fmt: skip  (brightness = 50 x the second of the footage around the clip)
    whole = (0, 0, 640, 360)
    spec = podtrack.FrameSpec(
        sc.Rect(0, 0, 320, 180),
        1,
        [
            podtrack.Piece(0.0, 1.0, 2.0, whole, file=1, rev=True),  # 3 s -> 2 s
            podtrack.Piece(1.0, 2.0, 2.0, whole, file=1),  # 2 s -> 3 s
        ],
    )
    assert "reverse" in podtrack.piece_graph(spec.pieces[0], 320, 180)
    [out] = podtrack.ensure_frames(edited, [spec], tmp_path / "frames")
    lum = _lum(out)
    assert len(lum) == 60
    assert lum[0] == pytest.approx(150, abs=6) and lum[29] == pytest.approx(100, abs=6)
    assert lum[30] == pytest.approx(100, abs=6) and lum[59] == pytest.approx(150, abs=6)
    assert max(abs(a - b) for a, b in pairwise(lum)) < 6  # no jump where it turns


@needs_ffmpeg
@pytest.mark.parametrize("template", sc.PODCAST_TEMPLATES)
def test_podcast_template_renders(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, template: str
) -> None:
    monkeypatch.setattr(vision_sig, "ensure_face_id_model", lambda d: d / "sface.onnx")
    seen: list[float] = []

    def analysed(_video: Path, *, duration: float, **_k: Any) -> dict[str, Any]:
        seen.append(duration)
        d = round(duration, 3)
        return {**POD, "shots": [[0, d / 2], [d / 2, d]],
                "turns": [[0, d / 4, 1], [d / 4, d / 2, 0], [d / 2, d, 2]],
                "single": [[0, d / 4, 1, 0], [d / 4, d / 2, 0, 0], [d / 2, d, 2, 1]],
                "tracks": [[[0, d, 0, 0]], [[0, d, 0, 0]],
                           [[0, d / 2, d / 2, 1], [d / 2, d, d / 2, 1]]]}  # fmt: skip

    monkeypatch.setattr(speakers, "run", analysed)
    sid = seed_short(video_s=14, start=2, end=11)
    short = render(client, sid, template=template)
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    assert seen  # the podcast analysis ran once for the cut
    info = ffmpeg.probe(media_path(short["active"]["mp4_asset_id"]))
    assert info.video is not None and (info.video.width, info.video.height) == (1080, 1920)
    studio = client.get(f"/api/v1/shorts/{sid}/studio").json()
    assert studio["scene"]["template"] == template
    assert studio["cut"]["pod"]["ready"] and len(studio["cut"]["pod"]["people"]) == 3


def test_content_type_is_kept_on_the_source(client: TestClient) -> None:
    sid = seed_short()
    src = client.get(f"/api/v1/shorts/{sid}").json()["source_id"]
    assert client.get(f"/api/v1/sources/{src}").json()["content_type"] == "gaming"
    r = client.patch(f"/api/v1/sources/{src}", json={"content_type": "podcast"})
    assert r.status_code == 200 and r.json()["content_type"] == "podcast"
    assert client.patch(f"/api/v1/sources/{src}", json={"content_type": "x"}).status_code == 422
    tpl = client.post(f"/api/v1/shorts/{sid}/scene/template", json={"template": "auto"}).json()
    assert tpl["template"].startswith("pod_")
    kinds = {t["id"]: t["kind"] for t in client.get("/api/v1/render/options").json()["templates"]}
    assert kinds["pod_double"] == "podcast" and kinds["streamer_first"] == "gaming"
