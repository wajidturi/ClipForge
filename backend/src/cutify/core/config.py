"""Application settings.

Layering: built-in defaults -> environment variables / `.env` (prefix ``CF_``)
-> values saved in the Settings page (database, see ``services/settings_store``).
Only a whitelisted set of fields can be changed from the UI; paths, ports and
secrets stay in the environment.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DB_FILE = "cutify.db"
# Backward compat: before the rename to Cutify the database file had this name.
# db/legacy.py moves it to DB_FILE; until that works the old file is used.
LEGACY_DB_FILE = "clipforge.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CF_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mode: Literal["local", "server"] = "local"
    data_dir: Path = Path("data")
    database_url: str = ""
    secret_key: SecretStr = SecretStr("change-me")
    host: str = "127.0.0.1"
    port: int = Field(default=8800, ge=1, le=65535)
    workers: int = Field(default=2, ge=0, le=64)
    log_level: str = "INFO"
    log_format: Literal["console", "json"] = "console"

    # Job queue tuning
    job_lease_seconds: int = Field(default=60, ge=5)
    # how often the API asks whether enabled creators are live (0 = never)
    creator_live_check_s: int = Field(default=180, ge=0)
    # storage: link sources and leftovers unused this many days are cleaned up (0 = never)
    retention_days: int = Field(default=14, ge=0, le=365)
    autopilot_tick_s: int = Field(default=60, ge=0)  # 0 = autopilot never starts by itself
    # live recording: ring buffer length, streams at once, disk to keep free
    live_buffer_s: int = Field(default=900, ge=60, le=7200)
    live_max_sessions: int = Field(default=1, ge=1, le=4)
    live_min_free_gb: float = Field(default=10.0, ge=0)
    live_resume: bool = True  # restart recording after an app restart
    # live chat: read it while recording; a spike is a rate of at least ratio x the
    # usual rate and at least min_rate messages per minute
    live_chat: bool = True
    live_spike_ratio: float = Field(default=3.0, ge=1.2, le=20)
    live_spike_min_rate: int = Field(default=15, ge=1)
    job_poll_interval: float = Field(default=0.5, gt=0)
    # A stopped job gets this long to end by itself; then its worker process is
    # ended (with every program it started) and the supervisor starts a fresh one.
    cancel_grace_s: float = Field(default=5.0, gt=0)
    event_poll_interval: float = Field(default=0.5, gt=0)

    # Ingestion (Phase 2)
    # Browser to borrow cookies from (e.g. "firefox") when a site asks for a sign-in/bot check
    ytdlp_cookies_browser: str | None = None
    ytdlp_retries: int = Field(default=5, ge=0, le=20)
    ytdlp_socket_timeout: float = Field(default=30, gt=0)
    max_source_hours: float = Field(default=12.0, gt=0)  # longer sources need a window
    default_window_hours: float = Field(default=2.0, gt=0)  # applied to over-long sources
    max_upload_mb: int = Field(default=60_000, gt=0)  # a 10 h 1080p recording
    # Moments from links are fetched up to this height: a 9:16 crop of a 16:9 video
    # needs a 1920 px tall source (1440p/4K) to be a true 1080 px wide Short.
    segment_max_height: int = Field(default=2160, ge=360, le=4320)

    # Analysis (Phase 3)
    whisper_model: str | None = None  # None = small on GPU, base on CPU
    whisper_device: Literal["auto", "cuda", "cpu"] = "auto"
    transcribe_language: str | None = None  # None = detect
    ml_workers: int = Field(default=1, ge=0, le=8)  # workers allowed to run ML jobs
    vision_enabled: bool = True
    banner_ocr: bool = False
    banner_words: list[str] = Field(default_factory=list)  # empty = built-in list
    twitch_client_id: str | None = None
    twitch_client_secret: SecretStr | None = None
    chat_spike_ratio: float = Field(default=3.0, gt=1)
    chat_spike_min_per_min: float = Field(default=15.0, ge=0)
    loud_rise_db: float = Field(default=8.0, gt=0)

    # Moment selection (Phase 4)
    ai_provider: Literal["ollama", "none"] = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3.5:4b"
    # Ollama frees the GPU this long after its last answer (and at once when Whisper
    # or the HD cam need it); 0 = after every answer (slower: it reloads each time)
    ollama_keep_alive_s: int = Field(default=120, ge=0, le=3600)
    # Whisper, the AI and the HD cam take turns on the GPU (core/gpu.py)
    gpu_turns: bool = True
    ai_timeout_s: float = Field(default=300, gt=0)
    candidates_k: int = Field(default=30, ge=5, le=120)

    # Rendering defaults (Phase 6; editable in Settings)
    render_style: str = "template"  # caption preset, or "template" = the template's own
    render_template: Literal[
        "auto", "streamer_first", "gameplay_first", "dual_vision", "floating_facecam", "cinematic",
        "pod_single", "pod_double", "pod_triple",
        # the first podcast templates, still accepted (-> the three layouts above)
        "pod_split", "pod_solo", "pod_trio", "pod_boxed", "pod_guest", "pod_multicam",
    ] = "auto"  # fmt: skip
    render_aspects: list[Literal["4:5", "1:1"]] = Field(default_factory=list)
    auto_render: bool = False  # render picks as soon as a run finishes

    # First-run wizard finished (stored in the database by the UI)
    onboarded: bool = False

    # Where the built frontend lives (served by the API in production)
    frontend_dist: Path = Path(__file__).resolve().parents[4] / "frontend" / "dist"

    @property
    def resolved_data_dir(self) -> Path:
        return self.data_dir.expanduser().resolve()

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{self.sqlite_path.as_posix()}"

    @property
    def sqlite_path(self) -> Path:
        """The default SQLite file: cutify.db, or the old file while it can't be moved."""
        new = self.resolved_data_dir / DB_FILE
        old = self.resolved_data_dir / LEGACY_DB_FILE
        return old if old.is_file() and not new.exists() else new

    @property
    def is_sqlite(self) -> bool:
        return self.resolved_database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
