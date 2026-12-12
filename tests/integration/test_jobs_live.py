"""Live download jobs against YouTube: the real params on real data (cover art, tags, merging).

Run manually: ``uv run pytest -m live``. Needs network access, ffmpeg and Deno.
"""

import json
import shutil
import subprocess
import time
from collections.abc import Iterator

import pytest
from e2e import App, running_app, sse_events
from mutagen.id3 import ID3
from mutagen.oggopus import OggOpus

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH"),
]

URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg"


@pytest.fixture
def app(tmp_path) -> Iterator[App]:
    with running_app(tmp_path) as running:
        yield running


def run_job(app: App, option_id: str, probe: dict) -> tuple[list[dict], bytes, float]:
    started = time.perf_counter()
    response = app.client.post(
        "/api/jobs", json={"probe_id": probe["probe_id"], "option_id": option_id}
    )
    assert response.status_code == 202, response.text
    job = response.json()
    events = []
    with app.client.stream("GET", job["events_url"], timeout=300) as stream:
        for event in sse_events(stream):
            events.append(event)
            if event["event"] == "error":
                pytest.fail(f"{option_id} failed: {event['data']}")
            if event["event"] == "ready":
                break
    elapsed = time.perf_counter() - started
    body = app.client.get(job["file_url"], timeout=120).content
    return events, body, elapsed


def stages(events: list[dict]) -> list[str]:
    return [e["data"]["label"] for e in events if e["event"] == "stage"]


def test_live_audio_and_video_jobs(app, tmp_path):
    probe = app.client.post("/api/probe", json={"url": URL}, timeout=60).json()

    # Original Opus stream, remuxed, with cover art and tags.
    events, body, elapsed = run_job(app, "a:orig:251", probe)
    print(f"\na:orig:251 ready in {elapsed:.1f}s: {stages(events)}")
    opus = tmp_path / "check.opus"
    opus.write_bytes(body)
    tags = OggOpus(opus).tags
    assert tags["title"] == ["The Deadfire Shanties ~ Aim Spirente"]
    assert "metadata_block_picture" in tags  # the cover art
    assert stages(events)[-2:] == ["Adding cover art & tags", "Ready"]

    # MP3 conversion: ID3 tags with an attached picture.
    events, body, elapsed = run_job(app, "a:mp3:320", probe)
    print(f"a:mp3:320 ready in {elapsed:.1f}s: {stages(events)}")
    mp3 = tmp_path / "check.mp3"
    mp3.write_bytes(body)
    id3 = ID3(mp3)
    assert id3.getall("APIC")
    assert str(id3["TIT2"]) == "The Deadfire Shanties ~ Aim Spirente"
    assert "Converting to MP3" in stages(events)

    # Video: two formats (160 + 140) downloaded with one progress bar, merged into MP4.
    events, body, elapsed = run_job(app, "v:144:mp4", probe)
    print(f"v:144:mp4 ready in {elapsed:.1f}s: {stages(events)}")
    progress = [e["data"] for e in events if e["event"] == "progress"]
    assert progress[-1]["pct"] == 100.0
    assert "Merging video and audio" in stages(events)
    mp4 = tmp_path / "check.mp4"
    mp4.write_bytes(body)
    streams = json.loads(
        subprocess.run(  # noqa: S603
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(mp4)],  # noqa: S607
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    )["streams"]
    codecs = sorted(s["codec_name"] for s in streams)
    assert codecs == ["aac", "h264"]

    # Every download reused the probe: one extraction for all three jobs.
    assert app.extractions == [URL]
