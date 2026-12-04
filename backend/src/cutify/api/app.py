"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from cutify import __version__
from cutify.api import (
    routes_audio,
    routes_autopilot,
    routes_creators,
    routes_formats,
    routes_insights,
    routes_integrations,
    routes_jobs,
    routes_live,
    routes_media,
    routes_runs,
    routes_schedule,
    routes_settings,
    routes_shorts,
    routes_sources,
    routes_storage,
    routes_studio,
    routes_system,
    routes_translate,
)
from cutify.api.events import EventHub
from cutify.core.config import Settings, get_settings
from cutify.core.logging import configure_logging, get_logger
from cutify.core.paths import ensure_data_dirs
from cutify.db import migrate
from cutify.db.session import get_sessionmaker
from cutify.jobs import queue
from cutify.services.repair import repair_orphans

log = get_logger(__name__)
API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None, *, run_migrations: bool = True) -> FastAPI:
    settings = settings or get_settings()
    hub = EventHub(settings.event_poll_interval)

    def _repair() -> None:
        try:
            with get_sessionmaker()() as s:
                repair_orphans(s)
        except Exception as e:  # never block start-up
            log.warning("repair.failed", error=str(e))

    def _requeue() -> None:
        try:
            with get_sessionmaker()() as s:
                if n := queue.requeue_expired(s):
                    log.info("jobs.requeued", count=n)
        except Exception as e:
            log.warning("jobs.requeue_failed", error=str(e))

    async def _lease_watch() -> None:
        """Jobs whose worker died (app restart, crash) are put back in the queue here
        too: busy workers only look for them between jobs, so they used to show as
        "running" long after nothing was working on them."""
        while True:
            await asyncio.sleep(max(5.0, settings.job_lease_seconds / 4))
            await asyncio.to_thread(_requeue)

    def _check_creators() -> None:
        from cutify.services import creators

        try:
            with get_sessionmaker()() as s:
                creators.check_all_live(s)
        except Exception as e:
            log.warning("creators.live_check_failed", error=str(e)[:200])

    def _resume_live() -> None:
        from cutify.services import live as live_svc

        try:
            if n := live_svc.resume_all(settings):
                log.info("live.resumed", count=n)
        except Exception as e:
            log.warning("live.resume_failed", error=str(e)[:200])

    async def _live_watch() -> None:
        """Who is live: enabled creators are checked every few minutes (first after
        one interval, so start-up stays quick)."""
        every = settings.creator_live_check_s
        if every <= 0:
            return
        while True:
            await asyncio.sleep(every)
            await asyncio.to_thread(_check_creators)

    def _autopilot_tick() -> None:
        from datetime import UTC, datetime

        from cutify.services import autopilot, insights, storage

        try:
            with get_sessionmaker()() as s:
                autopilot.tick(s, datetime.now(UTC))
        except Exception as e:
            log.warning("autopilot.tick_failed", error=str(e)[:200])
        try:
            with get_sessionmaker()() as s:
                insights.maybe_refresh(s, datetime.now(UTC))
        except Exception as e:
            log.warning("insights.refresh_check_failed", error=str(e)[:200])
        try:
            with get_sessionmaker()() as s:
                storage.maybe_clean(s, datetime.now(UTC))
        except Exception as e:
            log.warning("storage.cleanup_failed", error=str(e)[:200])

    async def _autopilot_watch() -> None:
        """Starts autopilot rounds when their time comes and finishes waiting ones; fetches
        the posts' numbers every few hours (Insights)."""
        if settings.autopilot_tick_s <= 0:
            return
        while True:
            await asyncio.sleep(settings.autopilot_tick_s)
            await asyncio.to_thread(_autopilot_tick)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        configure_logging(settings.log_level, settings.log_format)
        ensure_data_dirs(settings.resolved_data_dir)
        if run_migrations:
            await asyncio.to_thread(migrate.upgrade, settings.resolved_database_url)
        await asyncio.to_thread(_repair)
        hub.start()
        watcher = asyncio.create_task(_lease_watch())
        live_watch = asyncio.create_task(_live_watch())
        autopilot_watch = asyncio.create_task(_autopilot_watch())
        if settings.live_resume:
            await asyncio.to_thread(_resume_live)
        log.info("api.start", data_dir=str(settings.resolved_data_dir), version=__version__)
        yield
        from cutify.services import live as live_svc

        await asyncio.to_thread(live_svc.shutdown)
        for task in (watcher, live_watch, autopilot_watch):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await hub.stop()

    app = FastAPI(
        title="Cutify API",
        version=__version__,
        contact={"name": "Wajid Hussain", "url": "https://github.com/wajidturi/Cutify"},
        license_info={"name": "MIT", "url": "https://opensource.org/licenses/MIT"},
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
    )
    app.state.hub = hub

    # Vite dev server runs on another port during development.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api = APIRouter(prefix=API_PREFIX)
    api.include_router(routes_system.router)
    api.include_router(routes_jobs.router)
    api.include_router(routes_sources.router)
    api.include_router(routes_media.router)
    api.include_router(routes_runs.router)
    api.include_router(routes_shorts.router)
    api.include_router(routes_settings.router)
    api.include_router(routes_studio.router)
    api.include_router(routes_creators.router)
    api.include_router(routes_live.router)
    api.include_router(routes_formats.router)
    api.include_router(routes_audio.router)
    api.include_router(routes_translate.router)
    api.include_router(routes_schedule.router)
    api.include_router(routes_integrations.router)
    api.include_router(routes_autopilot.router)
    api.include_router(routes_insights.router)
    api.include_router(routes_storage.router)

    @api.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        q = hub.subscribe()

        async def drain_client() -> None:
            while True:  # we only need to notice disconnects; client messages are ignored
                await socket.receive_text()

        reader = asyncio.create_task(drain_client())
        try:
            while not reader.done():
                with contextlib.suppress(TimeoutError):
                    msg = await asyncio.wait_for(q.get(), timeout=15)
                    await socket.send_text(msg)
                    continue
                await socket.send_text('{"type":"ping"}')
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            reader.cancel()
            hub.unsubscribe(q)

    app.include_router(api)
    _mount_frontend(app, settings.frontend_dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built SPA (production). Unknown paths fall back to index.html."""
    index = dist / "index.html"
    if not index.exists():
        return
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        return FileResponse(index)
