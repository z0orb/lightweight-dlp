# Phase 7 — Advanced options (full yt-dlp coverage)

**Goal:** every yt-dlp option is reachable from the UI, safely, without cluttering the primary flow.

**Depends on:** Phase 6. **Branch:** `phase/7-advanced`.
**Read first:** `00-product.md` (FR-11, FR-15, NFR-P3, NFR-U3), `03-ux.md`, `04-security.md` (option
guard), `02-api.md`, ADR-0008.

## Scope

In:
- `ytdlp/catalog.py` — walk `yt_dlp.options.create_parser()` option groups and options; emit JSON
  `{version, groups:[{title, options:[{flags, dest, help, metavar, choices, type, takes_value, denied, reason}]}]}`;
  cache in `/data/cache/catalog-<yt-dlp version>.json`; `python -m ldlp dump-options`.
- `GET /api/options/catalog` with `ETag` = yt-dlp version and long caching.
- `POST /api/options/validate {argv}` → `yt_dlp.parse_options(argv)` + deny-list → normalized argv or
  per-option errors.
- Option guard in `ytdlp/params.py`: user argv → YoutubeDL params, deny-list enforced, server-controlled
  keys always overwritten. UI-chosen format/conversion wins over conflicting raw options unless the
  user enables "Let advanced options override the format".
- **Curated "More options"** under the format list (≤ 6 controls):
  1. Cover art & metadata (on by default)
  2. Trim: start / end time (`download_sections`)
  3. Remove non-music parts (SponsorBlock remove: `music_offtopic`, `sponsor`, `intro`, `outro`, `selfpromo`)
  4. File name: presets (`Title`, `Artist - Title`, `Channel - Title`) + custom template
  5. Subtitles (video only): languages, embed or separate file
  6. Split by chapters
- **"All yt-dlp options" dialog:** lazy-loaded catalog, client-side search over flags and help text,
  typed inputs (boolean / text / number / choice), selected options as removable chips, raw-flags box
  (split like a shell, validated live), named presets in localStorage, Reset.

Out: playlists (P8).

## Acceptance criteria

- [ ] The catalog lists every option yt-dlp's parser has (count matches); denied options are shown
      disabled with the reason.
- [ ] Search over the full catalog responds in < 16 ms.
- [ ] Output files have embedded tags and cover art (verified with ffprobe/mutagen in tests);
      trim and SponsorBlock removal produce the expected output.
- [ ] `--exec "rm -rf /"` and `-o /etc/x` are rejected with a reason; `--audio-quality 0` is accepted.
- [ ] The first-load budget (≤ 30 KB) is unchanged; the catalog loads only when the dialog opens.
- [ ] Presets save and restore.
- [ ] Lint, format and tests pass.

## Commits (suggested)

`feat(ytdlp): generate option catalog from yt-dlp parser` · `feat(api): add option catalog and validate endpoints` ·
`feat(ytdlp): enforce option deny-list and server-controlled params` · `feat(ui): add curated more-options section` ·
`feat(ui): add searchable all-options dialog with presets` · `test(ytdlp): cover option guard and catalog`
