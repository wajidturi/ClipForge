# Meme sounds, music beds and voice-over (Phases 8d, 8e)

Every sound effect and music bed is made by our own code (`pipeline/render/audiofx.py`):
oscillators, filtered noise and envelopes in numpy, 48 kHz, fixed seeds. No
recordings are shipped or downloaded, so there are no copyright questions. Voice-overs are
your own recordings, made in the studio with the microphone.

## Scene

`scene.audio` (`pipeline/render/scene.py`):

- `memes` (up to 12): `t` (seconds of the Short), `mood`, `sfx`, `visual`
  (`none | zoom | shake | flash | vignette`), `volume` (dB, -18..+6).
- `music`: `bed` (`none | hype | chill | tense | funny`), `volume` (dB, -30..0,
  default -16), `duck` (dip under speech, default on).
- `voices` (up to 8): voice-over takes, `asset_id` (the recording), `t` (where it
  starts), `seconds`, `volume` (dB, -18..+6).
- `voice_duck`: how far the clip (speech and music) dips while a take plays (dB,
  -30..0, default -12).

Old scenes have no `audio` part (or no `voices`): no sounds, the plain speech chain as before.

## Moods

| Mood | Sound | Visual |
|---|---|---|
| 😱 Shock | Boom | push-in |
| 🔥 Hype | Air horn | shake |
| 🏆 Win | Fanfare | flash |
| 💀 Fail | Sad trombone | dark edges |
| 😳 Embarrassing | Record scratch | push-in |
| 😐 Awkward | Crickets | dark edges |
| 😬 Cringe | Record scratch | dark edges |
| 😂 Funny | Boing | shake |
| 😰 Suspense | Drum roll (crashes on the moment) | push-in |

Each sound has a *hit*: the instant that lands on the meme time (a drum roll
starts 1.8 s early). "Add at the big moment" uses the cut's loudest peak and the
mood the streamer's reaction suggests (`REACTION_MOODS`: "OH MY GOD!" → shock).

## Render

- **Audio** (`scene_render.audio_graph`): speech chain (denoise, compressor, gain
  to -14 LUFS, limiter) → music bed at its level, ducked by the speech with
  `sidechaincompress` (threshold 0.015, ratio 8, 20/400 ms) → each sound delayed to
  its time at -6 dB + its volume → `amix` (no normalising) → -1 dBFS limiter.
  4:5 and 1:1 copies reuse the main video's mixed audio.
- **Voice-over**: speech and music are mixed into the *clip*, which dips by
  `voice_duck` over each take with 0.15 s fades (a `volume` expression, so the
  dip is exact and the studio plays the same curve); each take is delayed to its
  time at its volume and joins the final mix with the meme sounds (which do not
  dip). A take whose file is gone is left out.
- The mix keeps the clip's own layout: a mono clip stays mono (an upmix would make
  the streamer 3 dB quieter than in a Short without effects), a stereo clip keeps
  its stereo. Takes go to both sides at full level.
- **Visuals**: push-in (+15 %, 0.12 s in, 0.7 s hold, 0.3 s out) and dark edges
  (1.4 s) are drawn before the branding, so the watermark and progress bar stay
  put; shake (0.5 s) and flash (0.2 s) join the template's effects.
- The studio canvas draws the same (`features/studio/audio.ts`) and plays the
  sounds, the bed and the takes with Web Audio in step with the preview, and dips
  the video's own sound under the takes. Music ducking under speech is heard in the
  rendered video only.

## API

| Method & path | Purpose |
|---|---|
| `GET /audio` | moods, sounds (with hit and length), beds, visuals, reaction → mood |
| `GET /audio/sfx/{id}.wav` | a sound |
| `GET /audio/music/{id}.wav` | one loop of a bed |
| `POST /shorts/{id}/voice` | upload a take (WebM/Ogg/WAV from the browser, up to 2 min / 25 MB) |
| `GET /audio/voice/{asset_id}.wav` | a take |

## Voice-over takes

`services/voice_takes.py`. The studio records with `MediaRecorder` while the
preview plays from the playhead, so you talk over the moment you see. The upload is
decoded by ffmpeg (anything that is not audio is refused), cleaned (80 Hz high-pass,
loudness -16 LUFS, a little under the -14 LUFS speech) and stored as 48 kHz mono
WAV under `data/renders/<short>/voice/`. Takes belong to the Short: deleting the
Short deletes them. Removing a take from the scene keeps its file, so older
versions of the Short still render.

## Tests

Backend `tests/test_audio_fx.py` (19): catalogue vs scene model, every sound
audible, ≤ -3 dBFS and deterministic, beds tiled and faded, a golden fingerprint
per sound and bed (`tests/golden/audio`, length / peak / RMS / brightness with
tolerance; `UPDATE_GOLDEN=1`), the mix and visuals in the graph, template switch,
the API, and a real render where the boom makes its moment louder and the 4:5 copy
carries the same audio. `tests/test_voice.py` (8): the dip curve, takes in the
graph (missing or late ones left out, memes not dipped, the clip's layout kept), upload / playback /
refusals, and a real render where the take is heard and the clip dips about 12 dB
under it and is back to its level afterwards. Frontend
`features/studio/audio.test.ts`.

## Not done yet

- Your own sound files and music (only the synthesised ones for now).
- Freeze-frame as a meme visual (it would change the Short's timing).
