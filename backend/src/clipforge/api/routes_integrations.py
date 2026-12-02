"""Integrations (Phase 9b): the user's Google OAuth client and YouTube channel."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from clipforge.api.deps import DB
from clipforge.core.logging import get_logger
from clipforge.services import integrations as integ
from clipforge.services import youtube as yt

router = APIRouter(tags=["integrations"])
log = get_logger(__name__)


class ChannelOut(BaseModel):
    id: str
    title: str
    handle: str = ""


class YouTubeOut(BaseModel):
    provider: str
    client_id: str | None
    has_client_secret: bool
    connected: bool
    analytics: bool = False  # watch time allowed (connected with the Insights scope)
    channel: ChannelOut | None
    status: str  # unknown / ok / error
    error: str | None
    last_tested_at: datetime | None
    redirect_uri: str  # what to add to the OAuth client when it is a "Web application"


class ClientIn(BaseModel):
    client_id: str = Field(min_length=10, max_length=300)
    client_secret: str | None = Field(None, max_length=300)  # empty: keep the saved one


class ConnectOut(BaseModel):
    url: str


def _out(db: DB, request: Request) -> YouTubeOut:
    return YouTubeOut(
        **integ.view(integ.youtube_row(db)),
        redirect_uri=str(request.base_url).rstrip("/") + yt.CALLBACK_PATH,
    )


def _bad(e: Exception) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(e))


@router.get("/integrations/youtube", response_model=YouTubeOut)
def get_youtube(db: DB, request: Request) -> YouTubeOut:
    return _out(db, request)


@router.put("/integrations/youtube/client", response_model=YouTubeOut)
def set_client(body: ClientIn, db: DB, request: Request) -> YouTubeOut:
    try:
        integ.set_client(db, body.client_id, body.client_secret)
    except integ.IntegrationError as e:
        raise _bad(e) from e
    db.commit()
    return _out(db, request)


@router.post("/integrations/youtube/connect", response_model=ConnectOut)
def connect(db: DB, request: Request) -> ConnectOut:
    """The Google consent page to open; Google sends the browser back to the callback."""
    try:
        return ConnectOut(url=integ.start_connect(db, str(request.base_url)))
    except integ.IntegrationError as e:
        raise _bad(e) from e


@router.get("/integrations/youtube/callback", include_in_schema=False)
def callback(db: DB, state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    def back(**q: str) -> RedirectResponse:
        return RedirectResponse(f"/settings?{urlencode(q)}#youtube", status_code=303)

    if error:  # the user pressed Cancel, or Google refused
        return back(youtube_error="access_denied" if error == "access_denied" else error)
    try:
        integ.finish_connect(db, state, code)
    except (integ.IntegrationError, yt.YouTubeError) as e:
        db.rollback()
        log.warning("youtube.connect_failed", error=str(e))
        return back(youtube_error=str(e))
    db.commit()
    return back(youtube="connected")


@router.post("/integrations/youtube/test", response_model=YouTubeOut)
def test(db: DB, request: Request) -> YouTubeOut:
    try:
        integ.test(db)
    except (integ.IntegrationError, yt.YouTubeError) as e:
        db.commit()  # keep the error on the row
        raise _bad(e) from e
    db.commit()
    return _out(db, request)


@router.post("/integrations/youtube/disconnect", response_model=YouTubeOut)
def disconnect(db: DB, request: Request) -> YouTubeOut:
    integ.disconnect(db)
    db.commit()
    return _out(db, request)
