# ADR-0001 — Python + Starlette with yt-dlp as a library

- Status: Accepted
- Date: 2026-12-12

## Context

The tool must be lightweight on a cheap VPS (Performance driver) and expose all of yt-dlp's
functionality. yt-dlp is a Python program, and YouTube support additionally needs Deno and ffmpeg
whatever the web stack is. Three stacks were considered:

| Option | Idle memory | Notes |
|---|---|---|
| Go backend + plain JS, yt-dlp as a subprocess | ~10–15 MB | Smallest footprint, single binary; progress parsed from CLI output |
| **Python (Starlette) with yt-dlp as a library** + plain JS | ~70–100 MB est. | Native access to `YoutubeDL`, progress hooks and the option parser |
| Bun/Node + Hono + Svelte | ~40–60 MB | Shared TypeScript types; needs a build step and a second heavy runtime |

## Decision

Use **Python 3.14, Starlette and uvicorn[standard]**, with yt-dlp imported as a library. No FastAPI
or pydantic. Runtime dependencies: `starlette`, `uvicorn[standard]`, `yt-dlp[default]`. Dev:
`pytest`, `httpx2` (Starlette's test client transport), `ruff`. Managed with **uv** (lockfile, pinned interpreter). Python 3.14 rather
than 3.15 so every dependency has published builds.

## Consequences

- Direct access to `extract_info`, progress/postprocessor hooks, `build_format_selector`,
  `parse_options` and the option parser — no output parsing, full option coverage (ADR-0008).
- Higher idle memory than Go; mitigated by isolating downloads in worker processes (ADR-0002) and a
  bounded probe cache. Verified against NFR-P1/P2 in Phase 4 (local container under VPS-like limits).
- yt-dlp updates need a process restart; handled by the in-app updater (Phase 5).
- New runtime dependencies require a new ADR.
