"""Soak test for live recording (Phase 7i).

Records a real live stream through the running app for a while and samples, every
`--interval` seconds, what could leak: memory, handles and threads of the API and the
workers, the recorder's child programs (ffmpeg, yt-dlp), GPU memory, the session's
buffer on disk and free disk space. Optionally clips every `--clip-every` minutes so
the clip -> analysis -> Short path runs too.

    uv run python scripts/soak_live.py --url https://www.youtube.com/@LofiGirl/live \
        --minutes 60 --clip-every 10

Writes samples.csv and summary.json to data/soak/<time>/ and prints the verdict.
The app must already be running (default http://127.0.0.1:8800).
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

from clipforge.core.config import get_settings

ROLES = ("api", "worker", "ffmpeg", "render", "ytdlp", "other")
# ffmpeg: the recorder's (a child of the API); render: ffmpeg run by the workers


def role_of(p: psutil.Process) -> str:
    try:
        name = p.name().lower()
        cmd = " ".join(p.cmdline()).lower()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return "other"
    if "ffmpeg" in name:
        try:
            parent = " ".join(p.parent().cmdline()).lower() if p.parent() else ""
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            parent = ""
        return "ffmpeg" if "clipforge.cli api" in parent else "render"
    if "yt-dlp" in name or "yt_dlp" in cmd:
        return "ytdlp"
    if "clipforge.cli api" in cmd:
        return "api"
    if "clipforge.cli worker" in cmd:
        return "worker"
    return "other"


def listener(port: int) -> psutil.Process:
    for c in psutil.net_connections("tcp"):
        if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
            return psutil.Process(c.pid)
    sys.exit(f"nothing listens on port {port}: start the app first")


def app_root(port: int) -> psutil.Process:
    """The top process of `clipforge dev` (or the API itself when run alone)."""
    p = listener(port)
    while (par := p.parent()) is not None and "clipforge" in " ".join(par.cmdline()).lower():
        p = par
    return p


def app_data_dir(port: int) -> Path:
    """The app's data folder: a relative CF_DATA_DIR is relative to where the API runs
    (the process that listens; on Windows its venv launcher runs elsewhere)."""
    d = get_settings().data_dir.expanduser()
    if d.is_absolute():
        return d
    return (Path(listener(port).cwd()) / d).resolve()


def gpu_used_mib() -> float | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout  # fmt: skip
        return float(out.split()[0])
    except (subprocess.SubprocessError, ValueError, IndexError):
        return None


def dir_stats(path: Path) -> tuple[int, int]:
    n = size = 0
    if path.is_dir():
        for f in path.iterdir():
            if f.is_file():
                n += 1
                size += f.stat().st_size
    return n, size


def sample(root: psutil.Process, cpu_seen: dict[int, psutil.Process]) -> dict[str, Any]:
    row: dict[str, Any] = {}
    for r in ROLES:
        row.update({f"{r}_n": 0, f"{r}_rss_mb": 0.0, f"{r}_handles": 0, f"{r}_threads": 0,
                    f"{r}_cpu": 0.0})  # fmt: skip
    procs = [root, *root.children(recursive=True)]
    for p in procs:
        try:
            # psutil's cpu_percent needs the same Process object between calls
            q = cpu_seen.setdefault(p.pid, p)
            r = role_of(q)
            with q.oneshot():
                row[f"{r}_n"] += 1
                row[f"{r}_rss_mb"] += q.memory_info().rss / 2**20
                row[f"{r}_threads"] += q.num_threads()
                row[f"{r}_handles"] += q.num_handles() if sys.platform == "win32" else q.num_fds()
                row[f"{r}_cpu"] += q.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    alive = {p.pid for p in procs}
    for pid in list(cpu_seen):
        if pid not in alive:
            del cpu_seen[pid]
    for r in ROLES:
        row[f"{r}_rss_mb"] = round(row[f"{r}_rss_mb"], 1)
        row[f"{r}_cpu"] = round(row[f"{r}_cpu"], 1)
    return row


def slope_per_hour(ts: list[float], vs: list[float]) -> float:
    if len(ts) < 3:
        return 0.0
    mt, mv = statistics.fmean(ts), statistics.fmean(vs)
    den = sum((t - mt) ** 2 for t in ts)
    if den == 0:
        return 0.0
    return sum((t - mt) * (v - mv) for t, v in zip(ts, vs, strict=True)) / den * 3600


def summarize(rows: list[dict[str, Any]], settle_s: float) -> dict[str, Any]:
    """Compare the start (after the buffer filled) with the end, and fit a line."""
    late = [r for r in rows if r["t"] >= settle_s] or rows
    k = max(1, len(late) // 6)
    head, tail = late[:k], late[-k:]

    def med(rs: list[dict[str, Any]], key: str) -> float:
        vals = [float(r[key]) for r in rs if r.get(key) not in (None, "")]
        return round(statistics.median(vals), 1) if vals else 0.0

    out: dict[str, Any] = {}
    keys = [
        "api_rss_mb", "api_handles", "api_threads", "worker_rss_mb", "worker_handles",
        "ffmpeg_n", "ytdlp_n", "gpu_mib", "buffer_files", "buffer_mb", "disk_free_gb",
    ]  # fmt: skip
    for key in keys:
        pts = [(float(r["t"]), float(r[key])) for r in late if r.get(key) not in (None, "")]
        early = [v for t, v in pts if t <= pts[0][0] + (pts[-1][0] - pts[0][0]) / 3] if pts else []
        out[key] = {
            "start": med(head, key),
            "early_max": round(max(early, default=0.0), 1),
            "end": med(tail, key),
            "max": round(max((v for _, v in pts), default=0.0), 1),
            "per_hour": round(slope_per_hour([t for t, _ in pts], [v for _, v in pts]), 1),
        }
    return out


# what "flat" means over an hour (after the buffer has filled)
LIMITS = {
    "api_rss_mb": 60.0,  # MB per hour
    "api_handles": 150.0,
    "api_threads": 6.0,
    "worker_rss_mb": 150.0,
    "worker_handles": 300.0,
    "buffer_files": 4.0,
    "buffer_mb": 80.0,
}


def verdict(summary: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    problems = []
    for key, lim in LIMITS.items():
        s = summary[key]
        # a leak keeps climbing: the end is above anything seen in the first third
        grew = s["end"] - max(s["start"], s["early_max"])
        if s["per_hour"] > lim and grew > lim / 2:
            problems.append(f"{key} grows ~{s['per_hour']}/h ({s['start']} -> {s['end']})")
    if summary["ffmpeg_n"]["max"] > 2:
        problems.append(f"up to {summary['ffmpeg_n']['max']} ffmpeg at once (leftover programs?)")
    bad = [r for r in rows if r.get("status") not in ("recording", "waiting")]
    if bad:
        problems.append(f"session left 'recording' {len(bad)} time(s): {bad[0].get('status')}")
    gaps = [r for r in rows if r.get("buffer_age_s") not in (None, "") and r["buffer_age_s"] > 60]
    if gaps:
        problems.append(f"buffer fell behind (>60 s old) in {len(gaps)} sample(s)")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", required=True, help="a live stream or channel link")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--interval", type=float, default=30, help="seconds between samples")
    ap.add_argument("--clip-every", type=float, default=0, help="clip every N minutes (0: never)")
    ap.add_argument("--auto-shorts", action="store_true", help="make a Short of every spike")
    ap.add_argument("--template", default="auto")
    ap.add_argument("--api", default="http://127.0.0.1:8800")
    ap.add_argument("--keep", action="store_true", help="leave the session recording at the end")
    args = ap.parse_args()

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    port = int(args.api.rsplit(":", 1)[1].split("/")[0])
    root = app_root(port)
    data_dir = app_data_dir(port)
    out_dir = data_dir / "soak" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    # a fresh connection each time: the API closes idle ones after 5 s
    api = httpx.Client(
        base_url=f"{args.api}/api/v1", timeout=60, limits=httpx.Limits(max_keepalive_connections=0)
    )

    r = api.post(
        "/live", json={"url": args.url, "auto_shorts": args.auto_shorts, "template": args.template}
    )
    if r.status_code != 201:
        sys.exit(f"could not start: {r.status_code} {r.text}")
    ses = r.json()
    sid = ses["id"]
    buf_dir = data_dir / "live" / sid
    print(f"session {sid} on {ses['url']}; samples -> {out_dir}", flush=True)

    cpu_seen: dict[int, psutil.Process] = {}
    sample(root, cpu_seen)  # prime cpu_percent
    rows: list[dict[str, Any]] = []
    clips: list[str] = []
    t0 = time.monotonic()
    next_clip = args.clip_every * 60 if args.clip_every else None
    end = args.minutes * 60
    with (out_dir / "samples.csv").open("w", newline="", encoding="utf-8") as fh:
        writer: csv.DictWriter[str] | None = None
        try:
            while (t := time.monotonic() - t0) < end:
                cur = api.get(f"/live/{sid}").json()
                chat = cur.get("chat") or {}
                files, size = dir_stats(buf_dir)
                be = cur.get("buffer_end")
                age = (
                    round(datetime.now(UTC).timestamp() - datetime.fromisoformat(be).timestamp(), 1)
                    if be
                    else None
                )
                row = {
                    "t": round(t, 1),
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "status": cur["status"],
                    "state": cur.get("state"),
                    "buffered_s": round(cur.get("buffered_s") or 0, 1),
                    "buffer_age_s": age,
                    "buffer_files": files,
                    "buffer_mb": round(size / 2**20, 1),
                    "buffer_api_mb": round((cur.get("buffer_bytes") or 0) / 2**20, 1),
                    "chat_state": chat.get("state"),
                    "chat_msgs": chat.get("messages"),
                    "chat_rate": chat.get("rate"),
                    "spikes": cur.get("spikes"),
                    "gpu_mib": gpu_used_mib(),
                    "disk_free_gb": round(shutil.disk_usage(data_dir).free / 2**30, 2),
                    "clips": len(clips),
                    **sample(root, cpu_seen),
                }
                rows.append(row)
                if writer is None:
                    writer = csv.DictWriter(fh, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                fh.flush()
                print(
                    f"{row['time']} {row['status']:<9} buf {row['buffered_s']:>5}s "
                    f"{row['buffer_files']:>3} files {row['buffer_mb']:>6} MB | "
                    f"api {row['api_rss_mb']} MB {row['api_handles']} h {row['api_threads']} th | "
                    f"workers {row['worker_rss_mb']} MB | ffmpeg {row['ffmpeg_n']} | "
                    f"gpu {row['gpu_mib']} | chat {row['chat_state']} {row['chat_rate']}/min",
                    flush=True,
                )
                if next_clip is not None and t >= next_clip:
                    next_clip += args.clip_every * 60
                    c = api.post(f"/live/{sid}/clip", json={"before_s": 30})
                    if c.status_code == 201:
                        clips.append(c.json()["source_id"])
                        print(f"  clipped -> source {clips[-1]}", flush=True)
                    else:
                        print(f"  clip failed: {c.status_code} {c.text[:200]}", flush=True)
                time.sleep(max(0.0, args.interval - (time.monotonic() - t0 - t)))
        except KeyboardInterrupt:
            print("stopped early", flush=True)
        finally:
            if not args.keep:
                api.post(f"/live/{sid}/stop")

    # did the recorder's programs go away after the stop?
    time.sleep(10)
    after = sample(root, cpu_seen)
    settle = min(float(ses.get("buffer_s") or 900) + 120, end / 3)
    summary = summarize(rows, settle)
    problems = verdict(summary, rows)
    if not args.keep and (after["ffmpeg_n"] or after["ytdlp_n"]):
        problems.append(
            f"after stop: {after['ffmpeg_n']} ffmpeg and {after['ytdlp_n']} yt-dlp still running"
        )
    result = {
        "session_id": sid,
        "url": ses["url"],
        "minutes": round((rows[-1]["t"] if rows else 0) / 60, 1),
        "samples": len(rows),
        "settle_s": settle,
        "clips": clips,
        "summary": summary,
        "after_stop": {k: after[k] for k in ("api_rss_mb", "ffmpeg_n", "ytdlp_n")},
        "problems": problems,
        "ok": not problems,
    }
    (out_dir / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    print("PASS" if not problems else "FAIL:\n- " + "\n- ".join(problems))


if __name__ == "__main__":
    main()
