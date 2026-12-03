"""Podcast moments: picked by what is said, not by gameplay signals.

A podcast has no kills, banners or chat spikes, and its loudness barely moves, so the
heat of each sentence comes mostly from its words:

- hooks: lines that open a loop ("the biggest mistake...", "nobody tells you...")
- strong claims and contrarian lines ("... is a lie", "stop ...", "never ...")
- emotion and stakes (fear, money, failure, family, regret)
- concrete, quotable facts (numbers, percentages, money)
- questions the clip then answers

Windows must hold a complete thought: they start on a sentence that can open a clip
(no "and / so / he ..." with nothing before it) and end on a finished sentence, with
the punchline or answer near the end. Sponsor reads and filler-heavy stretches lose.
"""

from __future__ import annotations

import re
from dataclasses import replace

from cutify.pipeline.selection import Sent
from cutify.pipeline.selection.windows import BAD_OPENERS, talk_time

HOOK = re.compile(
    r"\b(?:the (?:truth|secret|problem|reason|thing|key|mistake|lesson) (?:is|was)|"
    r"here'?s (?:the|what|why|how)|nobody (?:tells|talks|knows)|no ?one (?:tells|talks)|"
    r"most people (?:don'?t|think|never|will)|the (?:biggest|number one|#1|worst|best|only) "
    r"\w+|what (?:nobody|no one|most people)|if you (?:want|don'?t|can'?t|ever)|"
    r"you (?:need|have) to|the one thing|i (?:realized|learned|discovered)|"
    r"let me tell you|this is why|that'?s why|the moment (?:i|you)|stop \w+ing|"
    r"never (?:ever )?\w+|everyone (?:thinks|says|wants)|people don'?t (?:realize|understand))\b",
    re.I,
)
CLAIM = re.compile(
    r"\b(?:lie|lies|myth|wrong|scam|overrated|underrated|broke|poor|rich|millionaires?|"
    r"billionaires?|wealth|truth|secret|mistake|fail(?:ed|ure)?|quit|fired|bankrupt|"
    r"controversial|unpopular|actually|honestly|literally changed|changed my life)\b",
    re.I,
)
EMOTION = re.compile(
    r"\b(?:afraid|scared|fear|terrified|anxious|cried|crying|tears|love|hate|hurt|pain|"
    r"regret|ashamed|shame|proud|grief|died|death|divorce|lonely|depressed|happy|happiest|"
    r"angry|furious|heartbroken|addicted|panic|trauma|my (?:mom|dad|mother|father|kids?|"
    r"son|daughter|wife|husband))\b",
    re.I,
)
NUMBER = re.compile(
    r"(?:\$\s?\d|\d+\s?(?:%|percent|k\b|million|billion|thousand|years?|x\b)|"
    r"\b(?:million|billion|thousand|hundred)\b)",
    re.I,
)
AD = re.compile(
    r"\b(?:sponsor(?:ed)?|promo code|use code|brought to you|link in (?:the )?description|"
    r"subscribe|patreon|discount|free trial|our partners?)\b",
    re.I,
)
FILLER = re.compile(r"\b(?:um+|uh+|you know|i mean|kind of|sort of|like,)\b", re.I)
END = re.compile(r"[.!?…][\"')\]]*\s*$")
TEXT_WEIGHT = 0.8  # text heat vs the analysed signals (laughter, loudness)


def sentence_heat(text: str) -> tuple[float, tuple[str, ...]]:
    """0..100 from the words alone, and the reasons (tags)."""
    t = text.strip()
    words = len(t.split())
    if words < 3:
        return 0.0, ()
    score, tags = 0.0, []
    if HOOK.search(t):
        score += 42
        tags.append("HOOK")
    claims = len(CLAIM.findall(t))
    if claims:
        score += min(30, 16 * claims)
        tags.append("CLAIM")
    feel = len(EMOTION.findall(t))
    if feel:
        score += min(28, 14 * feel)
        tags.append("EMOTION")
    if NUMBER.search(t):
        score += 14
        tags.append("FACT")
    if t.endswith("?"):
        score += 8
    if 6 <= words <= 22 and END.search(t) and (HOOK.search(t) or claims):
        score += 10  # short and complete: quotable
        tags.append("QUOTE")
    if AD.search(t):
        return 0.0, ("AD",)
    fill = len(FILLER.findall(t))
    score -= min(20, 6 * fill)
    return max(0.0, min(100.0, score)), tuple(tags)


def rescore(sents: list[Sent]) -> list[Sent]:
    """Sentences with podcast heat: mostly the words, a little of the analysed signals
    (laughter, a raised voice); tags say why."""
    out = []
    for s in sents:
        heat, tags = sentence_heat(s.text)
        mixed = TEXT_WEIGHT * heat + (1 - TEXT_WEIGHT) * s.heat
        out.append(replace(s, heat=round(mixed, 1), tags=tuple(dict.fromkeys(s.tags + tags))))
    return out


def complete(text: str) -> bool:
    """Does the sentence end a thought (finished punctuation, not a dangling 'and')?"""
    t = text.strip()
    return bool(END.search(t)) and not re.search(r"\b(?:and|but|so|or|because)[.…]*$", t, re.I)


def window_score(sents: list[Sent], *, min_talk: float, target: float | None = None) -> float:
    """0..100 for a podcast window: a strong line, an opening that stands alone and
    grabs (the hook in the first sentences), a finished last sentence, the payoff in
    the back half, little filler and no sponsor read."""
    heats = [s.heat for s in sents]
    if any("AD" in s.tags for s in sents):
        return 0.0
    peak = max(heats)
    if peak <= 0:
        return 0.0
    mean = sum(heats) / len(heats)
    score = 0.55 * peak + 0.45 * mean
    first, last = sents[0], sents[-1]
    if BAD_OPENERS.match(first.text) or first.text[:1].islower():
        score -= 22  # opens mid-thought
    head = sents[: min(2, len(sents))]
    if any("HOOK" in s.tags or s.text.strip().endswith("?") for s in head):
        score += 12  # grabs in the first seconds
    if not complete(last.text):
        score -= 25  # ends mid-sentence
    span = last.end - first.start
    i_peak = heats.index(peak)
    pos = (sents[i_peak].start - first.start) / span if span > 0 else 0.0
    if pos >= 0.35 or i_peak <= 1:  # a payoff that lands, or a hook up front
        score += 5
    kinds = {t for s in sents for t in s.tags} & {"HOOK", "CLAIM", "EMOTION", "FACT", "QUOTE"}
    score += 3 * max(0, len(kinds) - 1)
    if target:
        score -= 8 * abs(span - target) / target
    if talk_time(sents) < min_talk:
        score -= 20
    if talk_time(sents) < 0.7 * span:  # long silences or music
        score -= 10
    return max(0.0, min(100.0, score))
