# Insights (Phase 9d)

Insights shows how the posted Shorts did, why, and what to do more of.

## Numbers

| Where | How |
|---|---|
| YouTube posts sent by ClipForge | Fetched by themselves every 6 hours (`insights.refresh` job, needs `net`), or with **Fetch numbers**. |
| YouTube posts made by hand | **Add a posted link**: pick the Short and paste the link. It becomes a `sent` schedule entry with the video ID, and is fetched like the others. |
| TikTok, Instagram, Facebook, X | Add the link, then type the numbers in. These rows have `source = "manual"`. |

**Counts** come from the Data API: views, likes and comments, from `videos?part=statistics`. The channel's subscribers, views and videos come from `channels?part=statistics`.

**Watch time** comes from YouTube Analytics (`youtubeanalytics/v2/reports`, by video):

- average view duration
- average % watched
- shares
- subscribers gained

It needs the `yt-analytics.readonly` scope and the **YouTube Analytics API** enabled in the user's Google Cloud project.

- A channel connected before 9d lacks that scope. Settings and Insights both ask the user to connect again.
- An Analytics error is a warning, and the counts still come in.
- Analytics lags a day or two.

**Storage:**

- One `post_metrics` row per post per day. A second fetch on the same day updates that row.
- Each fetch also adds a `channel_insights` row with the channel counts and the warnings.
- A video that is private or deleted is reported as a warning.

## What works (learned rules)

1. **Which posts count:** posts with numbers that are at least 2 days old. There must be 6 or more.
2. **Grouping:** posts are grouped by what they share:
   - length (under 30 s, 30-60 s, over 60 s)
   - creator
   - hook style (question, number, all caps, statement, no hook)
   - format
   - posting time (morning, afternoon, evening, night, in the post's timezone)
   - weekday
3. **Becoming a rule:** a group of 3 or more posts, not all of them, whose median views are ≥ 1.3× or ≤ 0.75× the channel's median becomes a `learned_rules` row. It is **suggested** first. A suggested pattern that fades is removed. Rules the user turned on or off stay.
4. **On:** only length, creator and hook rules can be turned on.
   - New picks that match get their score multiplied by the rule's effect, clamped to 0.85–1.2 (and 0.85–1.2 in all).
   - The pick's reason says `Learned: +20% …`.
   - Higher scores also come first in Review and in auto-plan.
5. **Tips:** format, time and weekday rules are tips. They change nothing by themselves.

## Diagnosis ("Why?")

- **Findings from the numbers:**
  - views compared with the channel's usual
  - % watched (under 50%: a slow start or a weak hook; 90%+: it holds and loops)
  - average watch time against the length
  - like rate compared with usual
  - new subscribers
  - a note when the post is under 2 days old
- **Rules:** any rules the post matches are listed too.
- **AI:** with an AI provider set, it gets the same facts and writes 2-3 sentences and up to 3 ideas for the next Short. If the AI fails, the findings still show, with the error.
- **Storage:** kept in `schedule_entries.diagnosis` (migration 0011).

## API

| Request | What it does |
|---|---|
| `GET /insights` | Connection, channel counts, totals, posts with their latest numbers and diagnosis, rules, learning progress. |
| `POST /insights/refresh` | Fetches now. Returns 409 when not connected. |
| `POST /insights/posts` | Adds a posted link: Short, URL, platform, posted at. A YouTube link must hold a video ID and can't be added twice. |
| `DELETE /insights/posts/{id}` | Stops tracking a post and forgets its numbers. |
| `PUT /insights/posts/{id}/numbers` | Numbers typed in by hand. |
| `POST /insights/posts/{id}/diagnose` | Findings, plus the AI's view when one is set up. |
| `PUT /insights/rules/{id}` | `on`, `off`, `suggested` or `dismissed`. A tip can't be turned on. |

## Tests

- **`test_insights.py`:** Google (counts, Analytics, channel) and the AI are faked. It covers:
  - link parsing and the features
  - linking, including duplicates and bad links
  - a refresh with watch time and a missing video
  - same-day updates
  - typed numbers and unlinking
  - rules suggested from 7 posts, a rule turned on (a tip can't be), and its nudge on a real run
  - diagnosis with and without AI
- **`Insights.test.tsx`:** the page shows the numbers and the watch-time hint, turns a rule on, and shows learning progress.
