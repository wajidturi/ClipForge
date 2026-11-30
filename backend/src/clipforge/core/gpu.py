"""Turns on the GPU.

Whisper (speech to text), the local AI (Ollama) and the HD facecam upscaler share one
graphics card, often a small one (6 GB). Run together they overflow its memory and
everything slows to a crawl, so they take turns. Workers are separate processes, so
the turn is an OS file lock in the data folder; the OS lets go of it when its process
dies, so a crash never leaves the GPU locked.

When a turn starts, the models of the other users that can be reached are freed
first: Ollama's loaded models (any process can ask Ollama to unload) and this
process's Whisper model. Ollama also frees itself a short while after its last answer
(`ollama_keep_alive_s`).
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, Any

import httpx

from clipforge.core.config import Settings, get_settings
from clipforge.core.logging import get_logger

log = get_logger(__name__)

WHISPER = "whisper"
LLM = "llm"
CAMHD = "camhd"
LABELS = {WHISPER: "transcription", LLM: "the AI", CAMHD: "the HD streamer cam"}
POLL_S = 0.2

_local = threading.RLock()  # one turn per process at a time; nested turns reuse it
_depth = 0


def _try_lock(f: IO[bytes]) -> bool:
    f.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(f: IO[bytes]) -> None:
    f.seek(0)
    with contextlib.suppress(OSError):
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def _info_path(settings: Settings) -> Path:
    return settings.resolved_data_dir / "gpu.json"


def holder(settings: Settings | None = None) -> dict[str, Any] | None:
    """Who has the GPU now ({who, pid, since}), or None."""
    import psutil

    s = settings or get_settings()
    try:
        info = json.loads(_info_path(s).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or not info.get("who"):
        return None
    if not psutil.pid_exists(int(info.get("pid") or 0)):
        return None
    return info


def _set_holder(settings: Settings, who: str | None) -> None:
    data = {"who": who, "pid": os.getpid(), "since": time.time()} if who else {}
    with contextlib.suppress(OSError):
        _info_path(settings).write_text(json.dumps(data), encoding="utf-8")


def free_ollama(url: str, *, transport: httpx.BaseTransport | None = None) -> list[str]:
    """Ask Ollama to unload every model it has loaded. Returns their names."""
    url = url.rstrip("/")
    try:
        with httpx.Client(timeout=3, transport=transport) as c:
            ps = c.get(f"{url}/api/ps").json().get("models") or []
            loaded = [m.get("name") or m.get("model") for m in ps]
            for name in loaded:
                c.post(f"{url}/api/generate", json={"model": name, "keep_alive": 0}, timeout=15)
    except (httpx.HTTPError, ValueError, AttributeError):
        return []
    names = [n for n in loaded if n]
    if names:
        log.info("gpu.ollama_freed", models=names)
    return names


def _free_others(who: str) -> None:
    if who != LLM:
        from clipforge.services import settings_store

        s = settings_store.effective()
        if s.ai_provider == "ollama":
            free_ollama(s.ollama_url)
    if who != WHISPER:
        from clipforge.pipeline.transcription import whisper

        whisper.unload(device="cuda")


@contextlib.contextmanager
def turn(
    who: str,
    *,
    settings: Settings | None = None,
    on_wait: Callable[[str], None] | None = None,
) -> Iterator[None]:
    """Hold the GPU for `who` (WHISPER, LLM or CAMHD) inside the block. While another
    process has it, `on_wait(label of the holder)` is called about once a second; it
    may raise (to stop waiting when a job is cancelled)."""
    global _depth
    s = settings or get_settings()
    if not s.gpu_turns:
        yield
        return
    with _local:
        if _depth:  # already ours (a nested call in this thread)
            _depth += 1
            try:
                yield
            finally:
                _depth -= 1
            return
        path = s.resolved_data_dir / "gpu.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b") as f:
            t0 = time.monotonic()
            last = 0.0
            while not _try_lock(f):
                now = time.monotonic()
                if on_wait and now - last >= 1.0:
                    last = now
                    h = holder(s)
                    on_wait(LABELS.get(str(h["who"]), "another task") if h else "another task")
                time.sleep(POLL_S)
            waited = time.monotonic() - t0
            try:
                if waited > 1:
                    log.info("gpu.waited", who=who, seconds=round(waited, 1))
                _free_others(who)
                _set_holder(s, who)
                _depth = 1
                try:
                    yield
                finally:
                    _depth = 0
                    _set_holder(s, None)
            finally:
                _unlock(f)
