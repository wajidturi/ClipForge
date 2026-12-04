# Developer Setup

## 1. Prerequisites

| Tool | Version | Install (Windows) |
|---|---|---|
| Git | 2.4x+ | `winget install Git.Git` |
| uv | 0.13+ | `winget install astral-sh.uv` |
| Node.js | 22+ (24 used) | `winget install OpenJS.NodeJS.LTS` |
| FFmpeg + ffprobe | 7+ | `winget install Gyan.FFmpeg` (then open a new terminal) |
| NVIDIA driver | CUDA 12 capable | optional, only for GPU speed-ups |
| Docker Desktop | latest | optional, for PostgreSQL tests / server mode |

Python 3.12 is installed by uv (`uv python install 3.12`); you do not need a system Python.

On Windows the backend installs `onnxruntime-directml` instead of plain `onnxruntime`
(set in `backend/pyproject.toml`), so the HD facecam upscaler runs on any DirectX 12 GPU.
Its model (Real-ESRGAN, ~5 MB) is downloaded on the first render that needs it.

> **Windows path length:** keep the project in a short path (e.g. `Desktop\Cutify`). Python on Windows cannot read files whose full path exceeds 260 characters unless long paths are enabled system-wide, and deep virtual-env folders hit that limit quickly.

## 2. One-time setup

```powershell
.\scripts\setup.ps1
```

It checks the prerequisites, installs Python 3.12 + backend packages (`backend/.venv`), installs the git pre-commit hook, runs `cutify doctor`, installs frontend packages, and creates `.env` from `.env.example`.

Manual equivalent:

```powershell
cd backend; uv sync --python 3.12; uv run pre-commit install; uv run cutify doctor
cd ..\frontend; npm ci
```

## 3. Run

Everyday use (Windows): double-click **`Start Cutify.cmd`** in the project folder (or a
Desktop shortcut to it). It starts the API and workers from the project folder (so the
library in `./data` is used), builds the web app once if needed, and opens
http://localhost:8800. Close its window to stop Cutify.

### Development

```powershell
.\scripts\dev.ps1
```

- Backend window: `cutify dev` = API on http://127.0.0.1:8800 + 2 worker processes.
- Frontend: Vite on **http://localhost:5173** (open this one; it forwards `/api` and the WebSocket to the backend, with hot reload).
- Data (SQLite DB, media, logs) goes to `./data` (git-ignored). Change with `CUTIFY_DATA_DIR`.
- API docs: http://127.0.0.1:8800/api/v1/docs

Separate processes, if you prefer:

```powershell
cd backend; uv run cutify api              # API only
cd backend; uv run cutify worker --caps cpu,net
cd frontend; npm run dev
```

## 4. Everyday commands

| Task | Backend (`cd backend`) | Frontend (`cd frontend`) |
|---|---|---|
| Tests | `uv run pytest` | `npm test` |
| Lint | `uv run ruff check .` | `npm run lint` |
| Format | `uv run ruff format .` | `npm run format` |
| Types | `uv run mypy` | `npm run typecheck` |
| Build | — | `npm run build` (served by the API from `frontend/dist`) |
| Machine check | `uv run cutify doctor` | — |
| New migration | `uv run alembic revision --autogenerate -m "what changed"` | — |
| Apply migrations | `uv run cutify db upgrade` (the API also does this at start) | — |
| Regenerate API types | — | `npm run gen:api` (after changing backend schemas) |
| Update the video downloader | `uv run cutify update-downloader` | — |
| Real download tests (internet) | `$env:CUTIFY_TEST_NETWORK="1"; uv run pytest -m network` | — |

## 5. PostgreSQL tests (optional locally, always in CI)

```powershell
docker run -d --name cutify-pg -e POSTGRES_USER=cutify -e POSTGRES_PASSWORD=cutify -e POSTGRES_DB=cutify_test -p 5432:5432 postgres:16
$env:CUTIFY_TEST_POSTGRES_URL = "postgresql+psycopg://cutify:cutify@localhost:5432/cutify_test"
cd backend; uv run pytest -m postgres
```

## 6. Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError` for a file that exists in `.venv` | Path too long: move the project to a shorter folder, delete `backend/.venv`, run `uv sync` again |
| Jobs stay "Queued" | No worker running: use `cutify dev` or start `cutify worker` |
| Sidebar shows "Offline – reconnecting" | The backend is not running on port 8800 |
| `cutify doctor` says ffmpeg missing | Install FFmpeg and open a **new** terminal so PATH refreshes |
| A link fails with "sign-in or bot check" | Wait a few minutes, or set `CUTIFY_YTDLP_COOKIES_BROWSER=firefox` (a browser where you are signed in) |
| Links fail with "no formats" / "unsupported" | `uv run cutify update-downloader` |
