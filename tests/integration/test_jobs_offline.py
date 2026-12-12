"""Offline end-to-end tests for Phase 2: real server, real worker processes, real yt-dlp + ffmpeg.

ffmpeg generates the media, a local ``http.server`` serves it, and yt-dlp's generic extractor
treats it as a direct file link. No internet access is needed. Run with ``-m integration``.
"""

import json
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

import pytest
from e2e import App, child_processes, running_app, sse_events, wait_for

from conftest import pid_alive

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH"),
]

TONE = "Tönë 5s.wav"  # non-ASCII on purpose: exercises the RFC 5987 file name
SILENCE = "silence.flac"  # 30 minutes: the MP3 conversion runs long enough to cancel it


# --- media and servers -------------------------------------------------------------------------


def _ffmpeg(*args: str) -> None:
    subprocess.run(  # noqa: S603 - test helper, fixed arguments
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],  # noqa: S607
        check=True,
        timeout=120,
    )


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("media")
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-ac", "2", str(root / TONE))
    _ffmpeg(
        "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "1800", "-c:a", "flac",
        str(root / SILENCE),
    )  # fmt: skip
    return root


class _Handler(SimpleHTTPRequestHandler):
    """Static files; ``/slow/<name>`` sends the file in small, delayed chunks."""

    def log_message(self, format, *args) -> None:
        pass

    def do_GET(self) -> None:
        if not self.path.startswith("/slow/"):
            super().do_GET()
            return
        self.path = self.path.removeprefix("/slow")
        path = Path(self.translate_path(self.path))
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            for start in range(0, len(data), 8192):
                self.wfile.write(data[start : start + 8192])
                time.sleep(0.05)
        except BrokenPipeError, ConnectionResetError, ConnectionAbortedError:
            pass


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        pass  # clients (the probe, a killed worker) hang up mid-transfer on purpose


@pytest.fixture(scope="module")
def media_url(media) -> Iterator[str]:
    server = _QuietServer(("127.0.0.1", 0), partial(_Handler, directory=str(media)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def app(tmp_path) -> Iterator[App]:
    with running_app(tmp_path) as running:
        yield running


# --- helpers -----------------------------------------------------------------------------------


def probe_and_create(app: App, url: str, option_id: str) -> tuple[dict, dict]:
    probe = app.client.post("/api/probe", json={"url": url})
    assert probe.status_code == 200, probe.text
    body = probe.json()
    assert option_id in [row["id"] for row in body["audio"]]
    job = app.client.post("/api/jobs", json={"probe_id": body["probe_id"], "option_id": option_id})
    assert job.status_code == 202, job.text
    return body, job.json()


# --- tests -------------------------------------------------------------------------------------


def test_audio_job_end_to_end(app, media_url):
    url = f"{media_url}/{quote(TONE)}"
    _, job = probe_and_create(app, url, "a:mp3:320")
    job_id = job["job_id"]
    assert job["suggested_name"] == "Tönë 5s.mp3"
    assert job["events_url"] == f"/api/jobs/{job_id}/events"

    states, logs, ready = [], [], None
    with app.client.stream("GET", job["events_url"]) as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        events = sse_events(stream)
        for event in events:
            if event["event"] == "state":
                states.append(event["data"]["state"])
            elif event["event"] == "log":
                logs.append(event["data"]["msg"])
            elif event["event"] == "error":
                pytest.fail(f"job failed: {event['data']} / log: {logs}")
            elif event["event"] == "ready":
                ready = event["data"]
                break
        assert states == ["queued", "downloading", "processing", "ready"]
        assert ready["filename"] == "Tönë 5s.mp3"

        response = app.client.get(job["file_url"])
        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/mpeg"
        assert response.headers["content-disposition"] == (
            "attachment; filename=\"Tone 5s.mp3\"; filename*=UTF-8''T%C3%B6n%C3%AB%205s.mp3"
        )
        assert int(response.headers["content-length"]) == len(response.content) == ready["size"]
        assert response.content[:3] == b"ID3"  # tags were embedded

        rest = [event["event"] for event in events]  # the stream ends after "delivered"
    assert rest == ["state", "delivered"]

    saved = app.manager.jobs_dir.parent / "check.mp3"
    saved.write_bytes(response.content)
    info = json.loads(
        subprocess.run(  # noqa: S603
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(saved)],  # noqa: S607
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    )
    stream_info = info["streams"][0]
    assert stream_info["codec_name"] == "mp3"
    assert abs(float(info["format"]["duration"]) - 5) < 0.2
    assert int(stream_info["bit_rate"]) == 320000

    # The download reused the probe's info: one extraction in total, none in the worker.
    assert app.extractions == [url]
    assert not [line for line in logs if "Extracting URL" in line]

    # The janitor removes the delivered folder after the (shortened) grace period.
    job_dir = app.manager.jobs_dir / job_id
    wait_for(lambda: not job_dir.exists(), 10, "the job folder to be removed")
    snapshot = app.client.get(f"/api/jobs/{job_id}").json()
    assert snapshot["state"] == "delivered"
    assert app.client.get(job["file_url"]).status_code == 410
    assert app.client.get("/healthz").json() == {"status": "ok"}


def test_job_from_url_extracts_in_the_worker(app, media_url):
    response = app.client.post(
        "/api/jobs", json={"url": f"{media_url}/{quote(TONE)}", "option_id": "a:mp3:192"}
    )
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["suggested_name"] is None  # unknown until the worker has extracted

    with app.client.stream("GET", job["events_url"]) as stream:
        states = []
        for event in sse_events(stream):
            if event["event"] == "state":
                states.append(event["data"]["state"])
            if event["event"] in ("ready", "error"):
                assert event["event"] == "ready", event["data"]
                break
    assert states == ["queued", "preparing", "downloading", "processing", "ready"]
    assert app.extractions == []  # the probe service wasn't involved


def test_cancel_during_download_stops_the_worker(app, media_url):
    _, job = probe_and_create(app, f"{media_url}/slow/{quote(TONE)}", "a:mp3:320")
    record = app.manager.get(job["job_id"])
    wait_for(lambda: record.progress and record.progress["bytes"] > 0, 30, "download progress")
    pid = record.pid
    assert pid_alive(pid)

    started = time.monotonic()
    assert app.client.delete(f"/api/jobs/{job['job_id']}").status_code == 204
    elapsed = time.monotonic() - started
    print(f"cancel during download: worker {pid} stopped in {elapsed:.2f}s")

    assert elapsed < 3
    assert not pid_alive(pid)
    assert record.state == "cancelled"
    assert not record.dir.exists()
    events = [e.type for e in record.events]
    assert events[-2:] == ["state", "cancelled"]


def test_cancel_during_conversion_kills_ffmpeg(app, media_url):
    _, job = probe_and_create(app, f"{media_url}/{SILENCE}", "a:mp3:320")
    record = app.manager.get(job["job_id"])
    wait_for(
        lambda: record.stage and record.stage["label"] == "Converting to MP3", 60, "the conversion"
    )
    pid = record.pid
    ffmpeg = wait_for(
        lambda: [child for child, name in child_processes(pid) if "ffmpeg" in name],
        20,
        "ffmpeg to start",
    )

    started = time.monotonic()
    assert app.client.delete(f"/api/jobs/{job['job_id']}").status_code == 204
    elapsed = time.monotonic() - started
    print(f"cancel during conversion: worker {pid} + ffmpeg {ffmpeg} stopped in {elapsed:.2f}s")

    assert elapsed < 3
    assert not pid_alive(pid)
    assert not [child for child in ffmpeg if pid_alive(child)], "ffmpeg outlived the cancel"
    assert record.state == "cancelled"
    assert not record.dir.exists()
