# 04 — Security

Status: **Accepted** (2026-12-12). Controls are built in Phase 4, except the option guard (Phase 7)
and cookies storage (Phase 6).

## Threat model

| Asset | Threat |
|---|---|
| The server's bandwidth, CPU and IP reputation | Strangers using an open instance to download through it |
| The VPS's internal network and other hosted tools | **SSRF**: yt-dlp's generic extractor fetching `http://127.0.0.1:…`, other containers, or cloud metadata (`169.254.169.254`) |
| The host itself | Command execution through yt-dlp options (`--exec`), writing files outside the job folder (`-o /etc/...`), loading attacker-controlled config/plugins |
| The YouTube cookies file | Leaking the uploaded cookies (account takeover of the throwaway account) |
| The user's session | CSRF from other sites; cookie theft |

Actors: anonymous internet users and bots scanning the VPS; malicious web pages the user visits.

## Controls

### Authentication (Phase 4)
- Single user. Password hash in `LDLP_PASSWORD_HASH`, generated with `python -m ldlp hash-password`
  using stdlib `hashlib.scrypt` (n=2^14, r=8, p=1, 16-byte salt), compared in constant time.
- Session: stateless cookie `ldlp_session` = payload (issued-at, expiry) + HMAC-SHA256 with
  `LDLP_SECRET_KEY`. Flags `HttpOnly`, `Secure` (unless `LDLP_SECURE_COOKIES=false`), `SameSite=Lax`
  (so the bookmarklet's top-level navigation from YouTube stays logged in), `Path=/`, 30 days.
  Changing the secret logs everyone out.
- Login throttling: 5 failed attempts per 15 minutes per client IP → `429` with `Retry-After`.
- Everything except `/healthz`, `/login` and the login page's assets requires a session.
  Pages redirect to `/login`; API and SSE return `401`.

### CSRF (Phase 4)
- `SameSite=Lax` plus an `Origin` (fallback `Referer`) check on every `POST`/`PUT`/`DELETE`: it must
  match the request host, else `403`.

### Response headers (Phase 4)
- `Content-Security-Policy: default-src 'self'; img-src 'self' https://i.ytimg.com data:;
  style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none';
  form-action 'self'`
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=()`.
- HSTS is set at Caddy.
- No inline scripts or styles anywhere in the frontend (required by the CSP).

### SSRF guard (Phase 4)
- Only `http` and `https` URLs.
- The URL's host is resolved; if any address is private, loopback, link-local, multicast, reserved,
  or a cloud-metadata address (IPv4 and IPv6), the request is rejected with `invalid_url`.
- Enabled by default (`LDLP_SSRF_GUARD=true`). Tests allow-list the local test server.
- Residual risk: redirects followed by yt-dlp's generic extractor. Accepted because every request is
  authenticated.

### yt-dlp option guard (Phase 7)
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
- Cookies file stored at `/data/secrets/cookies.txt` with mode `0600`, never returned to the browser
  (Phase 6).
- Limits: JSON bodies ≤ 64 KB, cookies upload ≤ 1 MB, `max_filesize` from config, free-disk check
  before each job.

### Container (Phase 5)
- Runs as a non-root user (uid 10001), read-only root filesystem, `tmpfs` for `/tmp`,
  `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, memory and CPU limits.
- Only Caddy is published to the internet; the app listens on the internal Docker network.
