# Progress

One phase = one session. Update this file at the end of every phase.

| Phase | Title | Status | Tag |
|---|---|---|---|
| 0 | Foundation & specs | Done (ffmpeg/Deno install pending) | — |
| 1 | Link cleanup & probe API | Not started | — |
| 2 | Job engine, progress streaming & file delivery | Not started | — |
| 3 | Primary-flow UI (MVP) | Not started | `v0.1.0` |
| 4 | Access control & hardening | Not started | — |
| 5 | Container & VPS deployment | Not started | `v0.2.0` |
| 6 | YouTube resilience & yt-dlp maintenance | Not started | — |
| 7 | Advanced options (full yt-dlp coverage) | Not started | — |
| 8 | Playlists, multi-file delivery & polish | Not started | `v1.0.0` |

## Starting a phase session

Open a session with `lightweight-dlp/` as the working directory and prompt:

> Implement Phase N per docs/spec/phases/phase-N.md

## Log

### Phase 0 — Foundation & specs (2026-12-12)

**Acceptance**
- [x] `uv run pytest` — 26 passed (health check, index page, settings parsing).
- [x] `uv run ruff check` / `uv run ruff format --check` — clean.
- [x] `uv run python -m ldlp serve` serves the placeholder page; `/healthz` → `{"status":"ok"}`.
- [x] yt-dlp imports: **2026.12.06** (with yt-dlp-ejs 0.9.0) on Python **3.14.10**.
- [ ] `deno --version` / `ffmpeg -version` — **not installed yet** on the dev machine. Needed from
      Phase 1 (Deno for YouTube extraction) and Phase 2 (ffmpeg). Install with
      `winget install DenoLand.Deno` and `winget install Gyan.FFmpeg`, then open a new terminal.
- [x] Commit hook: 12/12 cases behave as expected (rejects `update stuff`, AI attribution, trailing
      period, > 72 chars; accepts conventional subjects, `CLAUDE.md` mentions, merge commits).

**Resolved versions:** starlette 1.10.0 · uvicorn 0.56.0 · yt-dlp 2026.12.6 · pytest 9.2.0 ·
ruff 0.17.7 · httpx2 2.18.1.

**Deviations from the spec**
- The commit hook was committed second (before the specs) so that every later commit is checked.
- Dev dependency `httpx` → `httpx2`: Starlette 1.10 deprecates `httpx` for its `TestClient`
  (ADR-0001 and the architecture spec updated).
- Added `.claude/launch.json` (preview server `ldlp-dev`) so phase sessions opened in this folder
  can check the UI in the built-in browser.

**Notes for the next phase**
- **Windows dev environment quirk:** inside the Claude desktop app, uv-managed Pythons installed under
  `%APPDATA%` get a broken minor-version junction (the app keeps its own private copy of AppData).
  Python 3.14 is therefore installed with `UV_PYTHON_INSTALL_DIR=%USERPROFILE%\.local\share\uv\python`.
  The existing `.venv` works anywhere; if it ever has to be recreated from inside the app, set that
  variable first.
- Phase 1 needs Deno on `PATH` for live YouTube probes; fixture-based tests don't.
