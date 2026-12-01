"""Meme sounds and music beds (Phase 8d): the catalogue and the sounds themselves,
so the studio can list, preview and play them in the live preview. Voice-over
takes (Phase 8e): upload a recording and play it back."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from clipforge.api.deps import DB
from clipforge.api.routes_runs import get_short_or_404
from clipforge.pipeline.render import audiofx
from clipforge.services import voice_takes

router = APIRouter(tags=["audio"])
CACHE = {"Cache-Control": "public, max-age=86400"}


class SfxOut(BaseModel):
    id: str
    name: str
    hit: float  # seconds into the sound that land on the meme time
    seconds: float


class MoodOut(BaseModel):
    id: str
    name: str
    emoji: str
    sfx: str
    visual: str


class BedOut(BaseModel):
    id: str
    name: str
    seconds: float  # length of one loop


class AudioCatalog(BaseModel):
    moods: list[MoodOut]
    sfx: list[SfxOut]
    beds: list[BedOut]
    visuals: list[str]
    reaction_moods: dict[str, str]  # streamer's reaction phrase -> suggested mood


def _catalog() -> AudioCatalog:
    return AudioCatalog(
        moods=[MoodOut(**m.__dict__) for m in audiofx.MOODS.values()],
        sfx=[
            SfxOut(id=s.id, name=s.name, hit=s.hit, seconds=len(audiofx.sfx(s.id)) / audiofx.SR)
            for s in audiofx.SFX.values()
        ],
        beds=[
            BedOut(id=b.id, name=b.name, seconds=len(audiofx.bed_loop(b.id)) / audiofx.SR)
            for b in audiofx.BEDS.values()
        ],
        visuals=list(audiofx.VISUALS),
        reaction_moods=audiofx.REACTION_MOODS,
    )


@router.get("/audio", response_model=AudioCatalog)
async def audio_catalog() -> AudioCatalog:
    return await run_in_threadpool(_catalog)


@router.get("/audio/sfx/{sfx_id}.wav", response_class=Response)
async def sfx_wav(sfx_id: str) -> Response:
    if sfx_id not in audiofx.SFX:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown sound")
    data = await run_in_threadpool(lambda: audiofx.wav_bytes(audiofx.sfx(sfx_id)))
    return Response(data, media_type="audio/wav", headers=CACHE)


@router.get("/audio/music/{bed_id}.wav", response_class=Response)
async def bed_wav(bed_id: str) -> Response:
    """One loop of a music bed (the studio loops it under the preview)."""
    if bed_id not in audiofx.BEDS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown music bed")
    data = await run_in_threadpool(lambda: audiofx.wav_bytes(audiofx.bed_loop(bed_id)))
    return Response(data, media_type="audio/wav", headers=CACHE)


class VoiceTakeOut(BaseModel):
    asset_id: uuid.UUID
    seconds: float


@router.post(
    "/shorts/{short_id}/voice", response_model=VoiceTakeOut, status_code=status.HTTP_201_CREATED
)
async def upload_voice(
    short_id: uuid.UUID, db: DB, file: Annotated[UploadFile, File()]
) -> VoiceTakeOut:
    """A voice-over take from the studio's microphone (WebM/Ogg/WAV, up to 2 min)."""
    get_short_or_404(db, short_id)
    data = await file.read(voice_takes.MAX_BYTES + 1)
    try:
        a = await run_in_threadpool(voice_takes.save_take, db, short_id, data)
    except voice_takes.VoiceError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from None
    return VoiceTakeOut(asset_id=a.id, seconds=round(a.duration_s or 0.0, 3))


@router.get("/audio/voice/{asset_id}.wav", response_class=FileResponse)
def voice_wav(asset_id: uuid.UUID, db: DB) -> FileResponse:
    path = voice_takes.take_file(db, asset_id)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "voice take not found")
    return FileResponse(path, media_type="audio/wav", headers=CACHE)
