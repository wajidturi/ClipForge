# Storage and cleanup (Phase 10a)

**Settings › Storage** shows what Cutify keeps on this computer, one line per data folder plus the database, and the free space on the disk. It also sets how long unused things are kept.

A cleanup only removes what Cutify can make or download again.

## What a cleanup removes

All of these must be unused for `retention_days`, which defaults to 14. Setting it to 0 turns the cleanup off.

| Kind | What | Afterwards |
|---|---|---|
| Trash | Shorts deleted from the library, and dropped picks | Purged for good: rows and files (`shorts.purge`). |
| Unused link sources | A source from a link that no Short in use needs, and that no Short or run touched for that long. "In use" means picked, rendering, review, approved, scheduled or failed. | Audio, 360p proxy, chat replay and cut cache are removed. `words.json`, `curves.json` and the DB rows stay. The source becomes `archived`, and **Download again** (`POST /sources/{id}/retry`) brings it back. |
| Cut cache | Segments cut for renders (`sources/*/segments`) | Cut again when a render needs them. |
| Leftovers | Folders and preview strips with no DB row, and `tmp/` files older than a day | Gone. |

These are never removed:

- **Uploaded videos:** they can't be downloaded again.
- **Sources a Short in use still needs.**
- **Sources autopilot is waiting on.**

An archived source can't start a run: the error says to download it again first.

## When it runs

- **Automatically:** once a day, from the API's minute tick.
  - The first run comes a day after the feature first starts, so the user can look at the preview first.
  - The last report is kept in `data/cleanup.json`.
- **By hand:** **Preview cleanup** lists every item and its size. **Clean up now** removes exactly that list.

## API

| Request | What it does |
|---|---|
| `GET /storage` | Usage per folder, database size, free disk space, the retention, archived sources, and the last cleanup. |
| `POST /storage/cleanup {"dry_run": true}` | What would go, without removing anything. |
| `POST /storage/cleanup {"dry_run": false}` | Cleans up. |
| `PATCH /settings {"values": {"retention_days": n}}` | Sets the retention. |

## Tests

- **`test_storage.py`** covers:
  - the preview, then the cleanup
  - what is kept and what goes: idle link source, busy source, upload, trash, dropped pick, cut cache, leftovers, old and new tmp files
  - an archived source refusing a run, then being downloaded again
  - retention off, the first-day wait, and once a day
- **`StorageCard.test.tsx`** covers the card: preview, then clean.
