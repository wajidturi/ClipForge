"""Record a live stream into a ring buffer of 10 s pieces.

yt-dlp finds the stream's HLS address (≤ 1080p); ffmpeg copies it without re-encoding
(little CPU) into numbered `.ts` pieces and writes each finished piece to a CSV list.
`Buffer` turns that list into wall-clock times, deletes pieces older than the buffer
length, and joins the pieces of any time range into one clip. When ffmpeg stops
(network, the stream URL expired), the recorder asks again whether the stream is
still live and starts a new ffmpeg; pieces keep their numbers across restarts.
"""

from __future__ import annotations

import contextlib
import csv
import json
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yt_dlp

from clipforge.core import ffmpeg
from clipforge.core.logging import get_logger
from clipforge.pipeline.live.twitch_ads import AdFreePlaylist, is_twitch

log = get_logger(__name__)

SEGMENT_S = 10
# ffmpeg can stay alive yet stop writing (an HLS playlist that no longer grows): with no
# new piece for this long it is restarted on a freshly resolved stream address
STALL_S = 6 * SEGMENT_S
CLOCK_SLACK_S = 2 * SEGMENT_S  # a newest piece this late moves the clock forward
MAX_HEIGHT = 1080
INDEX = "segments.json"


class StreamOfflineError(Exception):
    """The stream is not live (any more)."""


@dataclass
class StreamInfo:
    urls: list[str]  # what ffmpeg reads (HLS): one muxed stream, or video + audio
    title: str | None
    headers: dict[str, str] = field(default_factory=dict)
    height: int | None = None


def _ydl_opts(**extra: Any) -> dict[str, Any]:
    from clipforge.pipeline.ingest.channels import _Quiet
    from clipforge.pipeline.ingest.downloader import _deno_path

    o: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "logger": _Quiet(),
    }
    if deno := _deno_path():
        o["js_runtimes"] = {"deno": {"path": deno}}
    o.update(extra)
    return o


def resolve_stream(page_url: str, max_height: int = MAX_HEIGHT) -> StreamInfo:
    """The live stream's HLS address(es) for ffmpeg, ≤ max_height. YouTube lives come
    as separate video and audio streams; Twitch and Kick as one."""
    h = max_height
    fmt = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
    info: dict[str, Any] = {}
    for attempt in range(3):  # YouTube now and then answers without formats
        try:
            with yt_dlp.YoutubeDL(_ydl_opts(format=fmt)) as ydl:
                info = ydl.sanitize_info(ydl.extract_info(page_url, download=False)) or {}
            break
        except yt_dlp.utils.DownloadError as e:
            msg = str(e)
            if "not currently live" in msg or "offline" in msg.lower():
                raise StreamOfflineError(msg) from None
            if attempt == 2 or "format" not in msg.lower():
                raise
            time.sleep(2)
    if not (info.get("is_live") or info.get("live_status") == "is_live"):
        raise StreamOfflineError("this stream is not live")
    urls = [str(f["url"]) for f in info.get("requested_formats") or [] if f.get("url")]
    if not urls and info.get("url"):
        urls = [str(info["url"])]
    if not urls:
        raise StreamOfflineError("no live format found")
    headers = {k: v for k, v in (info.get("http_headers") or {}).items() if k in ("User-Agent",)}
    return StreamInfo(urls, info.get("title"), headers, info.get("height"))


@dataclass
class Segment:
    file: str
    t0: float  # wall clock (epoch seconds)
    t1: float
    run: float = 0.0  # which ffmpeg run wrote it (its start time): timestamps run on inside one

    @property
    def duration(self) -> float:
        return self.t1 - self.t0


class Buffer:
    """The pieces on disk, with their wall-clock times (kept in segments.json)."""

    def __init__(self, folder: Path, keep_s: float) -> None:
        self.dir = folder
        self.keep_s = keep_s
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.segments: list[Segment] = []
        p = self.dir / INDEX
        if p.exists():
            try:
                self.segments = [Segment(**s) for s in json.loads(p.read_text("utf-8"))]
            except (ValueError, TypeError):
                self.segments = []

    def next_number(self) -> int:
        nums = [int(s.file.split("_")[1].split(".")[0]) for s in self.segments]
        return max(nums, default=-1) + 1

    def add_from_csv(
        self,
        csv_path: Path,
        run_wall0: float,
        known: set[str],
        clock: dict[str, float] | None = None,
    ) -> int:
        """Pick up pieces ffmpeg finished (its CSV: file, start, end in stream time)."""
        if not csv_path.exists():
            return 0
        with csv_path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        new: list[tuple[str, str, float, float]] = []
        for row in rows:
            if len(row) < 3 or row[0] in known:
                continue
            name = Path(row[0]).name
            if (self.dir / name).exists():
                new.append((row[0], name, float(row[1]), float(row[2])))
        if not new:
            return 0
        base = run_wall0
        if clock is not None:
            # stream time counts only what ffmpeg got: it starts after Twitch's connect ad
            # and skips the ads left out later, so it falls behind the clock. With `clock`
            # pieces are placed by when they were finished (now), set again whenever the
            # newest piece would land well in the past
            now, last = time.time(), max(b for *_, b in new)
            if "offset" not in clock or now - (clock["offset"] + last) > CLOCK_SLACK_S:
                clock["offset"] = now - last
            base = clock["offset"]
        with self.lock:
            for key, name, a, b in new:
                known.add(key)
                self.segments.append(Segment(name, base + a, base + b, run_wall0))
        self.save()
        return len(new)

    def prune(self, now: float | None = None) -> int:
        """Delete pieces older than the buffer."""
        cut = (now or time.time()) - self.keep_s
        with self.lock:
            old = [s for s in self.segments if s.t1 < cut]
            self.segments = [s for s in self.segments if s.t1 >= cut]
        for s in old:
            (self.dir / s.file).unlink(missing_ok=True)
        if old:
            self.save()
        with self.lock:  # pieces ffmpeg wrote but never listed (stopped mid-piece)
            listed = {s.file for s in self.segments}
        for p in self.dir.glob("seg_*.ts"):
            try:
                if p.name not in listed and p.stat().st_mtime < cut:
                    p.unlink()
            except OSError:
                pass
        return len(old)

    def save(self) -> None:
        with self.lock:
            data = [asdict(s) for s in self.segments]
        tmp = self.dir / (INDEX + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.dir / INDEX)

    @property
    def span(self) -> tuple[float, float] | None:
        with self.lock:
            if not self.segments:
                return None
            return self.segments[0].t0, self.segments[-1].t1

    def bytes(self) -> int:
        total = 0
        for p in self.dir.glob("seg_*.ts"):
            with contextlib.suppress(OSError):
                total += p.stat().st_size
        return total

    def cut(self, t0: float, t1: float, out: Path) -> tuple[float, float]:
        """Join the pieces covering [t0, t1] (wall clock) into one mp4, without
        re-encoding. Returns the times it really covers (the start snaps back to a
        keyframe). MPEG-TS pieces of one ffmpeg run join byte for byte (as HLS players
        do); a range across a reconnect keeps the run that covers most of it."""
        with self.lock:
            parts = [s for s in self.segments if s.t1 > t0 and s.t0 < t1]
        if not parts:
            raise ValueError("nothing recorded for that time")
        runs: dict[float, list[Segment]] = {}
        for s in parts:
            runs.setdefault(s.run, []).append(s)
        parts = max(runs.values(), key=lambda ps: sum(min(t1, p.t1) - max(t0, p.t0) for p in ps))
        end = min(t1, parts[-1].t1)
        joined = out.with_suffix(".ts")
        with joined.open("wb") as w:
            for s in parts:
                with (self.dir / s.file).open("rb") as r:
                    shutil.copyfileobj(r, w)
        try:
            # Without re-encoding the video must start on a keyframe: go back to the last
            # one before the wanted start (each piece starts on one, so it is in the first).
            want = max(t0, parts[0].t0) - parts[0].t0
            offset = max((k for k in _keyframes(self.dir / parts[0].file) if k <= want + 0.01),
                         default=0.0)  # fmt: skip
            start = parts[0].t0 + offset
            ffmpeg.run_ffmpeg(
                [
                    "-i",
                    str(joined),
                    # output-side: keep packets from the keyframe on (a .ts input seek
                    # would jump to the keyframe *after* it and lose the first seconds)
                    "-ss",
                    f"{max(offset - 0.001, 0):.3f}",
                    "-t",
                    f"{end - start:.3f}",
                    "-map",
                    "0:v:0?",
                    "-map",
                    "0:a:0?",
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(out),
                ],
                duration_s=end - start,
            )
        finally:
            joined.unlink(missing_ok=True)
        return start, end


def _keyframes(piece: Path) -> list[float]:
    """Video keyframe times in a piece, in seconds from its start."""
    r = subprocess.run(
        [ffmpeg._exe("ffprobe"), "-v", "error", "-select_streams", "v:0",
         "-show_entries", "packet=pts_time,flags:format=start_time", "-of", "json", str(piece)],
        capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    try:
        data = json.loads(r.stdout or "{}")
        t0 = float((data.get("format") or {}).get("start_time") or 0)
        return [
            float(p["pts_time"]) - t0
            for p in data.get("packets") or []
            if "K" in str(p.get("flags", "")) and p.get("pts_time") not in (None, "N/A")
        ]
    except (ValueError, TypeError):
        return []


@dataclass
class RecorderStatus:
    state: str = "starting"  # starting | recording | reconnecting | stopped | failed
    error: str | None = None
    title: str | None = None
    height: int | None = None
    restarts: int = 0


class Recorder:
    """Keeps ffmpeg recording while the stream is live; runs in its own thread."""

    def __init__(
        self,
        page_url: str,
        buffer: Buffer,
        *,
        resolve: Callable[[str], StreamInfo] = resolve_stream,
        min_free_bytes: int = 10 * 1024**3,
        on_change: Callable[[RecorderStatus], None] | None = None,
        poll_s: float = 2.0,
        stall_s: float = STALL_S,
    ) -> None:
        self.page_url = page_url
        self.stall_s = stall_s
        self.buffer = buffer
        self.resolve = resolve
        self.min_free_bytes = min_free_bytes
        self.on_change = on_change
        self.poll_s = poll_s
        self.status = RecorderStatus()
        self._stop = threading.Event()
        self._proc: subprocess.Popen[bytes] | None = None
        self.thread = threading.Thread(target=self._run, daemon=True, name="live-recorder")

    # ---------------------------------------------------------------- control
    def start(self) -> None:
        self.thread.start()

    def stop(self, wait: float = 10.0) -> None:
        self._stop.set()
        self._end_ffmpeg()
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=wait)

    @property
    def running(self) -> bool:
        return self.thread.is_alive()

    def _set(self, **kw: Any) -> None:
        for k, v in kw.items():
            setattr(self.status, k, v)
        if self.on_change:
            try:
                self.on_change(self.status)
            except Exception as e:  # never stop recording over a status write
                log.warning("live.status_failed", error=str(e)[:200])

    def _end_ffmpeg(self) -> None:
        p = self._proc
        if p and p.poll() is None:
            try:
                if p.stdin:  # "q" lets ffmpeg finish the current piece cleanly
                    p.stdin.write(b"q")
                    p.stdin.flush()
                p.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired, ValueError):
                p.kill()

    # ---------------------------------------------------------------- loop
    def _run(self) -> None:
        backoff = 5.0
        while not self._stop.is_set():
            if shutil.disk_usage(self.buffer.dir).free < self.min_free_bytes:
                self._set(state="failed", error="the disk is almost full: recording stopped")
                return
            try:
                info = self.resolve(self.page_url)
            except StreamOfflineError:
                self._set(state="stopped", error=None)
                return
            except Exception as e:
                self._set(state="reconnecting", error=f"cannot open the stream: {str(e)[:200]}")
                if self._stop.wait(backoff):
                    break
                backoff = min(backoff * 2, 60)
                continue
            self._set(state="recording", error=None, title=info.title, height=info.height)
            started = time.time()
            self._record(info)
            if self._stop.is_set():
                break
            # ffmpeg ended by itself: the network dropped or the URL expired; try again
            backoff = 5.0 if time.time() - started > 60 else min(backoff * 2, 60)
            self._set(state="reconnecting", restarts=self.status.restarts + 1)
            if self._stop.wait(2):
                break
        if self.status.state not in ("failed",):
            self._set(state="stopped")

    def _record(self, info: StreamInfo) -> None:
        with contextlib.ExitStack() as stack:
            urls = info.urls
            if is_twitch(self.page_url) and len(urls) == 1 and "://" in urls[0]:
                proxy = stack.enter_context(AdFreePlaylist(urls[0], info.headers))
                urls = [proxy.url]
                if not proxy.wait_for_stream(self._stop):
                    return  # still an ad, or no playlist: tried again like a drop
                self._record_urls(info, urls, upstream=lambda: proxy.filter.last_new)
            else:
                self._record_urls(info, urls)

    def _record_urls(
        self, info: StreamInfo, urls: list[str], upstream: Callable[[], float] | None = None
    ) -> None:
        """`upstream`: when the source last listed a new piece (ads included), so an ad
        break, which brings no piece to record, is not taken for a stall."""
        d = self.buffer.dir
        first = self.buffer.next_number()
        csv_path = d / f"list_{first:06d}.csv"
        hdr: list[str] = []
        if info.headers:
            hdr = ["-headers", "".join(f"{k}: {v}\r\n" for k, v in info.headers.items())]
        # no -reconnect_streamed: Twitch sends its playlists without a length, and with
        # it ffmpeg takes each playlist's normal end for a drop and re-reads it forever
        net = [
            *hdr, "-rw_timeout", "20000000", "-reconnect", "1", "-reconnect_delay_max", "10",
        ]  # fmt: skip
        # network options only for network addresses (tests read local files)
        inputs = [a for u in urls for a in (*(net if "://" in u else []), "-i", u)]
        audio_in = len(urls) - 1  # the last input has the audio
        args = [
            ffmpeg._exe("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostats",
            *inputs,
            "-map", "0:v:0?", "-map", f"{audio_in}:a:0?", "-c", "copy",
            "-f", "segment", "-segment_time", str(SEGMENT_S),
            "-segment_start_number", str(first),
            "-segment_list", str(csv_path), "-segment_list_type", "csv",
            str(d / "seg_%06d.ts"),
        ]  # fmt: skip
        wall0 = time.time()
        self._proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            cwd=d,
        )
        err: list[bytes] = []
        drain = threading.Thread(
            target=lambda: err.append(self._proc.stderr.read() if self._proc.stderr else b""),  # type: ignore[union-attr]
            daemon=True,
        )
        drain.start()
        known: set[str] = set()
        clock: dict[str, float] = {}
        progress = time.monotonic()
        # the first piece may wait for an ad Twitch plays on connect (often 30-60 s)
        limit = 2 * self.stall_s
        while self._proc.poll() is None and not self._stop.is_set():
            time.sleep(self.poll_s)
            now = time.monotonic()
            if self.buffer.add_from_csv(csv_path, wall0, known, clock):
                progress = now
                limit = self.stall_s
            elif now - progress > limit and (upstream is None or now - upstream() > limit):
                log.warning("live.ffmpeg_stalled", seconds=round(time.monotonic() - progress))
                break  # ended below; the loop reconnects
            self.buffer.prune()
            if shutil.disk_usage(d).free < self.min_free_bytes:
                self._set(state="failed", error="the disk is almost full: recording stopped")
                self._stop.set()
        self._end_ffmpeg()
        drain.join(timeout=5)
        self.buffer.add_from_csv(csv_path, wall0, known, clock)
        csv_path.unlink(missing_ok=True)
        if err and err[0].strip() and not self._stop.is_set():
            log.info("live.ffmpeg_ended", detail=err[0].decode(errors="replace")[-300:])
