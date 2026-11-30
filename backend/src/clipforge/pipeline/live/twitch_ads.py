"""Record Twitch without its ads.

Twitch stitches ads into the live playlist itself: a 30 s ad each time a viewer (the
recorder) connects, and sometimes more later. Ad pieces are listed like the stream's
own but titled after the advertiser (`#EXTINF:2.000,Amazon|…`), while the stream's are
titled `live`. Recorded as they come, ads end up in the buffer and in clips, and their
different encoding can break the video of a clip that spans one.

`AdFreePlaylist` is a small local HTTP server that ffmpeg reads instead of Twitch: on
each reload it fetches Twitch's playlist and serves it with only the `live` pieces,
numbered by itself (ffmpeg finds new pieces by number, so the numbers must stay the
same across reloads while ads come and go).
"""

from __future__ import annotations

import http.server
import logging
import threading
import time
from collections import OrderedDict
from typing import Any
from urllib.parse import urljoin

import httpx

from clipforge.core.logging import get_logger

log = get_logger(__name__)

KEEP_URIS = 500  # numbers remembered (a playlist lists ~15 pieces)
CONNECT_AD_WAIT_S = 180.0  # the longest wait for the connect ad to end
LIVE = "live"


class _QuietPlaylistReloads(logging.Filter):
    """httpx logs every request; the playlist is reloaded every 2 s, with a token in
    its address. Keep those out of the log."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "ttvnw.net" not in str(record.args)


logging.getLogger("httpx").addFilter(_QuietPlaylistReloads())


def is_twitch(page_url: str) -> bool:
    return "twitch.tv/" in page_url.lower()


class AdFilter:
    """Turns successive Twitch playlists into ad-free playlists with stable numbers."""

    def __init__(self) -> None:
        self._seq: OrderedDict[str, int] = OrderedDict()
        self._next = 0
        self.ads_skipped = 0
        self._ads_seen: set[str] = set()
        self.last_new = time.monotonic()  # when a new piece (ad or not) was last listed
        self.live_listed = 0  # stream pieces in the last playlist

    def _number(self, uri: str) -> int:
        n = self._seq.get(uri)
        if n is None:
            self.last_new = time.monotonic()
            n = self._seq[uri] = self._next
            self._next += 1
            while len(self._seq) > KEEP_URIS:
                self._seq.popitem(last=False)
        return n

    def __call__(self, text: str, base_url: str) -> str:
        head: list[str] = []
        pieces: list[tuple[list[str], str, bool]] = []  # (tags, uri, is_ad)
        tags: list[str] = []
        started = False
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                if line.startswith(("#EXT-X-MEDIA-SEQUENCE", "#EXT-X-DISCONTINUITY-SEQUENCE")):
                    continue
                if line.startswith("#EXT-X-DATERANGE"):
                    continue  # ad markers and Twitch's own notes; ffmpeg needs none
                if line.startswith(("#EXTINF", "#EXT-X-PROGRAM-DATE-TIME", "#EXT-X-DISCONTINUITY")):
                    started = True
                    tags.append(line)
                elif not started:
                    head.append(line)
                else:
                    tags.append(line)
                continue
            uri = urljoin(base_url, line)
            title = next(
                (t.split(",", 1)[1] for t in tags if t.startswith("#EXTINF") and "," in t), ""
            )
            pieces.append((tags, uri, title.strip() not in ("", LIVE)))
            tags = []
        out = [*head]
        kept: list[str] = []
        first: int | None = None
        for piece_tags, uri, ad in pieces:
            if ad:
                if uri not in self._ads_seen:
                    self._ads_seen.add(uri)
                    self.ads_skipped += 1
                    self.last_new = time.monotonic()
                continue
            n = self._number(uri)
            if first is None:
                first = n
            kept += [t for t in piece_tags if not t.startswith("#EXT-X-DISCONTINUITY")]
            kept.append(uri)
        self.live_listed = sum(1 for k in kept if not k.startswith("#"))
        if len(self._ads_seen) > KEEP_URIS:
            self._ads_seen.clear()
        out.append(f"#EXT-X-MEDIA-SEQUENCE:{first if first is not None else self._next}")
        return "\n".join([*out, *kept, ""])


class AdFreePlaylist:
    """Serves `upstream` (a Twitch live playlist) without ads at `self.url`."""

    def __init__(
        self,
        upstream: str,
        headers: dict[str, str] | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.upstream = upstream
        self.filter = AdFilter()
        self._client = httpx.Client(
            headers=headers or {}, timeout=10, follow_redirects=True, transport=transport
        )
        self._lock = threading.Lock()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                try:
                    body = outer.playlist().encode()
                    code = 200
                except (httpx.HTTPError, OSError) as e:
                    body, code = str(e)[:200].encode(), 502
                self.send_response(code)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True, name="twitch-adfree"
        )
        port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{port}/live.m3u8"

    def playlist(self) -> str:
        r = self._client.get(self.upstream)
        r.raise_for_status()
        with self._lock:
            return self.filter(r.text, str(r.url))

    def wait_for_stream(
        self, stop: threading.Event, timeout: float = CONNECT_AD_WAIT_S, every: float = 2.0
    ) -> bool:
        """Reload until the stream itself is listed. Twitch shows an ad on each connect:
        given a playlist with nothing in it yet, ffmpeg gives up, and starting it again
        means a new connection and a new ad (found in the 7i soak test: 15 min lost)."""
        end = time.monotonic() + timeout
        while not stop.is_set():
            try:
                self.playlist()
                if self.filter.live_listed:
                    return True
            except (httpx.HTTPError, OSError) as e:
                log.debug("live.twitch_playlist_error", error=str(e)[:200])
            if time.monotonic() >= end:
                return False
            stop.wait(every)
        return False

    def __enter__(self) -> AdFreePlaylist:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._client.close()
        if self.filter.ads_skipped:
            log.info("live.twitch_ads_skipped", pieces=self.filter.ads_skipped)
