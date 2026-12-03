"""Integrations (Phase 9b): one YouTube connection per install.

The row's `config` holds what may be shown (client ID, channel, last error). Its
`secret_enc` holds, encrypted: the client secret, the refresh token and the current
access token.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cutify.core import secrets
from cutify.db.base import utcnow
from cutify.db.enums import IntegrationStatus
from cutify.db.models import Integration
from cutify.services import youtube as yt

YOUTUBE = "youtube"


class IntegrationError(Exception):
    """Not set up, or a Google error worth showing as it is."""


def youtube_row(db: Session) -> Integration | None:
    return db.scalar(select(Integration).where(Integration.provider == YOUTUBE))


def view(row: Integration | None) -> dict[str, Any]:
    cfg = dict(row.config or {}) if row else {}
    try:
        sec = secrets.unseal(row.secret_enc) if row else {}
    except secrets.SecretError:
        sec = {}
    return {
        "provider": YOUTUBE,
        "client_id": cfg.get("client_id"),
        "has_client_secret": bool(sec.get("client_secret")),
        "connected": bool(sec.get("refresh_token")),
        # connected before Insights asked for watch time: connect again to allow it
        "analytics": yt.ANALYTICS_SCOPE in (cfg.get("scopes") or []),
        "channel": cfg.get("channel"),
        "status": (row.status if row else IntegrationStatus.unknown).value,
        "error": cfg.get("error"),
        "last_tested_at": row.last_tested_at if row else None,
    }


def _save(row: Integration, sec: dict[str, Any], **cfg: Any) -> None:
    row.secret_enc = secrets.seal(sec)
    row.config = {**(row.config or {}), **cfg}


def set_client(db: Session, client_id: str, client_secret: str | None) -> Integration:
    client_id = client_id.strip()
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise IntegrationError("the client ID ends with .apps.googleusercontent.com")
    row = youtube_row(db)
    if row is None:
        row = Integration(provider=YOUTUBE, label="YouTube", config={})
        db.add(row)
    try:
        sec = secrets.unseal(row.secret_enc)
    except secrets.SecretError:
        sec = {}
    same = (row.config or {}).get("client_id") == client_id
    if client_secret and client_secret.strip():
        sec["client_secret"] = client_secret.strip()
    elif not same or not sec.get("client_secret"):
        raise IntegrationError("paste the client secret too")
    if not same:  # tokens belong to the old client
        for k in ("refresh_token", "access_token", "expires_at"):
            sec.pop(k, None)
        row.status = IntegrationStatus.unknown
        _save(row, sec, client_id=client_id, channel=None, error=None)
    else:
        _save(row, sec, client_id=client_id)
    db.flush()
    return row


def _client(row: Integration | None) -> tuple[Integration, str, dict[str, Any]]:
    if row is None or not (row.config or {}).get("client_id"):
        raise IntegrationError("add your Google OAuth client in Settings first")
    try:
        sec = secrets.unseal(row.secret_enc)
    except secrets.SecretError as e:
        raise IntegrationError(str(e)) from e
    if not sec.get("client_secret"):
        raise IntegrationError("add your Google OAuth client in Settings first")
    return row, str(row.config["client_id"]), sec


def start_connect(db: Session, base_url: str) -> str:
    _, client_id, _ = _client(youtube_row(db))
    return yt.auth_url(client_id, base_url.rstrip("/") + yt.CALLBACK_PATH)


def finish_connect(db: Session, state: str, code: str) -> Integration:
    row, client_id, sec = _client(youtube_row(db))
    pending = yt.take_pending(state)
    tok = yt.exchange_code(client_id, sec["client_secret"], code, pending)
    channel = yt.my_channel(tok["access_token"])
    # The old refresh token is not revoked here: Google revokes the whole grant for this
    # client and account, so revoking it would kill the token we just received too.
    sec.update(
        refresh_token=tok["refresh_token"],
        access_token=tok["access_token"],
        expires_at=yt.expires_at(tok),
    )
    row.status = IntegrationStatus.ok
    row.label = channel["title"] or "YouTube"
    row.last_tested_at = utcnow()
    scopes = sorted(set(str(tok.get("scope", "")).split()))
    _save(row, sec, channel=channel, error=None, scopes=scopes)
    return row


def access_token(db: Session, *, fresh: bool = False) -> tuple[Integration, str]:
    """A valid access token for the connected channel (refreshed when needed, or
    always with `fresh`, e.g. when Google turned the stored one down)."""
    row, client_id, sec = _client(youtube_row(db))
    if not sec.get("refresh_token"):
        raise IntegrationError("connect your YouTube channel in Settings first")
    exp = sec.get("expires_at")
    if (
        not fresh
        and sec.get("access_token")
        and exp
        and datetime.fromisoformat(exp) > datetime.now(UTC)
    ):
        return row, str(sec["access_token"])
    try:
        tok = yt.refresh(client_id, sec["client_secret"], sec["refresh_token"])
    except yt.YouTubeError as e:
        row.status = IntegrationStatus.error
        _save(row, sec, error=str(e))
        raise
    sec.update(access_token=tok["access_token"], expires_at=yt.expires_at(tok))
    _save(row, sec, error=None)
    return row, str(tok["access_token"])


def test(db: Session) -> Integration:
    row, token = access_token(db)
    try:
        try:
            channel = yt.my_channel(token)
        except yt.YouTubeError:
            # the stored access token may have been revoked early: refresh once and retry
            row, token = access_token(db, fresh=True)
            channel = yt.my_channel(token)
    except yt.YouTubeError as e:
        row.status = IntegrationStatus.error
        row.last_tested_at = utcnow()
        row.config = {**(row.config or {}), "error": str(e)}
        raise
    row.status = IntegrationStatus.ok
    row.last_tested_at = utcnow()
    row.label = channel["title"] or row.label
    row.config = {**(row.config or {}), "channel": channel, "error": None}
    return row


def disconnect(db: Session) -> Integration | None:
    row = youtube_row(db)
    if row is None:
        return None
    try:
        sec = secrets.unseal(row.secret_enc)
    except secrets.SecretError:
        sec = {}
    if sec.get("refresh_token"):
        yt.revoke(str(sec["refresh_token"]))
    for k in ("refresh_token", "access_token", "expires_at"):
        sec.pop(k, None)
    row.status = IntegrationStatus.unknown
    _save(row, sec, channel=None, error=None)
    return row
