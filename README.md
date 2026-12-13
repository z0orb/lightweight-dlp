# lightweight-dlp

A lightweight, self-hosted web GUI for [yt-dlp](https://github.com/yt-dlp/yt-dlp), built for a
low-spec VPS and focused on getting audio out of YouTube with as few clicks as possible:

1. Paste a link (Ctrl+V anywhere on the page) — it is cleaned to the plain video URL.
2. Audio is selected and the best-quality stream is preselected and highlighted.
3. Click **Download** — your browser asks where to save, progress is shown live, and you get a green
   **Download complete** check at the end.

Whole playlists download the same way, item by item into a folder you pick (or as one ZIP).
Everything else yt-dlp can do is available behind *More options* and *All yt-dlp options*.

<p>
  <img src="docs/screenshots/ready-video.png" width="320" alt="A video ready to download: Opus 124 kbps preselected as the best quality, AAC and MP3 below, and a Download audio button">
  <img src="docs/screenshots/playlist.png" width="320" alt="A playlist of 100 items with checkboxes, the range 1-5, 9 selected, and a Download 6 items button">
</p>
<p>
  <img src="docs/screenshots/playlist-working.png" width="320" alt="A playlist downloading: two items saved, the third getting video info, the fourth waiting">
  <img src="docs/screenshots/ready-video-light.png" width="320" alt="The same video in the light theme">
</p>

> **Status:** `v1.0.0` — the local track (Phases 0–7) is done; login and VPS deployment come when
> the VPS exists. See [`docs/progress.md`](docs/progress.md).

## Stack

Python 3.14 · Starlette + uvicorn · yt-dlp (as a library) · ffmpeg · Deno · plain HTML/CSS/JS
(no build step) · Docker. It runs in Docker Desktop on a local PC at `http://127.0.0.1:8000` for now,
and later on a VPS behind Caddy. Reasons are recorded in [`docs/adr/`](docs/adr/).

## Running locally

Requirements: [Docker Desktop](https://www.docker.com/products/docker-desktop/). From the repository
root:

```powershell
docker compose -f deploy/compose.yaml up -d --build
```

Then open <http://127.0.0.1:8000>. The port is published on `127.0.0.1` only, so nothing else on
your network can reach it; there is no login in this mode.

- **Start / stop:** the Start and Stop buttons next to *lightweight-dlp* on Docker Desktop's
  *Containers* page, or `docker compose -f deploy/compose.yaml up -d` / `down`.
- **Always on:** turn on *Start Docker Desktop when you sign in* (Settings → General). The container
  restarts by itself unless you stopped it.
- **Update the app:** `git pull`, then the same `up -d --build`.
- **Update yt-dlp:** ⚙ Settings → *yt-dlp updates* → **Update yt-dlp** (stable or nightly). No
  rebuild; the container restarts itself once no download is running. *Reset to bundled version*
  goes back.
- **Cookies and proxy:** also in ⚙ Settings: upload a `cookies.txt` (from a throwaway account) for
  age-restricted videos and bot checks, or set an `http://` / `socks5://` proxy and test it.
- **Playlists:** paste a playlist link, or click *Download playlist instead* under a video that is
  part of one. Pick items with the checkboxes or a range (`1-10, 15`), choose a format for all of
  them, and press Download. Chrome, Edge and other Chromium browsers ask for a folder and save each
  item into a new folder named after the playlist as soon as it is ready (`03 - Song title.opus`);
  other browsers (Firefox) download one ZIP that grows while the items arrive. An item that fails
  (a private video, say) is listed with the reason and the rest still download. The server only
  ever holds about one item. Lists of up to 1000 items; YouTube's auto-generated mixes are cut at
  50.
- **Recent downloads:** the last 10 appear under the link box; click one to fetch it again.
- **More options** (under the formats): cover art & tags, trim, remove non-music parts
  (SponsorBlock), file name style, subtitles (video), split by chapters. Several files come as one
  ZIP.
- **All yt-dlp options** (in More options): every yt-dlp option, searchable, with presets and a box
  for raw flags, checked as you type. Options that could run commands or touch files outside the
  download (`--exec`, `-o /path`, `--config-locations`, …) are turned off, each with the reason;
  `python -m ldlp dump-options` lists them all.
- Files go wherever your browser saves them. The container keeps only its cache and settings in
  the `ldlp-data` volume.

Details: [Operations → Local mode](docs/spec/05-ops.md), measurements: [docs/perf.md](docs/perf.md).

## Development

Requirements: [uv](https://docs.astral.sh/uv/), ffmpeg and Deno on `PATH`.

```powershell
uv sync
uv run python -m ldlp serve --reload
```

Then open <http://127.0.0.1:8000>.

```powershell
uv run pytest
uv run ruff check
```

## Documentation

- [Product requirements](docs/spec/00-product.md)
- [Architecture](docs/spec/01-architecture.md)
- [API contract](docs/spec/02-api.md)
- [UX spec](docs/spec/03-ux.md)
- [Security](docs/spec/04-security.md)
- [Operations](docs/spec/05-ops.md)
- [Performance measurements](docs/perf.md)
- [Phase plan](docs/spec/phases/)
- [Session handoff log](HANDOFF.md)
- [Contributing](CONTRIBUTING.md)

## License

[MIT](LICENSE). yt-dlp itself is released under the Unlicense; ffmpeg and Deno keep their own
licenses.
