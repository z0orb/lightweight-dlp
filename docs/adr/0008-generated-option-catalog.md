# ADR-0008 — "All of yt-dlp" through a generated option catalog

- Status: Accepted
- Date: 2026-12-12

## Context

The tool must offer all of yt-dlp's functionality, but yt-dlp has hundreds of options that change
between releases. Hand-mapping each one into the UI would be large, error-prone and quickly outdated.

## Decision

- Generate the catalog from yt-dlp's own parser (`yt_dlp.options.create_parser()`): groups, flags,
  help text, value names, choices and types, cached per yt-dlp version and served lazily to a
  searchable dialog.
- Selected options become an argument list, which `yt_dlp.parse_options()` turns into YoutubeDL
  params — exactly how yt-dlp's own CLI interprets them.
- A deny-list (see `04-security.md`) blocks dangerous options; output paths, cookie file, logger,
  hooks and cache dir are always set by the server.
- A small curated "More options" section covers the common needs without opening the catalog.

## Consequences

- 100 % option coverage with little code; new yt-dlp options appear automatically after an update.
- Help text comes from yt-dlp (English, CLI-oriented); the curated section provides friendlier labels
  for the common cases.
- Depends on `create_parser`/`parse_options`, which are part of yt-dlp's embedding surface but not
  formally frozen; covered by contract tests (ADR-0009).
