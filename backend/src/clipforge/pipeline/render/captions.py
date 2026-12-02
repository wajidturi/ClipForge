"""Word-by-word captions and the hook banner as an ASS subtitle file (burned by libass).

Styles are data (`STYLES`), so adding one is a dictionary entry. Modes:
- highlight : a group of words, the spoken word in the highlight colour
- single    : one big word at a time with a small pop
- karaoke   : the group fills with colour as it is spoken (\\kf)
- plain     : the group only, no highlight
Keywords (from the pick) stay in the keyword colour (green) in every style.
Every field has a twin in the studio canvas (features/studio/compositor.ts), so the
preview matches the burn-in.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from clipforge.pipeline.render.edl import CaptionWord
from clipforge.pipeline.render.fonts import ass_family, is_rtl, no_space, script_family

W, H = 1080, 1920


def ass_color(rgb: str, alpha: int = 0) -> str:
    """'#RRGGBB' -> '&HAABBGGRR' (alpha 0 = opaque)."""
    r, g, b = rgb[1:3], rgb[3:5], rgb[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


@dataclass(frozen=True)
class Style:
    name: str
    label: str
    font_id: str  # see fonts.FONTS (shared with the browser preview)
    size: int
    color: str = "#FFFFFF"
    highlight: str = "#FFE135"
    keyword: str = "#3DDC84"
    outline_color: str = "#000000"
    outline: float = 6
    shadow: float = 0  # drop shadow offset (px)
    shadow_color: str = "#000000"
    box: str | None = None  # opaque box colour behind the text
    upper: bool = True
    group: int = 3
    mode: str = "highlight"
    y: float = 0.7  # centre of the caption line (fraction of the height)
    animation: str = "none"  # see ANIMATIONS: how each new group comes in
    glow: float = 0  # blur of the outline and shadow: a neon glow
    spacing: float = 0  # extra space between letters (px)
    grow: float = 1.0  # the spoken word's size in highlight mode (1.2 = 20 % bigger)


ANIMATIONS = ("none", "pop", "bounce", "fade", "slide")
SLIDE_PX = 50  # how far a sliding group rises


STYLES: dict[str, Style] = {
    "gaming": Style(
        "gaming",
        "Gaming (bold, pops in)",
        "impact",
        96,
        highlight="#FFE135",
        outline=8,
        group=2,
        animation="pop",
    ),
    "classic": Style(
        "classic", "Classic (white caps, yellow word)", "arial_black", 78, animation="pop"
    ),
    "word": Style(
        "word",
        "One word (big, punchy)",
        "impact",
        132,
        outline=9,
        group=1,
        mode="single",
        highlight="#FFFFFF",
    ),
    "box": Style(
        "box",
        "Box (text on a colour block)",
        "arial_black",
        70,
        color="#FFFFFF",
        highlight="#111111",
        box="#7C5CFF",
        outline=14,
        group=3,
        animation="pop",
    ),
    "karaoke": Style(
        "karaoke",
        "Karaoke (fills as spoken)",
        "arial_black",
        74,
        color="#FFFFFF",
        highlight="#FFE135",
        mode="karaoke",
        animation="pop",
    ),
    "minimal": Style(
        "minimal",
        "Minimal (small, lower)",
        "segoe_bold",
        58,
        outline=2,
        shadow=2,
        upper=False,
        group=5,
        mode="plain",
    ),
    # --- 8a: bold highlight styles
    "punch": Style(
        "punch",
        "Punch (spoken word grows)",
        "arial_black",
        86,
        outline=8,
        shadow=4,
        grow=1.22,
        animation="pop",
    ),
    "hype": Style(
        "hype",
        "Hype (two big words, bounce)",
        "impact",
        108,
        highlight="#FF3B5C",
        outline=10,
        shadow=6,
        group=2,
        animation="bounce",
    ),
    "grow": Style(
        "grow",
        "Grow (huge spoken word)",
        "impact",
        92,
        highlight="#FFFFFF",
        outline=8,
        grow=1.35,
    ),
    "gold": Style(
        "gold",
        "Gold (gold text, white word)",
        "segoe_black",
        84,
        color="#FFD86B",
        highlight="#FFFFFF",
        outline_color="#4A2E00",
        outline=7,
        shadow=4,
        animation="pop",
    ),
    "fire": Style(
        "fire",
        "Fire (orange glow)",
        "impact",
        100,
        highlight="#FF7A00",
        outline_color="#B3261E",
        outline=7,
        glow=4,
        group=2,
        animation="bounce",
    ),
    "ice": Style(
        "ice",
        "Ice (cool blue)",
        "segoe_black",
        82,
        color="#EAF8FF",
        highlight="#6CD4FF",
        outline_color="#003B5C",
        outline=7,
        shadow=3,
        shadow_color="#00121F",
    ),
    "toxic": Style(
        "toxic",
        "Toxic (lime green)",
        "impact",
        98,
        highlight="#A6FF00",
        keyword="#00E5FF",
        outline_color="#0B2A00",
        outline=8,
        group=2,
        animation="pop",
    ),
    "sunset": Style(
        "sunset",
        "Sunset (warm pink)",
        "arial_black",
        78,
        color="#FFF1E6",
        highlight="#FF5E62",
        outline_color="#4A1030",
        outline=7,
        shadow=4,
        shadow_color="#2A0018",
    ),
    "pastel": Style(
        "pastel",
        "Pastel (soft pink)",
        "trebuchet",
        76,
        highlight="#FF8FD1",
        outline_color="#3A1145",
        outline=6,
        upper=False,
        animation="fade",
    ),
    # --- glow
    "neon": Style(
        "neon",
        "Neon (glowing outline)",
        "segoe_black",
        84,
        color="#F2FFFF",
        highlight="#00F0FF",
        keyword="#FF4FD8",
        outline_color="#7A2BFF",
        outline=5,
        glow=6,
        animation="fade",
    ),
    "esports": Style(
        "esports",
        "Esports (cyan, slides up)",
        "segoe_black",
        86,
        highlight="#00E5FF",
        outline=8,
        spacing=2,
        animation="slide",
    ),
    "horror": Style(
        "horror",
        "Horror (blood red, blurred)",
        "georgia",
        84,
        color="#E8E8E8",
        highlight="#C00000",
        outline_color="#1A0000",
        outline=6,
        glow=3,
        animation="fade",
    ),
    # --- boxes and labels
    "news": Style(
        "news",
        "News (white on red, slides up)",
        "franklin",
        70,
        highlight="#FFE135",
        box="#D0021B",
        outline=14,
        group=4,
        animation="slide",
    ),
    "label": Style(
        "label",
        "Label (black on yellow)",
        "arial_black",
        68,
        color="#111111",
        highlight="#D0021B",
        keyword="#0B7A3B",
        box="#FFE135",
        outline=14,
    ),
    "bubble": Style(
        "bubble",
        "Bubble (dark on white)",
        "segoe_black",
        66,
        color="#111111",
        highlight="#7C5CFF",
        keyword="#0B7A3B",
        box="#FFFFFF",
        outline=16,
        upper=False,
        animation="pop",
    ),
    "subtitle": Style(
        "subtitle",
        "Subtitle (film, on black)",
        "segoe_bold",
        54,
        box="#000000",
        outline=10,
        upper=False,
        group=6,
        mode="plain",
        y=0.84,
    ),
    # --- fun
    "comic": Style(
        "comic",
        "Comic (fun font, bounce)",
        "comic",
        82,
        highlight="#FFD400",
        outline=7,
        shadow=5,
        upper=False,
        animation="bounce",
    ),
    "drop": Style(
        "drop",
        "Drop shadow (no outline)",
        "arial_black",
        80,
        outline=0,
        shadow=7,
    ),
    # --- calm
    "cinematic": Style(
        "cinematic",
        "Cinematic (serif, fades in)",
        "georgia",
        62,
        outline=0,
        shadow=3,
        upper=False,
        group=5,
        mode="plain",
        spacing=2,
        animation="fade",
        y=0.8,
    ),
    "whisper": Style(
        "whisper",
        "Whisper (small, soft grey)",
        "segoe_bold",
        50,
        color="#E2E2E2",
        outline=0,
        shadow=2,
        upper=False,
        group=6,
        mode="plain",
        animation="fade",
        y=0.85,
    ),
    "spaced": Style(
        "spaced",
        "Spaced (wide letters)",
        "franklin",
        64,
        outline=4,
        spacing=8,
        animation="fade",
    ),
    # --- one word
    "word_neon": Style(
        "word_neon",
        "One word, neon",
        "impact",
        128,
        color="#F2FFFF",
        outline_color="#00C2FF",
        outline=6,
        glow=7,
        group=1,
        mode="single",
    ),
    "word_red": Style(
        "word_red",
        "One word, red outline",
        "impact",
        136,
        outline_color="#E0001B",
        outline=10,
        shadow=6,
        group=1,
        mode="single",
    ),
    # --- karaoke
    "karaoke_neon": Style(
        "karaoke_neon",
        "Karaoke, neon",
        "segoe_black",
        78,
        highlight="#00F0FF",
        outline_color="#7A2BFF",
        outline=5,
        glow=5,
        mode="karaoke",
    ),
    "karaoke_fire": Style(
        "karaoke_fire",
        "Karaoke, fire",
        "impact",
        96,
        highlight="#FF7A00",
        outline_color="#8B0000",
        outline=8,
        group=2,
        mode="karaoke",
        animation="pop",
    ),
}
DEFAULT_STYLE = "classic"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _clean(text: str) -> str:
    return re.sub(r"[{}\\]", "", text).replace("\n", " ").strip()


def _norm(word: str) -> str:
    return re.sub(r"[^\w']", "", word).upper()


@dataclass(frozen=True)
class Group:
    words: tuple[CaptionWord, ...]
    start: float
    end: float


def group_words(words: list[CaptionWord], size: int, *, max_gap: float = 0.6) -> list[Group]:
    groups: list[list[CaptionWord]] = []
    for w in words:
        cur = groups[-1] if groups else None
        if (
            cur is None
            or len(cur) >= size
            or w.start - cur[-1].end > max_gap
            or cur[-1].text.rstrip().endswith((".", "?", "!"))
        ):
            groups.append([w])
        else:
            cur.append(w)
    out: list[Group] = []
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0].start if i + 1 < len(groups) else g[-1].end + 0.6
        out.append(Group(tuple(g), g[0].start, min(nxt, g[-1].end + 0.6)))
    return out


def _word_text(w: CaptionWord, style: Style, family: str = "", bold: bool = False) -> str:
    """The word as shown. A word in a script the caption font lacks (Urdu, Chinese...)
    switches to a font that has it, then back to the caption font (`family`)."""
    t = _clean(w.text)
    t = t.upper() if style.upper else t
    if family and (other := script_family(style.font_id, t)):
        return f"{{\\fn{other}\\b1}}{t}{{\\fn{family}\\b{1 if bold else 0}}}"
    return t


def _join(parts: list[str], words: tuple[CaptionWord, ...]) -> str:
    """Words joined by spaces, except between Chinese / Japanese / Thai words. A line of
    Arabic-script or Hebrew words keeps this (spoken) order: libass lays it out right to
    left."""
    out = parts[0] if parts else ""
    for i in range(1, len(parts)):
        tight = no_space(words[i - 1].text) and no_space(words[i].text)
        out += ("" if tight else " ") + parts[i]
    return out


def _colored(text: str, color: str, back: str) -> str:
    """`text` in `color`, then back to the style's own text colour `back`."""
    return f"{{\\c{ass_color(color)}}}{text}{{\\c{ass_color(back)}}}"


SETTING_FIELDS = {
    "font": "font_id",
    "size": "size",
    "color": "color",
    "highlight": "highlight",
    "keyword": "keyword",
    "outline_color": "outline_color",
    "outline": "outline",
    "box": "box",
    "upper": "upper",
    "words": "group",
    "mode": "mode",
    "y": "y",
    "animation": "animation",
    "shadow": "shadow",
    "shadow_color": "shadow_color",
    "glow": "glow",
    "spacing": "spacing",
    "grow": "grow",
}


def resolve_style(style: str = DEFAULT_STYLE, settings: Mapping[str, Any] | None = None) -> Style:
    """A preset with the studio's caption settings applied on top."""
    st = STYLES.get(style, STYLES[DEFAULT_STYLE])
    if settings:
        st = STYLES.get(str(settings.get("preset") or style), st)
        # None = the preset's own value (scenes saved before a field existed)
        over = {f: v for k, f in SETTING_FIELDS.items() if (v := settings.get(k)) is not None}
        st = replace(st, **over)
    return st


def margin_for(st: Style, height: int) -> int:
    """Bottom margin that puts the centre of a one-line caption at `st.y`."""
    return max(10, int(height - (st.y * height + st.size * 0.55)))


def entrance(st: Style, size: tuple[int, int], margin_v: int) -> str:
    """Override tags that bring a new group in (the canvas mirrors each curve)."""
    if st.animation == "pop":
        return "{\\fscx114\\fscy114\\t(0,110,\\fscx100\\fscy100)}"
    if st.animation == "bounce":
        return "{\\fscx70\\fscy70\\t(0,120,\\fscx112\\fscy112)\\t(120,220,\\fscx100\\fscy100)}"
    if st.animation == "fade":
        return "{\\fad(150,0)}"
    if st.animation == "slide":
        x, y = size[0] // 2, size[1] - margin_v  # bottom-centre anchor (alignment 2)
        return f"{{\\fad(120,0)\\move({x},{y + SLIDE_PX},{x},{y},0,150)}}"
    return ""


def build_ass(
    words: list[CaptionWord],
    *,
    style: str = DEFAULT_STYLE,
    settings: Mapping[str, Any] | None = None,
    keywords: list[str] | None = None,
    hook: str | None = None,
    hook_s: float = 3.0,
    margin_v: int | None = None,
    duration: float | None = None,
    size: tuple[int, int] = (W, H),
) -> str:
    """`size` must equal the video size: libass stretches PlayRes to the frame, so a
    1080x1920 script on a 1080x1350 video would squash the text.

    `settings` are the scene's caption settings (font, size, colours, words per line,
    position, animation); `hook` adds the old top banner (templates draw their own)."""
    st = resolve_style(style, settings)
    if margin_v is None:
        margin_v = margin_for(st, size[1])
    family, bold = ass_family(st.font_id)
    kw = {_norm(k) for k in keywords or [] if k.strip()}
    box = st.box is not None
    cap_style = (
        f"Style: Cap,{family},{st.size},{ass_color(st.color)},{ass_color(st.color)},"
        f"{ass_color(st.box or st.outline_color)},{ass_color(st.box or st.shadow_color, 0x60)},"
        f"{-1 if bold else 0},0,0,0,100,100,{st.spacing:g},0,{3 if box else 1},"
        f"{st.outline:g},{st.shadow:g},2,80,80,{margin_v},1"
    )
    groups = group_words(words, st.group)
    # Urdu / Arabic / Hebrew lines: the same style with Encoding -1, which makes libass
    # pick the line's base direction, so the first spoken word is on the right (with the
    # default left-to-right base the words stay in reading order left to right)
    rtl = [is_rtl(" ".join(w.text for w in g.words)) for g in groups]
    rtl_style = [cap_style.replace("Style: Cap,", "Style: CapR,").rsplit(",", 1)[0] + ",-1"]
    if not any(rtl):
        rtl_style = []
    hfam, _ = ass_family("arial_black")
    hook_style = (
        f"Style: Hook,{hfam},76,{ass_color('#111111')},"
        f"{ass_color('#111111')},{ass_color('#FFFFFF')},{ass_color('#FFFFFF')},"
        "-1,0,0,0,100,100,0,0,3,18,0,8,90,90,190,1"
    )
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {size[0]}",
        f"PlayResY: {size[1]}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        cap_style,
        *rtl_style,
        hook_style,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    if hook:
        end = min(hook_s, duration) if duration else hook_s
        lines.append(
            f"Dialogue: 1,{_ts(0)},{_ts(end)},Hook,,0,0,0,,{{\\fad(0,250)}}{_clean(hook).upper()}"
        )

    def colour_of(w: CaptionWord) -> str | None:
        return st.keyword if _norm(w.text) in kw else None

    pop = entrance(st, size, margin_v)
    blur = f"{{\\blur{st.glow:g}}}" if st.glow > 0 else ""
    big = f"{{\\fscx{round(st.grow * 100)}\\fscy{round(st.grow * 100)}}}"
    normal = "{\\fscx100\\fscy100}"
    for g, right_to_left in zip(groups, rtl, strict=True):
        cap = "CapR" if right_to_left else "Cap"
        if st.mode == "single":
            for i, w in enumerate(g.words):
                end = g.words[i + 1].start if i + 1 < len(g.words) else g.end
                text = _word_text(w, st, family, bold)
                if c := colour_of(w):
                    text = _colored(text, c, st.color)
                one = "{\\fscx118\\fscy118\\t(0,90,\\fscx100\\fscy100)}"
                lines.append(
                    f"Dialogue: 0,{_ts(w.start)},{_ts(end)},{cap},,0,0,0,,{blur}{one}{text}"
                )
        elif st.mode == "karaoke":
            parts = []
            for i, w in enumerate(g.words):
                nxt = g.words[i + 1].start if i + 1 < len(g.words) else w.end
                cs = max(1, round((nxt - w.start) * 100))
                text = _word_text(w, st, family, bold)
                fill = colour_of(w) or st.highlight
                parts.append(f"{{\\kf{cs}\\1c{ass_color(fill)}\\2c{ass_color(st.color)}}}{text}")
            lines.append(
                f"Dialogue: 0,{_ts(g.start)},{_ts(g.end)},{cap},,0,0,0,,{blur}{pop}"
                + _join(parts, g.words)
            )
        elif st.mode == "plain":
            shown = []
            for w in g.words:
                t = _word_text(w, st, family, bold)
                shown.append(_colored(t, c, st.color) if (c := colour_of(w)) else t)
            text = _join(shown, g.words)
            lines.append(f"Dialogue: 0,{_ts(g.start)},{_ts(g.end)},{cap},,0,0,0,,{blur}{pop}{text}")
        else:  # highlight
            for i, cur in enumerate(g.words):
                a = g.start if i == 0 else cur.start
                b = g.words[i + 1].start if i + 1 < len(g.words) else g.end
                parts = []
                for w in g.words:
                    t = _word_text(w, st, family, bold)
                    if w is cur and st.grow != 1:
                        parts.append(big + _colored(t, st.highlight, st.color) + normal)
                    elif w is cur:
                        parts.append(_colored(t, st.highlight, st.color))
                    elif c := colour_of(w):
                        parts.append(_colored(t, c, st.color))
                    else:
                        parts.append(t)
                lead = pop if i == 0 else ""
                lines.append(
                    f"Dialogue: 0,{_ts(a)},{_ts(b)},{cap},,0,0,0,,{blur}{lead}"
                    + _join(parts, g.words)
                )
    return "\n".join(lines) + "\n"


def coverage(words: list[CaptionWord], ass_text: str) -> float:
    """Share of spoken words that appear in some caption event (QC)."""
    if not words:
        return 1.0
    events = " ".join(
        re.sub(r"\{[^}]*\}", "", line.split(",", 9)[-1]).upper()
        for line in ass_text.splitlines()
        if line.startswith("Dialogue:") and (",Cap," in line or ",CapR," in line)
    )
    found = sum(
        1 for w in words if _norm(w.text) and _norm(w.text) in re.sub(r"[^\w' ]", " ", events)
    )
    return found / len(words)
