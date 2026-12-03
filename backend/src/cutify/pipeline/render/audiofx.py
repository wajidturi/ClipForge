"""Meme sounds and music beds, synthesised by our own code (no shipped recordings).

"My sounds": audio files the user drops into <data dir>/sounds also become meme
sounds (ids "mine_<name>"). They stay on this PC, outside the repository.

Every sound is a few lines of numpy: oscillators, filtered noise and envelopes,
48 kHz mono float in [-1, 1]. Randomness uses fixed seeds, so the same id always
gives the same audio (tests compare a small fingerprint per sound).

SFX: each has a *hit* - the instant in the sound that lands on the meme's time
(a drum roll builds up and crashes on the moment; a boom hits right away).
Moods pair a sound with a short visual effect (see scene_render: meme visuals).
Music beds: a few bars of a groove, tiled to the Short's length with a fade-out.
"""

from __future__ import annotations

import io
import wave
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path

import numpy as np

SR = 48_000
F = np.float64


def _t(seconds: float) -> np.ndarray:
    return np.arange(int(SR * seconds), dtype=F) / SR


def _env(n: int, attack: float, decay_tau: float) -> np.ndarray:
    t = np.arange(n, dtype=F) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    return np.asarray(a * np.exp(-t / decay_tau), dtype=F)


def _saw(phase: np.ndarray) -> np.ndarray:
    return np.asarray(2.0 * (phase - np.floor(phase + 0.5)), dtype=F)


def _phase(freq: np.ndarray | float, n: int) -> np.ndarray:
    f = np.broadcast_to(np.asarray(freq, dtype=F), (n,))
    return np.asarray(np.cumsum(f) / SR, dtype=F)


def _lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    """One-pole low-pass (cheap, smooth)."""
    a = np.exp(-2 * np.pi * cutoff / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):  # small buffers (< 3 s): a plain loop is fine
        acc = (1 - a) * v + a * acc
        y[i] = acc
    return y


def _highpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    return np.asarray(x - _lowpass(x, cutoff), dtype=F)


def _mix(parts: list[np.ndarray]) -> np.ndarray:
    return np.asarray(np.sum(parts, axis=0), dtype=F)


def _norm(x: np.ndarray, peak_db: float = -3.0) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return x / m * 10 ** (peak_db / 20)


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).uniform(-1, 1, n)


# ------------------------------------------------------------------ sounds
def boom() -> np.ndarray:
    n = int(SR * 1.4)
    f = 45 + 45 * np.exp(-_t(1.4) / 0.12)
    body = np.sin(2 * np.pi * _phase(f, n)) + 0.25 * np.sin(4 * np.pi * _phase(f, n))
    click = _highpass(_noise(n, 1), 2000) * _env(n, 0.0005, 0.01)
    return _norm(np.tanh(2.2 * (body * _env(n, 0.004, 0.42) + 0.6 * click)))


def airhorn() -> np.ndarray:
    n = int(SR * 1.5)
    t = _t(1.5)
    gate = np.zeros(n)
    for a, b in ((0.0, 0.16), (0.22, 0.38), (0.44, 1.35)):
        gate[(t >= a) & (t < b)] = 1
    gate = _lowpass(gate, 60)
    tone = _mix([_saw(_phase(f, n)) for f in (466.2, 468.0, 554.4, 698.5)])
    return _norm(np.tanh(1.6 * _lowpass(tone, 2600) * gate))


def sad_trombone() -> np.ndarray:
    notes = [(233.1, 0.38), (220.0, 0.38), (207.7, 0.38), (196.0, 1.2)]
    out = []
    for i, (f, d) in enumerate(notes):
        t = _t(d)
        vib = 1 + (0.012 * np.sin(2 * np.pi * 5.5 * t) * np.clip(t - 0.3, 0, 1) if i == 3 else 0)
        n = len(t)
        x = _saw(_phase(f * vib, n)) * np.clip(t / 0.04, 0, 1) * np.clip((d - t) / 0.08, 0, 1)
        out.append(_lowpass(x, 1400))
    return _norm(np.concatenate(out))


def record_scratch() -> np.ndarray:
    n = int(SR * 0.6)
    t = _t(0.6)
    sweep = 900 + 2600 * np.abs(np.sin(2 * np.pi * 2.4 * t))
    carrier = np.sin(2 * np.pi * _phase(sweep, n))
    x = carrier * (0.6 + 0.4 * _noise(n, 3)) * np.clip((0.6 - t) / 0.15, 0, 1)
    return _norm(_highpass(x, 300))


def whoosh() -> np.ndarray:
    n = int(SR * 0.9)
    t = _t(0.9)
    swell = np.sin(np.pi * t / 0.9) ** 2
    x = _lowpass(_noise(n, 4), 900) * 0.5 + _highpass(_lowpass(_noise(n, 5), 3000), 600)
    return _norm(x * swell)


def ding() -> np.ndarray:
    n = int(SR * 1.6)
    t = _t(1.6)
    x = (np.sin(2 * np.pi * 1318.5 * t) + 0.35 * np.sin(2 * np.pi * 2637 * t)
         + 0.12 * np.sin(2 * np.pi * 3955.5 * t))  # fmt: skip
    return _norm(x * _env(n, 0.002, 0.45))


def crickets() -> np.ndarray:
    n = int(SR * 2.0)
    t = _t(2.0)
    x = np.zeros(n)
    for start, f in ((0.0, 4500), (0.25, 4800)):
        for k in range(4):
            for j in range(3):
                a = start + k * 0.5 + j * 0.05
                m = (t >= a) & (t < a + 0.03)
                x[m] += np.sin(2 * np.pi * f * t[m]) * np.sin(np.pi * (t[m] - a) / 0.03)
    return _norm(x, -8)


def drumroll() -> np.ndarray:
    n = int(SR * 2.2)
    x = np.zeros(n)
    hit_at = 1.8
    k = 0
    while (a := k / 26) < hit_at:
        i = int(a * SR)
        m = min(n - i, int(0.04 * SR))
        x[i : i + m] += _noise(m, 10 + k) * _env(m, 0.001, 0.012) * (0.25 + 0.75 * a / hit_at)
        k += 1
    i = int(hit_at * SR)
    crash = _highpass(_noise(n - i, 99), 2500) * _env(n - i, 0.001, 0.35)
    kick = np.sin(2 * np.pi * _phase(55 + 90 * np.exp(-_t((n - i) / SR) / 0.05), n - i))
    x[i:] += 1.2 * crash + 1.4 * kick * _env(n - i, 0.002, 0.2)
    return _norm(np.tanh(1.5 * x))


def fanfare() -> np.ndarray:
    notes = [(523.3, 0.12), (659.3, 0.12), (784.0, 0.12), (1046.5, 0.9)]
    out = []
    for f, d in notes:
        n = int(SR * d)
        sq = np.sign(np.sin(2 * np.pi * _phase(f, n))) * 0.5 + _saw(_phase(f * 1.003, n)) * 0.5
        out.append(_lowpass(sq, 3500) * _env(n, 0.005, d * 0.9 if d > 0.5 else 0.5))
    return _norm(np.concatenate(out))


def boing() -> np.ndarray:
    n = int(SR * 0.8)
    t = _t(0.8)
    f = (180 + 380 * np.clip(t / 0.25, 0, 1)) * (
        1 + 0.18 * np.sin(2 * np.pi * 14 * t) * np.exp(-t / 0.35)
    )
    return _norm(np.sin(2 * np.pi * _phase(f, n)) * _env(n, 0.003, 0.3))


@dataclass(frozen=True)
class Sfx:
    id: str
    name: str
    make: Callable[[], np.ndarray]
    hit: float  # seconds into the sound that land on the meme time


SFX: dict[str, Sfx] = {
    s.id: s
    for s in (
        Sfx("boom", "Boom", boom, 0.0),
        Sfx("airhorn", "Air horn", airhorn, 0.0),
        Sfx("sad_trombone", "Sad trombone", sad_trombone, 0.0),
        Sfx("record_scratch", "Record scratch", record_scratch, 0.0),
        Sfx("whoosh", "Whoosh", whoosh, 0.45),
        Sfx("ding", "Ding", ding, 0.0),
        Sfx("crickets", "Crickets", crickets, 0.0),
        Sfx("drumroll", "Drum roll", drumroll, 1.8),
        Sfx("fanfare", "Fanfare", fanfare, 0.0),
        Sfx("boing", "Boing", boing, 0.0),
    )
}


@dataclass(frozen=True)
class Mood:
    id: str
    name: str
    emoji: str
    sfx: str
    visual: str  # zoom | shake | flash | vignette


MOODS: dict[str, Mood] = {
    m.id: m
    for m in (
        Mood("shock", "Shock", "😱", "boom", "zoom"),
        Mood("hype", "Hype", "🔥", "airhorn", "shake"),
        Mood("win", "Win", "🏆", "fanfare", "flash"),
        Mood("fail", "Fail", "💀", "sad_trombone", "vignette"),
        Mood("embarrassing", "Embarrassing", "😳", "record_scratch", "zoom"),
        Mood("awkward", "Awkward", "😐", "crickets", "vignette"),
        Mood("cringe", "Cringe", "😬", "record_scratch", "vignette"),
        Mood("funny", "Funny", "😂", "boing", "shake"),
        Mood("suspense", "Suspense", "😰", "drumroll", "zoom"),
    )
}
VISUALS = ("none", "zoom", "shake", "flash", "vignette")

# a streamer's reaction phrase (cuts.find_reaction) -> the mood it suggests
REACTION_MOODS = {
    "NO WAY!": "shock",
    "OH MY GOD!": "shock",
    "OH MY GOSH!": "shock",
    "WHAT THE!": "shock",
    "HOLY!": "shock",
    "WHAT!": "shock",
    "WOW!": "shock",
    "LET'S GO!": "hype",
    "INSANE!": "hype",
    "UNBELIEVABLE!": "hype",
    "YES!": "win",
    "ARE YOU KIDDING!": "fail",
    "BRO!": "funny",
}


# ------------------------------------------------------------------ my sounds
MINE_PREFIX = "mine_"
MINE_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus")
MINE_MAX_S = 12.0  # longer files are cut, with a short fade-out


def sounds_dir() -> Path:
    from cutify.core.config import get_settings

    return get_settings().resolved_data_dir / "sounds"


def _slug(stem: str) -> str:
    out = "".join(c if c.isalnum() else "_" for c in stem.lower())
    return "_".join(p for p in out.split("_") if p)[:48] or "sound"


def _decode(path: Path) -> np.ndarray:
    """Any audio file -> 48 kHz mono float, leading silence cut, peak at -3 dB."""
    import tempfile

    from cutify.core import ffmpeg

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "s.wav"
        args = [
            "-i", str(path), "-vn",
            "-af", "silenceremove=start_periods=1:start_threshold=-45dB",
            "-t", str(MINE_MAX_S), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(out),
        ]  # fmt: skip
        ffmpeg.run_ffmpeg(args)
        with wave.open(str(out)) as w:
            raw = w.readframes(w.getnframes())
    x = np.frombuffer(raw, dtype="<i2").astype(F) / 32768.0
    if not len(x):
        raise ValueError(f"no audio in {path.name}")
    fade = min(len(x), int(SR * 0.08))
    x[len(x) - fade :] *= np.linspace(1, 0, fade)
    return _norm(x)


def my_sounds() -> dict[str, Sfx]:
    """The user's own sound files, by id; the name is the file name."""
    folder = sounds_dir()
    if not folder.is_dir():
        return {}
    out: dict[str, Sfx] = {}
    for f in sorted(folder.iterdir()):
        if f.is_file() and f.suffix.lower() in MINE_EXTS:
            sid = MINE_PREFIX + _slug(f.stem)
            name = " ".join(f.stem.replace("_", " ").replace("-", " ").split()).capitalize()
            out.setdefault(sid, Sfx(sid, name, partial(_decode, f), 0.0))
    return out


def all_sfx() -> dict[str, Sfx]:
    """Built-in sounds first, then the user's own."""
    return {**SFX, **my_sounds()}


def has_sfx(id: str) -> bool:
    return id in SFX or id in my_sounds()


def sfx_hit(id: str) -> float:
    s = SFX.get(id) or my_sounds().get(id)
    return s.hit if s else 0.0


@lru_cache(maxsize=32)
def sfx(id: str) -> np.ndarray:
    if id in SFX:
        return SFX[id].make()
    return my_sounds()[id].make()


# ------------------------------------------------------------------ music beds
def _kick(n: int) -> np.ndarray:
    t = np.arange(n, dtype=F) / SR
    return np.asarray(
        np.sin(2 * np.pi * _phase(45 + 110 * np.exp(-t / 0.04), n)) * _env(n, 0.001, 0.18), dtype=F
    )


def _hat(n: int, seed: int) -> np.ndarray:
    return np.asarray(_highpass(_noise(n, seed), 6000) * _env(n, 0.0005, 0.02), dtype=F)


def _clap(n: int, seed: int) -> np.ndarray:
    return np.asarray(
        _highpass(_lowpass(_noise(n, seed), 5000), 900) * _env(n, 0.001, 0.07), dtype=F
    )


def _place(buf: np.ndarray, at: float, x: np.ndarray, gain: float = 1.0) -> None:
    i = int(at * SR)
    m = min(len(buf) - i, len(x))
    if m > 0:
        buf[i : i + m] += gain * x[:m]


def _chord_tone(freqs: list[float], d: float, kind: str) -> np.ndarray:
    n = int(SR * d)
    t = _t(d)
    if kind == "pad":
        x = _mix([np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) for f in freqs])
        return x * np.clip(t / 0.4, 0, 1) * np.clip((d - t) / 0.4, 0, 1)
    if kind == "pluck":
        x = _mix([np.abs(_saw(_phase(f, n))) * 2 - 1 for f in freqs])  # triangle
        return np.asarray(x * _env(n, 0.003, 0.12), dtype=F)
    x = _mix([_saw(_phase(f, n)) for f in freqs])  # stab
    return np.asarray(_lowpass(x, 1800) * _env(n, 0.004, 0.09), dtype=F)


def _midi(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def _bed_hype() -> np.ndarray:
    bpm, bars = 140, 4
    beat = 60 / bpm
    buf = np.zeros(int(SR * beat * 4 * bars))
    roots = [57, 53, 48, 55]  # A F C G (A minor)
    for bar, r in enumerate(roots):
        for b in range(4):
            at = (bar * 4 + b) * beat
            _place(buf, at, _kick(int(SR * 0.3)), 0.9)
            if b in (1, 3):
                _place(buf, at, _clap(int(SR * 0.2), 20 + bar * 4 + b), 0.5)
            for h in (0, 0.5):
                _place(buf, at + h * beat, _hat(int(SR * 0.05), 40 + bar * 8 + b * 2), 0.25)
            _place(buf, at + 0.5 * beat, _chord_tone([_midi(r + 12), _midi(r + 15), _midi(r + 19)],
                                                     beat * 0.45, "stab"), 0.18)  # fmt: skip
            bass = _saw(_phase(_midi(r - 12), int(SR * beat))) * _env(int(SR * beat), 0.005, 0.2)
            _place(buf, at, _lowpass(bass, 400), 0.45)
    return buf


def _bed_chill() -> np.ndarray:
    bpm, bars = 80, 4
    beat = 60 / bpm
    buf = np.zeros(int(SR * beat * 4 * bars))
    chords = [[53, 57, 60, 64], [52, 55, 59, 62], [50, 53, 57, 60], [48, 52, 55, 59]]
    for bar, ch in enumerate(chords):
        at = bar * 4 * beat
        _place(buf, at, _chord_tone([_midi(m) for m in ch], 4 * beat, "pad"), 0.12)
        for b in range(4):
            if b in (0, 2):
                _place(buf, at + b * beat, _kick(int(SR * 0.3)), 0.5)
            else:
                _place(buf, at + b * beat, _clap(int(SR * 0.15), 60 + bar * 4 + b), 0.18)
            _place(buf, at + (b + 0.5) * beat, _hat(int(SR * 0.04), 80 + bar * 4 + b), 0.1)
    crackle = _highpass(_noise(len(buf), 7), 3000) * (
        np.random.default_rng(8).random(len(buf)) > 0.9995
    )
    return _lowpass(buf, 4000) + 0.3 * crackle


def _bed_tense() -> np.ndarray:
    bpm, bars = 96, 4
    beat = 60 / bpm
    n = int(SR * beat * 4 * bars)
    t = np.arange(n, dtype=F) / SR
    buf = 0.12 * (np.sin(2 * np.pi * 73.4 * t) + 0.6 * np.sin(2 * np.pi * 110.0 * t))
    for k in range(bars * 16):
        f = _midi(62 if (k // 2) % 2 == 0 else 63)
        _place(
            buf, k * beat / 4, _chord_tone([f], beat / 4 * 0.8, "stab"), 0.1 + 0.08 * (k % 4 == 0)
        )
    for k in range(bars * 4):
        _place(buf, k * beat, _hat(int(SR * 0.03), 120 + k), 0.35)
    return buf


def _bed_funny() -> np.ndarray:
    bpm, bars = 120, 4
    beat = 60 / bpm
    buf = np.zeros(int(SR * beat * 4 * bars))
    roots = [48, 53, 55, 48]  # C F G C
    for bar, r in enumerate(roots):
        for b in range(4):
            at = (bar * 4 + b) * beat
            n = int(SR * beat * 0.5)
            tuba = np.sign(np.sin(2 * np.pi * _phase(_midi(r - 12 + (7 if b % 2 else 0)), n)))
            _place(buf, at, _lowpass(tuba * _env(n, 0.01, 0.15), 500), 0.35)
            _place(buf, at + 0.5 * beat, _chord_tone([_midi(r + 12), _midi(r + 16), _midi(r + 19)],
                                                     beat * 0.4, "pluck"), 0.15)  # fmt: skip
    return buf


@dataclass(frozen=True)
class Bed:
    id: str
    name: str
    make: Callable[[], np.ndarray]


BEDS: dict[str, Bed] = {
    b.id: b
    for b in (
        Bed("hype", "Hype", _bed_hype),
        Bed("chill", "Chill", _bed_chill),
        Bed("tense", "Tense", _bed_tense),
        Bed("funny", "Funny", _bed_funny),
    )
}


@lru_cache(maxsize=8)
def bed_loop(id: str) -> np.ndarray:
    return _norm(BEDS[id].make(), -3)


def bed(id: str, duration: float, fade: float = 1.2) -> np.ndarray:
    """The bed tiled to `duration` seconds, fading out at the end."""
    loop = bed_loop(id)
    n = int(SR * duration)
    x = np.tile(loop, n // len(loop) + 1)[:n].copy()
    k = min(n, int(SR * fade))
    if k:
        x[-k:] *= np.linspace(1, 0, k)
    return x


# ------------------------------------------------------------------ files
def wav_bytes(x: np.ndarray) -> bytes:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return out.getvalue()


def write_wav(x: np.ndarray, path: Path) -> Path:
    path.write_bytes(wav_bytes(x))
    return path


def fingerprint(x: np.ndarray) -> dict[str, float]:
    """Stable, rounded features of a sound (golden tests)."""
    peak = float(np.max(np.abs(x))) or 1e-9
    rms = float(np.sqrt(np.mean(x**2))) or 1e-9
    spec = np.abs(np.fft.rfft(x))
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    centroid = float((spec * freqs).sum() / (spec.sum() or 1))
    return {
        "seconds": round(len(x) / SR, 2),
        "peak_db": round(float(20 * np.log10(peak)), 1),
        "rms_db": round(float(20 * np.log10(rms))),
        "centroid_hz": round(centroid / 100) * 100,
    }
