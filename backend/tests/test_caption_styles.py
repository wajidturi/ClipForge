"""Caption styles (8a): a golden ASS file and a preview picture for every style.

Golden files live in tests/golden/captions/. After changing a style on purpose,
rewrite them with:  UPDATE_GOLDEN=1 uv run pytest tests/test_caption_styles.py
"""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from PIL import Image

from clipforge.pipeline.render import caption_preview, captions
from clipforge.pipeline.render import scene as sc
from clipforge.pipeline.render.edl import CaptionWord

GOLDEN = Path(__file__).parent / "golden" / "captions"
WORDS = [
    CaptionWord(0.0, 0.4, "no"),
    CaptionWord(0.4, 0.8, "way"),
    CaptionWord(0.8, 1.3, "he"),
    CaptionWord(1.3, 1.9, "clutched"),
    CaptionWord(1.9, 2.4, "that!"),
    CaptionWord(3.4, 3.9, "insane"),
]


@pytest.fixture
def font_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Font ids instead of system families: the same golden on Windows and Linux."""
    monkeypatch.setattr(captions, "ass_family", lambda font_id: (font_id, False))


def golden_ass(style: str) -> str:
    return captions.build_ass(WORDS, style=style, keywords=["clutched"], duration=4.0)


def test_there_are_about_thirty_styles() -> None:
    assert len(captions.STYLES) >= 30
    for key, st in captions.STYLES.items():
        assert st.name == key
        assert st.animation in captions.ANIMATIONS
        assert st.mode in ("highlight", "single", "karaoke", "plain")


@pytest.mark.parametrize("style", list(captions.STYLES))
def test_style_matches_its_golden_file(style: str, font_ids: None) -> None:
    path = GOLDEN / f"{style}.ass"
    text = golden_ass(style)
    if os.environ.get("UPDATE_GOLDEN") or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        if not os.environ.get("UPDATE_GOLDEN"):
            pytest.fail(f"wrote a new golden file {path.name}: check it in")
    assert text == path.read_text(encoding="utf-8")
    assert captions.coverage(WORDS, text) == 1.0  # every spoken word is shown


def test_no_golden_file_is_left_over() -> None:
    assert {p.stem for p in GOLDEN.glob("*.ass")} == set(captions.STYLES)


@pytest.mark.parametrize("style", list(captions.STYLES))
def test_style_has_a_preview_picture(style: str) -> None:
    png = caption_preview.preview_png(style)
    im = Image.open(io.BytesIO(png)).convert("L")
    assert im.size == (456, 150)
    lo, hi = im.getextrema()
    assert hi - lo > 60  # the text is drawn, not just the background


def test_new_fields_reach_the_ass_file() -> None:
    st = captions.Style(
        "t", "t", "impact", 80, shadow=5, shadow_color="#112233", glow=4, spacing=3, grow=1.3
    )
    captions.STYLES["t"] = st
    try:
        text = captions.build_ass(WORDS[:3], style="t")
    finally:
        del captions.STYLES["t"]
    cap = next(ln for ln in text.splitlines() if ln.startswith("Style: Cap"))
    f = cap.split(",")
    assert f[13] == "3"  # Spacing
    assert f[6] == "&H60332211"  # BackColour = shadow colour, partly transparent
    assert f[17] == "5"  # Shadow
    assert "\\blur4" in text and "\\fscx130\\fscy130" in text


@pytest.mark.parametrize(
    ("animation", "tag"),
    [("pop", "\\t(0,110"), ("bounce", "\\fscx70"), ("fade", "\\fad(150,0)"), ("slide", "\\move(")],
)
def test_each_entrance_animation(animation: str, tag: str) -> None:
    text = captions.build_ass(WORDS[:3], settings={"preset": "classic", "animation": animation})
    first = next(ln for ln in text.splitlines() if ",Cap," in ln)
    assert tag in first


def test_slide_ends_where_the_caption_normally_sits() -> None:
    st = captions.resolve_style("esports")
    mv = captions.margin_for(st, 1920)
    tag = captions.entrance(st, (1080, 1920), mv)
    assert tag.endswith(f"\\move(540,{1920 - mv + 50},540,{1920 - mv},0,150)}}")


def test_old_scenes_keep_the_presets_own_shadow() -> None:
    """Scenes saved before 8a have no shadow etc.: they get the preset's value."""
    cap = sc.Captions(preset="minimal")
    assert (cap.shadow, cap.grow, cap.shadow_color) == (2, 1.0, "#000000")
    st = captions.resolve_style("minimal", cap.model_dump())
    assert st.shadow == captions.STYLES["minimal"].shadow == 2


def test_studio_presets_carry_every_style_field() -> None:
    p = sc.caption_preset("neon")
    assert (p.glow, p.animation, p.outline_color) == (6, "fade", "#7A2BFF")
    assert set(sc.caption_presets()) == set(captions.STYLES)
    # what the studio sends back renders the same as the preset itself
    a = captions.build_ass(WORDS, style="neon")
    b = captions.build_ass(WORDS, settings=p.model_dump())
    assert a == b


def test_words_after_a_coloured_one_keep_the_styles_colour() -> None:
    """They went back to white: on 'label' (dark text on yellow) they vanished."""
    text = captions.build_ass(WORDS[:3], style="label")
    first = next(ln for ln in text.splitlines() if ",Cap," in ln)
    assert first.endswith(r"NO{\c&H00111111} WAY HE")


def test_em_scale_turns_ass_sizes_into_browser_px() -> None:
    """The studio drew captions 12-41 % too big: libass reads a size as line height."""
    from clipforge.pipeline.render import fonts

    for f in fonts.available():
        assert 0.6 < fonts.em_scale(f.id) <= 1.0
    if fonts.font_path("arial_black") == fonts.WIN / "ariblk.ttf":  # Windows fonts
        assert fonts.em_scale("arial_black") == pytest.approx(0.709, abs=0.002)
