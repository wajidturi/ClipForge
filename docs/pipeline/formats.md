# Formats (Phase 8c)

A format says how a Short's parts (source time ranges, `short_parts`) are put
together and adds *format cards*. The registry is `pipeline/render/formats.py`;
the studio's **Format** tab picks the format and its parts.

| Format | Parts | Plays | Cards |
|---|---|---|---|
| Moment | 1 | as is | none |
| Callback | setup, payoff (in video order) | setup → payoff | EARLIER tag; "40 MINUTES LATER" jump card |
| Compilation | 2–5, any order | as listed | #3 → #1 badge per part |
| Escalation | 2–5, in order | in order | ATTEMPT 1..n, yellow → red |
| Then vs now | then, now (in order) | then → now | THEN / NOW tags; "2 HOURS LATER" |
| Reveal | 1 + payoff time | 1.7 s around the payoff, then the whole part | WATCH THIS 👀; "HOW IT STARTED" |
| Chat overlay | 1 | as is | chat replay messages as bubbles (up to 12, spaced, no bot commands) |
| Wait for it | 1 + payoff time | build-up with pauses squeezed (gaps > 0.25 s → 0.06 s) | WAIT FOR IT... and a bar filling up to the payoff |

A part's label replaces its card text. The payoff, when not set, is the hottest
sentence of the part (else 65 % in). Limits: parts 1–120 s, 3 minutes in all, no
overlaps; ordered formats need each part after the previous one.

## How it renders

- **Cut** (`services/cuts.py`): one EDL per played part; each part's segment is
  fetched and edited, then the pieces are joined without re-encoding
  (`compose.join`). `cut.json` gets `parts`: each part's output start/end. A plain
  moment keeps the old single-range path and cache key.
- **Cards** (`services/render.apply_format`): ordinary scene layers with a `fmt_`
  role, so the studio can move, restyle or hide them. `scene.format_key` (a hash
  of format, parts, labels and payoff) keeps restyled cards across re-renders;
  changing the parts replaces them. Template switches keep them.
- **Bar layer**: a new layer kind `bar` (fill `color`, track `shape_color`,
  width `max_width`, height `size`) fills from `start` to `end`; FFmpeg slides a
  fill strip over the track (`scene_render`), the canvas twin is `drawBar`.
- A format's parts are never moved by the QC re-cut; Custom Shorts (typed range)
  are never snapped to sentences.

## API

| Method & path | Purpose |
|---|---|
| `GET /formats` | the registry |
| `GET /render/formats/{id}.png` | preview picture (the cards on a sample Short) |
| `PUT /shorts/{id}/format` | `{format, parts: [{start, end, label}], payoff?}`; snaps to sentences; 422 with a reason |
| `GET /shorts/{id}/format/suggestions` | callback pairs (claim → payoff) and the other moments of the source |

## Tests

Backend `tests/test_formats.py` (42): rules, playlist, payoff, gap text, format
key, chat picking, a golden JSON of the cards per format (`tests/golden/formats`,
regenerate with `UPDATE_GOLDEN=1`), a preview per format, the squeeze, multi-part
time mapping, the bar in the graph, the API, Custom Shorts keeping their times,
and real renders of callback (two parts, restyled card kept, back to moment),
reveal, wait for it and the chat overlay. Frontend `features/studio/formats.test.ts`.

## Not done yet

- The AI picker still makes plain moments; formats are chosen in the studio.
- Trim edits only plain moments; a multi-part Short's times are changed in the Format tab.
