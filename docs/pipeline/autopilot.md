# Autopilot (Phase 9c)

On the days and at the time you choose, autopilot takes the newest streams or videos of the creators who allow clipping. It adds them as sources, waits for their analysis, and then makes one run from them with rendering on.

The Shorts wait in **Review** like any other run. Autopilot never schedules or posts anything: posting still goes through the Schedule page and **Confirm send**.

## Settings (Settings › Autopilot)

| Setting | Default | Meaning |
|---|---|---|
| On | off | Run on the chosen days. **Run now** works either way. |
| Days, time | Mon/Wed/Fri 09:00 | In the browser's timezone, which is saved with the settings. |
| Take from | Past streams | Each creator's *streams* or *videos* list. |
| Newest per creator | 1 | How many new videos to take from each creator (1–5). |
| Videos per round | 3 | At most this many in all (1–10). Creators are taken in turns, so one creator can't fill the round. |
| Shorts per round | 5 | The run's `n` (1–30). |
| How to pick, length | Smart, 15–60 s | As on the Create page. Custom and Whole clip aren't offered. |

**Creators used:** enabled creators whose clip policy is **Allowed**. Other creators are skipped, and the card says how many.

**Preview:** shows the next 5 run times and the videos a round would take right now, for the settings in the form (saved or not). It reads the channels but adds nothing.

## One round

1. **Due:** every minute, the API process (`autopilot_tick_s`, 0 turns it off) checks whether `next_run_at` has passed.
   - The time is claimed with a conditional update that moves `next_run_at` on, so a round never starts twice.
   - If the last round is still busy, the new one is skipped.
2. **Finding:** an `autopilot.discover` job, which needs `net`, lists each creator's videos.
   - It skips videos that are already a source or still live.
   - It adds the rest with `sources.create_from_url`. Download and analysis follow as usual.
3. **Waiting:** the tick checks whether every new source is `ready`, `failed` or `skipped`. After 24 hours it stops waiting.
   - It then makes one run, with `trigger = autopilot` and `render = {}` (rendered with the defaults), from the ready sources.
4. **Outcome:** the result is kept in `autopilot_configs.state.last` and shown on the card:
   - a run, with a link to it
   - nothing new
   - failed, with the reason
   - stopped

The current round is in `autopilot_configs.state` (`phase` = `finding` or `waiting`, the job ID, and the new source IDs). It was added in migration 0010.

## API

| Request | What it does |
|---|---|
| `GET /autopilot` | Settings, next run, the current phase, the last round, and creator counts. |
| `PUT /autopilot` | Saves the settings. The next run is worked out again. |
| `POST /autopilot/preview` | Next runs and the videos a round would take. The optional body is the unsaved form. |
| `POST /autopilot/run` | Starts a round now. Returns 409 while one is busy. |

## Tests

`test_autopilot.py` fakes the creators' channel lists. It covers:

- Run times in the user's timezone.
- Settings validation.
- Which videos a round takes: allowed creators only, newest first in turns, nothing already added or still live, and channel errors reported.
- The preview of unsaved settings.
- A full round: claimed once, finding, waiting, then a run with `trigger = autopilot` from the ready sources.
- A round with nothing new.
- **Run now**, including while busy, and a failed find.
