# ADR-0012 — Cache YouTube's preprocessed player for the challenge solver

- Status: Accepted
- Date: 2026-12-13

## Context

yt-dlp solves YouTube's JavaScript challenges (the `n` and signature functions) by running
yt-dlp-ejs in Deno. Every solve first *preprocesses* YouTube's player script (~2.5 MB of
JavaScript) into a smaller program. Phase 7 measured what that costs in the container (yt-dlp
2026.12.12, Deno 2.9.9):

| | Deno peak RSS | Solve time |
|---|---|---|
| Every solve today (player preprocessed each time) | 362–378 MB | 6–8 s |
| `DENO_V8_FLAGS=--optimize-for-size` | ~276 MB | ~7.5 s |
| `--max-old-space-size=128` (or lower) | — | the solve fails |
| Preprocessed player cached, second and later solves | **127 MB** | **~3 s** |

This was invisible until now: a single-video job reuses the probe's info and never runs Deno, and
earlier phases measured memory *after* a probe. Every probe, though, peaks at ~390 MB working set
(server + Deno), and a playlist (Phase 7) runs a solve for every item inside its job: the
container's working set reached 444 MB of its 512 MB limit (NFR-P2: ≤ 300 MB).

yt-dlp can keep the preprocessed player in its cache folder, but ships with that switched off
(`EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = False`) "as files are large and we do not support
rotation": each player version is a ~5 MB file that yt-dlp never deletes.

## Decision

- `ldlp.ytdlp.base` sets `EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE = True` when it is imported
  (both the server and the worker processes import it). If a yt-dlp version renames or drops the
  switch, nothing happens: the attribute is only set when it exists.
- The cache lives where yt-dlp's cache already is: `<data>/cache/challenge-solver/player,….json`.
- The janitor keeps the newest two cached players (by modification time) on every sweep, so the
  folder stays at ~10 MB however often YouTube rotates its player.
- No V8 heap limit: a cap low enough to matter makes the solver fail when YouTube's player grows.

## Consequences

- After the first solve for a player version, probes and playlist items peak ~240 MB lower and
  solve ~3 s faster. The first solve after YouTube ships a new player (every few days) still
  costs the full ~370 MB once.
- The setting is a private yt-dlp attribute: an in-app yt-dlp update could change it. The unit test
  `test_player_cache_is_enabled` fails if it disappears, and the old behaviour (no cache) is the
  fallback, never an error.
- Two processes writing the same cache file at once is safe: yt-dlp writes its cache files
  atomically (temporary file + rename).
