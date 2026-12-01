# Meme sounds and music beds (Phase 8d)

Everything you hear is made by our own code (`pipeline/render/audiofx.py`):
oscillators, filtered noise and envelopes in numpy, 48 kHz, fixed seeds. No
recordings are shipped or downloaded, so there are no copyright questions.

## Scene

`scene.audio` (`pipeline/render/scene.py`):

- `memes` (up to 12): `t` (seconds of the Short), `mood`, `sfx`, `visual`
  (`none | zoom | shake | flash | vignette`), `volume` (dB, -18..+6).
- `music`: `bed` (`none | hype | chill | tense | funny`), `volume` (dB, -30..0,
  default -16), `duck` (dip under speech, default on).

Old scenes have no `audio` part: no sounds, the plain speech chain as before.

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
- **Visuals**: push-in (+15 %, 0.12 s in, 0.7 s hold, 0.3 s out) and dark edges
  (1.4 s) are drawn before the branding, so the watermark and progress bar stay
  put; shake (0.5 s) and flash (0.2 s) join the template's effects.
- The studio canvas draws the same (`features/studio/audio.ts`) and plays the
  sounds and the bed with Web Audio in step with the preview. Ducking is heard in
  the rendered video only.

## API

| Method & path | Purpose |
|---|---|
| `GET /audio` | moods, sounds (with hit and length), beds, visuals, reaction → mood |
| `GET /audio/sfx/{id}.wav` | a sound |
| `GET /audio/music/{id}.wav` | one loop of a bed |

## Tests

Backend `tests/test_audio_fx.py` (19): catalogue vs scene model, every sound
audible, ≤ -3 dBFS and deterministic, beds tiled and faded, a golden fingerprint
per sound and bed (`tests/golden/audio`, length / peak / RMS / brightness with
tolerance; `UPDATE_GOLDEN=1`), the mix and visuals in the graph, template switch,
the API, and a real render where the boom makes its moment louder and the 4:5 copy
carries the same audio. Frontend `features/studio/audio.test.ts`.

## Not done yet

- Your own sound files and music (only the synthesised ones for now).
- Freeze-frame as a meme visual (it would change the Short's timing).
