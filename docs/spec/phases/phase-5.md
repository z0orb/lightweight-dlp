# Phase 5 — YouTube resilience & yt-dlp maintenance

**Goal:** keep downloads working from a datacenter IP as far as possible, and keep yt-dlp current
without rebuilding the image.

**Depends on:** Phase 4 (the container and its restart policy). **Branch:** `phase/5-resilience`.
**Read first:** `00-product.md` (FR-14, NFR-M1), `02-api.md` (system endpoints), `04-security.md`
(files and storage), `05-ops.md`, ADR-0005, ADR-0010.

## Background

YouTube often answers datacenter IPs with "Sign in to confirm you're not a bot". Cookies, a proxy
and a PO-token provider can help, but none is guaranteed; a residential proxy may be needed. In local
mode (home IP) bot checks are rare, but cookies still matter for age-restricted videos. yt-dlp also
has to be updated often (stable or nightly) to keep up with YouTube changes. That applies in every
mode, so the updater is built and tested in local mode now.

## Scope

In:
- Settings panel (⚙ Settings in the header; a dialog, no new page):
  - **Versions:** app, yt-dlp, ffmpeg, Deno, Python. "Update available" from PyPI's JSON API, checked
    at most once per 24 h and only while the UI is open.
  - **Update yt-dlp** with channel stable / nightly (`--pre`):
    `pip install --upgrade --target /data/pylib "yt-dlp[default]"` in a subprocess with live log →
    once no jobs are running, the app exits with code 3 → Docker restarts it → the new version loads
    from `/data/pylib`, which Phase 4 put first on `sys.path`. **Reset to bundled version** deletes
    `/data/pylib`.
  - **Cookies:** upload a Netscape-format cookies.txt (validated, ≤ 1 MB), stored at
    `/data/secrets/cookies.txt` with mode `0600`, never sent back; show "uploaded N days ago"; delete
    button; advice to use a throwaway account.
  - **Proxy:** `http(s)://` or `socks5://` URL with a "Test" button (`/api/system/proxy-test`).
- `/data/settings.json` for persisted settings; environment variables override.
- The `bot_check`, `age_restricted` and `geo_blocked` errors link straight to the relevant Settings section.
- Optional compose profile `pot` in `deploy/compose.yaml`: the bgutil PO-token provider HTTP server;
  the provider's yt-dlp plugin installed in the image; `extractor_args` built from
  `LDLP_POT_PROVIDER_URL`. Off by default (memory cost; mainly useful on the VPS's datacenter IP).

Out: advanced options (P6).

## As built (2026-12-13, see `docs/progress.md` → Phase 5)

- The update installs into `/data/pylib.next`; the next start swaps it into `/data/pylib` before
  yt-dlp is imported (the running process never changes the folder it imports from). **Reset**
  likewise leaves a marker and the next start deletes `/data/pylib`.
- The app exits with code 3 through uvicorn's `should_exit` (a signal would end it with 143), only
  with `LDLP_AUTO_RESTART=true` (set in the compose file); otherwise it asks for a manual restart.
  While it waits for running jobs, new jobs get `503 restarting`.
- New endpoint `GET /api/system/ytdlp/update?after=N` for the live log (polled, not SSE). The
  channel is saved in `settings.json`; the update check is stored there too.
- Cookies are uploaded as the raw request body (`PUT`), not JSON. Proxies may also be `socks5h`,
  `socks4(a)`. A new proxy or cookies file empties the probe cache.
- The PO-token plugin lives in `/app/yt-dlp-plugins`, on `sys.path` only with
  `LDLP_POT_PROVIDER_URL` (ADR-0011); the profile is switched on through `deploy/.env`.

## Acceptance criteria

- [ ] Versions are shown; updating to nightly and back to stable works in the local container without
      a rebuild, and the new version is shown after the automatic restart. Reset restores the bundled version.
- [ ] Invalid cookies files are rejected with a clear message; a valid file is used by probes and
      jobs and can be deleted; it is stored `0600` and never returned by any endpoint.
- [ ] The proxy setting is applied to probes and jobs; the Test button reports success/failure.
- [ ] With the `pot` profile up, the verbose yt-dlp log shows the PO-token provider loaded.
- [ ] Settings are keyboard accessible and use no inline scripts or styles (the CSP arrives in Phase 8).
- [ ] Lint, format and tests pass.

## Commits (suggested)

`feat(api): add system info and settings endpoints` · `feat(ytdlp): add in-app yt-dlp update with rollback` ·
`feat(ytdlp): add managed cookies file` · `feat(ytdlp): add proxy setting and test` ·
`build(deploy): add optional po-token provider profile` · `feat(ui): add settings dialog`
