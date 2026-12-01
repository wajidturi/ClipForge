"""Formats: how the parts of a Short are put together, and the cards that explain it.

A format turns the Short's parts (source time ranges) into the parts the video plays,
in order, and adds *format cards*: ordinary scene layers with a ``fmt_`` role, so they
can be moved, restyled or hidden in the studio like any template element.

- moment: one moment as it happened; no cards.
- callback: setup, payoff (in source order); EARLIER tag, then a "40 MINUTES LATER" card.
- compilation: 2-5 parts in any order, played as listed; a #3 -> #1 badge per part.
- escalation: 2-5 parts in order; ATTEMPT 1..n tags getting hotter.
- thenvsnow: then, now (in order); THEN / NOW tags and a "2 HOURS LATER" card.
- reveal: 1 part + payoff time; plays 1.7 s of the payoff (WATCH THIS), then a
  "HOW IT STARTED" card and the whole part.
- chat: 1 part; chat replay messages as bubbles.
- waitforit: 1 part + payoff time; the build-up loses its pauses, WAIT FOR IT and a
  bar that fills up to the payoff.

Labels: a part's label replaces its card text (empty = the default above).
"""

from __future__ import annotations

import hashlib
import itertools
import json
from dataclasses import dataclass
from typing import Any

from clipforge.pipeline.render.scene import Layer

TEASER_BEFORE, TEASER_AFTER = 0.8, 0.9  # reveal: the cold open around the payoff
JUMP_S = 1.4  # how long a jump card stays
CHAT_MAX = 12
CHAT_SHOW_S = 2.6
CHAT_SLOTS = (0.78, 0.84, 0.9)
MAX_PART_S = 120.0
MAX_TOTAL_S = 180.0


@dataclass(frozen=True)
class FormatInfo:
    id: str
    name: str
    tagline: str
    min_parts: int
    max_parts: int
    ordered: bool  # parts must follow each other in the source
    payoff: bool  # needs a payoff time inside the (last) part


FORMATS: dict[str, FormatInfo] = {
    f.id: f
    for f in (
        FormatInfo("moment", "Moment", "One moment, as it happened", 1, 1, False, False),
        FormatInfo(
            "callback", "Callback", "A claim early on, the payoff much later", 2, 2, True, False
        ),
        FormatInfo("compilation", "Compilation", "Top moments counted down", 2, 5, False, False),
        FormatInfo("escalation", "Escalation", "It keeps getting worse", 2, 5, True, False),
        FormatInfo(
            "thenvsnow", "Then vs now", "The same thing, before and after", 2, 2, True, False
        ),
        FormatInfo(
            "reveal", "Reveal", "Open on the payoff, then how it started", 1, 1, False, True
        ),
        FormatInfo("chat", "Chat overlay", "What chat said, on screen", 1, 1, False, False),
        FormatInfo(
            "waitforit", "Wait for it", "Squeezed build-up to the payoff", 1, 1, False, True
        ),
    )
}


@dataclass(frozen=True)
class Part:
    start: float  # source seconds
    end: float
    label: str = ""

    @property
    def duration(self) -> float:
        return self.end - self.start


class FormatError(ValueError):
    pass


def validate(fmt: str, parts: list[Part], payoff: float | None) -> None:
    """Raise FormatError with a readable reason if these parts do not fit the format."""
    info = FORMATS.get(fmt)
    if info is None:
        raise FormatError(f"unknown format '{fmt}'")
    n = len(parts)
    if not info.min_parts <= n <= info.max_parts:
        want = (
            str(info.min_parts)
            if info.min_parts == info.max_parts
            else f"{info.min_parts}-{info.max_parts}"
        )
        raise FormatError(f"{info.name} needs {want} part{'s' if info.max_parts > 1 else ''}")
    for i, p in enumerate(parts, 1):
        if p.end - p.start < 1.0:
            raise FormatError(f"part {i} must be at least 1 second long")
        if p.end - p.start > MAX_PART_S:
            raise FormatError(f"part {i} can be at most {MAX_PART_S:g} seconds")
    if sum(p.duration for p in parts) > MAX_TOTAL_S:
        raise FormatError("a Short can be at most 3 minutes long")
    if info.ordered and any(b.start < a.end for a, b in itertools.pairwise(parts)):
        raise FormatError(f"{info.name}: each part must come after the previous one in the video")
    if not info.ordered:
        spans = sorted(parts, key=lambda p: p.start)
        if any(b.start < a.end for a, b in itertools.pairwise(spans)):
            raise FormatError("parts must not overlap")
    if info.payoff and payoff is not None and not parts[-1].start < payoff < parts[-1].end:
        raise FormatError("the payoff time must be inside the part")


def payoff_time(parts: list[Part], payoff: float | None, hottest: float | None) -> float:
    """The payoff (reveal / wait for it): as set, else the hottest moment, else 65 %."""
    p = parts[-1]
    for t in (payoff, hottest):
        if t is not None and p.start < t < p.end:
            return t
    return p.start + p.duration * 0.65


def playlist(fmt: str, parts: list[Part], payoff: float | None = None) -> list[Part]:
    """The parts the video plays, in order (source times)."""
    if fmt == "reveal" and payoff is not None:
        main = parts[0]
        a = max(main.start, payoff - TEASER_BEFORE)
        b = min(main.end, payoff + TEASER_AFTER)
        return [Part(a, b, "teaser"), main]
    return list(parts)


def format_key(fmt: str, parts: list[Part], payoff: float | None) -> str:
    """Changes whenever the cards would change (scene.format_key)."""
    if fmt == "moment":
        return ""
    raw = json.dumps([fmt, [[round(p.start, 2), round(p.end, 2), p.label] for p in parts],
                      round(payoff, 2) if payoff is not None else None])  # fmt: skip
    return hashlib.sha1(raw.encode(), usedforsecurity=False).hexdigest()[:12]


def gap_text(seconds: float) -> str:
    """Jump card text for a time skip: 45 SECONDS / 12 MINUTES / 2 HOURS LATER."""
    s = max(1, round(seconds))
    if s < 90:
        n, unit = s, "SECOND"
    elif s < 90 * 60:
        n, unit = round(s / 60), "MINUTE"
    else:
        n, unit = round(s / 3600), "HOUR"
    return f"{n} {unit}{'' if n == 1 else 'S'} LATER"


# ------------------------------------------------------------------ cards
def _tag(text: str, color: str, start: float, end: float, *, size: int = 60, **kw: Any) -> Layer:
    return Layer(
        id=f"fmt_{hashlib.sha1(f'{text}{start}'.encode(), usedforsecurity=False).hexdigest()[:6]}",
        kind="text",
        role="fmt_tag",
        name=f"Format: {text}",
        text=text,
        font="segoe_black",
        size=size,
        color="#FFFFFF",
        stroke=0,
        shadow=True,
        upper=True,
        shape="tag",
        shape_color=color,
        x=kw.pop("x", 0.5),
        y=kw.pop("y", 0.065),
        start=round(start, 3),
        end=round(end, 3),
        anim_in="pop",
        anim_out="fade",
        **kw,
    )


def _jump(text: str, at: float, duration: float) -> Layer:
    return Layer(
        id=f"fmt_jump_{round(at * 100)}",
        kind="text",
        role="fmt_jump",
        name=f"Format: {text}",
        text=text,
        font="impact",
        size=110,
        color="#FFE135",
        stroke=8,
        stroke_color="#000000",
        shadow=True,
        upper=True,
        shape="box",
        shape_color="#111111E6",
        x=0.5,
        y=0.5,
        max_width=0.9,
        rotation=-3,
        start=round(at, 3),
        end=round(min(duration, at + JUMP_S), 3),
        anim_in="zoom",
        anim_out="fade",
    )


HEAT = ("#EAB308", "#F97316", "#EF4444", "#DC2626", "#991B1B")


def cards(
    fmt: str,
    played: list[Part],
    bounds: list[tuple[float, float]],
    *,
    payoff_out: float | None = None,
    chat: list[tuple[float, str]] | None = None,
) -> list[Layer]:
    """Format cards for a cut. `played` = playlist(); `bounds` = each played part's
    (start, end) in output seconds; `chat` = (output time, "author: text")."""
    if not bounds:
        return []
    d = bounds[-1][1]
    out: list[Layer] = []
    lab = [p.label for p in played]
    if fmt == "callback":
        out.append(_tag(lab[0] or "EARLIER", "#EF4444", 0, bounds[0][1]))
        gap = played[1].start - played[0].end
        out.append(_jump(lab[1] or gap_text(gap), bounds[1][0], d))
    elif fmt == "thenvsnow":
        out.append(_tag(lab[0] or "THEN", "#64748B", 0, bounds[0][1]))
        out.append(_tag(lab[1] or "NOW", "#16A34A", bounds[1][0], d))
        out.append(_jump(gap_text(played[1].start - played[0].end), bounds[1][0], d))
    elif fmt == "compilation":
        n = len(played)
        for i, (a, b) in enumerate(bounds):
            out.append(
                _tag(
                    lab[i] or f"#{n - i}",
                    "#7C3AED",
                    a,
                    b,
                    size=96,
                    x=0.16,
                    y=0.11,
                    shape_stroke="#FDE047",
                )
            )
    elif fmt == "escalation":
        for i, (a, b) in enumerate(bounds):
            out.append(_tag(lab[i] or f"ATTEMPT {i + 1}", HEAT[min(i, len(HEAT) - 1)], a, b))
    elif fmt == "reveal":
        first = lab[0] if lab[0] != "teaser" else "WATCH THIS 👀"
        out.append(_tag(first, "#EF4444", 0, bounds[0][1]))
        out.append(_jump(lab[1] or "HOW IT STARTED", bounds[1][0], d))
    elif fmt == "waitforit" and payoff_out is not None and payoff_out > 0.5:
        out.append(_tag(lab[0] or "WAIT FOR IT...", "#111111", 0, payoff_out, y=0.11, loop="pulse"))
        out.append(
            Layer(
                id="fmt_waitbar",
                kind="bar",
                role="fmt_bar",
                name="Format: wait bar",
                color="#FFE135",
                shape_color="#00000099",
                x=0.5,
                y=0.155,
                max_width=0.6,
                size=16,
                start=0,
                end=round(payoff_out, 3),
                anim_in="none",
                anim_out="fade",
            )
        )
    elif fmt == "chat" and chat:
        for i, (t, text) in enumerate(chat):
            out.append(
                Layer(
                    id=f"fmt_chat_{i}",
                    kind="text",
                    role="fmt_chat",
                    name=f"Chat: {text[:24]}",
                    text=text,
                    font="segoe_bold",
                    size=40,
                    color="#FFFFFF",
                    stroke=0,
                    shadow=False,
                    upper=False,
                    shape="box",
                    shape_color="#000000B3",
                    x=0.5,
                    y=CHAT_SLOTS[i % len(CHAT_SLOTS)],
                    max_width=0.8,
                    start=round(t, 3),
                    end=round(min(d, t + CHAT_SHOW_S), 3),
                    anim_in="slide_up",
                    anim_out="fade",
                )
            )
    return out


def pick_chat(
    messages: list[tuple[float, str, str]], start: float, end: float, limit: int = CHAT_MAX
) -> list[tuple[float, str]]:
    """Chat lines worth showing in [start, end): (source time, "author: text"),
    spread over the range, at most one every CHAT_SHOW_S / slots seconds."""
    good = [
        (t, f"{a}: {x.strip()}" if a else x.strip())
        for t, a, x in messages
        if start <= t < end and 1 <= len(x.strip()) <= 60 and not x.strip().startswith("!")
    ]
    good.sort()
    spaced: list[tuple[float, str]] = []
    gap = CHAT_SHOW_S / len(CHAT_SLOTS)
    for t, x in good:
        if not spaced or t - spaced[-1][0] >= gap:
            spaced.append((t, x[:70]))
    if len(spaced) <= limit:
        return spaced
    step = len(spaced) / limit
    return [spaced[int(i * step)] for i in range(limit)]
