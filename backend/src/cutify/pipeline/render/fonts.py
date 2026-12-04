"""Fonts shared by the renderer (Pillow + libass) and the browser preview.

The browser loads the very same files through ``GET /api/v1/fonts/{id}`` under the
family name ``cutify-<id>``, so what the studio shows is what FFmpeg burns in.
On Windows the system fonts are used; elsewhere DejaVu is the fallback.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

WIN = Path(r"C:\Windows\Fonts")
LINUX_BOLD = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
LINUX_EMOJI = Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")


@dataclass(frozen=True)
class Font:
    id: str
    label: str
    family: str  # family name as libass knows it
    bold: bool  # ASS Bold flag for this family
    win_file: str
    category: str  # headline | text | fun | serif | emoji


FONTS: dict[str, Font] = {
    f.id: f
    for f in [
        Font("impact", "Impact (gaming headline)", "Impact", False, "impact.ttf", "headline"),
        Font("arial_black", "Arial Black", "Arial Black", False, "ariblk.ttf", "headline"),
        Font("segoe_black", "Segoe UI Black", "Segoe UI Black", False, "seguibl.ttf", "headline"),
        Font(
            "franklin", "Franklin Gothic", "Franklin Gothic Medium", False, "framd.ttf", "headline"
        ),
        Font("segoe_bold", "Segoe UI Bold", "Segoe UI", True, "segoeuib.ttf", "text"),
        Font("trebuchet", "Trebuchet Bold", "Trebuchet MS", True, "trebucbd.ttf", "text"),
        Font("verdana", "Verdana Bold", "Verdana", True, "verdanab.ttf", "text"),
        Font("comic", "Comic Bold (fun)", "Comic Sans MS", True, "comicbd.ttf", "fun"),
        Font("georgia", "Georgia Bold (cinematic)", "Georgia", True, "georgiab.ttf", "serif"),
        Font("emoji", "Emoji", "Segoe UI Emoji", False, "seguiemj.ttf", "emoji"),
    ]
}
DEFAULT_FONT = "impact"


@lru_cache
def font_path(font_id: str) -> Path | None:
    f = FONTS.get(font_id) or FONTS[DEFAULT_FONT]
    if sys.platform == "win32":
        p = WIN / f.win_file
        if p.exists():
            return p
    fallback = LINUX_EMOJI if f.id == "emoji" else LINUX_BOLD
    return fallback if fallback.exists() else None


def available() -> list[Font]:
    return [f for f in FONTS.values() if font_path(f.id) is not None]


@lru_cache
def em_scale(font_id: str) -> float:
    """libass reads an ASS font size as the font's whole line height (winAscent +
    winDescent); a browser reads a px size as the em. A caption of size S therefore
    draws at S * em_scale px in the studio canvas (Arial Black 0.71, Georgia 0.88)."""
    path = font_path(font_id)
    if path is None:
        return 1.0
    try:
        from fontTools.ttLib import TTFont  # type: ignore[import-untyped]

        with TTFont(path, fontNumber=0, lazy=True) as t:
            os2 = t["OS/2"]
            height = os2.usWinAscent + os2.usWinDescent
            return round(t["head"].unitsPerEm / height, 4) if height else 1.0
    except Exception:  # a font fontTools cannot read: no correction
        return 1.0


def ass_family(font_id: str) -> tuple[str, bool]:
    """(family, bold) for an ASS style line."""
    f = FONTS.get(font_id) or FONTS[DEFAULT_FONT]
    if sys.platform != "win32":
        return "DejaVu Sans", True
    return f.family, f.bold


# ------------------------------------------------------------------ other scripts
# Caption fonts are Latin (and Cyrillic). A word in another script (a translation, or a
# caption fix typed in Urdu) is drawn in a font that has it, the rest stay as styled.
# (first code point, last, family, bold) - Windows families, Noto on Linux.
SCRIPTS: tuple[tuple[int, int, str, str], ...] = (
    (0x0590, 0x05FF, "Segoe UI", "Noto Sans Hebrew"),
    (0x0600, 0x06FF, "Segoe UI", "Noto Sans Arabic"),
    (0x0750, 0x077F, "Segoe UI", "Noto Sans Arabic"),
    (0x08A0, 0x08FF, "Segoe UI", "Noto Sans Arabic"),
    (0xFB50, 0xFDFF, "Segoe UI", "Noto Sans Arabic"),
    (0xFE70, 0xFEFF, "Segoe UI", "Noto Sans Arabic"),
    (0x0900, 0x0DFF, "Nirmala UI", "Noto Sans Devanagari"),
    (0x0E00, 0x0E7F, "Leelawadee UI", "Noto Sans Thai"),
    (0x1100, 0x11FF, "Malgun Gothic", "Noto Sans CJK KR"),
    (0x3130, 0x318F, "Malgun Gothic", "Noto Sans CJK KR"),
    (0xAC00, 0xD7AF, "Malgun Gothic", "Noto Sans CJK KR"),
    (0x3040, 0x30FF, "Yu Gothic", "Noto Sans CJK JP"),
    (0x3000, 0x303F, "Microsoft YaHei", "Noto Sans CJK SC"),
    (0x3400, 0x4DBF, "Microsoft YaHei", "Noto Sans CJK SC"),
    (0x4E00, 0x9FFF, "Microsoft YaHei", "Noto Sans CJK SC"),
    (0xF900, 0xFAFF, "Microsoft YaHei", "Noto Sans CJK SC"),
    (0xFF00, 0xFFEF, "Microsoft YaHei", "Noto Sans CJK SC"),
)


@lru_cache
def _cmap(font_id: str) -> frozenset[int] | None:
    path = font_path(font_id)
    if path is None:
        return None
    try:
        from fontTools.ttLib import TTFont

        with TTFont(path, fontNumber=0, lazy=True) as t:
            return frozenset(t.getBestCmap() or {})
    except Exception:
        return None


def script_family(font_id: str, text: str) -> str | None:
    """The family to draw `text` with when the caption font lacks its letters, else None.
    Japanese kana anywhere in the word picks the Japanese font for its kanji too."""
    have = _cmap(font_id)
    missing = [ord(c) for c in text if c.isalpha() and (have is None or ord(c) not in have)]
    if not missing:
        return None
    win = sys.platform == "win32"
    if any(0x3040 <= o <= 0x30FF for o in missing):
        return "Yu Gothic" if win else "Noto Sans CJK JP"
    for o in missing:
        for lo, hi, w, other in SCRIPTS:
            if lo <= o <= hi:
                return w if win else other
    return None


RTL_RANGES = ((0x0590, 0x08FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF))


def is_rtl(text: str) -> bool:
    """Mostly Hebrew / Arabic-script letters (Urdu, Persian...)."""
    letters = [ord(c) for c in text if c.isalpha()]
    rtl = sum(1 for o in letters if any(lo <= o <= hi for lo, hi in RTL_RANGES))
    return bool(letters) and rtl * 2 > len(letters)


def no_space(text: str) -> bool:
    """Chinese, Japanese and Thai words sit next to each other without a space."""
    letters = [ord(c) for c in text if c.isalpha()]
    odd = sum(
        1
        for o in letters
        if 0x0E00 <= o <= 0x0E7F or 0x3040 <= o <= 0x30FF or 0x3400 <= o <= 0x9FFF
        or 0xF900 <= o <= 0xFAFF
    )  # fmt: skip
    return bool(letters) and odd * 2 > len(letters)
