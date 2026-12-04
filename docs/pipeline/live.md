# Creators, discovery and live (Phase 7)

Status: **in progress**. Steps are built and demoed one at a time.

## Plan

| Step | What you get | Status |
|---|---|---|
| 7a Creators | Add a streamer by channel link (YouTube, Twitch, Kick); name and picture; clip policy (allowed / ask / denied); enable/disable | done |
| 7b Past streams | A creator's recent streams and videos; one click adds one as a source (Kick channels cannot be listed) | done |
| 7c Who is live | Live badge per creator (checked every 3 min, `CUTIFY_CREATOR_LIVE_CHECK_S`) | done |
| 7d Live recorder | Start recording a live stream (link or creator): last N minutes kept on disk as 10 s pieces (ring buffer), never the whole stream; Live page with start/stop, buffer size and "Clip it" (last 15–120 s → a new source) | done |
| 7e Live chat | Twitch chat (anonymous IRC), YouTube live chat (yt-dlp's live-chat reader); messages per minute; spike = rate ≥ ratio × rolling baseline and ≥ minimum, with a cooldown; chat rate, a small graph and the spikes ("Clip this moment") on the Live page | done |
| 7f Spike → Short | On a spike (or a "Clip that!" button): cut [t − 25 s, t + 10 s] from the buffer → a source → transcript → Short → render with the chosen template; chat's top lines kept with the clip; "Auto Shorts" switch and template per session; the spike shows "Making the Short…" then "View Short" | done |
| 7g GPU turns | Whisper, Ollama and the HD facecam take turns on the GPU (a lock all workers share); before each turn the others' models are freed; Ollama also frees itself a while after its last answer | done |
| 7h Live page + hunt | Live page with a big chat graph per session (messages per minute, the spike line, the spikes; hover for values); "Record when they go live" per creator, with Auto Shorts and a template | done |
| 7i Soak test | One hour on a real stream: memory, GPU, disk and CPU stay flat | done |

## Design

- **Where things run.** The recorder (ffmpeg) and chat readers are long-lived, so they run
  in the API process (a `LiveManager` started with the app), not as queue jobs that would
  block a worker for hours. A spike enqueues a normal job (`live.clip`) for the workers.
  After an app restart, sessions that were recording start again if the stream is still live.
- **Recording.** yt-dlp resolves the live HLS URL (≤ 1080p); ffmpeg copies it
  (`-c copy`, no re-encode, low CPU) into 10 s pieces with a CSV list of their times. Pieces
  older than the buffer (default 15 min) are deleted. The stream URL is refreshed when
  ffmpeg stops (YouTube URLs expire after some hours) and when ffmpeg stays alive but
  writes nothing for 60 s (120 s for the first piece). A piece's time comes from when the
  first piece was finished plus stream time, set again whenever a new piece would land more
  than 20 s in the past, so a late start or a skipped ad does not shift clips.
- **Twitch ads.** Twitch puts ads into the live playlist (30–60 s when a viewer connects,
  sometimes more later), titled after the advertiser while the stream's pieces are titled
  `live`. ffmpeg reads a small local proxy (`twitch_ads.py`) that serves the playlist with
  only the `live` pieces, so ads never reach the buffer or a clip. An ad break is not taken
  for a stall (the playlist still moves). ffmpeg starts only once the stream itself is
  listed (it gives up on an empty playlist, and a new connection brings a new ad), so a
  Twitch recording can take a minute or two to start.
- **Settings.** `CUTIFY_LIVE_BUFFER_S` (900), `CUTIFY_LIVE_MAX_SESSIONS` (1),
  `CUTIFY_LIVE_MIN_FREE_GB` (10), `CUTIFY_LIVE_RESUME` (true). Buffers live in `data/live/<id>/`
  (`seg_NNNNNN.ts` + `segments.json` with each piece's wall-clock start and end).
- **Chat.** Read while recording, in the API process too. Twitch: the public IRC chat as an
  anonymous viewer (`justinfan…`, no account). YouTube: `yt-dlp --write-subs --sub-langs
  live_chat` in a child process appends messages to `chat.live_chat.json.part` in the
  session folder, which is followed like a log. Kick has no reader yet. Rate = messages
  per minute over the last 30 s; usual rate = median 5 s bucket of the 5 minutes before;
  a spike needs ≥ `CUTIFY_LIVE_SPIKE_RATIO` (3) × usual and ≥ `CUTIFY_LIVE_SPIKE_MIN_RATE` (15/min),
  after one minute of warm-up, at most one a minute. Spikes are kept (`chat_spikes`) with
  the most repeated lines; "Clip this moment" cuts 25 s before to 10 s after.
  `CUTIFY_LIVE_CHAT=false` turns chat reading off.
- **Auto Shorts.** With the switch on, each spike waits until the 10 s after it are on
  disk (at most 90 s), is clipped (25 s before to 10 s after) into a source marked
  `auto_short`, and once analysed gets a `custom` run over the whole clip with the
  session's template, so the Short is exactly the clip and lands in Review.
- **Clips.** "Clip it" takes the newest recorded seconds (pieces are written 10 s at a
  time, so the last few seconds of "now" are not on disk yet). Pieces of one recording
  run are joined byte for byte (MPEG-TS) and remuxed from the last keyframe before the
  start, so video and audio start together. The pieces covering the spike are joined without re-encoding into
  `clip.mp4`, which becomes a `file` source of the creator ("Live: <title> 21:14"). The
  usual analysis and a `whole` run with the session's template make the Short.
- **Limits on this laptop (RTX 4050, 6 GB).** One live session at a time by default;
  renders one at a time; a disk guard stops recording below 10 GB free.

## GPU turns (7g)

A laptop GPU (6 GB here) cannot hold Whisper, the local AI and the HD cam upscaler at
once; together they spill into shared memory and everything crawls. `core/gpu.py` makes
them take turns:

- **The turn** is an OS file lock, `data/gpu.lock`, so it works across the worker
  processes; the OS drops it when a process dies, so a crash never leaves the GPU locked.
  `data/gpu.json` says who has it. Whisper takes it only when it runs on CUDA; the AI for
  each request to Ollama; the HD cam for all of one cut's cams.
- **Freeing the others.** When a turn starts, Ollama is asked to unload its models
  (`keep_alive: 0`) unless the AI is the one starting, and this process's Whisper model is
  dropped unless Whisper is. Whisper reloads in a few seconds when it is needed again.
- **Ollama keep-alive.** Every request sends `keep_alive` = `ollama_keep_alive_s`
  (Settings → AI, default 120 s): several answers in a row reuse the loaded model, and it
  frees the GPU two minutes after the last one, or at once when another turn starts.
  0 = free after every answer (slower).
- **Waiting.** A job that waits shows "waiting for the GPU (transcription is using it)";
  stopping the job stops the wait. `CUTIFY_GPU_TURNS=false` turns this off.
- Not covered: NVENC encoding (a separate engine on the card, small memory) and the live
  recorder (no GPU).

## Chat graph and auto-record (7h)

- **Chat graph.** Each session reading chat shows messages per minute for the last 15
  minutes (one point per 10 s), the **spike line** (the rate chat had to reach for a spike
  at that moment: ratio × usual rate, never below the minimum; missing while it is still
  learning the usual rate) and a dot for every spike. Hover shows the time and values.
  The API sends `chat.history`, `chat.threshold` (same length) and `chat.history_end`.
- **Record when they go live.** A creator can be set (Creators page) to start recording
  by itself: the 3-minute live check (`CUTIFY_CREATOR_LIVE_CHECK_S`, creators with *Watch*
  on) starts a session when they are live and none is running, with the creator's Auto
  Shorts choice and template (`creators.live_auto`). It starts once per stream: a session
  you stop stays stopped until the creator has been seen offline. Creators marked
  "denied" never record. If the recording slots are full it tries again at the next check.
  Sessions started this way say "Started automatically".

## Soak test (7i)

`backend/scripts/soak_live.py` records a real stream through the running app for an hour
and samples every 30 s: memory, handles, threads and CPU of the API, the workers and
their programs (the recorder's ffmpeg, render ffmpegs, yt-dlp), GPU memory, the buffer
folder (files, size, how far its newest piece is behind the clock), chat and spikes, and
free disk. It writes `data/soak/<time>/samples.csv` and `summary.json` and fails on
growth (a slope over the limit that also ends well above the start), more than one
recorder ffmpeg, a buffer more than 60 s behind, or programs left after Stop.

```
uv run python scripts/soak_live.py --url https://www.twitch.tv/<channel> --minutes 60 --auto-shorts
```

**Runs** (YouTube lofi, then Twitch gaming and esports with busy chat and Auto Shorts on):

| | API | Workers | GPU | Recorder |
|---|---|---|---|---|
| lofi, 60 min | 165 → 155 MB | flat | back to idle | stalled once (fixed below) |
| yourragegaming, 60 min | 161 → 162 MB | flat | back to idle | 94 pieces held steady |
| pgl, 60 min | 179 → 179 MB, −1 MB/h | 1.07 → 1.14 GB (models loaded) | 1.3 GB idle, 5.4 GB while rendering | 1 ffmpeg; 6 Shorts, all rendered |
| pgl, 60 min (fixes below) | 164 → 168 MB | 0.95 → 1.00 GB | back to idle | first piece in 60 s; 7 Shorts |

No leaks: memory, handles and threads stay flat with Shorts rendering during the hour,
and nothing is left running after Stop. The last run's final 20 minutes lost pieces
because the internet dropped to ~10 KB/s (measured), not because of the app: the
watchdog restarted ffmpeg each time as designed.

**Found and fixed:**
- ffmpeg could stay alive writing nothing: a watchdog restarts it after 60 s (120 s for
  the first piece).
- `-reconnect_streamed` made ffmpeg re-read Twitch playlists forever (no pieces at all).
- Twitch ads were recorded and broke clips across them: the ad-free playlist proxy.
- An ad break was taken for a stall, and each reconnect brought a new ad: the watchdog
  checks whether the playlist still moves.
- ffmpeg gave up on the empty playlist during the connect ad, and each retry brought a
  new ad (15 minutes lost): ffmpeg starts once the stream itself is listed.
- Clip times were off by the connect ad, and by every skipped ad after it (3 min seen):
  piece times follow the clock.
- The httpx log printed every Twitch playlist reload with its token: filtered out.
