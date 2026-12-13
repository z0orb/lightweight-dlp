# 04 — Security

Status: **Accepted** (2026-12-12). Controls are built in Phase 8, except the option guard (Phase 6)
and cookies storage and the updater (Phase 5).

## Threat model

| Asset | Threat |
|---|---|
| The server's bandwidth, CPU and IP reputation | Strangers using an open instance to download through it |
| The VPS's internal network and other hosted tools | **SSRF**: yt-dlp's generic extractor fetching `http://127.0.0.1:…`, other containers, or cloud metadata (`169.254.169.254`) |
| The host itself | Command execution through yt-dlp options (`--exec`), writing files outside the job folder (`-o /etc/...`), loading attacker-controlled config/plugins |
| The YouTube cookies file | Leaking the uploaded cookies (account takeover of the throwaway account) |
| The user's session | CSRF from other sites; cookie theft |

Actors: anonymous internet users and bots scanning the VPS; malicious web pages the user visits.

## Local mode (ADR-0010, baseline built in Phase 3)

Until the VPS is bought, the app runs in Docker Desktop on the owner's PC with no login. The
container's port is published **on `127.0.0.1` only** (`127.0.0.1:8000:8000`), so other devices on the
home network can't reach it. The remaining threat is other websites open in the same browser sending
requests to `127.0.0.1`, through CSRF or DNS rebinding. Controls:

- `Host` header must be `127.0.0.1[:port]`, `localhost[:port]`, or a name listed in
  `LDLP_ALLOWED_HOSTS`; anything else gets `400`. This blocks DNS rebinding.
- `Origin` (fallback `Referer`) must match the host on every `POST`/`PUT`/`PATCH`/`DELETE`; otherwise
  `403`. A request with neither header is refused as well (browsers always send `Origin` on these
  requests, so only non-browser clients are affected, and they can set it). `localhost` and
  `127.0.0.1` are different origins: the page only talks to the host it was loaded from.
- API `POST`s require `Content-Type: application/json`. Foreign pages can't send that without a
  CORS preflight, and the app never answers preflights.
- The dev server (native Windows) binds to `127.0.0.1` by default.

## Controls

### Authentication (Phase 8, VPS track)
- Controlled by `LDLP_AUTH` (default `required`): with `required` the app refuses to start without
  `LDLP_PASSWORD_HASH` and `LDLP_SECRET_KEY`. The local compose file sets `LDLP_AUTH=off` explicitly,
  next to the loopback-only port mapping. The bind address can't decide this, because inside a
  container the app always listens on `0.0.0.0`.
- Single user. Password hash in `LDLP_PASSWORD_HASH`, generated with `python -m ldlp hash-password`
  using stdlib `hashlib.scrypt` (n=2^14, r=8, p=1, 16-byte salt), compared in constant time.
- Session: stateless cookie `ldlp_session` = payload (issued-at, expiry) + HMAC-SHA256 with
  `LDLP_SECRET_KEY`. Flags `HttpOnly`, `Secure` (unless `LDLP_SECURE_COOKIES=false`), `SameSite=Lax`
  (so the bookmarklet's top-level navigation from YouTube stays logged in), `Path=/`, 30 days.
  Changing the secret logs everyone out.
- Login throttling: 5 failed attempts per 15 minutes per client IP → `429` with `Retry-After`.
- Everything except `/healthz`, `/login` and the login page's assets requires a session.
  Pages redirect to `/login`; API and SSE return `401`.

### CSRF (Origin check in Phase 3, cookie in Phase 8)
- `SameSite=Lax` session cookie (Phase 8) plus the `Origin` (fallback `Referer`) check on every
  `POST`/`PUT`/`DELETE` (Phase 3, see Local mode): it must match the request host, else `403`.

### Response headers (Phase 8)
- `Content-Security-Policy: default-src 'self'; img-src 'self' https://i.ytimg.com data:;
  style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none';
  form-action 'self'`
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=()`.
- HSTS is set at Caddy.
- No inline scripts or styles anywhere in the frontend (required by the CSP).

### SSRF guard (Phase 8)
- Only `http` and `https` URLs.
- The URL's host is resolved; if any address is private, loopback, link-local, multicast, reserved,
  or a cloud-metadata address (IPv4 and IPv6), the request is rejected with `invalid_url`.
- Enabled by default (`LDLP_SSRF_GUARD=true`). Tests allow-list the local test server.
- Residual risk: redirects followed by yt-dlp's generic extractor. Accepted because every request is
  authenticated.

### yt-dlp option guard (Phase 6)
The server always controls: output template and paths, cookie file, logger, progress/postprocessor
hooks, cache dir, ffmpeg location. User-supplied options are parsed with `yt_dlp.parse_options()`
and rejected if they include any of:

`--exec`, `--exec-before-download` (and any `--exec*`), `-o/--output` or `-P/--paths` outside the job
folder, `--config-locations`, `--ignore-config` overrides that load other configs, `-a/--batch-file`,
`--load-info-json`, `--cookies`, `--cookies-from-browser`, `--plugin-dirs`, `--ffmpeg-location`,
`--print-to-file`, `--download-archive`, `--cache-dir`, `--netrc`, `--netrc-location`, `--netrc-cmd`,
`-U/--update`, `--update-to`, `--alias`, `--write-*` options that write outside the job folder.

Denied options are shown disabled in the catalog with the reason.

### Files and storage
- Job IDs are 128-bit random (`secrets.token_urlsafe(16)`); the file endpoint only serves the path
  the job recorded, never a user-supplied path.
- Cookies file stored at `/data/secrets/cookies.txt` with mode `0600` in a `0700` folder, never
  returned to the browser; the API shows only a count, whether it has YouTube cookies and when it
  was uploaded (Phase 5). An upload is checked and loaded with yt-dlp's cookie jar as
  `cookies.txt.new` before it replaces the file, so a bad upload never removes a working file.
  yt-dlp writes refreshed cookies back into the file after each run; the mode stays `0600`.
- `settings.json` is written `0600` too: a proxy address may carry a password. The API returns the
  proxy with its password masked.
- Upload and settings changes are `PUT`/`DELETE`/`POST` requests, so the Origin check applies.
- Limits: JSON bodies ≤ 64 KB, cookies upload ≤ 1 MB, `max_filesize` from config, free-disk check
  before each job.

### yt-dlp updater (Phase 5)
- Runs `pip install --upgrade --target <data>/pylib.next --only-binary :all: --no-cache-dir
  --no-input "yt-dlp[default]"` with the image's own Python. Packages come from PyPI over TLS
  (pip's certificate checks); `--only-binary` means no package build scripts run. `PIP_*` and
  `PYTHON*` variables and pip's config files are ignored.
- The result is imported in a fresh isolated interpreter (`python -I`) before it is marked
  complete; a broken install is deleted and the current version stays.
- `<data>/pylib` is the one volume folder on `sys.path` (see Container). Only the updater writes it,
  and only at startup (`pylib.next` is swapped in before yt-dlp is imported).
- The PO-token plugin (ADR-0011) sits in the read-only image, its wheel checked against a pinned
  SHA-256; it's on `sys.path` only when `LDLP_POT_PROVIDER_URL` is set.

### Container (Phase 4, both Docker modes)
- Runs as a non-root user (uid 10001), read-only root filesystem, `tmpfs` for `/tmp`,
  `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, memory and CPU limits.
- The only writable places are the data volume (`/data`, also `HOME` and `DENO_DIR`) and `/tmp`.
  `PYTHONSAFEPATH=1` and `WORKDIR /app` keep the working directory off `sys.path`, so a file in the
  volume can't shadow a module; `<data>/pylib` is the one volume folder put on `sys.path`, on
  purpose (ADR-0010).
- ffmpeg comes from a pinned yt-dlp FFmpeg-Builds release, checked against its SHA-256 at build time;
  Deno, uv and Python come from version-pinned images.
- Only Caddy is published to the internet; the app listens on the internal Docker network.
