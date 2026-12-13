# 02 — HTTP API contract

Status: **Accepted** (2026-12-12). Same-origin JSON API used only by the bundled frontend.

## Conventions

- Request and response bodies are JSON (`Content-Type: application/json`), UTF-8.
- After Phase 8 every endpoint except `/healthz`, `/login` and login assets requires a valid session;
  unauthenticated API calls get `401`.
- Every request needs an allowed `Host` (`127.0.0.1`, `localhost`, `LDLP_ALLOWED_HOSTS`), else
  `400 bad_host`. Requests that change state (`POST`, `PUT`, `PATCH`, `DELETE`) must carry an
  `Origin` (fallback `Referer`) whose host and port equal the `Host` header, else
  `403 forbidden_origin`; a request with neither is refused too. API `POST`s need
  `Content-Type: application/json` (parameters such as `charset` are fine), else
  `415 unsupported_media_type`. Preflight (`OPTIONS`) requests are never answered (`405`).
  Phase 3, `web/security.py`; see `04-security.md` → Local mode.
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
`"playlist": true` (Phase 7) lists the playlist a video link belongs to (its `list=`) instead of the
video; a link without one is `400 bad_request`. A playlist link (`/playlist?list=…`) is listed
without it.

Response `200`:
```json
{
  "probe_id": "p_9f2c…",
  "canonical_url": "https://www.youtube.com/watch?v=FUyIG3jXTwg",
  "playlist_hint": { "id": "RDFUyIG3jXTwg", "is_mix": true },
  "kind": "video",
  "meta": { "id": "FUyIG3jXTwg", "title": "…", "channel": "…", "duration": 222,
            "thumbnail": "https://i.ytimg.com/vi/FUyIG3jXTwg/mqdefault.jpg",
            "artist": null, "track": null },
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
- `meta.artist` / `meta.track` (Phase 6): YouTube Music's fields when present, for the "Artist -
  Title" name the save dialog suggests.
- `playlist_hint` is only set for a video (`kind: "video"`) whose link carried a `list=`.
- Errors: `400 invalid_url` / `bad_request`, `422` for extraction failures (codes below),
  `502 network`, `503 busy` with `Retry-After: 5` if too many extractions are waiting (4 per probe
  thread).

#### Playlists (Phase 7)

A playlist is listed flat (`extract_flat: "in_playlist"`): yt-dlp reads the list, not its items.
At most 1000 items are listed (an auto-generated mix: 50, since YouTube's mixes never end). The
listing link: `https://www.youtube.com/playlist?list=<id>`; a mix (`RD…`) keeps its seed video,
`https://www.youtube.com/watch?v=<id>&list=<RD…>` (YouTube refuses `/playlist?list=RD…`).

```json
{
  "probe_id": "p_Lq0…",
  "canonical_url": "https://www.youtube.com/playlist?list=PLHg022HMFzFCJNn0WN7UM0_0uY109bcv2",
  "playlist_hint": null,
  "kind": "playlist",
  "meta": { "id": "PLHg…", "title": "Top 100 Songs 2026 …", "channel": "#MusicPlaylist LIT",
            "duration": 20645, "thumbnail": "https://i.ytimg.com/vi/B402rKl4bUg/mqdefault.jpg",
            "artist": null, "track": null },
  "playlist": {
    "id": "PLHg…", "title": "Top 100 Songs 2026 …", "count": 100, "total": 100, "is_mix": false,
    "items": [ { "index": 1, "id": "B402rKl4bUg", "title": "Olivia Rodrigo - the cure …", "duration": 315 } ],
    "durations": [315, 239, null, …]
  },
  "audio": [
    { "id": "a:best:orig", "label": "Best original audio", "detail": "Opus or AAC as uploaded, no conversion",
      "ext": null, "size": 361235000, "size_estimated": true, "best": true, "group": "primary", "kbps": 140 },
    { "id": "a:mp3:320", "label": "MP3 · 320 kbps", "…": "…", "kbps": 320 }
  ],
  "video": [
    { "id": "v:1080:mp4", "label": "1080p", "detail": "Up to 1080p · H.264 + AAC where available",
      "ext": "mp4", "size": …, "size_estimated": true, "best": true, "group": "primary", "kbps": 3500,
      "alt": { "mkv": { "detail": "Up to 1080p · Best codec (AV1 or VP9) + Opus", "size": …, "size_estimated": true },
               "webm": { "…": "…" } } }
  ],
  "containers": ["mp4", "mkv", "webm"], "languages": [], "lang": null, "warnings": []
}
```
- `items`: the first 200 (`index` is the 1-based position); `count` is how many are listed and can
  be downloaded, `total` what the site reports when that is more (a 5000-item list: `count` 1000).
  `durations` has one entry per listed item (`null` when unknown), so the page can estimate any
  selection: `kbps × 125 × seconds` bytes.
- `title` and `duration` can be `null` for items YouTube hides (a private video shows only its id).
- Options are the same for every item: `a:best:orig` (each video's best audio stream, no
  conversion; also valid for single videos), the conversions, and `v:<height>:<container>` for
  2160/1440/1080/720/480/360 ("the best up to that height"). Sizes are estimates over the items
  whose duration is known.

### `POST /api/jobs` (Phase 2)

Request:
```json
{ "probe_id": "p_9f2c…", "option_id": "a:orig:251",
  "options": { "embed_meta": true, "embed_thumb": true, "lang": "de",
               "trim": { "start": 30, "end": 95.5 },
               "sponsorblock": ["music_offtopic", "sponsor", "intro", "outro", "selfpromo"],
               "filename_tpl": "%(artist,uploader).60B - %(track,title,id).100B",
               "subtitles": { "langs": ["en", "de"], "mode": "embed" },
               "split_chapters": false,
               "argv": ["--embed-chapters", "--audio-quality", "0"],
               "override_format": false } }
```
- Send either `probe_id` (the download reuses the probe's info, no second extraction) or `url`
  (cleaned like a probe link; the worker extracts first and the job shows a `preparing` stage).
- `option_id` must be one the video has: an `a:orig:<id>` format that exists, a conversion from
  the table, a `v:<height>:<container>` height that exists, or the file's own `v:best:<ext>`.
- `options` (all optional; unknown keys are `invalid_option`):
  - `items` (Phase 7, playlist probes only): the 1-based item numbers to download, 1–5000 of
    them (default: every listed item). A number that isn't listed, or `items` for a single video,
    is `invalid_option`.
  - `embed_meta` / `embed_thumb`: booleans; default `true` for audio, `false` for video; cover art
    is skipped where the container can't hold it (WAV, WebM).
  - `lang`: an audio language code from the probe, used by converted audio and video rows; falls
    back to the default track if missing.
  - `trim` (Phase 6): `{start, end}` in seconds, either may be `null`; `end` must come after
    `start`, a `start` past the video's end is `invalid_option`. The whole file is downloaded and
    cut afterwards (exact to the audio frame; video cuts land on a keyframe).
  - `sponsorblock` (Phase 6): SponsorBlock categories to cut out (yt-dlp's names). The page sends
    the five non-music ones.
  - `filename_tpl` (Phase 6): a yt-dlp output template without folders; `.%(ext)s` is added when
    missing. The page's presets: `%(artist,uploader).60B - %(track,title,id).100B` and
    `%(channel,uploader).60B - %(title,id).100B`.
  - `subtitles` (Phase 6, video only): `{langs: [1–10 codes], mode: "embed" | "file"}`; uploaded
    subtitles, else YouTube's automatic ones. `file` writes SRT files next to the video.
  - `split_chapters` (Phase 6): one file per chapter, named `NN - Chapter title.ext`; the whole
    file is dropped once its chapters exist.
  - `argv` (Phase 6): the user's yt-dlp flags, checked like `POST /api/options/validate`; any
    problem is `422 invalid_option` with the flag and reason in `message`.
  - `override_format` (Phase 6): the flags' format and conversion (`-f`, `-x`, `--remux-video`…)
    replace the page's choice; otherwise they are ignored.
- **Several files → one ZIP** (Phase 6): when the options make more than one file (`split_chapters`,
  `subtitles.mode: "file"`, or flags that keep extra files such as `--write-info-json`, `-k`,
  `--write-subs`), the job delivers a ZIP (stored, not compressed) named after the video,
  `suggested_name` and `filename` end in `.zip`, and the parts are deleted once it is packed.

Response `202`:
```json
{ "job_id": "j_Qm9…", "events_url": "/api/jobs/j_Qm9…/events",
  "file_url": "/api/jobs/j_Qm9…/file", "suggested_name": "Song title.opus" }
```
`suggested_name` is yt-dlp's output template (`%(title,id).120B.%(ext)s`, or `filename_tpl`, or the
flags' `-o`; valid on Windows) evaluated for the expected extension; `null` for `url` jobs (the
title isn't known yet) and when overriding flags make the extension unknown. The `ready` event's
`filename` is the authoritative name.

**Playlist jobs (Phase 7)** — a `probe_id` of a playlist probe. Only `a:best:orig`, the conversions
and `v:<height>:<container>` are accepted (`invalid_option` otherwise). The items run one after
another in one worker, each extracted and downloaded like a job from a link, with every More option
applied per item (the page hides Trim). Files are named `%(playlist_index)0Nd - %(title,id).110B.%(ext)s`
(N: at least 2, the digits of the list's length) unless `filename_tpl` or the flags' `-o` say
otherwise. A failing item is reported and the next one starts. The response adds the items and
the ZIP's address; `file_url` is `null` and `suggested_name` is the ZIP's name:
```json
{ "job_id": "j_…", "events_url": "/api/jobs/j_…/events", "file_url": null,
  "suggested_name": "Top 100 Songs 2026 ….zip", "kind": "playlist",
  "zip_url": "/api/jobs/j_…/zip", "items": [12, 13, 14] }
```
Before an item starts, the worker waits while more than one finished item still waits for the
browser (a fetch deletes the item's folder), so the server holds about one item: the one
downloading plus at most one finished. Nobody fetching for `JOB_TTL_MIN` ends the job with
`expired`.

Errors: `400 bad_request` (neither or both of `probe_id`/`url`, malformed values), `400
invalid_url`, `422 playlist_unsupported`, `404 probe_expired` (client re-probes),
`422 invalid_option`, `507 disk_full` (below `MIN_FREE_DISK`).

### `GET /api/jobs/{id}` (Phase 2)
Snapshot:
```json
{ "job_id": "j_Qm9…", "state": "downloading",
  "stage": { "stage": "downloading", "label": "Downloading from YouTube" },
  "progress": { "pct": 42.1, "bytes": 1720000, "total": 4089012, "speed": 1250000, "eta": 2 },
  "position": null, "filename": null, "size": null, "error": null }
```
`progress` is set only while downloading; `position` only while queued; `error` has the shape of
an error body. Unknown or forgotten jobs (records are kept 1 h after the end): `404 not_found`.
A playlist job adds `"playlist": {"id", "title", "count", "done", "failed"}` and
`"items": [{"index", "title", "state", "filename", "size", "error"}]` (item states: `queued`,
`preparing`, `downloading`, `processing`, `ready`, `delivered`, `error`).

### `GET /api/jobs/{id}/events` (Phase 2) — Server-Sent Events

`Content-Type: text/event-stream`, `Cache-Control: no-cache`. Each event has an increasing `id:`.
A new connection gets every buffered event; a reconnect with `Last-Event-ID` gets only the newer
ones (the job keeps its last 500 events; consecutive `progress` events are kept as one, the latest).
A `: ping` comment is sent every 15 s. Progress events are throttled to ≤ 4 per second.

| Event | Data |
|---|---|
| `state` | `{ "state": "queued", "position": 1 }` — on every state change; `position` only for `queued` |
| `stage` | `{ "stage": "downloading", "label": "Downloading from YouTube" }` — when the stage or its label changes |
| `progress` | `{ "stage": "downloading", "pct": 42.1, "bytes": 1720000, "total": 4089012, "speed": 1250000, "eta": 2 }` |
| `log` | `{ "level": "info", "msg": "[youtube] FUyIG3jXTwg: Downloading webpage", "ts": 1765540000.12 }` |
| `item` | Playlists: `{ "index": 3, "state": "downloading", "label": "Downloading from YouTube" }`; `ready` adds `filename`, `size`, `file_url` (`/api/jobs/…/items/3/file`); `error` has `error` (an error body); `delivered` |
| `ready` | `{ "filename": "Song title.opus", "size": 4120000, "file_url": "/api/jobs/…/file" }`; a playlist: `{ "finished": 9, "failed": 1, "filename": "….zip", "zip_url": "/api/jobs/…/zip" }` once the worker went through every item |
| `delivered` | `{}` |
| `error` | `{ "code": "network", "message": "…", "hint": "…", "detail": "…" }` |
| `cancelled` | `{}` |

- `ready`, `delivered`, `error` and `cancelled` follow the `state` event of the same name.
  `expired` is only a `state`.
- Stage values: `queued`, `preparing`, `downloading`, `processing`, `ready`. Labels (see
  `03-ux.md`): "Starting" / "Waiting in line (N ahead)", "Getting video info", "Downloading from
  YouTube" (the site's name for other sites), "Converting to MP3" / "Extracting the audio" /
  "Merging video and audio" / "Adding cover art & tags" / "Adding tags", "Ready".
- `position`: 1 = next in line. The first `queued` event has `position: 0` when a slot is free and
  the job starts at once.
- A playlist job stays `downloading` (label "Downloading N items") until its worker is done, then
  `ready`, then `delivered` once no finished item is left to fetch (or the ZIP was sent). If every
  item failed, the job ends in `error` with `playlist_failed`. Its `progress` events carry
  `"item": 3` and cover that item.
- `progress`: `pct`, `total` and `eta` are `null` when the size is unknown. For a video it covers
  both downloaded parts (video, then audio) as one bar. `processing` has no progress (ffmpeg doesn't
  report it): the UI shows an indeterminate bar.
- `log` lines have the job folder removed from paths.
- The stream ends after the job's final event (`delivered`, `error`, `cancelled`, or the `expired`
  state). A reconnect after that gets `204 No Content`, which makes `EventSource` stop reconnecting.

### `GET /api/jobs/{id}/file` (Phase 2)
Streams the finished file: `Content-Disposition: attachment; filename="<ascii fallback>";
filename*=UTF-8''<percent-encoded>` (RFC 6266 / RFC 5987), `Content-Length`, `Content-Type` by
extension, `Cache-Control: no-store`, `Accept-Ranges: none` (whole file only, so a partial fetch
can't count as delivered). Emits `delivered` on the job's event stream once the last byte has been
handed to the connection and the client is still there; `HEAD` doesn't count. The file stays
available for a 2-minute grace after delivery (a browser retry works). `409 not_ready` while the
job is queued or running, `410 expired` once the file is gone (expired, cancelled, failed, or
deleted after delivery).

### `GET /api/jobs/{id}/items/{n}/file` (Phase 7)
One finished playlist item, like `/file` (same headers, whole file only). Once its last byte went
out the item is `delivered` and its folder is deleted at once (no grace: the worker waits for the
room). `404 not_found` for an item the job doesn't have, `409 not_ready` while it is queued or
running, `410 expired` once it failed, was delivered, or was taken by the ZIP.

### `GET /api/jobs/{id}/zip` (Phase 7)
The playlist's items as one ZIP, **streamed while they arrive**: it answers at once (the browser's
own download starts at the click) and adds each item as soon as it is ready, deleting it right
after, so the disk holds about one item. Stored, not compressed (media doesn't compress); written
by Python's `zipfile` into an unseekable stream (sizes in data descriptors, ZIP64 where needed).
`Content-Type: application/zip`, `Content-Disposition` with the playlist's name, no
`Content-Length`. The job is `delivered` once the last byte went out with the client still
connected. A browser that stops the download cancels the job (the rest could never be fetched);
a job that ends early (cancelled, failed) ends the response without the ZIP's closing bytes, so
the browser reports a failed download instead of saving a truncated archive. `404 not_found` for
a single-video job, `409 zip_busy` while another ZIP stream runs, `410 expired` for a job that
already ended.

### `DELETE /api/jobs/{id}` (Phase 2)
- Queued: leaves the line (the jobs behind it move up).
- Running: kills the worker together with its ffmpeg/Deno children: SIGTERM to its process group,
  SIGKILL after 3 s (POSIX, the container); `taskkill /T /F` (native Windows dev). Answers once
  the worker is gone.
- Ready: the file is discarded.
- These three end in state `cancelled` (+ `cancelled` event). A job already in an end state keeps
  it. The job folder is deleted in every case. `204`; `404 not_found` for an unknown job.

### System (Phase 5) — the Settings dialog

`web/system.py`, backed by `system.py`. Settings changed here live in `<data>/settings.json`
(ADR-0005); `LDLP_*` variables win over them.

#### `GET /api/system`
```json
{
  "boot_id": "Xk3…",
  "versions": { "app": "0.0.1", "ytdlp": "2026.12.12", "ytdlp_channel": "stable",
                "ytdlp_source": "updated", "ffmpeg": "N-129398-…", "deno": "2.9.9",
                "python": "3.14.11", "pot_plugin": null },
  "ytdlp": { "channel": "stable", "latest": { "stable": "2026.12.12", "nightly": "2026.12.12.235104.dev0" },
             "available": false, "checked_at": 1765540000.1, "checking": false,
             "check_error": null, "pending": null },
  "updater": { "state": "idle", "action": null, "channel": null, "version": null, "error": null,
               "lines": [], "next": 0 },
  "auto_restart": true,
  "cookies": { "present": true, "count": 24, "youtube": true, "uploaded_at": 1765540000.1 },
  "settings": { "proxy": "socks5://user:•••@host:1080", "proxy_source": "settings", "channel": "stable" },
  "pot": { "url": null, "plugin": null },
  "disk_free": 190603235328
}
```
- `boot_id` changes with every server start: the page uses it to see that a restart after an
  update has happened.
- `versions.ytdlp_source`: `bundled` (the image's) or `updated` (loaded from `<data>/pylib`).
  `ytdlp_channel` comes from yt-dlp's own `CHANNEL` (a nightly reports its version without
  PyPI's `.dev0`; versions are compared numerically).
- **Update check:** a request starts a check of PyPI's JSON API (`/pypi/yt-dlp/json`) when the last
  one is older than 24 h (1 h after a failed one), and answers at once with `checking: true`; the
  result is stored in `settings.json`. Nothing checks while no page asks. `available` compares
  `latest[channel]` with the running version; switching channel counts as an update.
- `ytdlp.pending`: `update` or `reset` while a change waits for the next start.
- `cookies` never contains the file or any cookie value. `settings.proxy` has its password masked.

#### `GET /api/system/settings`, `PUT /api/system/settings`
Body (all keys optional): `{ "proxy": "socks5://host:1080" | null, "channel": "stable" | "nightly" }`.
Answers with the `settings` object above. `proxy`: `http`, `https`, `socks5`, `socks5h`, `socks4`,
`socks4a`, as `scheme://[user[:password]@]host[:port]`; `null` or `""` removes it. Sending the
masked address back unchanged keeps the stored one. A new proxy (or cookies file) empties the probe
cache: YouTube's stream links are bound to the requesting IP. Errors: `400 bad_request` (unknown
key or channel), `422 invalid_proxy` (the hint says what is wrong), `409 setting_locked` when
`LDLP_PROXY` is set.

#### `PUT /api/system/cookies`, `DELETE /api/system/cookies`
`PUT` takes the cookies.txt file itself as the request body (any content type, ≤ 1 MB) and answers
with the `cookies` object. The upload is checked line by line (Netscape format: 7 tab-separated
fields; `#HttpOnly_` lines count, a missing header line is added), then loaded with yt-dlp's cookie
jar, and only then replaces the file. `422 invalid_cookies` with the reason in `hint` (a JSON
export, a line that isn't a cookie, no cookies, over 1 MB, not text). `DELETE` → `204`.

#### `POST /api/system/ytdlp/update`, `POST /api/system/ytdlp/reset`, `GET /api/system/ytdlp/update`
- `POST …/update` with `{ "channel": "stable" | "nightly" }` (default: the saved channel, which it
  also saves) → `202` with the updater object. It runs
  `pip install --upgrade --target <data>/pylib.next --only-binary :all: [--pre] "yt-dlp[default]"`,
  imports the result in a fresh interpreter to read its version, and marks it complete; the next
  start switches to it (`ldlp.pylib`). Installing the version already running changes nothing
  (`state: unchanged`).
- `POST …/reset` with `{}` → `202`: the next start deletes `<data>/pylib` and uses the image's yt-dlp.
- With `LDLP_AUTO_RESTART=true` (the compose file) the server then refuses new jobs
  (`503 restarting`), waits until no job is running or waiting, and exits with code 3; Docker's
  restart policy starts it again. Without it, the log says to restart the server by hand.
- `GET …/update?after=N` → the updater object with the log lines after line `N`; `next` is the
  value for the following poll. `state`: `idle`, `running`, `installed`, `restarting`, `failed`,
  `unchanged`; `action`: `update` or `reset`; `version`: what was installed; `error`: an error body.
- `409 update_running` while a run is in progress or waiting for its restart.

#### `POST /api/system/proxy-test`
`{ "proxy": "…" }` (omitted or the masked address: the saved proxy) → `200 { "ok": true, "ms": 229 }`
or `200 { "ok": false, "message": "…" }`. It fetches `https://www.youtube.com/generate_204` through
the proxy with yt-dlp's own request handlers (15 s timeout). `422 invalid_proxy` without an address.

### Options (Phase 6, ADR-0008)

#### `GET /api/options/catalog`
Every option of yt-dlp's parser (`ytdlp/catalog.py`), built on first request and kept per process:
```json
{ "version": "2026.12.12", "count": 323,
  "groups": [ { "title": "Post-Processing Options",
                "options": [ { "flags": ["--audio-quality"], "flag": "--audio-quality",
                               "dest": "audioquality", "help": "…", "metavar": "QUALITY",
                               "choices": null, "type": "text", "takes_value": true, "nargs": 1,
                               "hidden": false, "denied": false, "reason": null } ] } ] }
```
- `type`: `bool` (no value), `text`, `int`, `float` or `choice` (`choices` lists them); `nargs` is
  the number of values (up to 3). `hidden`: deprecated or help-less (yt-dlp's `SUPPRESSHELP`).
- Options outside any group (deprecated spellings) form the last group, `Other (deprecated
  spellings)`, so `count` matches the parser. Denied options carry the guard's `reason`.
- `ETag: "<yt-dlp version>-<hash>"` (the hash covers the app's deny-list too), `Cache-Control:
  no-cache`: the browser keeps it and revalidates; `If-None-Match` gets `304`. (An in-app yt-dlp
  update changes the catalog under the same URL, so it isn't cached blindly.) Gzipped: ~18 KB.

#### `POST /api/options/validate`
`{ "argv": ["-x", "--audio-format", "mp3"], "override_format": false }` → `200`:
```json
{ "ok": true, "argv": ["--extract-audio", "--audio-format", "mp3"], "errors": [], "warnings": [],
  "changes_format": true, "format_flags": ["--extract-audio", "--audio-format"], "ext": "mp3",
  "extra_files": false,
  "notes": ["--extract-audio, --audio-format: not used, because the format chosen on the page wins. …"] }
```
- `argv`: the flags in canonical spelling (abbreviations resolved, `-o` → `--output`); options a
  preset alias (`-t mp3`) expands to aren't repeated.
- `errors`: `{flag, message}` per problem: a denied option with its reason, an output template
  outside the job folder, an unknown or ambiguous option, a bad value, a positional argument (the
  link belongs in the link box), or options that would download nothing (`--simulate`, `-O`).
- `warnings`: yt-dlp's own (deprecations, odd combinations). `notes`: what the page will do
  differently (format flags ignored without `override_format`, a ZIP for extra files, `--output`
  replacing the File name choice, `--download-sections` replacing Trim).
- `changes_format` / `ext` / `extra_files` tell the page which extension the save dialog should
  use (`ext: null` with an override → the browser asks at the end instead).
- Limits: at most 200 arguments of 2000 characters. `400 bad_request` for a non-boolean
  `override_format`.

### Later phases
| Endpoint | Phase |
|---|---|
| `GET /login`, `POST /login`, `POST /logout` | P8 |

## Error codes

| Code | HTTP | Message (shown to the user) | Hint |
|---|---|---|---|
| `bad_request` | 400 | The request was malformed. | Reload the page and try again. |
| `bad_host` | 400 | This address isn't allowed. | Open the tool at http://127.0.0.1:8000, or add the name to LDLP_ALLOWED_HOSTS. |
| `forbidden_origin` | 403 | This request came from another website. | Use the tool from its own page. |
| `unsupported_media_type` | 415 | The request must be sent as JSON. | Reload the page and try again. |
| `invalid_url` | 400 | That doesn't look like a link. | Paste a full link starting with https:// |
| `playlist_unsupported` | 422 | This link is a playlist, not a single video. | Paste the link in the link box to see the playlist's items. (a `url` job with a playlist link; a playlist item that is itself a playlist) |
| `playlist_failed` | 422 | None of the playlist's items could be downloaded. | Open Details to see why each one failed. |
| `zip_busy` | 409 | The ZIP is already being downloaded. | Wait for that download to finish. |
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
| `invalid_option` | 422 | That option isn't allowed. (a denied flag: "This yt-dlp option isn't allowed: --exec: Runs commands on the server.") | See the reason next to the option. (flags: "Change it in “All yt-dlp options” (under More options).") |
| `not_found` | 404 | This download doesn't exist. | Start the download again. |
| `not_ready` | 409 | The file isn't ready yet. | Wait until the download has finished. |
| `expired` | 410 | The file is no longer available. | Start the download again. |
| `restarting` | 503 | The server is restarting to finish a yt-dlp update. | Try again in a few seconds. |
| `update_running` | 409 | A yt-dlp update is already running. | Wait until it has finished. |
| `update_failed` | 502 | The yt-dlp update failed. | The current version stays in use. Check the log and try again later. |
| `invalid_cookies` | 422 | That isn't a usable cookies.txt file. | (the reason, e.g. "This looks like a JSON export. …") |
| `invalid_proxy` | 422 | That isn't a valid proxy address. | (the reason, e.g. "Start the proxy with http://, https:// or socks5:// …") |
| `setting_locked` | 409 | This setting is fixed by the server's environment. | Change or remove the LDLP_* variable and restart the server. |
| `cancelled` | — | Download cancelled. | — |
| `internal` | 500 | Something went wrong on the server. | Open Details and copy the log. |
