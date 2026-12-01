"""Voice-over takes (Phase 8e): recordings made in the studio with the microphone.

The browser uploads what MediaRecorder made (WebM/Opus, Ogg or WAV). We decode it
with ffmpeg, so anything that is not audio is refused, and store a cleaned 48 kHz
mono WAV: rumble cut at 80 Hz and loudness set to -16 LUFS, a little under the
Short's -14 LUFS speech so a voice-over sits with it, not on top of it. Takes live
under ``data/renders/<short>/voice/`` and belong to the Short, so deleting the
Short deletes them (a take dropped from the scene stays, so an older version
of the Short can still use it). A scene's ``audio.voices`` point at them by id.
"""

from __future__ import annotations

import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from clipforge.core import ffmpeg
from clipforge.core.config import get_settings
from clipforge.core.hashing import sha256_file
from clipforge.db.enums import AssetKind, AssetOwner
from clipforge.db.models import MediaAsset
from clipforge.db.session import get_sessionmaker

MAX_BYTES = 25 * 1024 * 1024
MAX_SECONDS = 120.0
LUFS = -16
CLEAN = f"highpass=f=80,loudnorm=I={LUFS}:TP=-2:LRA=11,aresample=48000"


class VoiceError(ValueError):
    pass


def _folder(short_id: uuid.UUID) -> Path:
    return get_settings().resolved_data_dir / "renders" / str(short_id) / "voice"


def save_take(db: Session, short_id: uuid.UUID, data: bytes) -> MediaAsset:
    if len(data) > MAX_BYTES:
        raise VoiceError("a recording can be at most 25 MB")
    if len(data) < 64:
        raise VoiceError("the recording is empty")
    folder = _folder(short_id)
    folder.mkdir(parents=True, exist_ok=True)
    aid = uuid.uuid4()
    raw = folder / f"{aid.hex}.upload"
    out = folder / f"{aid.hex}.wav"
    raw.write_bytes(data)
    try:
        try:
            info = ffmpeg.probe(raw)
        except Exception:
            raise VoiceError("this file is not a recording we can read") from None
        if not info.has_audio:
            raise VoiceError("this file has no sound")
        if (info.duration_s or 0) > MAX_SECONDS + 1:
            raise VoiceError("a take can be at most 2 minutes")
        try:
            ffmpeg.run_ffmpeg(
                [
                    *("-i", str(raw), "-vn", "-ac", "1", "-af", CLEAN),
                    *("-t", f"{MAX_SECONDS:g}", "-c:a", "pcm_s16le", str(out)),
                ],
                timeout_s=120,
            )
        except ffmpeg.FFmpegError:
            out.unlink(missing_ok=True)
            raise VoiceError("this recording could not be decoded") from None
    finally:
        raw.unlink(missing_ok=True)
    seconds = ffmpeg.probe(out).duration_s or 0.0
    if seconds < 0.2:
        out.unlink(missing_ok=True)
        raise VoiceError("the recording is too short")
    root = get_settings().resolved_data_dir
    asset = MediaAsset(
        id=aid,
        owner_type=AssetOwner.short,
        owner_id=short_id,
        kind=AssetKind.voice,
        path=out.relative_to(root).as_posix(),
        bytes=out.stat().st_size,
        sha256=sha256_file(out),
        duration_s=seconds,
        codec="pcm_s16le",
    )
    db.add(asset)
    db.commit()
    return asset


def _take(db: Session, asset_id: uuid.UUID) -> MediaAsset | None:
    a = db.get(MediaAsset, asset_id)
    if a is None or a.owner_type != AssetOwner.short or a.kind != AssetKind.voice:
        return None
    return a


def take_file(db: Session, asset_id: uuid.UUID) -> Path | None:
    a = _take(db, asset_id)
    if a is None:
        return None
    p = get_settings().resolved_data_dir / a.path
    return p if p.exists() else None


def voice_path(asset_id: str) -> Path | None:
    """File of a take (used by the renderer); None if it is gone."""
    try:
        aid = uuid.UUID(asset_id)
    except ValueError:
        return None
    with get_sessionmaker()() as s:
        return take_file(s, aid)
