# Session handoff log

The baton passed from one Claude session to the next.

- **Start of every session:** read *Current state* and the newest session entry before doing anything else.
- **End of every session** (phase or not, finished or cut short): update *Current state* and add a new
  entry at the top of *Sessions*, using the template at the bottom.

`docs/progress.md` holds the phase status and acceptance records. This file says what each session
did, what it left open, and what the next session needs to know.

---

## Current state

| | |
|---|---|
| Last session | Session 1 — 2026-12-12 (planning, Phase 0, local-first spec change) |
| Branch | `main`, clean, nothing unpushed (no remote configured yet) |
| Phases done | Phase 0 |
| **Next** | **Phase 1 — Link cleanup & probe API** → `docs/spec/phases/phase-1.md` |
| How the tool runs | Not usable yet (placeholder page). Daily use will be Docker Desktop at `http://127.0.0.1:8000` from Phase 4 (ADR-0010) |
| Dev environment | Windows 11, uv 0.13, Python 3.14.10 (uv-managed, outside AppData), Deno 2.9.9, ffmpeg 9.1, Docker Desktop installed (not used yet) |
| Blockers | None. Restart the Claude desktop app once so it picks up the new PATH entries for Deno and ffmpeg |

---

## Sessions (newest first)

### Session 1 — 2026-12-12 — Planning, Phase 0, local-first spec change

**Goal:** turn the idea (a lightweight, audio-first web GUI for yt-dlp) into a phased SDD plan, then
build Phase 0.

**What was done**
1. **Stack chosen.**
   - Compared three stacks: Go + plain JS; Python with yt-dlp as a library; Bun/Node + Svelte.
   - The user chose **Python (Starlette) + yt-dlp as a library**, **built-in password login** and
     **Docker Compose + Caddy** (ADR-0001).
   - Research showed that yt-dlp now needs **Deno ≥ 2.3 + yt-dlp-ejs** for YouTube, and that YouTube
     often blocks **datacenter IPs** with bot checks (handled in Phase 5).
2. **SDD plan approved.** The plan file lives outside the repo
   (`~/.claude/plans/create-an-sdd-style-stateless-eclipse-…md`). It was written into the repo as
   `docs/spec/` (00–05 + per-phase specs) and `docs/adr/`, which are authoritative from now on.
3. **Phase 0 built:**
   - Repo at `C:\Projects\Lightweight-dlp\lightweight-dlp`, plus a one-line pointer `CLAUDE.md` in the
     parent folder (outside the repo).
   - `.githooks/commit-msg`, which enforces Conventional Commits and rejects AI attribution
     (12/12 test cases pass).
   - uv project (Python 3.14 pinned), app skeleton (`config.py`, `app.py` with `/healthz`, `python -m ldlp serve`).
   - 26 tests passing, ruff clean.
4. **Dev tools installed via winget:** Deno 2.9.9 and ffmpeg 9.1. yt-dlp's debug header detects both.
5. **Spec change — local-first in Docker (ADR-0010).**
   - The user decided that until a VPS is bought, the tool runs on their own PC at localhost, and that
     the local run also uses Docker "to keep things tidy".
   - Result: a new **Phase 4 — Container & local deployment**; login and VPS deployment became the
     **VPS track (Phases 8–9)**; login is switched by `LDLP_AUTH`; a Host/Origin safety baseline moved
     into Phase 3.
   - Phases were renumbered: 0–3 unchanged, new 4, old 6→5, old 7→6, old 8→7, old 4→8, old 5→9.
6. Created this handoff log and made reading/updating it mandatory in `CLAUDE.md`.

**Commits:** `135e129` chore: initialize repository · `e993562` chore: add commit-msg hook enforcing
conventional commits · `7509306` docs(spec): add SDD specification and ADRs · `bcc337a` build: add uv
project and tooling · `467d36a` feat(core): add app skeleton with health check · `eba51a5` docs(spec):
use httpx2 for the starlette test client · `78dd97a` docs: record phase 0 results · `f6802dd`
docs(spec): run locally in docker until the vps exists · `da4e52a` docs: record tool installs and the
new phase order · plus the commit adding this file.

**Decisions by the user**
- Conventional Commits; **no AI attribution anywhere** (commits, pushes, PRs).
- One session per phase.
- Local use until the VPS is bought, in Docker.

**Gotchas found**
- **uv + the Claude desktop app:** uv-managed Pythons under `%APPDATA%` get a broken junction because
  the app keeps a private copy of AppData. Python lives in `%USERPROFILE%\.local\share\uv\python`.
  Set `UV_PYTHON_INSTALL_DIR` to that path before any uv command that might install a Python; the
  existing `.venv` needs nothing.
- **`httpx2`:** Starlette 1.10 deprecates `httpx` for `TestClient`; the dev dependency is `httpx2`.
- **PATH:** winget added Deno and ffmpeg to the *user* PATH as package folders, not via the WinGet
  `Links` folder. Already-running apps need a restart to see them.
- **Browser preview:** the preview tool only reads `.claude/launch.json` from the session's *starting*
  folder. The repo has one (`ldlp-dev`), so open sessions in the repo folder to use it.

**Left open:** nothing in scope. Phase 0's acceptance criteria are all met (see `docs/progress.md`).

**Next session:** restart the Claude app, open a session in `C:\Projects\Lightweight-dlp\lightweight-dlp`,
prompt *"Implement Phase 1 per docs/spec/phases/phase-1.md"*. Phase 1 needs network access for the
live YouTube check and for recording the fixtures.

---

## Entry template

```markdown
### Session N — YYYY-MM-DD — <phase or topic>

**Goal:** <what this session set out to do>

**What was done**
1. …

**Commits:** `<hash>` <subject> · …

**Decisions by the user:** <anything the user decided or changed; "none">

**Gotchas found:** <surprises, workarounds, environment quirks; "none">

**Left open:** <unfinished items, failing checks, known bugs — or "nothing">

**Next session:** <exact next step and prompt>
```
