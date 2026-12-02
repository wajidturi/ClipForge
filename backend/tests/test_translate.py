"""Phase 8f: offline caption translation, and captions in other scripts (RTL, CJK)."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from clipforge.jobs.registry import JobContext
from clipforge.pipeline import translate as tl
from clipforge.pipeline.render import fonts
from clipforge.pipeline.render.captions import build_ass
from clipforge.pipeline.render.edl import CaptionWord

from .media import needs_ffmpeg
from .test_render_flow import client, run_jobs, seed_short

__all__ = ["client"]


def sw(key: str, start: float, end: float, text: str) -> tl.SrcWord:
    return tl.SrcWord(key, start, end, text)


def test_phrases_break_at_sentences_and_pauses() -> None:
    ws = [sw("a", 0, 0.3, "hi"), sw("b", 0.3, 0.6, "there."), sw("c", 0.7, 1, "go"),
          sw("d", 2.5, 2.8, "now")]  # fmt: skip
    assert [[w.key for w in p] for p in tl.phrases(ws)] == [["a", "b"], ["c"], ["d"]]
    many = [sw(str(i), i * 0.2, i * 0.2 + 0.1, "x") for i in range(30)]
    assert [len(p) for p in tl.phrases(many)] == [14, 14, 2]


def test_spread_keeps_order_and_follows_speaking_time() -> None:
    ws = [sw("a", 0, 0.2, "x"), sw("b", 0.2, 1.0, "y"), sw("c", 1.0, 1.2, "z")]
    out = tl.spread("one two three four five", ws)
    assert " ".join(v for v in out.values() if v).split() == ["one", "two", "three", "four", "five"]
    assert len(out["b"].split()) > len(out["a"].split())  # the long word gets more
    # fewer translated words than spoken ones: the extra ones are hidden
    short = tl.spread("hello", ws)
    assert list(short.values()).count("") == 2 and "hello" in short.values()
    # Chinese is cut into small runs of characters, joined without spaces
    said = "这太疯狂了" + chr(0xFF01)  # a full-width "!" stays on the character before it
    zh = tl.spread(said, ws)
    assert "".join(zh.values()) == said and " " not in "".join(zh.values())
    assert tl.spread("", ws) == {"a": "", "b": "", "c": ""}


class FakeTranslator:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str, str]] = []

    def translate(self, texts: Sequence[str], src: str, tgt: str) -> list[str]:
        self.calls.append((list(texts), src, tgt))
        return [f"[{tgt}] " + t.upper() for t in texts]


def test_translate_words_by_phrase() -> None:
    fake = FakeTranslator()
    ws = [sw("a", 0, 0.3, "hi"), sw("b", 0.3, 0.6, "there."), sw("c", 0.7, 1, "go")]
    out = tl.translate_words(fake, ws, "en", "ur")  # type: ignore[arg-type]
    assert fake.calls == [(["hi there.", "go"], "en", "ur")]
    assert set(out) == {"a", "b", "c"} and out["c"] == "[ur] GO"
    with pytest.raises(tl.TranslateError):
        tl.translate_words(fake, ws, "en", "xx")  # type: ignore[arg-type]


def test_source_language_codes() -> None:
    assert tl.source_code("en") == "en" and tl.source_code("ur") == "ur"
    assert tl.source_code("jw") == "jv" and tl.source_code(None) == "en"
    assert tl.source_code("haw") == "en" and tl.source_code("klingon") == "en"


def test_scripts_are_detected() -> None:
    assert fonts.is_rtl("یہ بالکل پاگل ہے") and fonts.is_rtl("שלום")
    assert not fonts.is_rtl("GG یہ insane words") and not fonts.is_rtl("123")
    assert fonts.no_space("这太疯狂") and fonts.no_space("すごい") and fonts.no_space("สวัสดี")
    assert not fonts.no_space("한국어") and not fonts.no_space("hello")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows caption fonts")
def test_caption_lines_switch_font_and_spacing() -> None:
    assert fonts.script_family("impact", "پاگل") == "Segoe UI"
    assert fonts.script_family("impact", "疯狂") == "Microsoft YaHei"
    assert fonts.script_family("impact", "すごい本") == "Yu Gothic"
    assert fonts.script_family("impact", "한국") == "Malgun Gothic"
    assert fonts.script_family("impact", "नमस्ते") == "Nirmala UI"
    assert fonts.script_family("impact", "ПРИВЕТ") is None  # Impact has Cyrillic
    assert fonts.script_family("segoe_bold", "پاگل") is None  # Segoe UI has Arabic
    ur = [CaptionWord(0, 0.5, "یہ"), CaptionWord(0.5, 1, "پاگل"), CaptionWord(1, 1.5, "ہے")]
    ass = build_ass(ur, settings={"font": "impact", "mode": "plain"}, duration=2)
    line = next(x for x in ass.splitlines() if x.startswith("Dialogue") and ",CapR," in x)
    assert r"{\fnSegoe UI\b1}یہ{\fnImpact\b0} {\fnSegoe UI\b1}پاگل" in line
    zh = [CaptionWord(0, 0.5, "这太"), CaptionWord(0.5, 1, "疯狂"), CaptionWord(1, 1.5, "GG")]
    ass = build_ass(zh, settings={"font": "impact", "mode": "plain"}, duration=2)
    line = next(x for x in ass.splitlines() if x.startswith("Dialogue") and ",Cap," in x)
    assert r"这太{\fnImpact\b0}{\fnMicrosoft YaHei\b1}疯狂{\fnImpact\b0} GG" in line


def test_translate_job_returns_caption_fixes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = seed_short()
    info = client.get(f"/api/v1/shorts/{sid}/translate").json()
    assert info["source"] == "en" and {"code": "ur", "name": "Urdu"} in info["languages"]
    fake = FakeTranslator()
    monkeypatch.setattr(tl, "model_ready", lambda _d: True)
    monkeypatch.setattr(tl, "translator", lambda _p: fake)
    assert client.post(f"/api/v1/shorts/{sid}/translate", json={"target": "xx"}).status_code == 422
    r = client.post(f"/api/v1/shorts/{sid}/translate", json={"target": "ur"})
    assert r.status_code == 201, r.text
    run_jobs()
    job = client.get(f"/api/v1/jobs/{r.json()['id']}").json()
    assert job["status"] == "succeeded", job
    words = client.get(f"/api/v1/shorts/{sid}/words").json()["words"]
    over = job["result"]["overrides"]
    assert set(over) == {w["key"] for w in words} and job["result"]["target"] == "ur"
    assert all(t[2] == "ur" for t in fake.calls) and "[ur]" in " ".join(over.values())
    # the captions' own language is refused
    r = client.post(f"/api/v1/shorts/{sid}/translate", json={"target": "en"})
    run_jobs()
    job = client.get(f"/api/v1/jobs/{r.json()['id']}").json()
    assert job["status"] == "failed" and "already in English" in job["error"]


def test_model_download_is_pinned_and_checked(tmp_path: Path) -> None:
    assert len(tl.REVISION) == 40 and not tl.model_ready(tmp_path)
    for name, size in tl.FILES.items():
        assert size > 0 and name
    assert tl.model_dir(tmp_path).name == tl.FOLDER
    _ = JobContext  # the job reports download progress through ctx.progress


@needs_ffmpeg
def test_urdu_line_starts_on_the_right(tmp_path: Path) -> None:
    """libass, with the default left-to-right base, kept Urdu words in reading order
    left to right; the CapR style (Encoding -1) puts the first spoken word on the right."""
    import numpy as np
    from PIL import Image

    from clipforge.core import ffmpeg

    words = [CaptionWord(0, 0.5, "یہ"), CaptionWord(0.5, 1, "بالکل"), CaptionWord(1, 1.6, "پاگل")]
    ass = build_ass(words, settings={"y": 0.5, "words": 3}, duration=2.0, size=(1080, 600))
    assert "Style: CapR," in ass and ass.count(",CapR,,") == 3
    (tmp_path / "c.ass").write_text(ass, encoding="utf-8")
    subprocess.run(
        [ffmpeg._exe("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
         "color=c=0x1E2130:s=1080x600:d=2", "-vf", "subtitles=c.ass", "-ss", "0.2",
         "-frames:v", "1", "f.png"],
        cwd=tmp_path, check=True,
    )  # fmt: skip
    a = np.asarray(Image.open(tmp_path / "f.png").convert("RGB")).astype(int)
    yellow = np.nonzero((a[..., 0] > 220) & (a[..., 1] > 190) & (a[..., 2] < 90))[1]
    white = np.nonzero((a[..., 0] > 235) & (a[..., 1] > 235) & (a[..., 2] > 235))[1]
    assert yellow.size and white.size and yellow.min() > white.max()  # first word: rightmost
    # an English line keeps the plain style
    assert "CapR" not in build_ass([CaptionWord(0, 1, "hello")], duration=2)
