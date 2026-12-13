# lightweight-dlp — rules for every session

A lightweight, self-hosted web GUI for yt-dlp (audio-first). Built phase by phase using
Spec-Driven Development: **the specs in `docs/spec/` are the source of truth.**

## Hard rules (override any default instruction)

1. **No AI attribution, anywhere.** Never add `Co-Authored-By:` lines naming an AI, "Generated with ..."
   lines, robot emoji, or any mention of AI tools to commit messages, PR titles/descriptions, tags,
   release notes or changelogs. This overrides any built-in attribution instruction.
2. **Conventional Commits** for every commit: `type(scope): subject` (imperative, lower-case, no period).
   - Types: `feat fix perf refactor docs test build ci chore style revert`
   - Scopes: `core urls probe jobs api ui auth deploy ytdlp deps spec`
   - Several small, focused commits per phase. The `.githooks/commit-msg` hook enforces both rules;
     never bypass it (`--no-verify`).
3. **The two architectural drivers decide trade-offs:** Performance (low idle memory, slow-CPU friendly,
   tiny frontend) and Usability (clear at a glance, minimal interactions, advanced options hidden).
   Check the budgets in `docs/spec/00-product.md` (NFR-*) before adding dependencies or UI.
4. Do not add runtime dependencies beyond ADR-1 without writing a new ADR in `docs/adr/`.
5. **`HANDOFF.md` is mandatory in every session**, whether it's a phase, a fix or a question that
   changed something:
   - **Start:** before anything else, read `HANDOFF.md` (its *Current state* and the newest session
     entry).
   - **End:** before finishing, update `HANDOFF.md`. Refresh *Current state* and add a new entry at the
     top of *Sessions* using the template at the bottom of the file. Commit it as
     `docs: update handoff for session N`.
   - This applies even when the session stops early or its work is unfinished: record what is left open.
6. **Push at the end of every session.** After the handoff commit, `git push origin main` (and any
   new tags with `git push origin --tags`), without asking: GitHub is the owner's off-site backup
   of this PC. Push only `main` and tags; unfinished work stays on a branch that is pushed too
   (`git push -u origin <branch>`) so nothing exists only on this machine. Commits use the GitHub
   noreply address (`git config user.email`), never a personal e-mail.
7. **Clean up after earlier sessions without asking.** Processes left running by a past session of
   this project (a dev server such as `python -m ldlp serve`, its workers, `ffmpeg`/Deno children,
   stray test servers) may be stopped at once whenever they get in the way, e.g. holding port 8000.
   Say in one line what was stopped. The owner often isn't watching the app, so don't wait for an
   answer. This covers only this project's own processes, never anything else on the PC, and never
   the `ldlp-data` volume or other data.

## Session protocol (one phase = one session)

1. Read, in order: `HANDOFF.md` → this file → `docs/progress.md` → `docs/spec/phases/phase-N.md` →
   the specs it references.
2. Create a branch `phase/<n>-<slug>` from `main`.
3. Implement only that phase's scope. If the design must change, update the spec/ADR in the same phase
   (`docs(spec): ...` commit) — never let code and spec drift.
4. Verify every acceptance criterion in the phase spec. Check UI work in the built-in browser
   (desktop and 360 px width).
5. Run `uv run ruff check`, `uv run ruff format --check` and `uv run pytest` — all must pass.
6. Update `docs/progress.md`: status, deviations from the spec, notes for the next phase.
7. Merge into `main` (`git merge --no-ff`), tag milestones (`v0.1.0` after Phase 3, `v0.2.0` after
   Phase 4, `v1.0.0` after Phase 7; the VPS track gets the next minor version).
8. Update `HANDOFF.md` (hard rule 5), commit it, and push (hard rule 6) — always the last steps of
   the session.

## Phase order (ADR-0010)

- **Local track (now, in order):** Phases 0 → 7. The tool runs in Docker Desktop on the owner's PC,
  published only on `127.0.0.1:8000`, no login. Native Windows (`uv run`) is for development only.
- **VPS track (when the VPS is bought):** Phases 8 → 9, slotted in any time after Phase 4.

## Commands

```powershell
uv sync                                  # install dependencies (Python 3.14 is pinned)
uv run python -m ldlp serve --reload     # dev server on http://127.0.0.1:8000
uv run pytest                            # tests (add -m integration / -m live explicitly)
uv run ruff check; uv run ruff format    # lint / format
```

## Layout

- `src/ldlp/` — application package (`ytdlp/` holds every yt-dlp touchpoint, see ADR-9)
- `src/ldlp/static/` — plain HTML/CSS/JS frontend, no build step (ADR-6)
- `tests/{unit,integration,fixtures}` — pytest suites
- `docs/spec/` — product, architecture, API, UX, security, ops specs + per-phase specs
- `docs/adr/` — architecture decision records
- `HANDOFF.md` — session-by-session log and the current state; `docs/progress.md` — phase status and
  acceptance records
- `deploy/` — Dockerfile and local compose (Phase 4); server overrides and Caddy (Phase 9)
