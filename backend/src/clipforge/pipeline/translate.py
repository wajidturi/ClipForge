"""Offline caption translation with M2M100 (418M, int8 CTranslate2, MIT licence).

One model translates between any two of its 100 languages. It is downloaded once
(~490 MB) into data/models/m2m100 and runs on the GPU when CTranslate2 sees one.

Captions are timed per word, so a translation is made per phrase (a sentence, or the
words up to a pause) and its words are spread back over the phrase's original words:
each original word shows a slice of the translation for as long as it was spoken.
"""

from __future__ import annotations

import threading
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from clipforge.core.logging import get_logger
from clipforge.pipeline.render.fonts import no_space
from clipforge.pipeline.transcription.cuda import cuda_device_count

log = get_logger(__name__)

REPO = "jncraton/m2m100_418M-ct2-int8"
REVISION = "7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0"  # pinned: the files below, as checked
FILES = {  # name -> smallest plausible size
    "config.json": 50,
    "shared_vocabulary.json": 1_000_000,
    "sentencepiece.bpe.model": 1_000_000,
    "model.bin": 400_000_000,
}
FOLDER = "m2m100_418m_int8"

# Languages offered in the studio (M2M100 code -> English name). The model knows more;
# these are the ones a gaming / streaming audience asks for most.
LANGUAGES: dict[str, str] = {
    "en": "English",
    "ur": "Urdu",
    "hi": "Hindi",
    "ar": "Arabic",
    "bn": "Bengali",
    "pa": "Punjabi",
    "fa": "Persian",
    "tr": "Turkish",
    "es": "Spanish",
    "pt": "Portuguese",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "ru": "Russian",
    "uk": "Ukrainian",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "id": "Indonesian",
    "ms": "Malay",
    "vi": "Vietnamese",
    "th": "Thai",
    "tl": "Filipino",
    "sw": "Swahili",
    "he": "Hebrew",
}
# every M2M100 language, for the source side (Whisper's code for the transcript)
_CODES = (
    "af am ar ast az ba be bg bn br bs ca ceb cs cy da de el en es et fa ff fi fr fy ga "
    "gd gl gu ha he hi hr ht hu hy id ig ilo is it ja jv ka kk km kn ko lb lg ln lo lt "
    "lv mg mk ml mn mr ms my ne nl no ns oc or pa pl ps pt ro ru sd si sk sl so sq sr ss "
    "su sv sw ta th tl tn tr uk ur uz vi wo xh yi yo zh zu"
)
M2M_CODES = frozenset(_CODES.split())
WHISPER_TO_M2M = {"jw": "jv", "nn": "no", "iw": "he", "haw": "en"}

MAX_PHRASE_WORDS = 14
PHRASE_GAP_S = 0.8


class TranslateError(Exception):
    """Bad input (unknown language, nothing to translate)."""


def model_dir(models_dir: Path) -> Path:
    return models_dir / FOLDER


def model_ready(models_dir: Path) -> bool:
    d = model_dir(models_dir)
    return all((d / n).exists() and (d / n).stat().st_size >= m for n, m in FILES.items())


def ensure_model(
    models_dir: Path,
    progress: Callable[[float], None] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> Path:
    """Download the model once (resumes file by file). `progress` gets 0..1."""
    import os
    import tempfile

    import httpx

    d = model_dir(models_dir)
    if model_ready(models_dir):
        return d
    d.mkdir(parents=True, exist_ok=True)
    total = sum(FILES.values())
    done = 0
    for name, min_bytes in FILES.items():
        dst = d / name
        if dst.exists() and dst.stat().st_size >= min_bytes:
            done += min_bytes
            continue
        url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"
        fd, tmp = tempfile.mkstemp(dir=d, suffix=".part")
        os.close(fd)
        try:
            with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r:
                r.raise_for_status()
                got = 0
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        if cancelled():
                            raise InterruptedError("download cancelled")
                        f.write(chunk)
                        got += len(chunk)
                        if progress:
                            progress(min(1.0, (done + min(got, min_bytes)) / total))
            if os.path.getsize(tmp) < min_bytes:
                raise RuntimeError(f"download of {name} is incomplete")
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        done += min_bytes
    log.info("translate.model_ready", path=str(d))
    return d


def source_code(lang: str | None) -> str:
    """The transcript's Whisper language as an M2M100 code (English when unknown)."""
    code = WHISPER_TO_M2M.get(lang or "", lang or "en")
    return code if code in M2M_CODES else "en"


# ------------------------------------------------------------------ model
class Translator:
    def __init__(self, path: Path) -> None:
        import ctranslate2
        import sentencepiece as spm

        self.path = path
        self.sp = spm.SentencePieceProcessor(model_file=str(path / "sentencepiece.bpe.model"))
        self.model: Any = None
        # makes the pip-installed cuBLAS findable, like Whisper (Windows: not on the DLL path)
        if cuda_device_count() > 0:
            try:
                self.model = ctranslate2.Translator(
                    str(path), device="cuda", compute_type="int8_float16"
                )
            except Exception as e:  # no usable CUDA runtime: the CPU is fast enough
                log.warning("translate.cuda_failed", error=str(e))
        if self.model is None:
            self._cpu()

    def _cpu(self) -> None:
        import ctranslate2

        self.model = ctranslate2.Translator(str(self.path), device="cpu", compute_type="int8")

    def translate(self, texts: Sequence[str], src: str, tgt: str) -> list[str]:
        if not texts:
            return []
        batch = [[f"__{src}__", *self.sp.encode(t, out_type=str), "</s>"] for t in texts]

        def run() -> Any:
            return self.model.translate_batch(
                batch,
                target_prefix=[[f"__{tgt}__"]] * len(batch),
                beam_size=4,
                # M2M100 can loop on one syllable ("ああああ…" for Japanese) or repeat a
                # question; these stop it without changing normal output (checked by hand)
                no_repeat_ngram_size=3,
                repetition_penalty=1.1,
                max_batch_size=16,
                max_decoding_length=160,
            )

        try:
            res = run()
        except RuntimeError as e:  # a CUDA library failed at first use: once more on the CPU
            if self.model.device == "cpu":
                raise
            log.warning("translate.cuda_failed", error=str(e))
            self._cpu()
            res = run()
        out = []
        for r in res:
            toks = [t for t in r.hypotheses[0] if not (t.startswith("__") and t.endswith("__"))]
            out.append(self.sp.decode(toks).strip())
        return out


_lock = threading.Lock()
_cache: dict[str, Translator] = {}


def translator(path: Path) -> Translator:
    """One loaded model per process (loading takes a few seconds)."""
    with _lock:
        key = str(path)
        if key not in _cache:
            _cache[key] = Translator(path)
        return _cache[key]


# ------------------------------------------------------------------ words
@dataclass(frozen=True)
class SrcWord:
    key: str
    start: float
    end: float
    text: str


def phrases(words: Sequence[SrcWord]) -> list[list[SrcWord]]:
    """Sentences, cut at a pause or after MAX_PHRASE_WORDS words."""
    out: list[list[SrcWord]] = []
    for w in words:
        cur = out[-1] if out else None
        if (
            cur is None
            or len(cur) >= MAX_PHRASE_WORDS
            or w.start - cur[-1].end > PHRASE_GAP_S
            or cur[-1].text.rstrip().endswith((".", "?", "!", "…"))
        ):
            out.append([w])
        else:
            cur.append(w)
    return out


def _units(text: str) -> list[str]:
    """What a translation is cut into: words, or for Chinese / Japanese small runs of
    characters with the punctuation kept on the character before it."""
    if not no_space(text):
        return text.split()
    out: list[str] = []
    for ch in text.replace(" ", ""):
        if out and (unicodedata.category(ch).startswith("P") or not ch.isalpha()):
            out[-1] += ch
        else:
            out.append(ch)
    # pairs of characters read better than single ones on a fast caption
    return ["".join(out[i : i + 2]) for i in range(0, len(out), 2)]


def spread(translation: str, words: Sequence[SrcWord]) -> dict[str, str]:
    """The phrase's translation spread over its words, in order and in proportion to how
    long each word was spoken. A word left without a slice is hidden ("")."""
    units = _units(translation)
    n = len(words)
    if not units:
        return {w.key: "" for w in words}
    weights = [max(0.05, w.end - w.start) for w in words]
    total = sum(weights)
    m = len(units)
    out: dict[str, str] = {}
    acc = 0.0
    lo = 0
    for i, w in enumerate(words):
        acc += weights[i]
        hi = m if i == n - 1 else round(acc / total * m)
        hi = max(lo, min(m, hi))
        out[w.key] = (" " if not no_space(translation) else "").join(units[lo:hi])
        lo = hi
    return out


def translate_words(tr: Translator, words: Sequence[SrcWord], src: str, tgt: str) -> dict[str, str]:
    """Caption overrides (word key -> shown text) that show `words` in `tgt`."""
    if tgt not in LANGUAGES:
        raise TranslateError(f"unknown language '{tgt}'")
    groups = phrases([w for w in words if w.text.strip()])
    if not groups:
        raise TranslateError("the Short has no words to translate")
    texts = [" ".join(w.text.strip() for w in g) for g in groups]
    out: dict[str, str] = {}
    for g, t in zip(groups, tr.translate(texts, src, tgt), strict=True):
        out.update(spread(t, g))
    return out
