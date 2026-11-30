"""GPU turns: Whisper, the AI and the HD cam never use the GPU at the same time."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from clipforge.ai.ollama import OllamaProvider
from clipforge.core import gpu
from clipforge.core.config import get_settings
from clipforge.pipeline.transcription import whisper

REAL_FREE_OLLAMA = gpu.free_ollama  # the fixture below swaps it out


@pytest.fixture(autouse=True)
def turns_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CF_GPU_TURNS", "true")
    get_settings.cache_clear()
    monkeypatch.setattr(gpu, "free_ollama", lambda url: [])  # never touch a real Ollama


HOLD = """
import sys, time
from clipforge.core import gpu
gpu._free_others = lambda who: None
with gpu.turn(gpu.WHISPER):
    print("held", flush=True)
    time.sleep(float(sys.argv[1]))
"""


def test_a_turn_waits_for_another_process(tmp_path: Path) -> None:
    script = tmp_path / "hold.py"
    script.write_text(HOLD)
    p = subprocess.Popen([sys.executable, str(script), "2.5"], stdout=subprocess.PIPE, text=True)
    assert p.stdout and p.stdout.readline().strip() == "held"
    h = gpu.holder()
    assert h and h["who"] == "whisper"  # (pid: the venv launcher runs python as a child)
    waits: list[str] = []
    t0 = time.monotonic()
    with gpu.turn(gpu.CAMHD, on_wait=waits.append):
        assert time.monotonic() - t0 > 1  # it had to wait
        assert (gpu.holder() or {}).get("who") == "camhd"
    p.wait(10)
    assert waits and waits[0] == "transcription"
    assert gpu.holder() is None  # given back


def test_a_crashed_holder_frees_the_turn(tmp_path: Path) -> None:
    script = tmp_path / "hold.py"
    script.write_text(HOLD)
    p = subprocess.Popen([sys.executable, str(script), "60"], stdout=subprocess.PIPE, text=True)
    assert p.stdout and p.stdout.readline().strip() == "held"
    p.kill()
    p.wait(10)
    t0 = time.monotonic()
    with gpu.turn(gpu.LLM):
        pass
    assert time.monotonic() - t0 < 5


def test_waiting_can_be_stopped(tmp_path: Path) -> None:
    script = tmp_path / "hold.py"
    script.write_text(HOLD)
    p = subprocess.Popen([sys.executable, str(script), "60"], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout and p.stdout.readline().strip() == "held"

        def stop(who: str) -> None:
            raise RuntimeError("cancelled")

        with pytest.raises(RuntimeError), gpu.turn(gpu.CAMHD, on_wait=stop):
            pass
    finally:
        p.kill()
        p.wait(10)


def test_nested_turns_and_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    with gpu.turn(gpu.WHISPER), gpu.turn(gpu.WHISPER):
        assert (gpu.holder() or {}).get("who") == "whisper"
    assert gpu.holder() is None
    monkeypatch.setenv("CF_GPU_TURNS", "false")
    get_settings.cache_clear()
    with gpu.turn(gpu.WHISPER):
        assert gpu.holder() is None


def test_a_turn_frees_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    freed: list[str] = []
    monkeypatch.setattr(gpu, "free_ollama", lambda url: freed.append(url) or [])
    whisper._models[("small", "cuda", "float16")] = object()
    whisper._models[("base", "cpu", "int8")] = object()
    try:
        with gpu.turn(gpu.LLM):  # the AI: Whisper's GPU model goes, Ollama stays
            pass
        assert freed == [] and list(whisper._models) == [("base", "cpu", "int8")]
        whisper._models[("small", "cuda", "float16")] = object()
        with gpu.turn(gpu.WHISPER):  # transcription: Ollama goes, Whisper stays
            pass
        assert freed == ["http://127.0.0.1:11434"] and len(whisper._models) == 2
        with gpu.turn(gpu.CAMHD):  # the HD cam: both go
            pass
        assert len(freed) == 2 and list(whisper._models) == [("base", "cpu", "int8")]
    finally:
        whisper._models.clear()


def test_free_ollama_unloads_loaded_models() -> None:
    calls: list[tuple[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        calls.append((req.url.path, body))
        if req.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "qwen3.5:4b"}]})
        return httpx.Response(200, json={"done": True})

    names = REAL_FREE_OLLAMA("http://x:1/", transport=httpx.MockTransport(handler))
    assert names == ["qwen3.5:4b"]
    assert calls[1] == ("/api/generate", {"model": "qwen3.5:4b", "keep_alive": 0})
    assert REAL_FREE_OLLAMA("http://127.0.0.1:9") == []  # Ollama not running: nothing


def test_ollama_answers_in_a_turn_and_sends_keep_alive() -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append({**json.loads(req.content), "holder": (gpu.holder() or {}).get("who")})
        return httpx.Response(200, json={"message": {"content": '{"x": 1}'}})

    from pydantic import BaseModel

    class X(BaseModel):
        x: int

    p = OllamaProvider("m", transport=httpx.MockTransport(handler), keep_alive_s=30)
    out, _ = p.complete_json("s", "u", X, timeout=5)
    assert out.x == 1 and seen[0]["keep_alive"] == 30 and seen[0]["holder"] == "llm"


def test_whisper_on_cuda_takes_the_turn(tmp_path: Path) -> None:
    held: list[str | None] = []

    class Model:
        def transcribe(self, *a: Any, **k: Any) -> Any:
            held.append((gpu.holder() or {}).get("who"))
            return iter([]), type(
                "I", (), {"duration": 0, "language": "en", "language_probability": 1}
            )()

    t = whisper.Transcriber(device="cuda", download_root=tmp_path, loader=lambda *a: Model())
    t.transcribe(tmp_path / "a.wav")
    cpu = whisper.Transcriber(device="cpu", download_root=tmp_path, loader=lambda *a: Model())
    cpu.transcribe(tmp_path / "a.wav")
    assert held == ["whisper", None]
