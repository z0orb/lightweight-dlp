# Contributing

## Workflow

- `main` always passes lint and tests.
- Each phase from `docs/spec/phases/` is built on its own branch, `phase/<n>-<slug>`, and merged into
  `main` with `git merge --no-ff` once all of its acceptance criteria pass.
- Phases run in order 0 → 7 (local track); Phases 8–9 (VPS track) run when the VPS is bought.
- Milestone tags: `v0.1.0` (local MVP, after Phase 3), `v0.2.0` (runs in Docker locally, after
  Phase 4), `v1.0.0` (feature-complete, after Phase 7); the VPS track gets the next minor version.

## Commit messages — Conventional Commits

```
type(scope): short imperative subject

Optional body explaining why.
```

| Types | `feat` `fix` `perf` `refactor` `docs` `test` `build` `ci` `chore` `style` `revert` |
|---|---|
| Scopes | `core` `urls` `probe` `jobs` `api` `ui` `auth` `deploy` `ytdlp` `deps` `spec` |

Breaking changes use `!` (`feat(api)!: ...`) or a `BREAKING CHANGE:` footer.

Commit messages, PR descriptions and tags must not contain AI attribution of any kind.

## Commit hook

The repository ships a `commit-msg` hook that enforces the format above. Enable it once per clone:

```powershell
git config core.hooksPath .githooks
```

## Checks

```powershell
uv run ruff check
uv run ruff format --check
uv run pytest
```
