"""Creators' channels: parse a channel link, list its streams/videos, check if it is live.

All through yt-dlp (no API keys): YouTube channel tabs, Twitch past broadcasts, and
the live pages of YouTube, Twitch and Kick. Network calls are blocking; callers run
them in a thread.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlsplit

import yt_dlp

from clipforge.db.enums import Platform
from clipforge.pipeline.ingest.resolver import InvalidSourceError

YDLFactory = Callable[[dict[str, Any]], Any]
VideoKind = Literal["streams", "videos"]

_HANDLE = r"[A-Za-z0-9_.\-]{2,60}"
_PATTERNS: list[tuple[Platform, re.Pattern[str]]] = [
    (Platform.youtube, re.compile(rf"^(?:www\.|m\.)?youtube\.com/(@{_HANDLE})")),
    (Platform.youtube, re.compile(r"^(?:www\.|m\.)?youtube\.com/(channel/UC[A-Za-z0-9_\-]{20,})")),
    (Platform.youtube, re.compile(rf"^(?:www\.|m\.)?youtube\.com/((?:c|user)/{_HANDLE})")),
    (Platform.twitch, re.compile(rf"^(?:www\.|m\.)?twitch\.tv/({_HANDLE})/?(?:$|videos|about)")),
    (Platform.kick, re.compile(rf"^(?:www\.)?kick\.com/({_HANDLE})/?(?:$|videos|about)")),
]
_NOT_CHANNELS = {"videos", "directory", "search", "watch", "settings", "p", "shorts"}


@dataclass(frozen=True)
class Channel:
    platform: Platform
    handle: str  # "@IShowSpeed", "channel/UC...", "kaicenat"

    @property
    def url(self) -> str:
        if self.platform == Platform.youtube:
            return f"https://www.youtube.com/{self.handle}"
        if self.platform == Platform.twitch:
            return f"https://www.twitch.tv/{self.handle}"
        return f"https://kick.com/{self.handle}"

    @property
    def live_url(self) -> str:
        return self.url + "/live" if self.platform == Platform.youtube else self.url


def parse_channel(raw: str) -> Channel:
    """A channel link (or "@handle" for YouTube) -> platform and handle."""
    text = (raw or "").strip()
    if not text:
        raise InvalidSourceError("paste a channel link, e.g. https://www.youtube.com/@IShowSpeed")
    if re.fullmatch(rf"@{_HANDLE}", text):
        return Channel(Platform.youtube, text)
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    target = (parts.hostname or "").lower() + parts.path
    for platform, rx in _PATTERNS:
        if (m := rx.search(target)) and m.group(1).split("/")[-1].lower() not in _NOT_CHANNELS:
            handle = m.group(1)
            if platform != Platform.youtube:
                handle = handle.lower()
            return Channel(platform, handle)
    raise InvalidSourceError(
        "this is not a channel link: use e.g. https://www.youtube.com/@IShowSpeed, "
        "https://www.twitch.tv/kaicenat or https://kick.com/adinross"
    )


@dataclass
class ChannelVideo:
    url: str
    title: str
    duration_s: float | None
    views: int | None
    thumbnail: str | None
    live: bool = False  # live right now (YouTube marks it in the list)


@dataclass
class ChannelMeta:
    name: str | None
    avatar_url: str | None
    followers: int | None


@dataclass
class LiveInfo:
    live: bool
    url: str | None = None
    title: str | None = None
    viewers: int | None = None
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class _Quiet:
    """yt-dlp prints "ERROR: ... not currently live" even when quiet; offline is a
    normal answer here, so its messages are dropped (the exception still says it)."""

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def _opts(**extra: Any) -> dict[str, Any]:
    from clipforge.pipeline.ingest.downloader import _deno_path

    o: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "skip_download": True,
        "socket_timeout": 20,
        "extractor_retries": 1,
        "consoletitle": False,
        "logger": _Quiet(),
    }
    if deno := _deno_path():
        o["js_runtimes"] = {"deno": {"path": deno}}
    o.update(extra)
    return o


def _default_factory(opts: dict[str, Any]) -> Any:
    return yt_dlp.YoutubeDL(opts)


def _best_thumb(thumbs: list[dict[str, Any]] | None) -> str | None:
    if not thumbs:
        return None
    good = [t for t in thumbs if t.get("url")]
    return str(good[-1]["url"]) if good else None


def list_videos(
    ch: Channel, kind: VideoKind = "streams", limit: int = 20, factory: YDLFactory | None = None
) -> list[ChannelVideo]:
    """The newest streams (past broadcasts) or videos of a channel."""
    if ch.platform == Platform.youtube:
        url = f"{ch.url}/{'streams' if kind == 'streams' else 'videos'}"
    elif ch.platform == Platform.twitch:
        flt = "archives" if kind == "streams" else "all"
        url = f"{ch.url}/videos?filter={flt}&sort=time"
    else:
        return []  # yt-dlp cannot list Kick channels; paste a Kick VOD link on Sources
    make = factory or _default_factory
    with make(_opts(extract_flat="in_playlist", playlistend=limit)) as ydl:
        info = ydl.sanitize_info(ydl.extract_info(url, download=False)) or {}
    out = []
    for e in info.get("entries") or []:
        if not e or not e.get("url"):
            continue
        dur = e.get("duration")
        out.append(
            ChannelVideo(
                url=str(e["url"]),
                title=str(e.get("title") or e["url"]),
                duration_s=float(dur) if dur else None,
                views=int(e["view_count"]) if e.get("view_count") is not None else None,
                thumbnail=_best_thumb(e.get("thumbnails")),
                live=e.get("live_status") == "is_live",
            )
        )
    return out[:limit]


def channel_meta(ch: Channel, factory: YDLFactory | None = None) -> ChannelMeta:
    """Name and picture of a channel (best effort: YouTube has both, Twitch a name)."""
    if ch.platform == Platform.kick:
        return ChannelMeta(ch.handle, None, None)
    make = factory or _default_factory
    url = f"{ch.url}/streams" if ch.platform == Platform.youtube else f"{ch.url}/videos"
    with make(_opts(extract_flat="in_playlist", playlistend=1)) as ydl:
        info = ydl.sanitize_info(ydl.extract_info(url, download=False)) or {}
    name = info.get("channel") or info.get("uploader")
    if not name and ch.platform == Platform.twitch:
        name = ch.handle
    thumbs = [t for t in info.get("thumbnails") or [] if t.get("url")]
    # YouTube: a square picture is the avatar (the wide ones are the banner)
    square = [t for t in thumbs if t.get("width") and t.get("width") == t.get("height")]
    named = [t for t in thumbs if t.get("id") == "avatar_uncropped"]
    avatar = (square or named or [{}])[-1].get("url")
    followers = info.get("channel_follower_count")
    return ChannelMeta(name, avatar, int(followers) if followers else None)


_OFFLINE = re.compile(r"not currently live|is offline|does not exist|no live|not live", re.I)


def live_status(ch: Channel, factory: YDLFactory | None = None) -> LiveInfo:
    """Is the channel live right now? Offline is a normal answer, not an error."""
    make = factory or _default_factory
    try:
        with make(_opts(format="b/bv*+ba/best", ignore_no_formats_error=True)) as ydl:
            info = ydl.sanitize_info(ydl.extract_info(ch.live_url, download=False)) or {}
    except yt_dlp.utils.DownloadError as e:
        msg = str(e)
        if _OFFLINE.search(msg):
            return LiveInfo(False)
        return LiveInfo(False, error=msg.replace("ERROR: ", "")[:200])
    live = bool(info.get("is_live")) or info.get("live_status") == "is_live"
    if not live:
        return LiveInfo(False)
    viewers = info.get("concurrent_view_count")
    return LiveInfo(
        True,
        url=info.get("webpage_url") or ch.live_url,
        title=info.get("title") or info.get("description"),
        viewers=int(viewers) if viewers else None,
    )
