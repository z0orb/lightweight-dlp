# ADR-0011 — Optional PO-token provider (bgutil) as an image-baked yt-dlp plugin

- Status: Accepted
- Date: 2026-12-13

## Context

YouTube increasingly asks clients for a *proof-of-origin token* (PO token), mostly from datacenter
IP addresses. yt-dlp has a provider framework for these tokens but generates none itself. The
[bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider) project ships
two parts: an HTTP server that makes tokens (a Node.js container, ~85 MB idle) and a yt-dlp plugin
that asks that server. Phase 5 makes this available but off by default: the tool runs on a home IP
now, where tokens are rarely needed, and the server costs memory (NFR-P1/P6).

The plugin is a runtime addition to yt-dlp, so hard rule 4 asks for an ADR.

## Decision

- **Plugin:** `bgutil-ytdlp-pot-provider` 2.0.2, a pure-Python wheel with no dependencies, unpacked
  in the image to `/app/yt-dlp-plugins` (the wheel's SHA-256 is checked at build time). It is
  **not** a project dependency: it isn't in `pyproject.toml`, the venv or the dev environment.
- **Only when configured:** `python -m ldlp` appends the folder to `sys.path` only when
  `LDLP_POT_PROVIDER_URL` is set. Without it, yt-dlp never sees the plugin (no extra imports, no
  attempts to reach a server that isn't there).
- **Server address:** `ytdlp/base.py` passes `extractor_args = {"youtubepot-bgutilhttp":
  {"base_url": [LDLP_POT_PROVIDER_URL]}}` to every `YoutubeDL`.
- **Server:** the compose service `pot-provider` (`brainicism/bgutil-ytdlp-pot-provider:2.0.2`,
  pinned by digest) in the profile `pot`, limited to 256 MB / 0.5 CPU, not published on any port.
  Turned on with `COMPOSE_PROFILES=pot` and `LDLP_POT_PROVIDER_URL=http://pot-provider:4416` in
  `deploy/.env`.
- The plugin stays outside `<data>/pylib`, so an in-app yt-dlp update or reset doesn't touch it.

## Consequences

- Zero cost when off; ~85 MB for the provider container when on (measured idle in Phase 5).
- The plugin and server versions move together and are bumped by editing the Dockerfile and
  compose file (pinned, like ffmpeg and Deno). A yt-dlp update can in theory break the plugin's
  provider API; then the plugin is bumped too.
- With the plugin loaded, yt-dlp's verbose log lists `bgutil:http` (external) and the two script
  providers as unavailable (the image doesn't ship their scripts); that's expected.
