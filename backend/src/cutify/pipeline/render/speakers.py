"""Podcast speakers: who is who across camera angles, who talks when, and what the
podcast layouts show at every moment. Everything is on the edited clip (output
seconds); boxes are fractions of the frame.

1. Faces per sample (``reframe.analyze(describe=True)``): box, mouth opening and a
   colour signature of hair, skin and clothes.
2. Shots (scene cuts). Inside a shot the cameras stand still, so faces are linked by
   position (``reframe.track_faces``): one *shot track* per person per shot.
3. Identity: shot tracks are clustered by signature, never two tracks of the same
   shot together (they are two people) -> up to three people, the one who talks most
   first.
4. Speech: transcript words -> short chunks. Each chunk is scored per person by
   - mouth movement, for everyone on screen,
   - voice: MFCC statistics against each person's voice, learned from the chunks the
     picture is sure about,
   - the editor's choice: a person alone in the shot is probably the one talking,
   and a Viterbi pass with a switch penalty turns the scores into speaker turns that
   do not flick on short interjections or overlapping voices. Silences keep the last
   speaker.
5. Timelines, independent of the layout:
   - ``single``: who Single Screen shows (the speaker when the shot has them, else the
     person the shot is on, as a reaction; nobody in the shot: the whole picture);
   - ``tracks``: per person, their live footage while the shot shows them, else
     borrowed footage: while they listen, moments where they are on screen with
     their mouth still while someone else talks (from the clip, else from up to
     CONTEXT_S around it in the source, ``context``), played forward and back so it
     loops without a jump; while they talk off camera, footage of them talking. So
     Double and Triple Screen always show everyone, and only the speaker's lips move.

``pod`` dict stored in cut.json (``analyze_pod`` returns it)::

    people: [{"talk": s, "seen": s}]        person 0 talks most
    shots:  [[t0, t1]]
    faces:  [[shot, person, x, y, w, h]]    each person's face in each shot
    turns:  [[t0, t1, person]]              who talks (-1: nobody yet)
    single: [[t0, t1, person, shot]]        person -1: no one, the whole picture
    tracks: [[[t0, t1, src0, shot, file, rev]]]
                                            per person; src0 = source time at t0 (rev:
                                            the piece plays backwards from src0 + its
                                            length to src0); file 0 = the clip, 1 = ctx
    ctx:    {"shots": [[t0, t1]], "faces": [[shot, person, x, y, w, h]]} or None:
            the footage around the clip (cuts.ensure_pod adds "asset", its preview)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

from cutify.pipeline.render.reframe import Box, Sample, track_faces

POD_VERSION = 2
MAX_PEOPLE = 3
TRACK_SHARE = 0.4  # a face must be in this share of a shot's samples to count
MIN_FACE_AREA = 0.0012  # smaller faces (posters, screens, far background) are ignored
SAME_FACE = 0.38  # face fingerprint cosine above which two shot tracks are one person
SAME_LOOK = 0.88  # colour signature similarity for the same (when no fingerprint)
MIN_SEEN_S = 1.0  # a person must be on screen at least this long in the clip
CLOSE_H = 0.11  # a face this tall (share of the frame) is a usable close shot
CHUNK_GAP = 0.3  # words further apart start a new speech chunk
CHUNK_MAX = 2.0  # seconds
ACT_REF = 0.025  # mouth movement of someone talking (lip gap / face height per sample)
SWITCH_COST = 0.5  # Viterbi: price of changing speaker between two chunks
MIN_TURN = 0.8  # shorter turns join their neighbours
MIN_PIECE = 0.6  # shorter Single Screen pieces inside a shot join their neighbours
FILLER_MIN = 0.8  # shots shorter than this are not used as filler footage
W_MOUTH, W_VOICE, W_ALONE = 1.0, 0.8, 0.5
QUIET_MOVE = 0.4 * ACT_REF  # a still mouth (listening) moves less than this per sample
QUIET_WIN = 1.0  # seconds: the mouth is judged over this window
LISTEN_MIN = 0.8  # shorter listening moments are not used
LISTEN_EDGE = 0.3  # seconds dropped where a listening moment meets the person's own turn
REV_MAX = 3.0  # longest piece played backwards (it is held in memory)
ENOUGH_LISTEN = 3.0  # listening footage per person in the clip before looking around it
CONTEXT_S = 90.0  # how far around the clip to look for listening footage
CONTEXT_FPS = 4.0
MAX_LOOPS = 3  # listening moments one stretch of borrowed footage cycles through
TALK_MIN = 1.2  # shorter off-camera talk keeps the listening footage (no quick borrow)


@dataclass
class ShotTrack:
    shot: int
    # sample -> (face box, mouth opening, colour signature, face fingerprint)
    seen: dict[int, tuple[Box, float, np.ndarray | None, np.ndarray | None]] = field(
        default_factory=dict
    )
    person: int = -1

    @property
    def box(self) -> Box:
        bs = [v[0] for v in self.seen.values()]
        return Box(*(float(np.median([getattr(b, k) for b in bs])) for k in ("x", "y", "w", "h")))

    def _mean(self, k: int) -> np.ndarray | None:
        vs: list[np.ndarray] = []
        for v in self.seen.values():
            x = v[k]
            if isinstance(x, np.ndarray) and x.size:
                vs.append(x)
        if not vs:
            return None
        m = np.mean(vs, axis=0)
        n = float(np.linalg.norm(m))
        return m / n if n > 0 else None

    def look(self) -> np.ndarray | None:
        return self._mean(2)

    def face_id(self) -> np.ndarray | None:
        return self._mean(3)

    def movement(self, idx: list[int]) -> float | None:
        """Mean change of the mouth opening between consecutive samples in ``idx``
        (talking opens and closes the mouth); None when the face is not there."""
        m = [self.seen[i][1] for i in idx if i in self.seen]
        if len(m) < 2:
            return None
        return float(np.mean(np.abs(np.diff(m))))


# ------------------------------------------------------------------ shots & identity
def shot_bounds(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    edges = [0.0, *sorted(c for c in cuts if 0.05 < c < duration - 0.05), duration]
    return [(a, b) for a, b in pairwise(edges) if b - a > 1e-3]


def shot_of(shots: list[tuple[float, float]], t: float) -> int:
    for i, (_, b) in enumerate(shots):
        if t < b:
            return i
    return len(shots) - 1


def shot_tracks(samples: list[Sample], shots: list[tuple[float, float]]) -> list[ShotTrack]:
    out: list[ShotTrack] = []
    for si, (a, b) in enumerate(shots):
        idx = [i for i, s in enumerate(samples) if a <= s.t < b]
        if not idx:
            continue
        sub = [samples[i] for i in idx]
        for p in track_faces(sub):
            if len(p.seen) < max(1, TRACK_SHARE * len(idx)):
                continue
            st = ShotTrack(si)
            for k, (box, mouth) in p.seen.items():
                s = sub[k]
                j = next((n for n, f in enumerate(s.faces) if f == box), -1)
                look = s.looks[j] if 0 <= j < len(s.looks) else None
                fid = s.ids[j] if 0 <= j < len(s.ids) else None
                st.seen[idx[k]] = (box, mouth, look, fid)
            if st.box.area >= MIN_FACE_AREA:
                out.append(st)
    return out


def likeness(
    fa: np.ndarray | None, fb: np.ndarray | None, la: np.ndarray | None, lb: np.ndarray | None
) -> float | None:
    """How alike two shot tracks are (above 0: the same person), by face fingerprint,
    helped by the colour signature; None when nothing can be compared."""
    colour = float(np.dot(la, lb)) if la is not None and lb is not None else None
    if fa is not None and fb is not None:
        face = (float(np.dot(fa, fb)) - SAME_FACE) / 0.3
        return face + (0.3 * (colour - SAME_LOOK) / 0.1 if colour is not None else 0.0)
    return (colour - SAME_LOOK) / 0.1 if colour is not None else None


def cluster(tracks: list[ShotTrack]) -> list[list[int]]:
    """Average-linkage clustering of shot tracks: by face fingerprint (any camera
    angle), helped by the colour signature; two tracks of one shot are never merged
    (they are two people on screen at once)."""
    looks = [t.look() for t in tracks]
    ids = [t.face_id() for t in tracks]
    groups = [[i] for i in range(len(tracks))]

    def pair(i: int, j: int) -> float | None:
        return likeness(ids[i], ids[j], looks[i], looks[j])

    def sim(a: list[int], b: list[int]) -> float | None:
        if {tracks[i].shot for i in a} & {tracks[j].shot for j in b}:
            return None
        vals = [v for i in a for j in b if (v := pair(i, j)) is not None]
        return float(np.mean(vals)) if vals else None

    while len(groups) > 1:
        best, at = 0.0, None
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                v = sim(groups[i], groups[j])
                if v is not None and v >= best:
                    best, at = v, (i, j)
        if at is None:
            break
        i, j = at
        groups[i] += groups.pop(j)
    return groups


# ------------------------------------------------------------------ voice
def mfcc(x: np.ndarray, sr: int = 16000, n_mfcc: int = 20, n_mels: int = 40) -> np.ndarray:
    """(frames, n_mfcc) MFCCs, 25 ms frames every 10 ms."""
    flen, hop, nfft = int(0.025 * sr), int(0.01 * sr), 512
    if x.size < flen:
        return np.zeros((0, n_mfcc), np.float32)
    x = np.append(x[0], x[1:] - 0.97 * x[:-1]).astype(np.float32)
    n = 1 + (x.size - flen) // hop
    frames = np.lib.stride_tricks.as_strided(
        x, shape=(n, flen), strides=(x.strides[0] * hop, x.strides[0])
    ) * np.hamming(flen).astype(np.float32)
    power = np.abs(np.fft.rfft(frames, nfft)) ** 2 / nfft
    lo_mel, hi_mel = (2595 * np.log10(1 + f / 700) for f in (60.0, sr / 2 - 200))
    pts = 700 * (10 ** (np.linspace(lo_mel, hi_mel, n_mels + 2) / 2595) - 1)
    bins = np.floor((nfft + 1) * pts / sr).astype(int)
    fb = np.zeros((n_mels, nfft // 2 + 1), np.float32)
    for m in range(1, n_mels + 1):
        lo, c, hi = bins[m - 1], bins[m], bins[m + 1]
        if c > lo:
            fb[m - 1, lo:c] = (np.arange(lo, c) - lo) / (c - lo)
        if hi > c:
            fb[m - 1, c:hi] = (hi - np.arange(c, hi)) / (hi - c)
    logmel = np.log(power @ fb.T + 1e-10)
    k = np.arange(n_mels)
    dct = np.cos(np.pi / n_mels * (k[None, :] + 0.5) * np.arange(n_mfcc)[:, None])
    return (logmel @ dct.T).astype(np.float32)


def voice_features(
    audio: np.ndarray | None, chunks: list[tuple[float, float]], sr: int = 16000
) -> np.ndarray | None:
    """One unit vector per chunk: mean and spread of the MFCCs (no energy term) over
    its louder frames, normalised over the clip."""
    if audio is None or audio.size < sr or not chunks:
        return None
    rows: list[np.ndarray | None] = []
    for a, b in chunks:
        seg = audio[int(a * sr) : int(b * sr)]
        c = mfcc(seg, sr)
        if len(c) < 5:
            rows.append(None)
            continue
        energy = c[:, 0]
        keep = c[energy >= np.median(energy)][:, 1:]
        rows.append(np.concatenate([keep.mean(axis=0), keep.std(axis=0)]))
    good = [r for r in rows if r is not None]
    if len(good) < 2:
        return None
    m = np.array(good)
    mu, sd = m.mean(axis=0), m.std(axis=0) + 1e-6
    out = np.zeros((len(rows), m.shape[1]), np.float32)
    for i, r in enumerate(rows):
        if r is not None:
            v = (r - mu) / sd
            out[i] = v / (np.linalg.norm(v) + 1e-9)
    return out


# ------------------------------------------------------------------ speech
def speech_chunks(
    words: list[list[Any]] | list[tuple[float, float, str]],
) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for w in words:
        a, b = float(w[0]), float(w[1])
        if out and a - out[-1][1] <= CHUNK_GAP and b - out[-1][0] <= CHUNK_MAX:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def chunk_scores(
    chunks: list[tuple[float, float]],
    samples: list[Sample],
    tracks: list[ShotTrack],
    shots: list[tuple[float, float]],
    n_people: int,
    voices: np.ndarray | None,
) -> np.ndarray:
    """(chunks, people) evidence that each person says each chunk."""
    times = np.array([s.t for s in samples]) if samples else np.zeros(0)
    by_shot: dict[int, list[ShotTrack]] = {}
    for tr in tracks:
        if tr.person >= 0:
            by_shot.setdefault(tr.shot, []).append(tr)
    seen = np.zeros((len(chunks), n_people))
    alone = np.zeros((len(chunks), n_people))
    for c, (a, b) in enumerate(chunks):
        mid = (a + b) / 2
        on = by_shot.get(shot_of(shots, mid), [])
        idx = [int(i) for i in np.nonzero((times >= a - 0.15) & (times <= b + 0.15))[0]]
        for tr in on:
            mv = tr.movement(idx)
            if mv is not None:
                seen[c, tr.person] = max(seen[c, tr.person], min(1.5, mv / ACT_REF))
        people = {tr.person for tr in on}
        for p in people:
            alone[c, p] = 1.0 if len(people) == 1 else 0.3
    # mouths only tell who talks relative to who else is on screen
    mouth = np.zeros_like(seen)
    for c in range(len(chunks)):
        vis = [p for p in range(n_people) if alone[c, p] > 0]
        if len(vis) >= 2:
            top = max(seen[c, p] for p in vis)
            for p in vis:
                mouth[c, p] = seen[c, p] - 0.5 * top
        elif vis:
            mouth[c, vis[0]] = seen[c, vis[0]] - 0.3  # alone and quiet: maybe listening
    picture = W_MOUTH * mouth + W_ALONE * alone
    if voices is None:
        return picture
    # the voice only breaks ties: where the picture is sure, it decides
    ordered = np.sort(picture, axis=1)
    margin = ordered[:, -1] - (ordered[:, -2] if n_people > 1 else 0)
    unsure = 1 - np.clip(margin / 0.5, 0, 1)
    score = picture
    for _ in range(2):  # learn each voice from the chunks the picture is sure of
        labels = np.argmax(score, axis=1)
        sure = margin > 0.4
        cents = []
        for p in range(n_people):
            pick = voices[(labels == p) & sure & (np.abs(voices).sum(axis=1) > 0)]
            cents.append(pick.mean(axis=0) if len(pick) >= 2 else None)
        voice = np.zeros_like(seen)
        for p, cen in enumerate(cents):
            if cen is not None:
                voice[:, p] = voices @ (cen / (np.linalg.norm(cen) + 1e-9))
        known = [p for p, cen in enumerate(cents) if cen is not None]
        if len(known) < 2:
            break
        voice[:, known] -= voice[:, known].mean(axis=1, keepdims=True)  # relative
        score = picture + W_VOICE * voice * unsure[:, None]
    return score


def viterbi(score: np.ndarray, cost: float = SWITCH_COST) -> list[int]:
    n, k = score.shape
    if n == 0 or k == 0:
        return []
    acc = score[0].copy()
    back = np.zeros((n, k), int)
    for i in range(1, n):
        stay = acc
        move = acc.max() - cost
        prev = np.where(stay >= move, np.arange(k), int(np.argmax(acc)))
        acc = np.maximum(stay, move) + score[i]
        back[i] = prev
    path = [int(np.argmax(acc))]
    for i in range(n - 1, 0, -1):
        path.append(int(back[i, path[-1]]))
    return path[::-1]


def turns_from(
    chunks: list[tuple[float, float]], labels: list[int], duration: float
) -> list[tuple[float, float, int]]:
    """Speaker turns over the whole clip: a turn starts where its first chunk starts
    and lasts until the next speaker begins (silences keep the last speaker)."""
    if not chunks:
        return [(0.0, duration, -1)]
    marks: list[tuple[float, int]] = []
    for (a, _), p in zip(chunks, labels, strict=True):
        if not marks or marks[-1][1] != p:
            marks.append((a, p))
    out = []
    for i, (a, p) in enumerate(marks):
        b = marks[i + 1][0] if i + 1 < len(marks) else duration
        out.append((0.0 if i == 0 else a, b, p))
    # very short turns (a quick "yeah") go to the speaker around them
    changed = True
    while changed and len(out) > 1:
        changed = False
        for i, (a, b, _) in enumerate(out):
            if b - a < MIN_TURN:
                j = i - 1 if i > 0 else i + 1
                if (
                    0 < i < len(out) - 1
                    and out[i + 1][1] - out[i + 1][0] > out[i - 1][1] - out[i - 1][0]
                ):
                    j = i + 1
                q = out[j]
                lo, hi = min(q[0], a), max(q[1], b)
                out[min(i, j)] = (lo, hi, q[2])
                out.pop(max(i, j))
                changed = True
                break
    merged: list[tuple[float, float, int]] = []
    for a, b, p in out:
        if merged and merged[-1][2] == p:
            merged[-1] = (merged[-1][0], b, p)
        else:
            merged.append((a, b, p))
    return merged


def speaker_at(turns: list[tuple[float, float, int]], t: float) -> int:
    for a, b, p in turns:
        if a <= t < b:
            return p
    return turns[-1][2] if turns else -1


def share(turns: list[tuple[float, float, int]], p: int, a: float, b: float) -> float:
    if b <= a:
        return 0.0
    tot = sum(max(0.0, min(b, y) - max(a, x)) for x, y, q in turns if q == p)
    return tot / (b - a)


# ------------------------------------------------------------------ timelines
def single_timeline(
    shots: list[tuple[float, float]],
    on: dict[int, dict[int, Box]],
    turns: list[tuple[float, float, int]],
) -> list[tuple[float, float, int, int]]:
    """Single Screen: the speaker when the shot shows them, else whoever the shot is
    on (a reaction), nobody in the shot: -1 (the whole picture)."""
    out: list[tuple[float, float, int, int]] = []
    for si, (a, b) in enumerate(shots):
        people = on.get(si, {})
        main = max(people, key=lambda p: people[p].h) if people else -1
        pieces: list[list[Any]] = []
        for x, y, p in turns:
            lo, hi = max(a, x), min(b, y)
            if hi - lo <= 1e-3:
                continue
            who = p if p in people else main
            if pieces and pieces[-1][2] == who:
                pieces[-1][1] = hi
            else:
                pieces.append([lo, hi, who])
        if not pieces:
            pieces = [[a, b, main]]
        # do not cut to someone for a moment: short pieces join the one before
        merged: list[list[Any]] = []
        for pc in pieces:
            if merged and (pc[1] - pc[0] < MIN_PIECE or merged[-1][2] == pc[2]):
                merged[-1][1] = pc[1]
            else:
                merged.append(pc)
        if len(merged) > 1 and merged[0][1] - merged[0][0] < MIN_PIECE:
            merged[1][0] = merged[0][0]
            merged.pop(0)
        out += [(lo, hi, who, si) for lo, hi, who in merged]
    return out


@dataclass(frozen=True)
class Listen:
    """A moment someone is on screen with a still mouth (listening)."""

    file: int  # 0: the clip, 1: the footage around it
    a: float
    b: float
    shot: int
    other: bool  # someone else talks meanwhile (not just a pause)
    move: float  # mouth movement (lower: stiller)


def quiet_spans(
    tracks: list[ShotTrack],
    samples: list[Sample],
    shots: list[tuple[float, float]],
    turns: list[tuple[float, float, int]],
    p: int,
    file: int = 0,
    dt: float = 0.25,
) -> list[Listen]:
    """Where person p is on screen, not talking and with a still mouth."""
    out: list[Listen] = []
    half = QUIET_WIN / 2
    for tr in tracks:
        if tr.person != p:
            continue
        x, y = shots[tr.shot]
        idx = sorted(tr.seen)
        times = np.array([samples[i].t for i in idx])
        mouth = np.array([tr.seen[i][1] for i in idx])
        step = np.abs(np.diff(mouth, prepend=mouth[:1]))
        ok = []
        for t in times:
            near = np.abs(times - t) <= half
            move = float(step[near].mean()) if near.sum() >= 2 else 1.0
            ok.append(move <= QUIET_MOVE and speaker_at(turns, t) != p)
        k = 0
        while k < len(idx):
            if not ok[k]:
                k += 1
                continue
            j = k
            while j + 1 < len(idx) and ok[j + 1] and times[j + 1] - times[j] <= 2.5 * dt:
                j += 1
            lo, hi = float(times[k]), min(y, float(times[j]) + dt)
            # keep clear of the moments the person itself talks (turns are not exact)
            if lo > x + 1e-3 and speaker_at(turns, lo - dt) == p:
                lo += LISTEN_EDGE
            if hi < y - 1e-3 and speaker_at(turns, hi + dt) == p:
                hi -= LISTEN_EDGE
            if hi - lo >= LISTEN_MIN:
                other = share(turns, p, lo, hi) < 0.05 and any(
                    q not in (p, -1) and min(hi, e) - max(lo, s0) > 0.5 * (hi - lo)
                    for s0, e, q in turns
                )
                sel = (times >= lo) & (times <= hi)
                out.append(Listen(file, lo, hi, tr.shot, other, float(step[sel].mean())))
            k = j + 1
    return out


def quietest(
    tracks: list[ShotTrack],
    samples: list[Sample],
    shots: list[tuple[float, float]],
    p: int,
    file: int = 0,
    length: float = 2.0,
) -> Listen | None:
    """No listening moment at all: the stillest stretch of p's footage."""
    best: Listen | None = None
    for tr in tracks:
        if tr.person != p:
            continue
        x, y = shots[tr.shot]
        idx = sorted(tr.seen)
        times = np.array([samples[i].t for i in idx])
        step = np.abs(np.diff(np.array([tr.seen[i][1] for i in idx]), prepend=0.0))[1:]
        w = min(length, y - x)
        for t in times:
            lo = min(max(x, float(t)), y - w)
            sel = (times[1:] >= lo) & (times[1:] <= lo + w)
            move = float(step[sel].mean()) if sel.any() else 1.0
            if best is None or move < best.move:
                best = Listen(file, lo, lo + w, tr.shot, False, move)
            if t + w > y:
                break
    return best


def _talk_fill(
    p: int,
    a: float,
    b: float,
    here_shot: int,
    shots: list[tuple[float, float]],
    turns: list[tuple[float, float, int]],
    usable: list[int],
) -> list[tuple[float, float, float, int, int, int]]:
    """p talks off camera from a to b: footage of p talking, nearest first."""

    def rank(s: int) -> float:
        x, y = shots[s]
        same = abs(share(turns, p, x, y) - 1.0)
        near = abs((x + y) / 2 - (a + b) / 2) / (shots[-1][1] or 1.0)
        return near + 0.6 * same + (5.0 if s == here_shot else 0.0)

    order = sorted(usable, key=rank)
    out = []
    t, k = a, 0
    while b - t > 1e-3:
        s = order[k % len(order)]
        x, y = shots[s]
        take = min(b - t, y - x)
        out.append((t, t + take, x, s, 0, 0))
        t += take
        k += 1
    return out


def _listen_fill(
    a: float, b: float, mats: list[Listen]
) -> list[tuple[float, float, float, int, int, int]]:
    """p listens from a to b: their listening moments, each played forward and then
    back (a loop without a jump), the next one after a cut."""
    out: list[tuple[float, float, float, int, int, int]] = []
    t, k = a, 0

    def put(take: float, src0: float, m: Listen, rev: int) -> None:
        nonlocal t
        out.append((t, t + take, src0, m.shot, m.file, rev))
        t += take

    while b - t > 1e-3:
        m = mats[k % len(mats)]
        length = m.b - m.a
        put(min(b - t, length), m.a, m, 0)
        r = min(length, REV_MAX)
        while b - t > 1e-3:
            take = min(b - t, r)
            put(take, m.b - take, m, 1)  # back from m.b
            if len(mats) > 1 or b - t <= 1e-3:
                break
            put(min(b - t, take), m.b - take, m, 0)  # and forward again
        k += 1
    return out


def person_track(
    p: int,
    shots: list[tuple[float, float]],
    on: dict[int, dict[int, Box]],
    turns: list[tuple[float, float, int]],
    listen: list[Listen] | None = None,
) -> list[tuple[float, float, float, int, int, int]]:
    """Footage of person p for the whole clip: (t0, t1, source time at t0, shot,
    file, backwards). Live while the shot shows them; else borrowed footage that
    matches what they do (listening or talking)."""
    has = [si for si in range(len(shots)) if p in on.get(si, {})]
    if not has:
        return []
    close = [si for si in has if on[si][p].h >= CLOSE_H]
    usable = [si for si in (close or has) if shots[si][1] - shots[si][0] >= FILLER_MIN] or (
        close or has
    )
    # what each moment needs: live footage, p talking, p listening
    need: list[list[Any]] = []
    for si, (a, b) in enumerate(shots):
        here = p in on.get(si, {})
        if here and (on[si][p].h >= CLOSE_H or share(turns, p, a, b) >= 0.3 or not close):
            need.append(["live", a, b, si])
            continue
        cuts = sorted({a, b, *(x for x, _, _ in turns if a < x < b)})
        for lo, hi in pairwise(cuts):
            kind = "talk" if speaker_at(turns, (lo + hi) / 2) == p else "listen"
            if need and need[-1][0] == kind and kind != "live" and abs(need[-1][2] - lo) < 1e-6:
                need[-1][2] = hi  # one stretch: the loop goes on across camera cuts
            else:
                need.append([kind, lo, hi, si])
    # a moment of off-camera talk (often just before the camera cuts to them) is not
    # worth a jump to other footage and back: the listening footage goes on
    merged: list[list[Any]] = []
    for nd in need:
        if nd[0] == "talk" and nd[2] - nd[1] < TALK_MIN:
            nd = ["listen", *nd[1:]]
        if merged and merged[-1][0] == nd[0] == "listen" and abs(merged[-1][2] - nd[1]) < 1e-6:
            merged[-1][2] = nd[2]
        else:
            merged.append(nd)
    need = merged
    mats = sorted(
        listen or [],
        key=lambda m: (not m.other, m.file, -min(m.b - m.a, 2 * REV_MAX), m.move),
    )[:MAX_LOOPS]
    out: list[tuple[float, float, float, int, int, int]] = []
    for kind, a, b, si in need:
        if kind == "live":
            out.append((a, b, a, si, 0, 0))
        elif kind == "talk" or not mats:
            out += _talk_fill(p, a, b, si, shots, turns, usable)
        else:
            out += _listen_fill(a, b, mats)
    # slivers (rounding at the turns) join the piece before: no frame of their own
    tidy: list[tuple[float, float, float, int, int, int]] = []
    for pc in out:
        if tidy and pc[1] - pc[0] < 1 / 30:
            tidy[-1] = (tidy[-1][0], pc[1], *tidy[-1][2:])
        else:
            tidy.append(pc)
    return tidy


# ------------------------------------------------------------------ all together
@dataclass
class Found:
    """People, shots and turns of one stretch of video."""

    samples: list[Sample]
    shots: list[tuple[float, float]]
    tracks: list[ShotTrack]  # each with its person
    turns: list[tuple[float, float, int]]
    n: int
    dt: float

    def on(self) -> dict[int, dict[int, Box]]:
        out: dict[int, dict[int, Box]] = {}
        for t in self.tracks:
            out.setdefault(t.shot, {})[t.person] = t.box
        return out

    def quiet(self, p: int, file: int = 0) -> list[Listen]:
        return quiet_spans(self.tracks, self.samples, self.shots, self.turns, p, file, self.dt)


@dataclass
class Context:
    """The footage around the clip (seconds of the context video)."""

    samples: list[Sample]
    cuts: list[float]
    duration: float
    words: list[Any]


def _dt(samples: list[Sample]) -> float:
    return float(np.median(np.diff([s.t for s in samples]))) if len(samples) > 1 else 0.25


def _turns(
    words: list[Any],
    samples: list[Sample],
    tracks: list[ShotTrack],
    shots: list[tuple[float, float]],
    n: int,
    duration: float,
    audio: np.ndarray | None,
    sr: int,
) -> list[tuple[float, float, int]]:
    if not n:
        return [(0.0, duration, -1)]
    chunks = speech_chunks(words)
    voices = voice_features(audio, chunks, sr)
    score = chunk_scores(chunks, samples, tracks, shots, n, voices)
    return turns_from(chunks, viterbi(score), duration)


def find(
    samples: list[Sample],
    cuts: list[float],
    duration: float,
    words: list[Any],
    audio: np.ndarray | None,
    sr: int = 16000,
) -> Found:
    """Who is who and who talks when; person 0 talks most."""
    shots = shot_bounds(cuts, duration)
    tracks = shot_tracks(samples, shots)
    groups = cluster(tracks)
    dt = _dt(samples)
    seen_s = [sum(len(tracks[i].seen) for i in g) * dt for g in groups]
    groups = [g for g, s in zip(groups, seen_s, strict=True) if s >= MIN_SEEN_S]
    groups.sort(key=lambda g: -sum(len(tracks[i].seen) for i in g))
    groups = groups[:MAX_PEOPLE]
    for p, g in enumerate(groups):
        for i in g:
            tracks[i].person = p
    tracks = [t for t in tracks if t.person >= 0]
    n = len(groups)
    turns = _turns(words, samples, tracks, shots, n, duration, audio, sr)
    # people by how much they talk (person 0 is the main speaker)
    talk = [sum(b - a for a, b, q in turns if q == p) for p in range(n)]
    order = sorted(range(n), key=lambda p: -talk[p])
    remap = {old: new for new, old in enumerate(order)}
    remap[-1] = -1
    for t in tracks:
        t.person = remap[t.person]
    turns = [(a, b, remap[p]) for a, b, p in turns]
    return Found(samples, shots, tracks, turns, n, dt)


def in_context(clip: Found, ctx: Context) -> Found:
    """The same people in the footage around the clip: each shot track there goes to
    the clip person it looks most like (by face), or to nobody."""
    shots = shot_bounds(ctx.cuts, ctx.duration)
    tracks = shot_tracks(ctx.samples, shots)
    who = [(t.face_id(), t.look()) for t in clip.tracks]
    by_shot: dict[int, list[tuple[float, int, ShotTrack]]] = {}
    for t in tracks:
        fid, look = t.face_id(), t.look()
        best, at = 0.0, -1
        for p in range(clip.n):
            vals = [
                v
                for (f, lk), ct in zip(who, clip.tracks, strict=True)
                if ct.person == p and (v := likeness(fid, f, look, lk)) is not None
            ]
            if vals and float(np.mean(vals)) > best:
                best, at = float(np.mean(vals)), p
        by_shot.setdefault(t.shot, []).append((best, at, t))
    for cands in by_shot.values():  # one person once per shot, the likeliest first
        taken: set[int] = set()
        for _, p, t in sorted(cands, key=lambda c: -c[0]):
            t.person = p if p >= 0 and p not in taken else -1
            taken.add(p)
    tracks = [t for t in tracks if t.person >= 0]
    turns = _turns(ctx.words, ctx.samples, tracks, shots, clip.n, ctx.duration, None, 16000)
    return Found(ctx.samples, shots, tracks, turns, clip.n, _dt(ctx.samples))


def r3(v: float) -> float:
    return round(v, 3)


def _faces(on: dict[int, dict[int, Box]]) -> list[list[float]]:
    return [
        [si, p, round(bx.x, 4), round(bx.y, 4), round(bx.w, 4), round(bx.h, 4)]
        for si, ps in sorted(on.items())
        for p, bx in sorted(ps.items())
    ]


def analyze_pod(
    samples: list[Sample],
    cuts: list[float],
    duration: float,
    words: list[Any],
    audio: np.ndarray | None,
    sr: int = 16000,
    context: Callable[[], Context | None] | None = None,
) -> dict[str, Any]:
    """``context``: fetches the footage around the clip, called only when someone
    has too little listening footage in the clip itself."""
    f = find(samples, cuts, duration, words, audio, sr)
    on = f.on()
    listen = {p: f.quiet(p) for p in range(f.n)}
    ctx: Found | None = None
    lacking = [
        p for p in range(f.n) if sum(m.b - m.a for m in listen[p] if m.other) < ENOUGH_LISTEN
    ]
    if lacking and context is not None:
        got = context()
        if got is not None and got.samples:
            ctx = in_context(f, got)
            for p in range(f.n):
                listen[p] += ctx.quiet(p, file=1)
    for p in range(f.n):
        if not listen[p]:  # nobody ever seen listening: their stillest moment
            still = [
                q
                for q in (
                    quietest(f.tracks, f.samples, f.shots, p),
                    quietest(ctx.tracks, ctx.samples, ctx.shots, p, 1) if ctx else None,
                )
                if q is not None
            ]
            listen[p] = sorted(still, key=lambda m: m.move)[:1]
    seen_by = [0.0] * f.n
    for t in f.tracks:
        seen_by[t.person] += len(t.seen) * f.dt
    talk = [sum(b - a for a, b, q in f.turns if q == p) for p in range(f.n)]
    return {
        "v": POD_VERSION,
        "ready": True,
        "people": [{"talk": round(talk[p], 2), "seen": round(seen_by[p], 2)} for p in range(f.n)],
        "shots": [[r3(a), r3(b)] for a, b in f.shots],
        "faces": _faces(on),
        "turns": [[r3(a), r3(b), p] for a, b, p in f.turns],
        "single": [[r3(a), r3(b), p, si] for a, b, p, si in single_timeline(f.shots, on, f.turns)],
        "tracks": [
            [
                [r3(a), r3(b), r3(s0), si, file, rev]
                for a, b, s0, si, file, rev in person_track(p, f.shots, on, f.turns, listen[p])
            ]
            for p in range(f.n)
        ],
        "ctx": (
            {"shots": [[r3(a), r3(b)] for a, b in ctx.shots], "faces": _faces(ctx.on())}
            if ctx is not None
            else None
        ),
    }


def fallback_pod(duration: float, cams: list[Box], kind: str, primary: int = 0) -> dict[str, Any]:
    """Without the podcast analysis (clips that were not analysed as a podcast): one
    shot, the people found on the main camera, the main one shown."""
    people = cams if kind == "camera" else []
    faces = [b.expand(1 / 2.4, 1 / 2.4) for b in people]  # cams are face boxes x2.4
    main = min(primary, len(people) - 1) if people else -1
    return {
        "v": POD_VERSION,
        "ready": False,
        "people": [{"talk": 0.0, "seen": duration} for _ in people],
        "shots": [[0.0, duration]],
        "faces": [[0, p, f.x, f.y, f.w, f.h] for p, f in enumerate(faces)],
        "turns": [[0.0, duration, main]],
        "single": [[0.0, duration, main, 0]],
        "tracks": [[[0.0, duration, 0.0, 0, 0, 0]] for _ in people],
        "ctx": None,
    }


@dataclass(frozen=True)
class ContextVideo:
    """The footage around the clip, made by the caller (cuts.ensure_pod)."""

    path: Path
    words: list[Any]  # [start, end, text] in seconds of this video
    joins: list[float]  # where its parts meet (cuts)


def run(
    video: Path,
    *,
    face_model: Path | None,
    face_id_model: Path | None,
    cuts: list[float],
    duration: float,
    words: list[Any],
    fps: float = 6.0,
    context: Callable[[], ContextVideo | None] | None = None,
) -> dict[str, Any]:
    """The whole analysis on an edited clip (one extra pass over its frames), and on
    the footage around it when someone has too little listening footage."""
    from cutify.pipeline.render import reframe
    from cutify.pipeline.signals.audio import decode_pcm

    a = reframe.analyze(
        video,
        face_model=face_model,
        fps=fps,
        describe=True,
        face_id_model=face_id_model,
        cuts=cuts,
    )
    try:
        audio: np.ndarray | None = decode_pcm(video, 16000)
    except Exception:
        audio = None

    def around() -> Context | None:
        got = context() if context else None
        if got is None:
            return None
        c = reframe.analyze(
            got.path,
            face_model=face_model,
            fps=CONTEXT_FPS,
            describe=True,
            face_id_model=face_id_model,
        )
        return Context(c.samples, sorted({*c.cuts, *got.joins}), c.duration, got.words)

    return analyze_pod(a.samples, cuts, duration, words, audio, context=around if context else None)
