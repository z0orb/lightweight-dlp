# 02 — HTTP API contract

Status: **Accepted** (2026-12-12). Same-origin JSON API used only by the bundled frontend.

## Conventions

- Request and response bodies are JSON (`Content-Type: application/json`), UTF-8.
- After Phase 8 every endpoint except `/healthz`, `/login` and login assets requires a valid session;
  unauthenticated API calls get `401`.
- Requests that change state (`POST`, `PUT`, `DELETE`) must carry an `Origin` (or `Referer`) matching
  the host (Phase 8).
- Errors always use this shape, with an HTTP status of 4xx/5xx:

```json
{ "error": { "code": "bot_check", "message": "YouTube wants this server to prove it isn't a bot.", "hint": "Add a cookies file in Settings, or try again later." } }
```

  An optional `"detail"` carries the raw yt-dlp message (≤ 500 characters) for the error's
  "Details" view.

## Endpoints

### `GET /healthz`
`200 {"status": "ok"}`. No authentication. Used by Docker's healthcheck.

### `POST /api/probe` (Phase 1)

Request:
```json
{ "url": "https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3", "playlist": false }
```

Optional `"lang": "de"` asks for the audio options of another audio language (one of `languages[].code`).
It is answered from the cache without a new extraction; an unknown code falls back to the default.

Response `200`:
```json
{
  "probe_id": "p_9f2c…",
  "canonical_url": "https://www.youtube.com/watch?v=FUyIG3jXTwg",
  "playlist_hint": { "id": "RDFUyIG3jXTwg", "is_mix": true },
  "kind": "video",
  "meta": { "id": "FUyIG3jXTwg", "title": "…", "channel": "…", "duration": 222,
            "thumbnail": "https://i.ytimg.com/vi/FUyIG3jXTwg/mqdefault.jpg" },
  "audio": [
    { "id": "a:orig:251", "label": "Opus · 160 kbps", "detail": "Original quality, no conversion",
      "ext": "opus", "size": 4089012, "size_estimated": false, "best": true, "group": "primary" },
    { "id": "a:mp3:320", "label": "MP3 · 320 kbps", "detail": "Converted, plays everywhere",
      "ext": "mp3", "size": 8880000, "size_estimated": true, "best": false, "group": "primary" }
  ],
  "video": [
    { "id": "v:1080:mp4", "label": "1080p60", "detail": "H.264 + AAC", "ext": "mp4",
      "size": 98000000, "size_estimated": false, "best": true, "group": "primary",
      "alt": { "mkv": { "detail": "AV1 + Opus", "size": 61000000, "size_estimated": false },
               "webm": { "detail": "VP9 + Opus", "size": 72000000, "size_estimated": false } } }
  ],
  "containers": ["mp4", "mkv", "webm"],
  "languages": [],
  "lang": null,
  "warnings": []
}
```

- `group`: `primary` rows are shown by default (≤ 5), `more` rows sit behind "More formats".
- `size` is in bytes; it is `null` only when neither a file size nor a duration is known (some direct
  file links). `size_estimated: true` means the UI prefixes it with "~".
- Audio rows: the best original stream (`best: true`, always first), the best AAC stream when it
  differs, MP3 320/192 (all `primary`), then other original streams and the remaining conversions
  (`more`). A conversion to a codec that already exists as an original stream is left out.
- Video rows: one per resolution, highest first and `best`. `id`, `detail` and `size` are for MP4;
  `alt` holds the same for MKV and WebM (`null`: that container isn't available at this resolution,
  e.g. no VP9 stream for WebM). The client swaps the id's container part when the user picks one.
  A file whose codecs are unknown (direct links) gets a single row `v:best:<ext>` and
  `containers: ["<ext>"]` (kept as it is, no remux).
- Several audio languages: `languages` lists them (`[{ "code": "en", "label": "English",
  "original": true }, …]`, original first), `lang` is the language the audio rows are for (the original
  by default). Otherwise `languages` is `[]` and `lang` is `null`. Phase 2: jobs take the chosen
  language as `options.lang` for converted audio and video rows (original-stream ids already name it).
- `warnings`: up to 5 yt-dlp warnings, as plain strings.
- `kind: "playlist"` responses (Phase 7) add `playlist: {id, title, count, items:[{index,id,title,duration}]}`
  and use generic audio/video options.
- Errors: `400 invalid_url` / `bad_request`, `422` for extraction failures (codes below) and for
  playlist links until Phase 7 (`playlist_unsupported`, also for `"playlist": true`), `502 network`,
  `503 busy` with `Retry-After: 5` if too many extractions are waiting (4 per probe thread).

### `POST /api/jobs` (Phase 2)

Request:
```json
{ "probe_id": "p_9f2c…", "option_id": "a:orig:251",
  "options": { "embed_meta": true, "embed_thumb": true } }
```
`url` may be sent instead of `probe_id` (forces a fresh extraction). Phase 6 adds `trim`,
`sponsorblock`, `filename_tpl`, `argv`; Phase 7 adds `items`.

Response `202`:
```json
{ "job_id": "j_Qm9…", "events_url": "/api/jobs/j_Qm9…/events",
  "file_url": "/api/jobs/j_Qm9…/file", "suggested_name": "Song title.opus" }
```

Errors: `404 probe_expired` (client re-probes), `422 invalid_option`, `507 disk_full`.

### `GET /api/jobs/{id}` (Phase 2)
Snapshot: `{job_id, state, stage, progress:{pct,bytes,total,speed,eta}, position, filename, size, error}`.

### `GET /api/jobs/{id}/events` (Phase 2) — Server-Sent Events

`Content-Type: text/event-stream`, `Cache-Control: no-cache`. Each event has an increasing `id:`;
a reconnect with `Last-Event-ID` replays missed events from the job's ring buffer (last 500 events).
A `: ping` comment is sent every 15 s. Progress events are throttled to ≤ 4 per second.

| Event | Data |
|---|---|
| `state` | `{ "state": "queued", "position": 1 }` |
| `stage` | `{ "stage": "downloading", "label": "Downloading from YouTube" }` |
| `progress` | `{ "stage": "downloading", "pct": 42.1, "bytes": 1720000, "total": 4089012, "speed": 1250000, "eta": 2 }` |
| `log` | `{ "level": "info", "msg": "[youtube] FUyIG3jXTwg: Downloading webpage", "ts": 1765540000.12 }` |
| `ready` | `{ "filename": "Song title.opus", "size": 4120000, "file_url": "/api/jobs/…/file" }` |
| `delivered` | `{}` |
| `error` | `{ "code": "network", "message": "…", "hint": "…" }` |
| `cancelled` | `{}` |

Stage values: `queued`, `preparing`, `downloading`, `processing`, `ready`. The `label` is the
user-facing text (see `03-ux.md`), e.g. "Converting to MP3", "Adding cover art & tags".

### `GET /api/jobs/{id}/file` (Phase 2)
Streams the finished file: `Content-Disposition: attachment; filename="<ascii fallback>";
filename*=UTF-8''<percent-encoded>` (RFC 6266 / RFC 5987), `Content-Length`, `Content-Type` by extension.
Emits `delivered` on the job's event stream when the last byte is written. `409` if not ready,
`410` if expired.

### `DELETE /api/jobs/{id}` (Phase 2)
Cancels a running/queued job (kills the worker's process group: SIGTERM, SIGKILL after 3 s) or
discards a finished one. Deletes the job folder. `204`.

### Later phases
| Endpoint | Phase |
|---|---|
| `GET /login`, `POST /login`, `POST /logout` | P8 |
| `GET /api/system` (versions, update availability, disk free), `GET/PUT /api/system/settings`, `PUT/DELETE /api/system/cookies`, `POST /api/system/ytdlp/update`, `POST /api/system/ytdlp/reset`, `POST /api/system/proxy-test` | P5 |
| `GET /api/options/catalog` (ETag = yt-dlp version), `POST /api/options/validate` | P6 |
| `GET /api/jobs/{id}/items/{n}/file`, `GET /api/jobs/{id}/zip` | P7 |

## Error codes

| Code | HTTP | Message (shown to the user) | Hint |
|---|---|---|---|
| `bad_request` | 400 | The request was malformed. | Reload the page and try again. |
| `invalid_url` | 400 | That doesn't look like a link. | Paste a full link starting with https:// |
| `playlist_unsupported` | 422 | Playlist links aren't supported yet. | Paste a link to a single video. (until Phase 7) |
| `unsupported` | 422 | yt-dlp doesn't support this site or link. | Check the link, or try the page the video is on. |
| `unavailable` | 422 | This video isn't available. | It may have been removed or blocked. |
| `private` | 422 | This video is private. | Only the uploader can see it. |
| `age_restricted` | 422 | YouTube requires sign-in for this video (age restricted). | Add a cookies file in Settings. |
| `bot_check` | 422 | YouTube wants this server to prove it isn't a bot. | Add a cookies file or a proxy in Settings, or try again later. |
| `not_started` | 422 | This live stream or premiere hasn't started yet. | Try again once it has started. |
| `geo_blocked` | 422 | This video isn't available in the server's country. | Set a proxy in Settings. |
| `network` | 502 | Couldn't reach the site. | Check the server's connection and try again. |
| `too_large` | 422 | The file is larger than the server's limit. | Pick a smaller format. |
| `disk_full` | 507 | The server is low on disk space. | Try again later or free up space. |
| `busy` | 503 | The server is busy getting other videos. | Try again in a moment. |
| `probe_expired` | 404 | The video info has expired. | The page fetches it again automatically. |
| `invalid_option` | 422 | That option isn't allowed. | See the reason next to the option. |
| `cancelled` | — | Download cancelled. | — |
| `internal` | 500 | Something went wrong on the server. | Open Details and copy the log. |
