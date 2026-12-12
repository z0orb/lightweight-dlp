# Phase 0 — Foundation & specs

**Goal:** a repository that any later session can pick up cold: rules, specs, tooling, a running
skeleton and an enforced commit convention.

**Depends on:** nothing. **Branch:** commits directly on `main` (there is no base yet).

## Scope

In:
- `git init` on `main`; `.gitignore`, `.gitattributes` (LF everywhere, CRLF for `.ps1`), `.editorconfig`.
- `README.md`, `CONTRIBUTING.md`, `CLAUDE.md` (hard rules + session protocol); a one-line pointer
  `CLAUDE.md` in the parent folder (outside the repo).
- `.githooks/commit-msg` (Conventional Commits + no AI attribution), enabled with
  `git config core.hooksPath .githooks`, committed with the executable bit.
- uv project: `pyproject.toml` (package `ldlp`, src layout, Python 3.14 pinned via `.python-version`),
  dependencies from ADR-0001, ruff + pytest configuration, `uv.lock`.
- Skeleton: `config.py` (Settings from `LDLP_*`), `app.py` (`create_app()` with `/healthz` and a
  placeholder `index.html`), `__main__.py` (`serve`), `scripts/dev.ps1`.
- Specs: `docs/spec/00–05`, `docs/spec/phases/phase-0..9.md`, `docs/adr/0001–0009`, `docs/progress.md`.

Out: any feature code (probe, jobs, UI).

## Acceptance criteria

- [ ] `uv run pytest` passes (health check test).
- [ ] `uv run ruff check` and `uv run ruff format --check` are clean.
- [ ] `uv run python -m ldlp serve` serves the placeholder page at `http://127.0.0.1:8000` and
      `/healthz` returns `{"status": "ok"}`.
- [ ] `uv run python -c "import yt_dlp; print(yt_dlp.version.__version__)"` prints a version.
- [ ] `deno --version` and `ffmpeg -version` work on the dev machine.
- [ ] The hook rejects `update stuff` and messages containing AI attribution, and accepts
      `feat(core): add x`.

## Commits

`chore: initialize repository` · `chore: add commit-msg hook enforcing conventional commits` ·
`docs(spec): add SDD specification and ADRs` · `build: add uv project and tooling` ·
`feat(core): add app skeleton with health check`
