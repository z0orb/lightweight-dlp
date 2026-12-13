"""JobManager with real worker processes running the fake targets in ``fake_workers``."""

import asyncio
import json
import re
import time

import fake_workers
import pytest

from conftest import load_fixture, pid_alive
from ldlp.config import Settings
from ldlp.jobs import manager as manager_module
from ldlp.jobs.manager import JobManager
from ldlp.jobs.models import JobState
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.params import JobOptions


class FakeProbe:
    def __init__(self) -> None:
        self.info = load_fixture("youtube_music")

    def get_info(self, probe_id: str):
        return None if probe_id == "p_expired" else self.info


def make_manager(tmp_path, target=fake_workers.succeed, **settings) -> JobManager:
    settings = Settings(data_dir=tmp_path, min_free_disk=0, **settings)
    return JobManager(settings, FakeProbe(), worker_target=target)


async def wait_for(predicate, timeout: float = 20.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.02)


def event_types(job) -> list[str]:
    return [event.type for event in job.events]


def run(coro):
    return asyncio.run(coro)


def test_successful_job(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            assert job.suggested_name == "The Deadfire Shanties ~ Aim Spirente.mp3"
            stored = json.loads((job.dir / "info.json").read_text(encoding="utf-8"))
            assert stored["id"] == "FUyIG3jXTwg"  # the cached probe info, for the worker
            await wait_for(lambda: job.state.is_end or job.state is JobState.READY)
            return job
        finally:
            await manager.stop()

    job = run(scenario())
    assert job.state is JobState.READY, job.error
    assert job.filename == "Song title.mp3"
    assert job.size == 1000
    assert event_types(job) == [
        "state", "stage",  # queued, "Starting"
        "state", "stage",  # downloading (the worker's identical stage is not repeated)
        "progress",  # three progress events, coalesced in the buffer
        "log",
        "state", "stage",  # processing, "Converting to MP3"
        "state", "stage", "ready",
    ]  # fmt: skip
    events = list(job.events)
    assert events[0].data == {"state": "queued", "position": 0}
    assert events[3].data == {"stage": "downloading", "label": "Downloading from YouTube"}
    assert events[4].data == {
        "stage": "downloading", "pct": 100.0, "bytes": 1000, "total": 1000, "speed": None,
        "eta": None,
    }  # fmt: skip
    assert events[7].data == {"stage": "processing", "label": "Converting to MP3"}
    assert events[-1].data == {
        "filename": "Song title.mp3",
        "size": 1000,
        "file_url": f"/api/jobs/{job.id}/file",
    }
    assert [e.id for e in events] == sorted(e.id for e in events)
    snapshot = job.snapshot()
    assert snapshot["state"] == "ready"
    assert snapshot["position"] is None
    assert snapshot["progress"] is None


def test_spec_reaches_the_worker(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.record_spec)
        await manager.start()
        try:
            job = await manager.create(
                option_id="a:orig:251",
                options={
                    "embed_thumb": False,
                    "lang": "en",
                    "trim": {"start": 10, "end": 20.5},
                    "sponsorblock": ["sponsor", "intro"],
                    "filename_tpl": "%(uploader)s - %(title)s",
                    "split_chapters": True,
                    "argv": ["--audio-quality", "0"],
                },
                probe_id="p_x",
            )
            await wait_for(lambda: job.state in (JobState.READY, JobState.ERROR))
            return job.file_path.read_text()
        finally:
            await manager.stop()

    text = run(scenario())
    expected = JobOptions(
        embed_thumb=False,
        lang="en",
        trim_start=10.0,
        trim_end=20.5,
        sponsorblock=("intro", "sponsor"),
        filename_tpl="%(uploader)s - %(title)s.%(ext)s",
        split_chapters=True,
        argv=("--audio-quality", "0"),
    )
    assert text == f"a:orig:251|{expected!r}|None"


def test_worker_crash_becomes_an_error(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.crash)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: job.state.is_end)
            await wait_for(lambda: not job.dir.exists(), 5)
            return job
        finally:
            await manager.stop()

    job = run(scenario())
    assert job.state is JobState.ERROR
    assert job.error["code"] == "internal"
    assert "exit code 1" in job.error["detail"]
    assert event_types(job)[-2:] == ["state", "error"]


def test_worker_error_is_reported(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.fail)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: job.state.is_end)
            return job
        finally:
            await manager.stop()

    job = run(scenario())
    assert job.error == {
        "code": "network",
        "message": "Couldn't reach the site.",
        "hint": "Check the server's connection and try again.",
        "detail": "timed out",
    }
    logs = [event.data for event in job.events if event.type == "log"]
    assert logs == [{"level": "error", "msg": "Unable to download webpage", "ts": 1.0}]


def test_file_outside_the_job_folder_is_refused(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.outside_file)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: job.state.is_end)
            return job
        finally:
            await manager.stop()

    job = run(scenario())
    assert job.state is JobState.ERROR
    assert job.error["code"] == "internal"


def test_second_job_waits_in_line(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.hang, max_concurrent_jobs=1)
        await manager.start()
        try:
            first = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: first.state is JobState.DOWNLOADING)
            second = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            third = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            seen = (second.snapshot(), third.snapshot()["position"], dict(second.stage))

            await manager.cancel(second)  # leaving the line moves the third job up
            moved = third.snapshot()["position"]
            await manager.cancel(first)  # a free slot starts the next job in line
            await wait_for(lambda: third.state is JobState.DOWNLOADING)
            return seen, moved, second, third
        finally:
            await manager.stop()

    (snapshot, third_position, stage), moved, second, third = run(scenario())
    assert snapshot["state"] == "queued"
    assert snapshot["position"] == 1
    assert third_position == 2
    assert stage == {"stage": "queued", "label": "Waiting in line (1 ahead)"}
    assert moved == 1
    assert second.state is JobState.CANCELLED
    assert event_types(second)[-2:] == ["state", "cancelled"]
    assert [e.data for e in third.events if e.type == "state"][:2] == [
        {"state": "queued", "position": 2},
        {"state": "queued", "position": 1},
    ]


def test_cancel_kills_the_worker_and_its_children(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.hang)
        await manager.start()
        try:
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: any(e.type == "log" for e in job.events))
            log_line = next(e.data["msg"] for e in job.events if e.type == "log")
            child = int(re.fullmatch(r"child (\d+)", log_line).group(1))
            worker_pid = job.pid
            assert pid_alive(worker_pid)
            assert pid_alive(child)
            started = time.monotonic()
            await manager.cancel(job)
            return job, worker_pid, child, time.monotonic() - started
        finally:
            await manager.stop()

    job, worker_pid, child, elapsed = run(scenario())
    assert elapsed < 3
    assert not pid_alive(worker_pid)
    assert not pid_alive(child)
    assert job.state is JobState.CANCELLED
    assert not job.dir.exists()


def test_stop_kills_running_workers(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path, fake_workers.hang)
        await manager.start()
        job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
        await wait_for(lambda: job.pid is not None)
        pid = job.pid
        await manager.stop()
        return pid, job

    pid, job = run(scenario())
    assert not pid_alive(pid)
    assert not job.dir.exists()


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"option_id": "a:mp3:999", "probe_id": "p_x"}, "invalid_option"),
        ({"option_id": "a:orig:999", "probe_id": "p_x"}, "invalid_option"),
        ({"option_id": "v:4320:mp4", "probe_id": "p_x"}, "invalid_option"),
        ({"option_id": None, "probe_id": "p_x"}, "invalid_option"),
        ({"option_id": "a:mp3:320", "probe_id": "p_expired"}, "probe_expired"),
        ({"option_id": "a:mp3:320"}, "bad_request"),
        ({"option_id": "a:mp3:320", "probe_id": "p_x", "options": []}, "bad_request"),
        ({"option_id": "a:mp3:320", "probe_id": "p_x", "options": {"x": 1}}, "invalid_option"),
    ],
)
def test_create_rejects_bad_requests(tmp_path, kwargs, code):
    async def scenario():
        manager = make_manager(tmp_path)
        with pytest.raises(LdlpError) as caught:
            await manager.create(**kwargs)
        return caught.value, manager

    error, manager = run(scenario())
    assert error.code == code
    assert manager.jobs == {}


def test_create_refuses_when_the_disk_is_full(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path)
        manager.settings = Settings(data_dir=tmp_path, min_free_disk=10**18)
        with pytest.raises(LdlpError) as caught:
            await manager.create(option_id="a:mp3:320", probe_id="p_x")
        return caught.value

    assert run(scenario()).code == "disk_full"


def test_a_queued_job_fails_if_the_disk_filled_up(tmp_path, monkeypatch):
    async def scenario():
        manager = make_manager(tmp_path)
        await manager.start()
        try:
            monkeypatch.setattr(manager_module, "free_disk", lambda path: 0)
            manager.settings = Settings(data_dir=tmp_path, min_free_disk=1)
            monkeypatch.setattr(manager, "_check_disk", lambda: None)
            job = await manager.create(option_id="a:mp3:320", probe_id="p_x")
            await wait_for(lambda: job.state.is_end)
            return job
        finally:
            await manager.stop()

    job = run(scenario())
    assert job.error["code"] == "disk_full"


def test_delivered_expired_and_discarded(tmp_path):
    async def scenario():
        manager = make_manager(tmp_path)
        await manager.start()
        try:
            jobs = [await manager.create(option_id="a:mp3:320", probe_id="p_x") for _ in range(3)]
            await wait_for(lambda: all(j.state is JobState.READY for j in jobs))
            delivered, expired, discarded = jobs
            manager.mark_delivered(delivered)
            manager.mark_delivered(delivered)  # a second fetch changes nothing
            manager.expire(expired)
            await manager.cancel(discarded)
            return jobs
        finally:
            await manager.stop()

    delivered, expired, discarded = run(scenario())
    assert delivered.state is JobState.DELIVERED
    assert event_types(delivered)[-2:] == ["state", "delivered"]
    assert event_types(delivered).count("delivered") == 1
    assert expired.state is JobState.EXPIRED
    assert [e.data for e in expired.events][-1] == {"state": "expired"}
    assert discarded.state is JobState.CANCELLED
    assert not discarded.dir.exists()
