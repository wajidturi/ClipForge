"""Edit decision list: which parts of the source to keep.

Shorts feel fast because pauses are gone. From word timings we keep speech and
shrink every silence longer than `max_gap` to `keep_gap`, and drop standalone
fillers ("um", "uh"). Times here are full-video seconds; `map()` converts a source
time into output time (or None when that moment was cut).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from clipforge.pipeline.transcription.sentences import Word

FILLER = re.compile(r"^\W*(um+|uh+|erm+|hmm+|uhm+|ah+|eh+)\W*$", re.I)


@dataclass(frozen=True)
class Span:
    start: float  # full-video seconds
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class Edl:
    spans: tuple[Span, ...]

    @property
    def duration(self) -> float:
        return sum(s.duration for s in self.spans)

    @property
    def start(self) -> float:
        return self.spans[0].start

    @property
    def end(self) -> float:
        return self.spans[-1].end

    def map(self, t: float) -> float | None:
        """Source time -> output time; None if `t` falls in a cut."""
        acc = 0.0
        for s in self.spans:
            if s.start <= t <= s.end:
                return acc + (t - s.start)
            acc += s.duration
        return None

    def map_clamped(self, t: float) -> float:
        """Like map(), but a time inside a cut snaps to the next kept moment."""
        acc = 0.0
        for s in self.spans:
            if t <= s.end:
                return acc + max(0.0, t - s.start)
            acc += s.duration
        return acc

    def to_json(self) -> list[list[float]]:
        return [[round(s.start, 3), round(s.end, 3)] for s in self.spans]


@dataclass(frozen=True)
class CaptionWord:
    start: float  # output seconds
    end: float
    text: str


def build_edl(
    words: list[Word],
    start: float,
    end: float,
    *,
    # Natural pauses between words are 0.2-0.5 s; cutting those sounds choppy.
    # Only dead air above `max_gap` is shortened to `keep_gap`.
    max_gap: float = 0.55,
    keep_gap: float = 0.2,
    lead: float = 0.15,
    tail: float = 0.45,
    drop_fillers: bool = True,
) -> Edl:
    inside = [w for w in words if w.start >= start - 0.05 and w.end <= end + 0.05]
    kept = [w for w in inside if not (drop_fillers and FILLER.match(w.text.strip()))]
    if not kept:
        return Edl((Span(start, end),))
    spans: list[Span] = []
    s0 = max(start - lead, kept[0].start - lead)
    prev = kept[0]
    for w in kept[1:]:
        gap = w.start - prev.end
        if gap > max_gap:
            spans.append(Span(s0, prev.end + keep_gap / 2))
            s0 = w.start - keep_gap / 2
        prev = w
    spans.append(Span(s0, min(end + tail, prev.end + tail)))
    # merge slivers (< 0.25 s) into their neighbour so the cut does not stutter
    merged: list[Span] = []
    for sp in spans:
        if merged and (sp.duration < 0.25 or sp.start - merged[-1].end < 0.02):
            merged[-1] = Span(merged[-1].start, sp.end)
        else:
            merged.append(sp)
    return Edl(tuple(merged))


def caption_words(words: list[Word], edl: Edl, *, drop_fillers: bool = True) -> list[CaptionWord]:
    """Words that survive the cut, in output time."""
    out: list[CaptionWord] = []
    for w in words:
        if drop_fillers and FILLER.match(w.text.strip()):
            continue
        a, b = edl.map(w.start), edl.map(w.end)
        if a is None or b is None:
            continue
        text = w.text.strip()
        if text:
            out.append(CaptionWord(a, max(b, a + 0.08), text))
    return out


def keyed_words(words: list[Word], edl: Edl) -> list[tuple[CaptionWord, str]]:
    """Like `caption_words` (fillers kept out) but each word keeps its stable key (the
    source start time, 2 decimals) so studio caption fixes can be applied later."""
    out: list[tuple[CaptionWord, str]] = []
    for w in words:
        if FILLER.match(w.text.strip()):
            continue
        a, b = edl.map(w.start), edl.map(w.end)
        text = w.text.strip()
        if a is None or b is None or not text:
            continue
        out.append((CaptionWord(a, max(b, a + 0.08), text), f"{w.start:.2f}"))
    return out


def apply_fixes(keyed: list[tuple[CaptionWord, str]], fixes: dict[str, str]) -> list[CaptionWord]:
    out: list[CaptionWord] = []
    for w, key in keyed:
        new = fixes.get(key)
        if new is None:
            out.append(w)
        elif new.strip():
            out.append(CaptionWord(w.start, w.end, new.strip()))
    return out


def squeeze_edl(words: list[Word], start: float, end: float, payoff: float) -> Edl:
    """ "Wait for it": the build-up before the payoff loses almost every pause (gaps
    over 0.25 s shrink to 0.06 s); from the payoff on the cut is the normal one."""
    before = build_edl(words, start, payoff, max_gap=0.25, keep_gap=0.06, tail=0.0)
    after = build_edl(words, payoff, end, lead=0.0)
    spans: list[Span] = []
    for sp in (*before.spans, *after.spans):
        sp = Span(max(sp.start, spans[-1].end) if spans else sp.start, sp.end)
        if spans and sp.start - spans[-1].end < 0.02:
            spans[-1] = Span(spans[-1].start, max(spans[-1].end, sp.end))
        elif sp.duration > 0.05:
            spans.append(sp)
    return Edl(tuple(spans))


def keyed_words_parts(words: list[Word], edls: list[Edl]) -> list[tuple[CaptionWord, str]]:
    """keyed_words for a cut made of several parts played one after another."""
    out: list[tuple[CaptionWord, str]] = []
    off = 0.0
    for e in edls:
        out += [
            (CaptionWord(w.start + off, w.end + off, w.text), k) for w, k in keyed_words(words, e)
        ]
        off += e.duration
    return out


def map_parts(edls: list[Edl], t: float) -> float | None:
    """Source time -> output time in a cut of several parts (first part that has it)."""
    off = 0.0
    for e in edls:
        if e.start - 0.05 <= t <= e.end + 0.05:
            return off + e.map_clamped(t)
        off += e.duration
    return None


def part_bounds(edls: list[Edl]) -> list[tuple[float, float]]:
    out, off = [], 0.0
    for e in edls:
        out.append((round(off, 3), round(off + e.duration, 3)))
        off += e.duration
    return out
