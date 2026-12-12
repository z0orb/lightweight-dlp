# ADR-0009 — Isolate every yt-dlp touchpoint in `ldlp/ytdlp/`

- Status: Accepted
- Date: 2026-12-12

## Context

yt-dlp is updated often to keep up with YouTube. Its `YoutubeDL` params are a documented embedding
API, but helpers we rely on (`build_format_selector`, `parse_options`, `create_parser`, info-dict
fields, hook payloads) can change between releases.

## Decision

- Only modules under `src/ldlp/ytdlp/` (and the worker entry point that calls them) import `yt_dlp`.
- They expose small, typed functions/objects to the rest of the app (probe summary, option list,
  params builder, error mapping, catalog).
- Contract tests run those functions against recorded info-JSON fixtures in `tests/fixtures/`, so an
  incompatible yt-dlp update fails tests immediately.

## Consequences

- yt-dlp breakage is contained to one package with tests pointing at the exact contract that changed.
- Fixtures must be re-recorded occasionally (script in `scripts/`), stripped of URLs and bulky fields.
