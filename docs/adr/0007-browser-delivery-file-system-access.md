# ADR-0007 — Browser delivery: File System Access API with a download fallback

- Status: Accepted
- Date: 2026-12-12

## Context

The user's flow is: press Download → the browser asks where to save → progress → "Download
complete". The server must first download and convert the file, so a plain download link can only
open the save dialog at the end, and the page can't tell when the browser finished saving.

## Decision

- **Chromium (the user's Thorium):** in the Download click handler, call `showSaveFilePicker()` first
  (it needs the click's user activation), using the title and the chosen option's extension as the
  suggested name. Then create the job, follow its progress, and when it is ready `fetch()` the file
  and pipe it through a byte-counting `TransformStream` into the chosen file. "Download complete"
  means the file is really on disk.
- **Fallback** (no API, or not a secure context): when the job is ready, click a hidden
  `<a href=file_url download>`; the browser's own save dialog appears (Thorium is set to ask), and
  the server emits `delivered` once it has sent the last byte, which the page shows as complete.
- The file endpoint always sends `Content-Disposition: attachment` with an RFC 5987 UTF-8 file name.
- Production runs on HTTPS (Caddy); `localhost` counts as secure in development.

## Consequences

- Matches the user's step order exactly in Chromium, with a true transfer progress bar.
- Requires HTTPS in production for the primary path (already planned).
- Playlists (Phase 7) reuse the idea with `showDirectoryPicker()`.
