"""YouTube: the user's own Google OAuth client, the channel connection and uploads.

- Client: the user creates an OAuth client ("Desktop app") in their Google Cloud
  project and pastes its ID and secret.
- Connect: the browser goes through Google's consent screen (PKCE). Google sends it
  back to `/integrations/youtube/callback`, and the refresh token is stored encrypted
  (`core/secrets`).
- Upload: the YouTube Data API resumable upload. A scheduled post is uploaded as
  private with `publishAt`, and YouTube publishes it at that time even when ClipForge
  is closed.

Every call goes through `client()`, so tests swap in an `httpx.MockTransport`.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets as pysecrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - an endpoint, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
SCOPES = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",  # the channel's name and counts
    ANALYTICS_SCOPE,  # watch time per video (Insights)
)
ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
CALLBACK_PATH = "/api/v1/integrations/youtube/callback"
CHUNK = 8 * 1024 * 1024  # a multiple of 256 KiB, as the resumable protocol asks
GAMING = "20"  # YouTube category id
MIN_PUBLISH_LEAD = timedelta(minutes=2)  # publishAt has to be in the future

TRANSPORT: httpx.BaseTransport | None = None  # tests: httpx.MockTransport


def client(timeout: float = 30) -> httpx.Client:
    return httpx.Client(transport=TRANSPORT, timeout=timeout, follow_redirects=False)


class YouTubeError(Exception):
    """A YouTube or Google error, in words the user can act on."""


def _google_error(r: httpx.Response) -> YouTubeError:
    try:
        body = r.json()
    except ValueError:
        body = {}
    err = body.get("error")
    reason = ""
    msg = ""
    if isinstance(err, dict):
        msg = str(err.get("message") or "")
        errs = err.get("errors") or []
        if errs and isinstance(errs[0], dict):
            reason = str(errs[0].get("reason") or "")
    elif isinstance(err, str):
        reason = err
        msg = str(body.get("error_description") or "")
    hints = {
        "quotaExceeded": "the YouTube API quota for today is used up (about 6 uploads a day); "
        "try again after midnight Pacific time",
        "uploadLimitExceeded": "this channel has hit YouTube's upload limit for now",
        "invalid_grant": "Google no longer accepts the connection; connect the channel again",
        "invalid_client": "Google doesn't know this client ID and secret; check them in Settings",
        "youtubeSignupRequired": "the Google account has no YouTube channel yet",
        "forbidden": "the account can't upload to this channel",
        "insufficientPermissions": "ClipForge may not read this yet; connect the channel again",
        "accessNotConfigured": "enable the API in your Google Cloud project (APIs & Services)",
    }
    text = hints.get(reason) or msg or f"YouTube answered {r.status_code}"
    return YouTubeError(text)


# ------------------------------------------------------------------ OAuth
@dataclass(frozen=True)
class Pending:
    verifier: str
    redirect_uri: str
    created: float


_pending: dict[str, Pending] = {}
_lock = threading.Lock()
PENDING_TTL_S = 600


def auth_url(client_id: str, redirect_uri: str) -> str:
    """The Google consent page; remembers the PKCE verifier under a fresh state."""
    state = pysecrets.token_urlsafe(24)
    verifier = pysecrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    now = time.time()
    with _lock:
        for k in [k for k, p in _pending.items() if now - p.created > PENDING_TTL_S]:
            _pending.pop(k, None)
        _pending[state] = Pending(verifier, redirect_uri, now)
    q = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",  # a refresh token, so uploads work later
        "prompt": "consent",  # always return one, also when reconnecting
        "include_granted_scopes": "true",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urlencode(q)}"


def take_pending(state: str) -> Pending:
    with _lock:
        p = _pending.pop(state, None)
    if p is None or time.time() - p.created > PENDING_TTL_S:
        raise YouTubeError("the sign-in link expired; press Connect again")
    return p


def exchange_code(client_id: str, client_secret: str, code: str, p: Pending) -> dict[str, Any]:
    with client() as c:
        r = c.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": p.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": p.verifier,
            },
        )
    if r.status_code != 200:
        raise _google_error(r)
    tok = r.json()
    if not tok.get("refresh_token"):
        raise YouTubeError(
            "Google sent no refresh token; remove ClipForge's access and connect again"
        )
    granted = set(str(tok.get("scope", "")).split())
    if SCOPES[0] not in granted:
        raise YouTubeError("allow ClipForge to upload videos on the Google consent page")
    return dict(tok)


def refresh(client_id: str, client_secret: str, refresh_token: str) -> dict[str, Any]:
    with client() as c:
        r = c.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
    if r.status_code != 200:
        raise _google_error(r)
    return dict(r.json())


def revoke(token: str) -> None:
    """Best effort: the user can also remove access at myaccount.google.com."""
    try:
        with client(10) as c:
            c.post(REVOKE_URL, params={"token": token})
    except httpx.HTTPError:
        pass


def my_channel(access_token: str) -> dict[str, str]:
    with client() as c:
        r = c.get(
            f"{API}/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if r.status_code != 200:
        raise _google_error(r)
    items = r.json().get("items") or []
    if not items:
        raise YouTubeError("the Google account has no YouTube channel yet")
    ch = items[0]
    sn = ch.get("snippet") or {}
    return {
        "id": str(ch.get("id")),
        "title": str(sn.get("title") or ""),
        "handle": str(sn.get("customUrl") or ""),
    }


# ------------------------------------------------------------------ upload
def _clean(text: str, limit: int) -> str:
    # YouTube refuses < and > in titles and descriptions
    return text.replace("<", "").replace(">", "").strip()[:limit]


def video_metadata(
    title: str, description: str, tags: list[str], publish_at: datetime | None, now: datetime
) -> dict[str, Any]:
    """The `snippet` and `status` YouTube gets. A time far enough ahead goes out as
    private with `publishAt` (YouTube makes it public then); otherwise public now."""
    clean_tags: list[str] = []
    total = 0
    for t in tags:
        t = t.lstrip("#").strip().replace("<", "").replace(">", "")
        if not t or t.lower() in (x.lower() for x in clean_tags):
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if clean_tags else 0)
        if total + cost > 480:  # YouTube allows 500 characters of tags in all
            break
        clean_tags.append(t[:100])
        total += cost
    status: dict[str, Any] = {"selfDeclaredMadeForKids": False}
    if publish_at is not None and publish_at > now + MIN_PUBLISH_LEAD:
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    else:
        status["privacyStatus"] = "public"
    return {
        "snippet": {
            "title": _clean(title, 100) or "Short",
            "description": _clean(description, 4900),
            "tags": clean_tags,
            "categoryId": GAMING,
        },
        "status": status,
    }


def upload(
    access_token: str,
    video: Path,
    metadata: dict[str, Any],
    progress: Callable[[float], None] = lambda f: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Resumable upload; returns YouTube's video resource (`id`, `status`, …)."""
    size = video.stat().st_size
    auth = {"Authorization": f"Bearer {access_token}"}
    with client(timeout=120) as c:
        r = c.post(
            UPLOAD_URL,
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                **auth,
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/mp4",
            },
            json=metadata,
        )
        if r.status_code != 200 or not r.headers.get("location"):
            raise _google_error(r)
        session = r.headers["location"]
        sent = 0
        with video.open("rb") as f:
            while True:
                if cancelled():
                    raise InterruptedError("upload cancelled")
                chunk = f.read(CHUNK)
                end = sent + len(chunk) - 1
                r = c.put(
                    session,
                    headers={
                        **auth,
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {sent}-{end}/{size}",
                    },
                    content=chunk,
                )
                if r.status_code in (200, 201):
                    progress(1.0)
                    return dict(r.json())
                if r.status_code != 308:
                    raise _google_error(r)
                # 308: YouTube says how much it has; carry on from there
                rng = r.headers.get("range", "")
                got = int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else 0
                if got != end + 1:
                    f.seek(got)
                sent = got
                progress(sent / size)
                if not chunk:
                    raise YouTubeError("YouTube did not accept the whole video")


def watch_url(video_id: str) -> str:
    return f"https://youtube.com/shorts/{video_id}"


def expires_at(token: dict[str, Any]) -> str:
    secs = int(token.get("expires_in") or 3600)
    return (datetime.now(UTC) + timedelta(seconds=secs - 60)).isoformat()


# ------------------------------------------------------------------ stats (Phase 9d)
_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def video_id(url: str) -> str | None:
    """The video ID in a YouTube link (shorts/, watch?v=, youtu.be/), or None."""
    url = url.strip()
    if _ID.match(url):
        return url
    m = re.search(
        r"(?:youtube\.com/(?:shorts/|watch\?(?:.*&)?v=|live/|embed/)|youtu\.be/)"
        r"([A-Za-z0-9_-]{11})",
        url,
    )
    return m.group(1) if m else None


def _int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def video_stats(access_token: str, ids: list[str]) -> dict[str, dict[str, Any]]:
    """Public counts per video (50 IDs per request). Missing IDs were deleted or private."""
    out: dict[str, dict[str, Any]] = {}
    with client() as c:
        for i in range(0, len(ids), 50):
            r = c.get(
                f"{API}/videos",
                params={"part": "statistics,snippet", "id": ",".join(ids[i : i + 50])},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if r.status_code != 200:
                raise _google_error(r)
            for it in r.json().get("items") or []:
                st = it.get("statistics") or {}
                out[str(it.get("id"))] = {
                    "views": _int(st.get("viewCount")),
                    "likes": _int(st.get("likeCount")),
                    "comments": _int(st.get("commentCount")),
                    "published_at": (it.get("snippet") or {}).get("publishedAt"),
                }
    return out


def channel_stats(access_token: str) -> dict[str, int | None]:
    with client() as c:
        r = c.get(
            f"{API}/channels",
            params={"part": "statistics", "mine": "true"},
            headers={"Authorization": f"Bearer {access_token}"},
        )
    if r.status_code != 200:
        raise _google_error(r)
    items = r.json().get("items") or []
    st = (items[0].get("statistics") if items else None) or {}
    return {
        "subscribers": _int(st.get("subscriberCount")),
        "views": _int(st.get("viewCount")),
        "videos": _int(st.get("videoCount")),
    }


ANALYTICS_METRICS = (
    "views",
    "averageViewDuration",
    "averageViewPercentage",
    "shares",
    "subscribersGained",
)


def video_analytics(
    access_token: str, ids: list[str], start: str, end: str
) -> dict[str, dict[str, float | None]]:
    """Watch time per video from YouTube Analytics (it lags a day or two)."""
    out: dict[str, dict[str, float | None]] = {}
    with client() as c:
        for i in range(0, len(ids), 200):
            r = c.get(
                ANALYTICS_URL,
                params={
                    "ids": "channel==MINE",
                    "startDate": start,
                    "endDate": end,
                    "metrics": ",".join(ANALYTICS_METRICS),
                    "dimensions": "video",
                    "filters": "video==" + ",".join(ids[i : i + 200]),
                },
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if r.status_code != 200:
                raise _google_error(r)
            body = r.json()
            names = [str(h.get("name")) for h in body.get("columnHeaders") or []]
            for row in body.get("rows") or []:
                rec = dict(zip(names, row, strict=False))
                out[str(rec.get("video"))] = {
                    "avg_view_s": rec.get("averageViewDuration"),
                    "avg_view_pct": rec.get("averageViewPercentage"),
                    "shares": rec.get("shares"),
                    "subscribers": rec.get("subscribersGained"),
                }
    return out
