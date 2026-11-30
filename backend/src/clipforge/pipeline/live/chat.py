"""Live chat: read a stream's chat and find the moments where it suddenly gets loud.

* Twitch: the public chat over IRC, as an anonymous viewer (`justinfan…`), no account.
* YouTube: yt-dlp's live-chat reader in a child process, which appends each message to
  a JSON-lines file; we follow the file.
* Kick: no reader (its chat needs a browser session).

`SpikeDetector` turns messages into a rate (messages per minute over the last 30 s)
and compares it with the usual rate (median of the 5 s buckets of the 5 minutes
before). A spike is a rate of at least `ratio` x usual and at least `min_rate`, after
a minute of warm-up, and at most one per cooldown.
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import re
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlparse

import psutil

from clipforge.core.logging import get_logger

log = get_logger(__name__)

BUCKET_S = 5


@dataclass
class ChatMessage:
    t: float  # wall clock (epoch seconds)
    user: str
    text: str


class ChatUnavailableError(Exception):
    """This platform's chat cannot be read."""


# A reader yields messages, and None now and then while the chat is quiet, so the
# caller can check the clock and whether to stop.
class ChatReader(Protocol):
    def __call__(
        self, page_url: str, stop: threading.Event, folder: Path
    ) -> Iterator[ChatMessage | None]: ...


# ------------------------------------------------------------------ Twitch
TWITCH_HOST = ("irc.chat.twitch.tv", 6667)
_PRIVMSG = re.compile(r"^(?:@\S+ )?:(\w+)!\S+ PRIVMSG #\w+ :(.*)$")


def twitch_channel(page_url: str) -> str:
    parts = [p for p in urlparse(page_url).path.split("/") if p]
    if not parts:
        raise ChatUnavailableError("no Twitch channel in the link")
    return parts[0].lower()


def read_twitch(
    page_url: str,
    stop: threading.Event,
    folder: Path | None = None,
    *,
    host: tuple[str, int] = TWITCH_HOST,
) -> Iterator[ChatMessage | None]:
    channel = twitch_channel(page_url)
    sock = socket.create_connection(host, timeout=15)
    sock.settimeout(1.0)
    try:
        nick = f"justinfan{random.randint(10000, 99999)}"  # noqa: S311
        sock.sendall(f"NICK {nick}\r\nJOIN #{channel}\r\n".encode())
        pending = b""
        last_data = time.time()
        while not stop.is_set():
            try:
                data = sock.recv(65536)
            except TimeoutError:
                if time.time() - last_data > 360:  # Twitch PINGs every ~5 min
                    raise ConnectionError("Twitch chat went silent") from None
                yield None
                continue
            if not data:
                raise ConnectionError("Twitch closed the chat connection")
            last_data = time.time()
            pending += data
            *lines, pending = pending.split(b"\r\n")
            for raw in lines:
                line = raw.decode("utf-8", errors="replace")
                if line.startswith("PING"):
                    sock.sendall(b"PONG" + raw[4:] + b"\r\n")
                    continue
                if m := _PRIVMSG.match(line):
                    yield ChatMessage(last_data, m.group(1), m.group(2).strip())
            yield None
    finally:
        with contextlib.suppress(OSError):
            sock.close()


# ------------------------------------------------------------------ YouTube
def _runs_text(runs: list[dict[str, Any]]) -> str:
    out = []
    for r in runs:
        if "text" in r:
            out.append(str(r["text"]))
        elif emoji := r.get("emoji"):
            names = emoji.get("shortcuts") or []
            out.append(str(names[0]) if names else str(emoji.get("emojiId", "")))
    return "".join(out).strip()


def parse_youtube_line(line: str) -> ChatMessage | None:
    """One line of yt-dlp's live_chat.json → a text message (None for anything else)."""
    try:
        obj = json.loads(line)
    except ValueError:
        return None
    actions = (obj.get("replayChatItemAction") or {}).get("actions") or []
    for a in actions:
        item = (a.get("addChatItemAction") or {}).get("item") or {}
        r = item.get("liveChatTextMessageRenderer") or item.get("liveChatPaidMessageRenderer")
        if not r:
            continue
        text = _runs_text((r.get("message") or {}).get("runs") or [])
        if not text:
            continue
        usec = r.get("timestampUsec")
        t = int(usec) / 1e6 if usec else time.time()
        user = (r.get("authorName") or {}).get("simpleText") or "?"
        return ChatMessage(t, str(user), text)
    return None


def _yt_dlp_cmd(page_url: str, folder: Path) -> list[str]:
    from clipforge.pipeline.ingest.downloader import _deno_path

    cmd = [sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--skip-download",
           "--write-subs", "--sub-langs", "live_chat", "--no-continue",
           "-o", str(folder / "chat.%(ext)s")]  # fmt: skip
    if deno := _deno_path():
        cmd += ["--js-runtimes", f"deno:{deno}"]
    return [*cmd, page_url]


def _kill_tree(pid: int) -> None:
    """End a process and its children (on Windows a venv's python.exe is a launcher
    that runs the real interpreter as a child: killing only the launcher leaves it)."""
    try:
        root = psutil.Process(pid)
        procs = [*root.children(recursive=True), root]
    except psutil.Error:
        return
    for p in procs:
        with contextlib.suppress(psutil.Error):
            p.kill()
    psutil.wait_procs(procs, timeout=5)


def _kill_stale_readers(folder: Path) -> None:
    """Readers of this session left running (the app was closed hard)."""
    key = str(folder)
    for p in psutil.process_iter(["pid", "cmdline"]):
        cmd = p.info.get("cmdline") or []
        if "yt_dlp" in cmd and any(key in a for a in cmd) and p.pid != os.getpid():
            _kill_tree(p.pid)


def read_youtube(
    page_url: str,
    stop: threading.Event,
    folder: Path,
    *,
    command: Callable[[str, Path], list[str]] = _yt_dlp_cmd,
) -> Iterator[ChatMessage | None]:
    folder.mkdir(parents=True, exist_ok=True)
    _kill_stale_readers(folder)
    for old in folder.glob("chat.*"):
        old.unlink(missing_ok=True)
    errlog = folder / "chat_reader.log"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with errlog.open("wb") as err:
        proc = subprocess.Popen(
            command(page_url, folder),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=err,
            creationflags=flags,
        )
    f = None
    try:
        pending = ""
        while not stop.is_set():
            if f is None:
                found = sorted(folder.glob("chat.live_chat.json*"))
                if found:
                    f = found[0].open("r", encoding="utf-8", errors="replace")
            chunk = f.read() if f else ""
            if chunk:
                pending += chunk
                *lines, pending = pending.split("\n")
                for line in lines:
                    if line.strip() and (msg := parse_youtube_line(line)):
                        yield msg
            elif proc.poll() is not None:
                detail = errlog.read_text("utf-8", errors="replace").strip()[-300:]
                raise ConnectionError(detail or "the YouTube chat reader ended")
            yield None
            if not chunk:
                stop.wait(1.0)
    finally:
        if f:
            f.close()
        _kill_tree(proc.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)


def reader_for(platform: str) -> ChatReader:
    if platform == "twitch":
        return read_twitch
    if platform == "youtube":
        return read_youtube
    raise ChatUnavailableError(f"{platform} chat is not supported")


# ------------------------------------------------------------------ spikes
_REPEAT = re.compile(r"(.)\1{2,}")


def norm_line(text: str) -> str:
    """'LMAOOOOO' and 'lmaooo' count as one line."""
    t = " ".join(text.lower().split())[:80]
    return _REPEAT.sub(r"\1\1", t)


@dataclass
class Spike:
    t: float
    rate: float  # messages per minute
    baseline: float
    ratio: float
    top_lines: list[tuple[str, int]]


@dataclass
class SpikeDetector:
    ratio: float = 3.0
    min_rate: float = 15.0  # messages per minute
    window_s: float = 30.0
    baseline_s: float = 300.0
    warmup_s: float = 60.0
    cooldown_s: float = 60.0
    history_s: float = 900.0  # rate history kept for the graph
    buckets: dict[int, int] = field(default_factory=dict)
    recent: deque[tuple[float, str]] = field(default_factory=deque)
    started: float | None = None
    last_spike: float = float("-inf")
    total: int = 0

    def add(self, msg: ChatMessage) -> None:
        if self.started is None:
            self.started = msg.t
        b = int(msg.t // BUCKET_S)
        self.buckets[b] = self.buckets.get(b, 0) + 1
        self.recent.append((msg.t, msg.text))
        self.total += 1

    def rate(self, now: float) -> float:
        return sum(1 for t, _ in self.recent if t > now - self.window_s) * 60 / self.window_s

    def baseline(self, now: float) -> float | None:
        """Usual messages per minute: median 5 s bucket of the minutes before the window."""
        hi = int((now - self.window_s) // BUCKET_S)
        lo = int((now - self.baseline_s) // BUCKET_S)
        if self.started is not None:
            lo = max(lo, int(self.started // BUCKET_S))
        if hi - lo < 6:
            return None
        counts = [self.buckets.get(i, 0) for i in range(lo, hi)]
        return statistics.median(counts) * 60 / BUCKET_S

    def tick(self, now: float) -> Spike | None:
        if self.started is None:
            self.started = now
        while self.recent and self.recent[0][0] < now - self.window_s:
            self.recent.popleft()
        old = int((now - max(self.history_s, self.baseline_s)) // BUCKET_S)
        for k in [k for k in self.buckets if k < old]:
            del self.buckets[k]
        if now - self.started < self.warmup_s or now - self.last_spike < self.cooldown_s:
            return None
        rate = self.rate(now)
        base = self.baseline(now)
        if base is None or rate < self.min_rate:
            return None
        floor = max(base, self.min_rate / self.ratio)  # a silent chat has a usual rate of 0
        if rate < self.ratio * floor:
            return None
        self.last_spike = now
        top = Counter(norm_line(t) for _, t in self.recent if t.strip())
        return Spike(now, rate, base, rate / floor, top.most_common(5))

    def threshold(self, now: float) -> float | None:
        """The rate chat must reach for a spike at `now` (None while warming up)."""
        base = self.baseline(now)
        if base is None:
            return None
        return max(self.min_rate, self.ratio * max(base, self.min_rate / self.ratio))

    def history(self, now: float, step_s: int = 10) -> list[tuple[float, float, float | None]]:
        """(time, messages per minute, spike threshold) every `step_s` over the kept
        history; the time is the start of each step."""
        per = step_s // BUCKET_S
        end = int(now // BUCKET_S) - (int(now // BUCKET_S) % per)
        start = end - int(self.history_s // BUCKET_S)
        if self.started is not None:
            start = max(
                start, int(self.started // BUCKET_S) - (int(self.started // BUCKET_S) % per)
            )
        out: list[tuple[float, float, float | None]] = []
        for b in range(start, end, per):
            n = sum(self.buckets.get(b + i, 0) for i in range(per))
            t = float(b * BUCKET_S)
            out.append((t, n * 60 / step_s, self.threshold(t + step_s)))
        return out


# ------------------------------------------------------------------ watcher
@dataclass
class ChatStatus:
    state: str = "connecting"  # connecting | reading | reconnecting | unavailable | stopped
    error: str | None = None
    messages: int = 0
    rate: float = 0.0
    baseline: float | None = None


class ChatWatcher:
    """Reads the chat in its own thread, feeds the detector, reports spikes."""

    def __init__(
        self,
        platform: str,
        page_url: str,
        folder: Path,
        detector: SpikeDetector,
        *,
        on_spike: Callable[[Spike], None] | None = None,
        reader: ChatReader | None = None,
        retry_s: float = 10.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.page_url = page_url
        self.folder = folder
        self.detector = detector
        self.on_spike = on_spike
        self.retry_s = retry_s
        self.clock = clock
        self.status = ChatStatus()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        try:
            self.reader: ChatReader | None = reader or reader_for(platform)
        except ChatUnavailableError as e:
            self.reader = None
            self.status = ChatStatus(state="unavailable", error=str(e))
        self.thread = threading.Thread(target=self._run, daemon=True, name="live-chat")

    def start(self) -> None:
        if self.reader is not None:
            self.thread.start()

    def stop(self, wait: float = 8.0) -> None:
        self._stop.set()
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=wait)
        if self.status.state != "unavailable":
            self.status.state = "stopped"

    def snapshot(self) -> tuple[ChatStatus, list[tuple[float, float, float | None]]]:
        now = self.clock()
        with self.lock:
            st = ChatStatus(**vars(self.status))
            st.rate = self.detector.rate(now)
            st.baseline = self.detector.baseline(now)
            return st, self.detector.history(now)

    def _run(self) -> None:
        assert self.reader is not None
        while not self._stop.is_set():
            try:
                messages = self.reader(self.page_url, self._stop, self.folder)
                try:
                    self._read(messages)
                finally:  # end the reader (and its process) right away, not at GC
                    if close := getattr(messages, "close", None):
                        close()
            except Exception as e:
                with self.lock:
                    self.status.state = "reconnecting"
                    self.status.error = f"chat: {str(e)[:200]}"
                log.info("live.chat_dropped", error=str(e)[:200])
            if self._stop.wait(self.retry_s):
                break
        self.status.state = "stopped"

    def _read(self, messages: Iterator[ChatMessage | None]) -> None:
        for msg in messages:
            with self.lock:
                if msg is not None:
                    self.detector.add(msg)
                    self.status.messages += 1
                if self.status.state != "reading":
                    self.status.state, self.status.error = "reading", None
                spike = self.detector.tick(self.clock())
            if spike and self.on_spike:
                try:
                    self.on_spike(spike)
                except Exception as e:
                    log.warning("live.spike_save_failed", error=str(e)[:200])
            if self._stop.is_set():
                return
