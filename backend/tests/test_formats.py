"""Formats (8c): parts, playlist, cards (golden), previews, API and real renders."""

from __future__ import annotations

import itertools
import json
import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from clipforge.core import ffmpeg
from clipforge.core.config import get_settings
from clipforge.db.models import Short
from clipforge.db.session import get_sessionmaker
from clipforge.pipeline.render import edl as edl_mod
from clipforge.pipeline.render import format_preview, formats
from clipforge.pipeline.render import scene as sc
from clipforge.pipeline.render.formats import FormatError, Part
from clipforge.pipeline.render.scene_render import CutPlan, build_graph
from clipforge.pipeline.transcription.sentences import Word

from .media import needs_ffmpeg
from .test_render_flow import client, media_path, offline_faces, render, seed_short

__all__ = ["client", "offline_faces"]
GOLDEN = Path(__file__).parent / "golden" / "formats"


# ------------------------------------------------------------------ rules
def test_registry_has_every_format_of_the_database() -> None:
    from clipforge.db.enums import ShortFormat

    assert list(formats.FORMATS) == [f.value for f in ShortFormat]


@pytest.mark.parametrize(
    ("fmt", "parts", "payoff", "error"),
    [
        ("nope", [Part(0, 5)], None, "unknown format"),
        ("callback", [Part(0, 5)], None, "needs 2 parts"),
        ("compilation", [Part(i * 10, i * 10 + 5) for i in range(6)], None, "needs 2-5"),
        ("callback", [Part(50, 60), Part(0, 5)], None, "after the previous"),
        ("compilation", [Part(0, 10), Part(5, 15)], None, "overlap"),
        ("moment", [Part(0, 0.5)], None, "at least 1 second"),
        ("moment", [Part(0, 130)], None, "at most 120"),
        ("compilation", [Part(i * 200, i * 200 + 100) for i in range(2)], None, "3 minutes"),
        ("reveal", [Part(10, 20)], 25.0, "inside the part"),
    ],
)
def test_bad_parts_are_refused(
    fmt: str, parts: list[Part], payoff: float | None, error: str
) -> None:
    with pytest.raises(FormatError, match=error):
        formats.validate(fmt, parts, payoff)


def test_good_parts_pass() -> None:
    formats.validate("callback", [Part(0, 5), Part(100, 110)], None)
    formats.validate("compilation", [Part(100, 105), Part(0, 5), Part(50, 55)], None)  # any order
    formats.validate("reveal", [Part(10, 20)], 15.0)


def test_reveal_opens_on_the_payoff() -> None:
    played = formats.playlist("reveal", [Part(10, 30)], 25.0)
    assert played == [Part(24.2, 25.9, "teaser"), Part(10, 30)]
    near_end = formats.playlist("reveal", [Part(10, 30)], 29.8)
    assert near_end[0].end == 30  # stays inside the part
    assert formats.playlist("callback", [Part(0, 5), Part(9, 12)]) == [Part(0, 5), Part(9, 12)]


def test_payoff_defaults() -> None:
    parts = [Part(10, 30)]
    assert formats.payoff_time(parts, 20.0, 25.0) == 20.0
    assert formats.payoff_time(parts, None, 25.0) == 25.0
    assert formats.payoff_time(parts, None, 99.0) == pytest.approx(23.0)  # 65 %


def test_gap_text() -> None:
    assert formats.gap_text(1) == "1 SECOND LATER"
    assert formats.gap_text(45) == "45 SECONDS LATER"
    assert formats.gap_text(60 * 40) == "40 MINUTES LATER"
    assert formats.gap_text(3600) == "60 MINUTES LATER"
    assert formats.gap_text(3 * 3600) == "3 HOURS LATER"


def test_format_key_changes_with_the_parts() -> None:
    a = formats.format_key("callback", [Part(0, 5), Part(9, 12)], None)
    assert a and a == formats.format_key("callback", [Part(0, 5), Part(9, 12)], None)
    assert a != formats.format_key("callback", [Part(0, 5), Part(9, 13)], None)
    assert a != formats.format_key("callback", [Part(0, 5), Part(9, 12, "LATER ON")], None)
    assert formats.format_key("moment", [Part(0, 5)], None) == ""


def test_chat_lines_are_spaced_and_cleaned() -> None:
    msgs = [(1.0 + i * 0.1, "u", "lol") for i in range(40)] + [
        (2.0, "bot", "!uptime"),
        (3.0, "x", "a" * 80),
        (9.0, "late", "after"),
    ]
    lines = formats.pick_chat(msgs, 0, 8)
    gaps = [b[0] - a[0] for a, b in itertools.pairwise(lines)]
    assert all(g >= formats.CHAT_SHOW_S / len(formats.CHAT_SLOTS) - 1e-9 for g in gaps)
    assert all(not x.startswith("bot") and "a" * 61 not in x for _, x in lines)
    assert all(t < 8 for t, _ in lines)
    many = [(i * 1.0, "u", f"m{i}") for i in range(60)]
    assert len(formats.pick_chat(many, 0, 60)) == formats.CHAT_MAX


# ------------------------------------------------------------------ cards (golden)
@pytest.mark.parametrize("fmt", list(formats.FORMATS))
def test_cards_match_golden(fmt: str) -> None:
    layers, _ = format_preview.sample_cards(fmt)
    got = [
        ly.model_dump(
            include={
                "id",
                "kind",
                "role",
                "text",
                "start",
                "end",
                "x",
                "y",
                "size",
                "shape_color",
                "max_width",
            }
        )
        for ly in layers
    ]
    path = GOLDEN / f"{fmt}.json"
    if os.environ.get("UPDATE_GOLDEN"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert got == json.loads(path.read_text(encoding="utf-8"))
    for ly in layers:  # cards are ordinary layers the studio can edit
        assert (ly.role or "").startswith("fmt_")
        sc.Layer.model_validate(ly.model_dump())


def test_no_leftover_golden_files() -> None:
    assert {p.stem for p in GOLDEN.glob("*.json")} == set(formats.FORMATS)


@pytest.mark.parametrize("fmt", list(formats.FORMATS))
def test_every_format_has_a_preview(fmt: str) -> None:
    import io

    with Image.open(io.BytesIO(format_preview.preview_png(fmt))) as img:
        assert img.size == format_preview.SIZE


# ------------------------------------------------------------------ cut helpers
def _words(a: float, b: float, step: float = 0.5) -> list[Word]:
    out, t = [], a
    while t < b:
        out.append(Word(t, t + 0.3, "w", 0.9))
        t += step
    return out


def test_wait_for_it_squeezes_only_the_build_up() -> None:
    words = _words(0, 10, 0.7) + _words(10, 20, 0.7)  # 0.4 s pauses everywhere
    e = edl_mod.squeeze_edl(words, 0, 20, payoff=10)
    before = sum(min(s.end, 10) - s.start for s in e.spans if s.start < 10)
    assert before < 10 * 0.6  # most pauses before the payoff are gone
    after = [s for s in e.spans if s.start >= 10]
    assert len(after) == 1  # natural pauses after it are kept
    assert all(b.start >= a.end for a, b in zip(e.spans, e.spans[1:], strict=False))


def test_parts_map_to_output_time() -> None:
    a = edl_mod.Edl((edl_mod.Span(10, 15),))
    b = edl_mod.Edl((edl_mod.Span(100, 104),))
    assert edl_mod.part_bounds([a, b]) == [(0.0, 5.0), (5.0, 9.0)]
    assert edl_mod.map_parts([a, b], 12) == 2
    assert edl_mod.map_parts([a, b], 101) == 6
    assert edl_mod.map_parts([a, b], 50) is None
    words = [Word(11, 11.3, "x", 1), Word(102, 102.3, "y", 1)]
    keyed = edl_mod.keyed_words_parts(words, [a, b])
    assert [(round(w.start, 2), w.text, k) for w, k in keyed] == [
        (1, "x", "11.00"),
        (7, "y", "102.00"),
    ]


def test_bar_layer_reaches_the_graph(tmp_path: Path) -> None:
    s = sc.default_scene("cinematic", sc.Ctx(10.0, [3.0]))
    layers, _ = format_preview.sample_cards("waitforit")
    s.layers += layers
    plan = CutPlan(1920, 1080, 10.0, None, [(0.0, 0.5)], [], [3.0])
    g = build_graph(
        s, plan, tmp_path, words=[], keywords=[], values={}, image_path=lambda _: None
    ).graph
    assert "color=c=0x000000@0.60:s=648x16" in g and "color=c=0xFFE135:s=648x16" in g
    assert "overlay=x='-w+w*clip((t-0.000)/8.000,0,1)'" in g


# ------------------------------------------------------------------ API + real renders
def test_formats_api(client: TestClient) -> None:
    got = client.get("/api/v1/formats").json()
    assert [f["id"] for f in got] == list(formats.FORMATS)
    assert client.get("/api/v1/render/formats/callback.png").headers["content-type"] == "image/png"
    assert client.get("/api/v1/render/formats/nope.png").status_code == 404


def test_set_format_snaps_and_validates(client: TestClient) -> None:
    sid = seed_short(video_s=60, start=10, end=20)
    url = f"/api/v1/shorts/{sid}/format"
    r = client.put(
        url,
        json={
            "format": "callback",
            "parts": [{"start": 2.2, "end": 6}, {"start": 40.4, "end": 48}],
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "callback"
    parts = [(p["start_s"], p["end_s"]) for p in body["parts"]]
    assert parts[0][0] == 1.0 and parts[1][0] == 40.0  # snapped to sentence starts
    bad = client.put(
        url,
        json={"format": "callback", "parts": [{"start": 40, "end": 48}, {"start": 2, "end": 6}]},
    )
    assert bad.status_code == 422 and "after the previous" in bad.json()["detail"]
    r = client.put(
        url, json={"format": "waitforit", "parts": [{"start": 10, "end": 30}], "payoff": 22.0}
    )
    assert r.json()["format_opts"] == {"payoff": 22.0}
    sug = client.get(f"{url}/suggestions").json()
    assert set(sug) == {"callbacks", "moments"}


@needs_ffmpeg
def test_callback_render_plays_both_parts_with_cards(client: TestClient) -> None:
    sid = seed_short(video_s=60, start=10, end=20)
    r = client.put(
        f"/api/v1/shorts/{sid}/format",
        json={"format": "callback", "parts": [{"start": 1, "end": 7}, {"start": 40, "end": 46}]},
    )
    assert r.status_code == 200, r.text
    short = render(client, sid, template="cinematic")
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    mp4 = media_path(short["active"]["mp4_asset_id"])
    dur = ffmpeg.probe(mp4).duration_s or 0
    assert 9 < dur < 14  # two ~6 s parts, pauses cut
    studio = client.get(f"/api/v1/shorts/{sid}/studio").json()
    scene = studio["scene"]
    cards = [ly for ly in scene["layers"] if (ly["role"] or "").startswith("fmt_")]
    assert [c["role"] for c in cards] == ["fmt_tag", "fmt_jump"]
    assert cards[1]["text"] == "33 SECONDS LATER"
    assert 4 < cards[1]["start"] < 8  # at the start of part 2
    assert scene["format_key"]
    assert cards[0]["end"] == pytest.approx(cards[1]["start"], abs=0.01)
    # a restyled card survives a re-render with the same parts
    for ly in scene["layers"]:
        if ly["role"] == "fmt_jump":
            ly["color"] = "#00FF00"
    assert client.post(f"/api/v1/shorts/{sid}/render", json={"scene": scene}).status_code == 202
    from .test_render_flow import run_jobs

    run_jobs()
    again = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    jump = next(ly for ly in again["layers"] if ly["role"] == "fmt_jump")
    assert jump["color"] == "#00FF00"
    # back to a plain moment: the cards go away
    client.put(
        f"/api/v1/shorts/{sid}/format",
        json={"format": "moment", "parts": [{"start": 10, "end": 20}]},
    )
    short = render(client, sid)
    final = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    assert not [ly for ly in final["layers"] if (ly["role"] or "").startswith("fmt_")]
    assert final["format_key"] == ""


@needs_ffmpeg
def test_reveal_and_wait_for_it_render(client: TestClient) -> None:
    sid = seed_short(video_s=40, start=10, end=30)
    client.put(
        f"/api/v1/shorts/{sid}/format",
        json={"format": "reveal", "parts": [{"start": 10, "end": 30}], "payoff": 25.0},
    )
    short = render(client, sid, template="cinematic")
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    scene = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    texts = [ly["text"] for ly in scene["layers"] if (ly["role"] or "").startswith("fmt_")]
    assert texts == ["WATCH THIS 👀", "HOW IT STARTED"]
    plain = ffmpeg.probe(media_path(short["active"]["mp4_asset_id"])).duration_s or 0

    client.put(
        f"/api/v1/shorts/{sid}/format",
        json={"format": "waitforit", "parts": [{"start": 10, "end": 30}], "payoff": 25.0},
    )
    short = render(client, sid, template="cinematic")
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    scene = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    bar = next(ly for ly in scene["layers"] if ly["role"] == "fmt_bar")
    squeezed = ffmpeg.probe(media_path(short["active"]["mp4_asset_id"])).duration_s or 0
    assert squeezed < plain - 1.5  # no teaser, and the build-up lost its pauses
    assert 0 < bar["end"] < squeezed


def _yt_chat_line(t: float, author: str, text: str) -> str:
    item = {
        "liveChatTextMessageRenderer": {
            "message": {"runs": [{"text": text}]},
            "authorName": {"simpleText": author},
        }
    }
    return json.dumps(
        {
            "replayChatItemAction": {
                "actions": [{"addChatItemAction": {"item": item}}],
                "videoOffsetTimeMsec": str(int(t * 1000)),
            }
        }
    )


@needs_ffmpeg
def test_chat_overlay_shows_the_replay(client: TestClient) -> None:
    sid = seed_short(video_s=40, start=10, end=30)
    with get_sessionmaker()() as s:
        short_row = s.get(Short, uuid.UUID(sid))
        assert short_row is not None
        src = short_row.source_id
    folder = get_settings().resolved_data_dir / "sources" / str(src)
    lines = [_yt_chat_line(12 + i, f"fan{i}", f"NO WAY {i}") for i in range(8)]
    lines.append(_yt_chat_line(35, "late", "outside the part"))
    (folder / "chat.live_chat.json").write_text("\n".join(lines), encoding="utf-8")
    r = client.put(
        f"/api/v1/shorts/{sid}/format", json={"format": "chat", "parts": [{"start": 10, "end": 30}]}
    )
    assert r.status_code == 200, r.text
    short = render(client, sid, template="cinematic")
    assert short["status"] == "review", short["versions"][0]["qc_reasons"]
    scene = client.get(f"/api/v1/shorts/{sid}/studio").json()["scene"]
    bubbles = [ly for ly in scene["layers"] if ly["role"] == "fmt_chat"]
    assert bubbles and all(ly["text"].startswith("fan") for ly in bubbles)
    assert bubbles[0]["text"] == "fan0: NO WAY 0" and bubbles[0]["start"] < 3
    starts = [ly["start"] for ly in bubbles]
    assert starts == sorted(starts)


def test_custom_shorts_keep_their_typed_times(client: TestClient) -> None:
    """A Short made with Create -> Custom is never snapped to sentences, even after
    its part lost the "exact" label (a format change rewrites the parts)."""
    from clipforge.db.models import Run

    sid = seed_short(video_s=60, start=10, end=20)
    with get_sessionmaker()() as s:
        short_row = s.get(Short, uuid.UUID(sid))
        assert short_row is not None and short_row.run_id is not None
        run = s.get(Run, short_row.run_id)
        assert run is not None
        run.params = {"n": 1, "pick_mode": "custom"}
        s.commit()
    url = f"/api/v1/shorts/{sid}/format"
    body = {"format": "callback", "parts": [{"start": 2.2, "end": 6}, {"start": 40.4, "end": 48}]}
    assert client.put(url, json=body).status_code == 200
    body = {"format": "waitforit", "parts": [{"start": 10.3, "end": 25.7}], "payoff": 20}
    got = client.put(url, json=body).json()
    assert [(p["start_s"], p["end_s"]) for p in got["parts"]] == [(10.3, 25.7)]
