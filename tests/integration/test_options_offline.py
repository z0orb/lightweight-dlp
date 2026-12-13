"""Offline end-to-end tests for Phase 6: More options and user flags with real yt-dlp + ffmpeg.

A local ``http.server`` serves a generated 10 s tone and a cover image. yt-dlp's generic extractor
knows nothing but the file, so the probe's info is enriched the way YouTube's would be: title,
artist, a thumbnail, chapters and SponsorBlock segments. Run with ``-m integration``.
"""

import io
import json
import shutil
import subprocess
import threading
import zipfile
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from e2e import App, running_app, sse_events

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg on PATH"),
]

TONE = "tone10.wav"
COVER = "cover.jpg"
CHAPTERS = [
    {"start_time": 0.0, "end_time": 4.0, "title": "One"},
    {"start_time": 4.0, "end_time": 8.0, "title": "Two"},
    {"start_time": 8.0, "end_time": 10.0, "title": "Three"},
]
# What yt-dlp's SponsorBlock postprocessor stores (SponsorBlockPP._get_sponsor_chapters).
SPONSOR = [
    {
        "start_time": 3.0,
        "end_time": 6.0,
        "category": "sponsor",
        "title": "Sponsor",
        "type": "skip",
        "_categories": [("sponsor", 3.0, 6.0, "Sponsor")],
    }
]


def _ffmpeg(*args: str) -> None:
    subprocess.run(  # noqa: S603 - test helper, fixed arguments
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],  # noqa: S607
        check=True,
        timeout=120,
    )


def _ffprobe(path: Path) -> dict:
    out = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],  # noqa: S607
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    return json.loads(out)


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format, *args) -> None:
        pass


@pytest.fixture(scope="module")
def media_url(tmp_path_factory) -> Iterator[str]:
    root = tmp_path_factory.mktemp("media")
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=10", "-ac", "2", str(root / TONE))
    _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=320x320", "-frames:v", "1", str(root / COVER))
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(root)))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def app(tmp_path, media_url) -> Iterator[App]:
    with running_app(tmp_path) as running:
        probe = running.manager._probe
        extract = probe._extract

        def enriched(url: str):
            info, warnings = extract(url)
            info.update(
                title="Sea Shanty",
                artist="Test Artist",
                uploader="Test Channel",
                duration=10,
                thumbnail=f"{media_url}/{COVER}",
                thumbnails=[{"url": f"{media_url}/{COVER}", "id": "0"}],
                chapters=CHAPTERS,
                sponsorblock_chapters=SPONSOR,
            )
            return info, warnings

        probe._extract = enriched
        yield running


def download(app: App, url: str, option_id: str, options: dict | None = None) -> tuple[dict, bytes]:
    probe = app.client.post("/api/probe", json={"url": url})
    assert probe.status_code == 200, probe.text
    body = {"probe_id": probe.json()["probe_id"], "option_id": option_id}
    if options:
        body["options"] = options
    created = app.client.post("/api/jobs", json=body)
    assert created.status_code == 202, created.text
    job = created.json()
    logs = []
    with app.client.stream("GET", job["events_url"]) as stream:
        for event in sse_events(stream):
            if event["event"] == "log":
                logs.append(event["data"]["msg"])
            elif event["event"] == "error":
                pytest.fail(f"job failed: {event['data']} / log: {logs}")
            elif event["event"] == "ready":
                ready = event["data"]
                break
    response = app.client.get(job["file_url"])
    assert response.status_code == 200
    assert ready["filename"] == job["suggested_name"]
    return ready, response.content


def save(app: App, name: str, content: bytes) -> Path:
    path = app.manager.jobs_dir.parent / name
    path.write_bytes(content)
    return path


def duration(path: Path) -> float:
    return float(_ffprobe(path)["format"]["duration"])


# --- tags and cover art (FR-15) ----------------------------------------------------------------


def test_mp3_has_tags_and_cover_art(app, media_url):
    from mutagen.id3 import ID3

    ready, content = download(app, f"{media_url}/{TONE}", "a:mp3:320")
    assert ready["filename"] == "Sea Shanty.mp3"
    tags = ID3(io.BytesIO(content))
    assert str(tags["TIT2"]) == "Sea Shanty"
    assert str(tags["TPE1"]) == "Test Artist"
    (cover,) = tags.getall("APIC")
    assert cover.mime == "image/jpeg"
    assert len(cover.data) > 100
    chapters = tags.getall("CHAP")
    assert [str(c.sub_frames["TIT2"]) for c in chapters] == ["One", "Two", "Three"]


def test_flac_has_tags_and_cover_art(app, media_url):
    from mutagen.flac import FLAC

    _, content = download(app, f"{media_url}/{TONE}", "a:flac:-")
    audio = FLAC(save(app, "check.flac", content))
    assert audio["title"] == ["Sea Shanty"]
    assert audio["artist"] == ["Test Artist"]
    assert len(audio.pictures) == 1


def test_tags_off(app, media_url):
    from mutagen.id3 import ID3

    _, content = download(
        app, f"{media_url}/{TONE}", "a:mp3:192", {"embed_meta": False, "embed_thumb": False}
    )
    tags = ID3(io.BytesIO(content)) if content[:3] == b"ID3" else {}
    assert "TIT2" not in tags
    assert not tags.getall("APIC") if tags else True


# --- trim, SponsorBlock, file names --------------------------------------------------------------


def test_trim_keeps_only_the_range(app, media_url):
    _, content = download(
        app,
        f"{media_url}/{TONE}",
        "a:mp3:320",
        {"trim": {"start": 2, "end": 5}, "embed_thumb": False},
    )
    assert abs(duration(save(app, "trim.mp3", content)) - 3) < 0.3


def test_sponsorblock_removes_the_segments(app, media_url):
    """The SponsorBlock postprocessor only asks the API for YouTube videos; here the segments
    are in the info already, so ModifyChapters cuts what it would have fetched."""
    _, content = download(
        app, f"{media_url}/{TONE}", "a:mp3:320", {"sponsorblock": ["sponsor"], "embed_thumb": False}
    )
    assert abs(duration(save(app, "cut.mp3", content)) - 7) < 0.3


def test_file_name_template(app, media_url):
    ready, _ = download(
        app,
        f"{media_url}/{TONE}",
        "a:mp3:128",
        {"filename_tpl": "%(artist,uploader)s - %(title)s", "embed_thumb": False},
    )
    assert ready["filename"] == "Test Artist - Sea Shanty.mp3"


# --- several files: ZIP --------------------------------------------------------------------------


def test_split_by_chapters_delivers_a_zip_of_tracks(app, media_url):
    ready, content = download(app, f"{media_url}/{TONE}", "a:mp3:192", {"split_chapters": True})
    assert ready["filename"] == "Sea Shanty.zip"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = archive.namelist()
        assert names == ["01 - One.mp3", "02 - Two.mp3", "03 - Three.mp3"]  # no unsplit file
        for name, expected in zip(names, (4, 4, 2), strict=True):
            path = save(app, name, archive.read(name))
            assert abs(duration(path) - expected) < 0.3


def test_user_flags_reach_yt_dlp(app, media_url):
    ready, content = download(
        app,
        f"{media_url}/{TONE}",
        "a:mp3:320",
        {
            "argv": ["--write-info-json", "--parse-metadata", "title:(?P<album>.+)"],
            "embed_thumb": False,
        },
    )
    assert ready["filename"] == "Sea Shanty.zip"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert sorted(archive.namelist()) == ["Sea Shanty.info.json", "Sea Shanty.mp3"]
        info = json.loads(archive.read("Sea Shanty.info.json"))
        mp3 = archive.read("Sea Shanty.mp3")
    assert info["album"] == "Sea Shanty"
    from mutagen.id3 import ID3

    assert str(ID3(io.BytesIO(mp3))["TALB"]) == "Sea Shanty"


def test_format_flags_need_the_override(app, media_url):
    plain, _ = download(
        app, f"{media_url}/{TONE}", "a:mp3:192", {"argv": ["-x", "--audio-format", "flac"]}
    )
    assert plain["filename"].endswith(".mp3")  # the page's choice wins
    over, content = download(
        app,
        f"{media_url}/{TONE}",
        "a:mp3:192",
        {"argv": ["-x", "--audio-format", "flac"], "override_format": True},
    )
    assert over["filename"] == "Sea Shanty.flac"
    assert content[:4] == b"fLaC"
