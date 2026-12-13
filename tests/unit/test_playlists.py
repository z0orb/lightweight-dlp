"""Playlists (Phase 7): links, generic options, job options, the job model, the per-item worker
loop, the job manager, the item/ZIP endpoints and the ZIP stream."""

import asyncio
import io
import json
import time
import zipfile
from pathlib import Path

import fake_workers
import pytest

from conftest import local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.jobs.manager import JobManager
from ldlp.jobs.models import Item, ItemState, Job, JobState
from ldlp.urls import normalize
from ldlp.web import zipstream
from ldlp.ytdlp import download, formats, params
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.params import JobOptions, parse_option, playlist_template
from ldlp.ytdlp.probe import ProbeService, compact_playlist

PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLtest12345"


def playlist_info(*titles: str) -> dict:
    """A flat playlist as the probe stores it."""
    return compact_playlist(
        {
            "_type": "playlist",
            "id": "PLtest12345",
            "title": "Road trip",
            "channel": "Someone",
            "webpage_url": PLAYLIST_URL,
            "thumbnails": [{"url": "x"}],  # dropped
            "entries": [
                {
                    "_type": "url",
                    "id": f"vid{n:08d}",
                    "url": f"https://www.youtube.com/watch?v=vid{n:08d}",
                    "title": title,
                    "duration": 60 * n,
                    "description": "dropped",
                }
                for n, title in enumerate(titles, 1)
            ],
        }
    )


# --- links ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "listing"),
    [
        ("https://www.youtube.com/playlist?list=PLabcdefGHIJ&si=x",
         "https://www.youtube.com/playlist?list=PLabcdefGHIJ"),
        ("https://youtu.be/FUyIG3jXTwg?list=PLabcdefGHIJ&index=4",
         "https://www.youtube.com/playlist?list=PLabcdefGHIJ"),
        ("https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&start_radio=1",
         "https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg"),
        ("https://www.youtube.com/watch?v=FUyIG3jXTwg", None),
        ("https://example.com/album/1", None),
    ],
)  # fmt: skip
def test_playlist_url(raw, listing):
    assert normalize(raw).playlist_url == listing


# --- generic options -----------------------------------------------------------------------------


def test_playlist_options_estimate_from_durations():
    rows = formats.playlist_options([60, None, 120])
    best, mp3 = rows["audio"][0], rows["audio"][1]
    assert best["id"] == "a:best:orig" and best["best"] and best["ext"] is None
    assert mp3["id"] == "a:mp3:320"
    assert mp3["size"] == 320 * 1000 // 8 * 180
    assert all(row["size_estimated"] for row in rows["audio"] + rows["video"])
    assert {row["group"] for row in rows["audio"][:3]} == {"primary"}
    assert [row["id"] for row in rows["video"] if row["group"] == "primary"] == [
        "v:1080:mp4",
        "v:720:mp4",
        "v:480:mp4",
        "v:360:mp4",
    ]
    assert set(rows["video"][0]["alt"]) == {"mkv", "webm"}
    assert rows["containers"] == ["mp4", "mkv", "webm"]


def test_playlist_options_without_durations_have_no_size():
    assert formats.playlist_options([None, None])["audio"][0]["size"] is None


# --- job options and params ----------------------------------------------------------------------


def test_best_audio_option():
    option = parse_option("a:best:orig")
    assert option.family == "bestaudio" and option.is_audio
    plan = params.build_plan(option, JobOptions(), Path("job"), None)
    assert plan.params["format"] == "bestaudio/best"
    assert plan.params["postprocessors"][0] == {
        "key": "FFmpegExtractAudio",
        "preferredcodec": "best",
    }


def test_best_audio_ext_follows_the_selected_format():
    info = {
        "formats": [
            {"format_id": "140", "ext": "m4a", "acodec": "mp4a.40.2", "vcodec": "none", "abr": 129},
            {"format_id": "251", "ext": "webm", "acodec": "opus", "vcodec": "none", "abr": 135},
        ]
    }
    assert params.final_ext(parse_option("a:best:orig"), info) == "opus"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, ()), ([3, 1, 3], (1, 3)), ([1], (1,))],
)
def test_items_option(raw, expected):
    assert JobOptions.from_json({"items": raw}).items == expected


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ([], "bad_request"),
        ("1-3", "bad_request"),
        ([1, "2"], "bad_request"),
        ([True], "bad_request"),
        ([0], "invalid_option"),
        (list(range(1, params.MAX_ITEMS + 2)), "bad_request"),
    ],
)
def test_items_option_rejects(raw, code):
    with pytest.raises(LdlpError) as caught:
        JobOptions.from_json({"items": raw})
    assert caught.value.code == code


def test_playlist_template_pads_to_the_list_length():
    assert playlist_template(9).startswith("%(playlist_index)02d - ")
    assert playlist_template(150).startswith("%(playlist_index)03d - ")
    name = params.suggested_name(
        {"title": "Song", "id": "x", "playlist_index": 7}, "mp3", playlist_template(150)
    )
    assert name == "007 - Song.mp3"


# --- model ---------------------------------------------------------------------------------------


def test_playlist_snapshot():
    job = Job(id="j_x", dir=Path("j"), option_id="a:mp3:320", created=0.0)
    job.playlist = {"id": "PL", "title": "Road trip", "count": 3}
    job.items = {1: Item(1, "a"), 2: Item(2, "b"), 3: Item(3, "c")}
    job.items[1].state = ItemState.DELIVERED
    job.items[2].state = ItemState.ERROR
    snapshot = job.snapshot()
    assert snapshot["playlist"] == {
        "id": "PL",
        "title": "Road trip",
        "count": 3,
        "done": 1,
        "failed": 1,
    }
    assert [item["state"] for item in snapshot["items"]] == ["delivered", "error", "queued"]
    single = Job(id="j_y", dir=Path("j"), option_id="a:mp3:320", created=0.0)
    assert "items" not in single.snapshot()


# --- the per-item worker loop --------------------------------------------------------------------


class PlaylistReport:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.logs: list[str] = []

    def send(self, message) -> None:
        self.sent.append(message)

    def stage(self, stage, label) -> None:
        raise AssertionError("a playlist reports item states, not stages")

    def progress(self, data, *, force=False) -> None:
        self.sent.append({"t": "progress", **data})

    def log(self, level, msg) -> None:
        self.logs.append(msg)


def write_listing(job_dir: Path, info: dict, wanted: list[int]) -> None:
    job_dir.mkdir(parents=True, exist_ok=True)
    entries = {e["index"]: e for e in info["entries"]}
    listing = {"id": info["id"], "title": info["title"], "count": len(entries)}
    listing["entries"] = [entries[n] for n in wanted]
    (job_dir / download.PLAYLIST_FILE).write_text(json.dumps(listing), encoding="utf-8")


def test_run_playlist_goes_on_after_a_failing_item(tmp_path, monkeypatch):
    job_dir = tmp_path / "job"
    write_listing(job_dir, playlist_info("a", "b", "c"), [1, 2, 3])
    calls = []

    def fake_run(settings, folder, option_id, options, report, *, url, extra_info):
        calls.append((folder.name, url, extra_info["playlist_index"], extra_info["playlist"]))
        if extra_info["playlist_index"] == 2:
            raise LdlpError("private", "Private video")
        report.stage("downloading", "Downloading from YouTube")
        report.progress({"pct": 50.0})
        (folder / "info.json").write_text("{}")
        path = folder / f"0{extra_info['playlist_index']} - x.mp3"
        path.write_bytes(b"ID3")
        return path

    monkeypatch.setattr(download, "run", fake_run)
    report = PlaylistReport()
    settings = Settings(data_dir=tmp_path, min_free_disk=0)
    result = download.run_playlist(
        settings, job_dir, "a:mp3:320", JobOptions(), report, ahead=10, sleep=lambda s: None
    )
    assert result == (2, 1)
    assert [c[0] for c in calls] == ["item-00001", "item-00002", "item-00003"]
    assert calls[0][1] == "https://www.youtube.com/watch?v=vid00000001"
    assert calls[0][3] == "Road trip"
    states = [(m["index"], m["state"]) for m in report.sent if m["t"] == "item"]
    assert states == [
        (1, "preparing"),
        (1, "downloading"),
        (1, "ready"),
        (2, "preparing"),
        (2, "error"),
        (3, "preparing"),
        (3, "downloading"),
        (3, "ready"),
    ]
    error = next(m for m in report.sent if m.get("state") == "error")
    assert error["code"] == "private"
    assert {"t": "progress", "pct": 50.0, "item": 3} in report.sent
    assert not (job_dir / "item-00002").exists()  # a failed item leaves nothing
    assert [p.name for p in (job_dir / "item-00001").iterdir()] == ["01 - x.mp3"]  # info.json gone


def test_run_playlist_waits_for_room_and_gives_up(tmp_path, monkeypatch):
    job_dir = tmp_path / "job"
    write_listing(job_dir, playlist_info("a", "b"), [1, 2])

    def fake_run(settings, folder, *args, **kwargs):
        path = folder / "x.mp3"
        path.write_bytes(b"x")
        return path

    monkeypatch.setattr(download, "run", fake_run)
    slept = []
    report = PlaylistReport()
    settings = Settings(data_dir=tmp_path, min_free_disk=0)
    (job_dir / "item-00009").mkdir()  # an item nobody fetched yet
    with pytest.raises(LdlpError) as caught:
        download.run_playlist(
            settings, job_dir, "a:mp3:320", JobOptions(), report, ahead=1, wait_s=1.0,
            sleep=slept.append,
        )  # fmt: skip
    assert caught.value.code == "expired"
    assert len(slept) == 4  # 0.25 s steps
    assert [m["index"] for m in report.sent if m.get("state") == "ready"] == [1]


# --- job manager ---------------------------------------------------------------------------------


class FakeProbe:
    def __init__(self, info: dict) -> None:
        self.info = info

    def get_info(self, probe_id: str):
        return self.info


async def wait_for(predicate, timeout: float = 20.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


def test_playlist_job_items_ready_delivered(tmp_path):
    async def scenario():
        info = playlist_info("a", "fail", "c")
        settings = Settings(data_dir=tmp_path, min_free_disk=0)
        manager = JobManager(settings, FakeProbe(info), worker_target=fake_workers.playlist)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            assert job.is_playlist
            assert job.playlist == {"id": "PLtest12345", "title": "Road trip", "count": 3}
            assert job.suggested_name == "Road trip.zip"
            assert job.options.filename_tpl == playlist_template(3)
            listing = json.loads((job.dir / "playlist.json").read_text(encoding="utf-8"))
            assert [e["index"] for e in listing["entries"]] == [1, 2, 3]

            # nobody fetches: the worker stops after item 3 is ready (items 1 and 3 waiting)
            await wait_for(lambda: job.items[3].state is ItemState.READY)
            await wait_for(lambda: job.state is JobState.READY)
            assert job.items[2].state is ItemState.ERROR
            assert job.items[2].error["code"] == "unavailable"
            manager.mark_item_delivered(job, 1)
            assert job.state is JobState.READY  # item 3 is still waiting
            manager.mark_item_delivered(job, 3)
            assert job.state is JobState.DELIVERED
            return job
        finally:
            await manager.stop()

    job = asyncio.run(scenario())
    types = [e.type for e in job.events]
    assert types.count("ready") == 1 and types[-1] == "delivered"
    items = [(e.data["index"], e.data["state"]) for e in job.events if e.type == "item"]
    assert (2, "error") in items and items[-1] == (3, "delivered")
    progress = [e.data for e in job.events if e.type == "progress"]
    assert progress[-1]["item"] == 3
    ready = next(e.data for e in job.events if e.type == "ready")
    assert ready == {
        "finished": 2,
        "failed": 1,
        "filename": "Road trip.zip",
        "zip_url": f"/api/jobs/{job.id}/zip",
    }


def test_playlist_job_where_every_item_fails(tmp_path):
    async def scenario():
        settings = Settings(data_dir=tmp_path, min_free_disk=0)
        manager = JobManager(
            settings, FakeProbe(playlist_info("fail", "fail")), worker_target=fake_workers.playlist
        )
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: job.state.is_end)
            return job
        finally:
            await manager.stop()

    job = asyncio.run(scenario())
    assert job.state is JobState.ERROR
    assert job.error["code"] == "playlist_failed"


@pytest.mark.parametrize(
    ("option_id", "options", "message"),
    [
        ("a:orig:251", None, "playlist's formats"),
        ("v:best:mp4", None, "playlist's formats"),
        ("a:mp3:320", {"items": [4]}, "Item 4 isn't in the playlist."),
    ],
)
def test_playlist_job_refuses(tmp_path, option_id, options, message):
    async def scenario():
        settings = Settings(data_dir=tmp_path, min_free_disk=0)
        manager = JobManager(settings, FakeProbe(playlist_info("a", "b", "c")))
        with pytest.raises(LdlpError) as caught:
            await manager.create(option_id=option_id, options=options, probe_id="p_x")
        return caught.value

    error = asyncio.run(scenario())
    assert error.code == "invalid_option"
    assert message in error.detail


def test_items_only_for_playlists(tmp_path):
    from conftest import load_fixture

    async def scenario():
        settings = Settings(data_dir=tmp_path, min_free_disk=0)
        manager = JobManager(settings, FakeProbe(load_fixture("youtube_music")))
        with pytest.raises(LdlpError) as caught:
            await manager.create(option_id="a:mp3:320", options={"items": [1]}, probe_id="p_x")
        return caught.value

    assert asyncio.run(scenario()).code == "invalid_option"


# --- endpoints -----------------------------------------------------------------------------------


def make_client(tmp_path, info: dict):
    settings = Settings(data_dir=tmp_path, min_free_disk=0)
    probe = ProbeService(settings, extractor=lambda url: (info, []))
    manager = JobManager(settings, probe, worker_target=fake_workers.playlist)
    return local_client(create_app(settings, probe, manager)), manager


def start(client, items=None) -> dict:
    probe = client.post("/api/probe", json={"url": PLAYLIST_URL}).json()
    assert probe["kind"] == "playlist"
    options = {"items": items} if items else None
    body = {"probe_id": probe["probe_id"], "option_id": "a:mp3:320", "options": options}
    response = client.post("/api/jobs", json=body)
    assert response.status_code == 202, response.text
    return response.json()


def wait_snapshot(client, job_id: str, predicate, timeout: float = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = client.get(f"/api/jobs/{job_id}").json()
        if predicate(snapshot):
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"timed out: {snapshot}")


def test_item_files_endpoint(tmp_path):
    client, _ = make_client(tmp_path, playlist_info("a", "fail", "c"))
    with client:
        job = start(client)
        assert job["kind"] == "playlist"
        assert job["file_url"] is None
        assert job["items"] == [1, 2, 3]
        job_id = job["job_id"]
        url = f"/api/jobs/{job_id}/items/{{}}/file"

        wait_snapshot(client, job_id, lambda s: s["items"][0]["state"] == "ready")
        first = client.get(url.format(1))
        assert first.status_code == 200
        assert first.content.startswith(b"ID3\x01")
        assert "01%20-%20a.mp3" in first.headers["content-disposition"]
        assert client.get(url.format(1)).status_code == 410  # delivered and deleted
        assert client.get(url.format(9)).status_code == 404
        assert client.get(f"/api/jobs/{job_id}/file").status_code in (409, 410)

        snapshot = wait_snapshot(client, job_id, lambda s: s["state"] == "ready")
        assert client.get(url.format(2)).status_code == 410  # failed
        assert client.get(url.format(3)).status_code == 200
        snapshot = wait_snapshot(client, job_id, lambda s: s["state"] == "delivered")
        assert snapshot["playlist"]["done"] == 2
        assert not (tmp_path / "jobs" / job_id / "item-00003").exists()


def test_zip_endpoint(tmp_path):
    client, _ = make_client(tmp_path, playlist_info("a", "fail", "c"))
    with client:
        job = start(client)
        assert job["suggested_name"] == "Road trip.zip"
        response = client.get(job["zip_url"])
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert archive.testzip() is None
            assert archive.namelist() == ["01 - a.mp3", "03 - c.mp3"]
            assert archive.read("03 - c.mp3") == b"ID3" + b"\x03" * 997
        snapshot = wait_snapshot(client, job["job_id"], lambda s: s["state"] == "delivered")
        assert [i["state"] for i in snapshot["items"]] == ["delivered", "error", "delivered"]
        assert client.get(job["zip_url"]).status_code == 410


def test_zip_of_a_single_job_and_a_busy_zip(tmp_path):
    client, manager = make_client(tmp_path, playlist_info("a"))
    with client:
        job = start(client)
        manager.get(job["job_id"]).zip_open = True
        assert client.get(job["zip_url"]).json()["error"]["code"] == "zip_busy"
        manager.get(job["job_id"]).zip_open = False
        assert client.delete(f"/api/jobs/{job['job_id']}").status_code == 204
        assert client.get(job["zip_url"]).status_code == 410


# --- ZIP stream ----------------------------------------------------------------------------------


class FakeManager:
    def __init__(self) -> None:
        self.delivered: list[int] = []

    def mark_item_delivered(self, job, index, *, finish=True) -> None:
        job.items[index].state = ItemState.DELIVERED
        self.delivered.append(index)


def test_zip_chunks_wait_for_items_and_end_with_the_job(tmp_path):
    job = Job(id="j_z", dir=tmp_path, option_id="a:mp3:320", created=0.0)
    job.playlist = {"id": "PL", "title": "t", "count": 2}
    job.items = {1: Item(1), 2: Item(2)}
    job.state = JobState.DOWNLOADING
    manager = FakeManager()

    def finish(index: int, data: bytes) -> None:
        path = tmp_path / f"{index}.bin"
        path.write_bytes(data)
        item = job.items[index]
        item.state, item.path, item.filename = ItemState.READY, path, f"{index:02d} - x.bin"
        job.publish("item", {"index": index, "state": "ready"})

    async def scenario() -> bytes:
        out = bytearray()

        async def consume():
            async for data, item in zipstream.chunks(job, manager, chunk_size=1000):
                out.extend(data)
                if item is not None:
                    manager.mark_item_delivered(job, item.index, finish=False)

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        assert not out  # nothing ready yet: waiting, not finished
        finish(2, b"b" * 2500)
        await asyncio.sleep(0.05)
        finish(1, b"a" * 10)
        job.state = JobState.READY
        job.publish("ready", {})
        await asyncio.wait_for(task, 5)
        return bytes(out)

    data = asyncio.run(scenario())
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.namelist() == ["02 - x.bin", "01 - x.bin"]  # in the order they came
        assert archive.read("02 - x.bin") == b"b" * 2500
    assert manager.delivered == [2, 1]


def test_zip_chunks_stop_when_the_job_is_cancelled(tmp_path):
    job = Job(id="j_z", dir=tmp_path, option_id="a:mp3:320", created=0.0)
    job.playlist = {"id": "PL", "title": "t", "count": 1}
    job.items = {1: Item(1)}
    job.state = JobState.CANCELLED

    async def scenario():
        async for _ in zipstream.chunks(job, FakeManager()):
            pass

    with pytest.raises(zipstream.JobEnded):
        asyncio.run(scenario())


def test_run_playlist_keeps_the_file_in_a_relative_folder(tmp_path, monkeypatch):
    """yt-dlp reports the finished file with an absolute path; the job folder may be relative
    (``LDLP_DATA_DIR=./data``): the file must survive the cleanup of the item's folder."""
    monkeypatch.chdir(tmp_path)
    job_dir = Path("job")
    write_listing(job_dir, playlist_info("a"), [1])

    def fake_run(settings, folder, *args, **kwargs):
        (folder / "info.json").write_text("{}")
        path = (folder / "01 - a.opus").resolve()
        path.write_bytes(b"OggS")
        return path

    monkeypatch.setattr(download, "run", fake_run)
    report = PlaylistReport()
    settings = Settings(data_dir=Path("data"), min_free_disk=0)
    assert download.run_playlist(settings, job_dir, "a:best:orig", JobOptions(), report) == (1, 0)
    assert [p.name for p in (job_dir / "item-00001").iterdir()] == ["01 - a.opus"]
    ready = next(m for m in report.sent if m.get("state") == "ready")
    assert ready["size"] == 4
