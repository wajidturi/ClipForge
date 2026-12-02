# Posting schedule (Phase 9a)

The **Schedule** page plans when each approved Short goes out and where. An entry is
a plan, not a send. Nothing is posted from this page. Sending (9b) will need an
explicit confirm for every post.

## Rules

- **What can be scheduled:** an approved Short that has a render. A Short can have one
  open entry per platform: YouTube, TikTok, Instagram, Facebook or X.
- **Status:**
  - A Short with an open entry (`planned` or `approved`) is `scheduled`.
  - When its last open entry is cancelled, it goes back to `approved` (`schedule.sync_status`).
- **Changes after planning:**
  - Re-rendering a scheduled Short puts it back in review, like any other render. Its entries stay, and the calendar marks them **Approve again**.
  - Approving the Short again makes it `scheduled` again.
  - Rejecting or re-opening a Short cancels its open entries.
- **Version:**
  - `short_version_id` is the version that was current when the entry was planned.
  - Sending always uses the Short's current version.
  - `short_id` (migration 0009) links the entry to its Short.
- **Time:**
  - Times are stored in UTC.
  - Each entry keeps the user's IANA timezone (`Asia/Karachi`, …). The CSV export uses it for local times.
  - A time in the past is refused.

## Auto-plan

`schedule.auto_plan` spreads Shorts over the coming days, best score first. Nothing is
saved until the user confirms the preview.

- **Slots per day:** `per_day` times from `first` to `last`, evenly spaced (one a day = `first`), in the user's timezone, only on the chosen weekdays.
- **Skipped slots:** a slot is skipped when it is in the past (with 5 minutes of lead time) or within 30 minutes of another open post.
- **Limit:** planning gives up after 60 days.

## Page

- **Week calendar:**
  - Monday first, in local time.
  - Drag a post to another day; it keeps its time of day.
  - Click a post to change its time or caption, open its Short, or remove it.
- **Ready to post:** approved Shorts that are not planned yet.
  - Pick a time and a platform, then press **Add**.
  - Or drag a Short onto a day; it goes out at 18:00.
- **Auto-plan:** the plan form, **Preview times**, then **Add N to the schedule**.
- **Export CSV** for the week shown:
  - Columns: `local_time, timezone, utc_time, platform, status, title, caption, short_id, video` (the rendered MP4's path).
  - The file is UTF-8 with a BOM, so Excel shows Urdu or emoji captions correctly.
- **Studio Post tab:**
  - An approved Short can be added from there.
  - A scheduled Short shows that it is on the schedule.
- **Default caption:** the title, a blank line, then the hashtags.

## API

| Method | Path | |
|---|---|---|
| GET | `/schedule?start&end` | entries in the range (up to 62 days, with their Shorts) and the approved Shorts not on the schedule |
| POST | `/schedule` | `{short_id, at, timezone, platform, caption?}` → entry (409 when not allowed) |
| PATCH | `/schedule/{id}` | `{at?, timezone?, caption?}` |
| POST | `/schedule/{id}/cancel` | cancels an open entry |
| POST | `/schedule/auto-plan` | `{short_ids?, start, per_day, first, last, timezone, weekdays, platform, dry_run}` → `slots`, plus `created` when `dry_run` is false |
| GET | `/schedule.csv?start&end` | the CSV export |

## Tests

- **`test_schedule.py`:**
  - day slots in the user's timezone
  - auto-plan skipping past slots, busy slots and other weekdays
  - plan, refusals, move, cancel and the Short's status
  - re-opening, and approving again after a re-render
  - auto-plan preview, then creating the entries
  - the CSV (local time, quoting, BOM)
- **`frontend lib/schedule.test.ts`:** weeks start on Monday, moves keep the time of day, posts grouped by day, the **Approve again** flag.
