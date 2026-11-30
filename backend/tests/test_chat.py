"""Live chat: the spike detector, the Twitch and YouTube readers (against local fakes),
and the watcher that ties them together."""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from clipforge.pipeline.live import chat
from clipforge.pipeline.live.chat import (
    ChatMessage,
    ChatWatcher,
    SpikeDetector,
    norm_line,
    parse_youtube_line,
    read_twitch,
    read_youtube,
    twitch_channel,
)


def _feed(d: SpikeDetector, t0: float, t1: float, per_s: float, text: str = "hi") -> list:
    """Messages at `per_s` a second from t0 to t1, ticking every second; the spikes."""
    spikes = []
    t = t0
    step = 1 / per_s if per_s else 1.0
    next_tick = t0
    while t < t1:
        if per_s:
            d.add(ChatMessage(t, "u", text))
        if t >= next_tick:
            if sp := d.tick(t):
                spikes.append(sp)
            next_tick += 1
        t += step
    return spikes


def test_detector_finds_a_burst_once_per_cooldown() -> None:
    d = SpikeDetector(ratio=3, min_rate=15, cooldown_s=60)
    t0 = 1_000_000.0
    assert _feed(d, t0, t0 + 300, 0.5) == []  # 30 a minute, steady: nothing
    assert d.baseline(t0 + 300) == pytest.approx(30, abs=12)
    spikes = _feed(d, t0 + 300, t0 + 330, 5, "LMAOOOOOO")  # 300 a minute
    assert len(spikes) == 1  # the cooldown keeps it to one
    sp = spikes[0]
    assert sp.rate >= 90 and sp.ratio >= 3
    assert sp.top_lines[0][0] == "lmaoo"
    # calm again, then a second burst after the cooldown
    assert _feed(d, t0 + 330, t0 + 420, 0.5) == []
    assert len(_feed(d, t0 + 420, t0 + 440, 5)) == 1


def test_detector_ignores_small_chats_and_warmup() -> None:
    d = SpikeDetector(ratio=3, min_rate=15)
    t0 = 2_000_000.0
    assert _feed(d, t0, t0 + 30, 3) == []  # loud from the start: still warming up
    d2 = SpikeDetector(ratio=3, min_rate=15)
    _feed(d2, t0, t0 + 300, 0)  # silent chat
    assert _feed(d2, t0 + 300, t0 + 330, 0.15) == []  # 9 a minute < min_rate
    hist = d2.history(t0 + 330)
    assert hist and all(r >= 0 for _, r, _ in hist) and hist[-1][1] > 0
    assert hist[0][2] is None and hist[-1][2] == 15  # warming up, then the minimum rules


def test_norm_line_and_channel() -> None:
    assert norm_line("  LMAOOOOO   ") == norm_line("lmaooo") == "lmaoo"
    assert twitch_channel("https://www.twitch.tv/KaiCenat") == "kaicenat"


YT_LINE = json.dumps(
    {
        "replayChatItemAction": {
            "actions": [
                {
                    "addChatItemAction": {
                        "item": {
                            "liveChatTextMessageRenderer": {
                                "message": {
                                    "runs": [
                                        {"text": "W speed "},
                                        {"emoji": {"emojiId": "x", "shortcuts": [":fire:"]}},
                                    ]
                                },
                                "authorName": {"simpleText": "@fan"},
                                "timestampUsec": "1764441600000000",
                            }
                        }
                    }
                }
            ]
        },
        "videoOffsetTimeMsec": "0",
        "isLive": True,
    }
)


def test_parse_youtube_line() -> None:
    m = parse_youtube_line(YT_LINE)
    assert m and m.text == "W speed :fire:" and m.user == "@fan" and m.t == 1764441600.0
    assert parse_youtube_line('{"replayChatItemAction": {"actions": [{}]}}') is None
    assert parse_youtube_line("not json") is None


# ------------------------------------------------------------------ Twitch (fake IRC)
def _fake_irc() -> tuple[tuple[str, int], list[bytes], threading.Thread]:
    srv = socket.create_server(("127.0.0.1", 0))
    got: list[bytes] = []

    def serve() -> None:
        conn, _ = srv.accept()
        with conn:
            conn.settimeout(5)
            got.append(conn.recv(1024))
            conn.sendall(
                b":tmi.twitch.tv 001 justinfan :Welcome\r\n"
                b"PING :tmi.twitch.tv\r\n"
                b"@color=#F00 :alice!alice@alice.tmi.twitch.tv PRIVMSG #kai :W stream\r\n"
                b":bob!bob@bob.tmi.twitch.tv PRIVMSG #kai :LMAO"
            )
            time.sleep(0.2)
            conn.sendall(b"OOO\r\n")
            got.append(conn.recv(1024))
            time.sleep(0.5)
        srv.close()

    th = threading.Thread(target=serve, daemon=True)
    th.start()
    return srv.getsockname(), got, th


def test_read_twitch_from_irc() -> None:
    addr, got, th = _fake_irc()
    stop = threading.Event()
    msgs = []
    with pytest.raises(ConnectionError):
        for m in read_twitch("https://twitch.tv/Kai", stop, None, host=addr):
            if m:
                msgs.append(m)
    th.join(5)
    assert [(m.user, m.text) for m in msgs] == [("alice", "W stream"), ("bob", "LMAOOOO")]
    assert b"JOIN #kai" in got[0] and got[1].startswith(b"PONG :tmi.twitch.tv")


# ------------------------------------------------------------------ YouTube (fake yt-dlp)
def test_read_youtube_follows_the_chat_file(tmp_path: Path) -> None:
    script = tmp_path / "fake_ytdlp.py"
    script.write_text(
        "import sys, time\n"
        "out = sys.argv[1] + '/chat.live_chat.json'\n"
        "line = sys.argv[2]\n"
        "with open(out, 'w', encoding='utf-8') as f:\n"
        "    for _ in range(3):\n"
        "        f.write(line + '\\n'); f.flush(); time.sleep(0.2)\n"
        "    f.write(line[:20])\n"  # half a line: not read until complete
    )
    folder = tmp_path / "ses"
    stop = threading.Event()
    msgs = []
    with pytest.raises(ConnectionError):
        for m in read_youtube(
            "https://youtube.com/@x/live",
            stop,
            folder,
            command=lambda u, f: [sys.executable, str(script), str(f), YT_LINE],
        ):
            if m:
                msgs.append(m)
    assert len(msgs) == 3 and msgs[0].text == "W speed :fire:"


# ------------------------------------------------------------------ watcher
def test_watcher_reports_spikes_and_reconnects(tmp_path: Path) -> None:
    now = [5_000_000.0]
    runs = []

    def reader(url: str, stop: threading.Event, folder: Path) -> Iterator[ChatMessage | None]:
        runs.append(url)
        if len(runs) == 1:
            raise ConnectionError("dropped")
        for _ in range(400):  # 2 a second for 200 s, then a burst
            now[0] += 0.5
            yield ChatMessage(now[0], "u", "hi")
        for _ in range(300):
            now[0] += 0.05
            yield ChatMessage(now[0], "u", "OMG")
        while not stop.is_set():
            yield None
            stop.wait(0.05)

    spikes = []
    w = ChatWatcher(
        "twitch",
        "https://twitch.tv/x",
        tmp_path,
        SpikeDetector(ratio=3, min_rate=15),
        on_spike=spikes.append,
        reader=reader,
        retry_s=0.1,
        clock=lambda: now[0],
    )
    w.start()
    end = time.time() + 10
    while (not spikes or w.status.messages < 700) and time.time() < end:
        time.sleep(0.05)
    st, hist = w.snapshot()
    w.stop()
    assert len(runs) == 2 and len(spikes) == 1 and spikes[0].top_lines[0][0] == "omg"
    assert st.state == "reading" and st.messages == 700 and hist
    assert w.status.state == "stopped"


def test_kick_chat_is_unavailable(tmp_path: Path) -> None:
    w = ChatWatcher("kick", "https://kick.com/x", tmp_path, SpikeDetector())
    w.start()
    assert w.status.state == "unavailable" and not w.thread.is_alive()
    assert chat.reader_for("twitch") is read_twitch


def test_read_youtube_stops_the_whole_process_tree(tmp_path: Path) -> None:
    """A launcher that runs the real reader as a child (like a venv's python.exe on
    Windows): stopping must end both."""
    import psutil

    script = tmp_path / "launcher.py"
    script.write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "time.sleep(60)\n"
    )
    stop = threading.Event()
    gen = read_youtube(
        "https://youtube.com/@x/live",
        stop,
        tmp_path / "ses",
        command=lambda u, f: [sys.executable, str(script)],
    )
    assert next(gen) is None
    me = psutil.Process()
    deadline = time.time() + 10
    while time.time() < deadline:
        launched = [
            p for p in me.children(recursive=True) if "launcher.py" in " ".join(p.cmdline())
        ]
        if launched and launched[0].children():
            break
        time.sleep(0.1)
    tree = [launched[0], *launched[0].children(recursive=True)]
    assert len(tree) >= 2
    gen.close()
    psutil.wait_procs(tree, timeout=5)
    assert not any(p.is_running() and p.status() != psutil.STATUS_ZOMBIE for p in tree)
