"""A preview picture of each caption style, burned by libass like a real render.

The studio shows these on the style buttons, so what you pick is what FFmpeg draws.
One frame of three spoken words on a dark strip (its middle), taken when the second word is
being said (after every entrance animation has finished).
"""

from __future__ import annotations

import tempfile
from functools import lru_cache
from pathlib import Path

from clipforge.core import ffmpeg
from clipforge.pipeline.render.captions import STYLES, build_ass
from clipforge.pipeline.render.edl import CaptionWord

SIZE = (1080, 420)  # rendered at full caption scale
CROP = (760, 250)  # the middle, where the words are: bigger text on a small button
OUT_W = 456
WORDS = [
    CaptionWord(0.0, 0.3, "this"),
    CaptionWord(0.3, 1.2, "is"),
    CaptionWord(1.2, 1.6, "insane"),
]
KEYWORDS: list[str] = []  # keyword green would make every preview look alike
AT_S = 0.8  # the second word is spoken; pop, bounce, fade and slide are done
BACKGROUND = "0x1E2130"


def preview_ass(style: str) -> str:
    return build_ass(
        WORDS,
        style=style,
        settings={"preset": style, "y": 0.5},
        keywords=KEYWORDS,
        duration=2.0,
        size=SIZE,
    )


@lru_cache(maxsize=64)
def preview_png(style: str) -> bytes:
    """PNG bytes for `style` (a key of STYLES). Cached: styles are fixed in code."""
    if style not in STYLES:
        raise KeyError(style)
    with tempfile.TemporaryDirectory(prefix="cf-capprev-") as tmp:
        d = Path(tmp)
        (d / "cap.ass").write_text(preview_ass(style), encoding="utf-8")
        ffmpeg.run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c={BACKGROUND}:s={SIZE[0]}x{SIZE[1]}:d=2",
                "-vf",
                f"subtitles=filename=cap.ass,crop={CROP[0]}:{CROP[1]},scale={OUT_W}:-2",
                "-ss",
                str(AT_S),
                "-frames:v",
                "1",
                "out.png",
            ],
            cwd=d,
            timeout_s=30,
        )
        return (d / "out.png").read_bytes()
