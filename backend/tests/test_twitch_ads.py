"""Twitch ads are left out of the recording (found in the 7i soak test)."""

from __future__ import annotations

import httpx

from clipforge.pipeline.live.twitch_ads import AdFilter, AdFreePlaylist, is_twitch

HEAD = "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:5\n"


def playlist(seq: int, pieces: list[tuple[str, str]]) -> str:
    """pieces: (title, name); a title other than 'live' is an ad."""
    lines = [HEAD + f"#EXT-X-MEDIA-SEQUENCE:{seq}"]
    lines.append('#EXT-X-DATERANGE:ID="stitched-ad-1",CLASS="twitch-stitched-ad",DURATION=30')
    prev_ad = None
    for title, name in pieces:
        ad = title != "live"
        if prev_ad is not None and ad != prev_ad:
            lines.append("#EXT-X-DISCONTINUITY")
        prev_ad = ad
        lines += ["#EXT-X-PROGRAM-DATE-TIME:2026-11-30T08:12:41.235Z", f"#EXTINF:2.000,{title}"]
        lines.append(f"https://cdn.example/{name}.ts")
    return "\n".join(lines) + "\n"


def uris(text: str) -> list[str]:
    return [ln.rsplit("/", 1)[1] for ln in text.splitlines() if ln.startswith("https://")]


def seq_of(text: str) -> int:
    return next(int(ln.split(":")[1]) for ln in text.splitlines() if "MEDIA-SEQUENCE" in ln)


AD = "Amazon|2474283100495.0"


def test_ads_are_dropped_and_numbers_stay_stable() -> None:
    f = AdFilter()
    # the connect-time ad: nothing to record yet
    out = f(playlist(0, [(AD, "ad1"), (AD, "ad2")]), "https://x/p.m3u8")
    assert uris(out) == [] and "DATERANGE" not in out and f.live_listed == 0
    # ad ends, the stream begins
    out = f(playlist(0, [(AD, "ad1"), (AD, "ad2"), ("live", "a"), ("live", "b")]), "https://x")
    assert uris(out) == ["a.ts", "b.ts"] and seq_of(out) == 0 and f.live_listed == 2
    # the window slides: the same pieces keep their numbers, new ones follow
    out = f(playlist(3, [("live", "b"), ("live", "c")]), "https://x")
    assert uris(out) == ["b.ts", "c.ts"] and seq_of(out) == 1
    # a mid-roll ad in the window, then the stream again
    out = f(playlist(4, [("live", "c"), (AD, "ad3"), ("live", "d")]), "https://x")
    assert uris(out) == ["c.ts", "d.ts"] and seq_of(out) == 2
    assert "Amazon" not in out and "DISCONTINUITY" not in out
    assert f.ads_skipped == 3


def test_relative_piece_addresses_are_made_absolute() -> None:
    text = HEAD + "#EXT-X-MEDIA-SEQUENCE:7\n#EXTINF:2.000,live\nseg/7.ts\n"
    out = AdFilter()(text, "https://cdn.example/v1/playlist/abc.m3u8")
    assert uris(out) == ["7.ts"] and "https://cdn.example/v1/playlist/seg/7.ts" in out


def test_server_serves_the_filtered_playlist() -> None:
    upstream = playlist(0, [(AD, "ad1"), ("live", "a")])
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers.get("user-agent", ""))
        return httpx.Response(200, text=upstream)

    with AdFreePlaylist(
        "https://usher.example/live.m3u8",
        {"User-Agent": "Test UA"},
        transport=httpx.MockTransport(handler),
    ) as p:
        r = httpx.get(p.url, timeout=5)
    assert r.status_code == 200 and uris(r.text) == ["a.ts"]
    assert seen == ["Test UA"]


def test_upstream_errors_become_502() -> None:
    with AdFreePlaylist(
        "https://usher.example/live.m3u8",
        transport=httpx.MockTransport(lambda req: httpx.Response(404)),
    ) as p:
        assert httpx.get(p.url, timeout=5).status_code == 502


def test_only_twitch_pages_use_it() -> None:
    assert is_twitch("https://www.twitch.tv/kaicenat")
    assert not is_twitch("https://www.youtube.com/@LofiGirl/live")


def test_playlist_reloads_stay_out_of_the_log() -> None:
    import logging

    from clipforge.pipeline.live.twitch_ads import _QuietPlaylistReloads

    def rec(url: str) -> logging.LogRecord:
        return logging.LogRecord("httpx", logging.INFO, "", 0, "%s %s", ("GET", url), None)

    f = _QuietPlaylistReloads()
    assert not f.filter(rec("https://use21.playlist.ttvnw.net/v1/playlist/abc.m3u8"))
    assert f.filter(rec("http://127.0.0.1:11434/api/chat"))


def test_ads_count_as_the_stream_moving() -> None:
    import time

    f = AdFilter()
    f(playlist(0, [("live", "a")]), "https://x")
    before = f.last_new
    time.sleep(0.01)
    f(playlist(0, [("live", "a")]), "https://x")  # nothing new
    assert f.last_new == before
    time.sleep(0.05)  # Windows' clock moves in ~16 ms steps
    f(playlist(1, [("live", "a"), (AD, "ad1")]), "https://x")  # an ad break starts
    assert f.last_new > before


def test_waits_for_the_connect_ad_to_end() -> None:
    """ffmpeg is started only once the stream itself is listed: given an empty playlist
    it gives up, and a new connection brings a new ad (7i soak: 15 min lost)."""
    import threading

    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        pieces = [(AD, "ad1"), (AD, "ad2")] + ([("live", "a")] if calls >= 3 else [])
        return httpx.Response(200, text=playlist(0, pieces))

    stop = threading.Event()
    with AdFreePlaylist("https://u/live.m3u8", transport=httpx.MockTransport(handler)) as p:
        assert p.wait_for_stream(stop, timeout=5, every=0.01)
    assert calls == 3
    never = httpx.MockTransport(lambda req: httpx.Response(200, text=playlist(0, [(AD, "x")])))
    with AdFreePlaylist("https://u/live.m3u8", transport=never) as p:
        assert not p.wait_for_stream(stop, timeout=0.05, every=0.01)
        stop.set()
        assert not p.wait_for_stream(stop)
