"""Offline end-to-end tests for playlists (Phase 7): real server, worker, yt-dlp and ffmpeg.

A local RSS feed is the playlist (yt-dlp's generic extractor lists its enclosures); one entry
points at a missing file, so it fails while the others download. Run with ``-m integration``.
"""

import io
import shutil
import subprocess
import threading
import time
import zipfile
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from e2e import App, running_app, sse_events, wait_for

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH"),
]

# (title in the feed, file); "gone.wav" doesn't exist
ENTRIES = [("One", "one.wav"), ("Two", "two.wav"), ("Gone", "gone.wav"), ("Three", "three.wav")]


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("feed")
    for seconds, name in enumerate(("one.wav", "two.wav", "three.wav"), 1):
        subprocess.run(  # noqa: S603 - test helper, fixed arguments
            [  # noqa: S607
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                "-i", f"sine=frequency={220 * seconds}:duration={seconds}", "-ac", "2",
                str(root / name),
            ],
            check=True,
            timeout=60,
        )  # fmt: skip
    return root


class _Handler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args) -> None:
        pass

    def do_GET(self) -> None:
        if self.path != "/feed.xml":
            super().do_GET()
            return
        base = f"http://{self.headers['Host']}"
        items = "".join(
            f"<item><title>{title}</title><guid>{name}</guid>"
            f'<enclosure url="{base}/{name}" type="audio/wav" length="1000"/></item>'
            for title, name in ENTRIES
        )
        body = (
            '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
            f"<title>Test feed</title><link>{base}/</link><description>x</description>"
            f"{items}</channel></rss>"
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/rss+xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        pass


@pytest.fixture(scope="module")
def feed_url(media) -> Iterator[str]:
    server = _QuietServer(("127.0.0.1", 0), partial(_Handler, directory=str(media)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/feed.xml"
    server.shutdown()
    server.server_close()


@pytest.fixture
def app(tmp_path) -> Iterator[App]:
    with running_app(tmp_path) as running:
        yield running


def probe_playlist(app: App, url: str) -> dict:
    probe = app.client.post("/api/probe", json={"url": url})
    assert probe.status_code == 200, probe.text
    body = probe.json()
    assert body["kind"] == "playlist"
    return body


def create(app: App, probe: dict, option_id: str, items: list[int] | None = None) -> dict:
    options = {"items": items} if items else {}
    job = app.client.post(
        "/api/jobs",
        json={"probe_id": probe["probe_id"], "option_id": option_id, "options": options},
    )
    assert job.status_code == 202, job.text
    return job.json()


def item_dirs(app: App, job_id: str) -> int:
    folder = app.manager.jobs_dir / job_id
    return sum(1 for p in folder.glob("item-*") if p.is_dir()) if folder.is_dir() else 0


# --- tests -------------------------------------------------------------------------------------


def test_playlist_probe_lists_items(app, feed_url):
    body = probe_playlist(app, feed_url)
    playlist = body["playlist"]
    assert playlist["title"] == "Test feed"
    assert playlist["count"] == 4
    assert [i["index"] for i in playlist["items"]] == [1, 2, 3, 4]
    assert [i["title"] for i in playlist["items"]] == [t for t, _ in ENTRIES]
    assert body["audio"][0]["id"] == "a:best:orig"
    assert app.extractions == [feed_url]  # listed once, items not extracted


def test_items_one_by_one_with_a_failing_item(app, feed_url):
    """Folder delivery: each item is fetched as soon as it is ready; the missing one fails and
    the rest still download; the server never holds more than two item folders."""
    job = create(app, probe_playlist(app, feed_url), "a:mp3:192")
    assert job["kind"] == "playlist"
    assert job["items"] == [1, 2, 3, 4]
    assert job["file_url"] is None
    job_id = job["job_id"]

    most = 0
    stop = threading.Event()

    def sample() -> None:
        nonlocal most
        while not stop.is_set():
            most = max(most, item_dirs(app, job_id))
            time.sleep(0.02)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    saved: dict[int, bytes] = {}
    items: dict[int, list[str]] = {}
    ready = None
    with app.client.stream("GET", job["events_url"]) as stream:
        for event in sse_events(stream):
            data = event["data"]
            if event["event"] == "item":
                items.setdefault(data["index"], []).append(data["state"])
                if data["state"] == "ready":
                    response = app.client.get(data["file_url"])
                    assert response.status_code == 200
                    assert data["filename"] in response.headers["content-disposition"]
                    saved[data["index"]] = response.content
            elif event["event"] == "ready":
                ready = data
            elif event["event"] == "error":
                pytest.fail(f"job failed: {data}")
            elif event["event"] == "delivered":
                break
    stop.set()
    sampler.join(5)

    assert ready["finished"] == 3
    assert ready["failed"] == 1
    assert sorted(saved) == [1, 2, 4]
    assert all(content.startswith(b"ID3") for content in saved.values())
    assert items[3][-1] == "error"
    assert items[1][-1] == items[2][-1] == items[4][-1] == "delivered"
    assert most <= 2, f"{most} item folders at once"

    snapshot = app.client.get(f"/api/jobs/{job_id}").json()
    assert snapshot["state"] == "delivered"
    assert snapshot["playlist"]["done"] == 3
    assert snapshot["playlist"]["failed"] == 1
    failed = next(i for i in snapshot["items"] if i["index"] == 3)
    assert failed["error"]["code"] in ("unavailable", "network", "unsupported", "internal")
    names = [i["filename"] for i in snapshot["items"] if i["filename"]]
    assert names == ["01 - one.mp3", "02 - two.mp3", "04 - three.mp3"]
    gone = app.client.get(f"/api/jobs/{job_id}/items/1/file")
    assert gone.status_code == 410


def test_zip_streams_items_while_they_arrive(app, feed_url):
    job = create(app, probe_playlist(app, feed_url), "a:mp3:192", items=[1, 2, 4])
    assert job["suggested_name"] == "Test feed.zip"
    response = app.client.get(job["zip_url"])  # started at once, like the browser's fallback
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert "Test%20feed.zip" in response.headers["content-disposition"]
    assert "content-length" not in response.headers

    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == ["01 - one.mp3", "02 - two.mp3", "04 - three.mp3"]
        assert all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist())
        assert archive.read("02 - two.mp3").startswith(b"ID3")

    job_id = job["job_id"]
    wait_for(
        lambda: app.client.get(f"/api/jobs/{job_id}").json()["state"] == "delivered",
        10,
        "the job to be delivered",
    )
    assert item_dirs(app, job_id) == 0
    assert app.client.get(job["zip_url"]).status_code == 410


def test_worker_waits_while_nobody_fetches(app, feed_url):
    """Disk stays bounded: with nobody fetching, the worker stops after two finished items."""
    job = create(app, probe_playlist(app, feed_url), "a:mp3:192", items=[1, 2, 4])
    job_id = job["job_id"]
    wait_for(
        lambda: (
            [i["state"] for i in app.client.get(f"/api/jobs/{job_id}").json()["items"]]
            == ["ready", "ready", "queued"]
        ),
        60,
        "two ready items",
    )
    time.sleep(1.5)
    snapshot = app.client.get(f"/api/jobs/{job_id}").json()
    assert snapshot["state"] == "downloading"
    assert [i["state"] for i in snapshot["items"]] == ["ready", "ready", "queued"]
    assert item_dirs(app, job_id) == 2

    assert app.client.get(f"/api/jobs/{job_id}/items/1/file").status_code == 200
    wait_for(
        lambda: app.client.get(f"/api/jobs/{job_id}").json()["items"][2]["state"] == "ready",
        60,
        "the third item after the first was fetched",
    )
    assert app.client.delete(f"/api/jobs/{job_id}").status_code == 204
    wait_for(lambda: not (app.manager.jobs_dir / job_id).exists(), 10, "the job folder to go")


def test_only_failing_items_fail_the_job(app, feed_url):
    job = create(app, probe_playlist(app, feed_url), "a:mp3:192", items=[3])
    error = None
    with app.client.stream("GET", job["events_url"]) as stream:
        for event in sse_events(stream):
            if event["event"] == "error":
                error = event["data"]
                break
    assert error["code"] == "playlist_failed"
