"""Worker process plumbing: pipe reporter, entry point, process-tree control (POSIX and Windows)."""

import asyncio
import os
import signal
from pathlib import Path

import pytest
from yt_dlp.utils import DownloadError

from ldlp.config import Settings
from ldlp.jobs import manager as manager_module
from ldlp.jobs import worker
from ldlp.jobs.models import Job
from ldlp.ytdlp import download

SIGKILL = getattr(signal, "SIGKILL", 9)


class FakeConn:
    def __init__(self, broken: bool = False) -> None:
        self.sent: list[dict] = []
        self.closed = False
        self.broken = broken

    def send(self, message) -> None:
        if self.broken:
            raise BrokenPipeError
        self.sent.append(message)

    def close(self) -> None:
        self.closed = True


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


# --- PipeReporter ------------------------------------------------------------------------------


def test_progress_is_throttled_to_four_per_second():
    conn, clock = FakeConn(), Clock()
    reporter = worker.PipeReporter(conn, clock=clock)
    for _ in range(20):  # 20 updates within 1 s → 4 sent
        reporter.progress({"pct": 1.0})
        clock.now += 0.05
    assert len(conn.sent) == 4
    assert conn.sent[0] == {"t": "progress", "pct": 1.0}


def test_forced_progress_is_always_sent():
    conn, clock = FakeConn(), Clock()
    reporter = worker.PipeReporter(conn, clock=clock)
    reporter.progress({"pct": 99.0})
    reporter.progress({"pct": 100.0}, force=True)
    assert [m["pct"] for m in conn.sent] == [99.0, 100.0]


def test_stage_and_log_messages():
    conn = FakeConn()
    reporter = worker.PipeReporter(conn)
    reporter.stage("processing", "Converting to MP3")
    reporter.log("warning", "slow")
    assert conn.sent[0] == {"t": "stage", "stage": "processing", "label": "Converting to MP3"}
    assert conn.sent[1]["t"] == "log"
    assert conn.sent[1]["level"] == "warning"
    assert conn.sent[1]["msg"] == "slow"
    assert isinstance(conn.sent[1]["ts"], float)


def test_a_closed_pipe_means_the_server_is_gone():
    reporter = worker.PipeReporter(FakeConn(broken=True))
    with pytest.raises(worker.ParentGone):
        reporter.stage("downloading", "x")


# --- main() ------------------------------------------------------------------------------------


def spec(tmp_path: Path, **kwargs) -> worker.WorkerSpec:
    values = {
        "job_id": "j_test",
        "job_dir": str(tmp_path),
        "settings": Settings(data_dir=tmp_path),
        "option_id": "a:mp3:320",
        "options": {"embed_meta": None, "embed_thumb": False, "lang": None},
    }
    return worker.WorkerSpec(**(values | kwargs))


def test_main_reports_the_finished_file(tmp_path, monkeypatch):
    seen = {}

    def fake_run(settings, job_dir, option_id, options, report, *, url=None):
        seen.update(job_dir=job_dir, option_id=option_id, options=options, url=url)
        report.stage("processing", "Converting to MP3")
        path = job_dir / "Song.mp3"
        path.write_bytes(b"12345")
        return path

    monkeypatch.setattr(download, "run", fake_run)
    monkeypatch.setattr(worker, "new_process_group", lambda: None)
    conn = FakeConn()
    worker.main(spec(tmp_path), conn)

    assert seen["job_dir"] == tmp_path
    assert seen["options"].embed_thumb is False
    assert seen["url"] is None
    assert conn.sent[-1] == {"t": "done", "path": str(tmp_path / "Song.mp3"), "size": 5}
    assert conn.closed


@pytest.mark.parametrize(
    ("exc", "code", "detail"),
    [
        (DownloadError("ERROR: Unable to download webpage: timed out"), "network", None),
        (RuntimeError("boom"), "internal", "boom"),
        (KeyboardInterrupt(), "internal", ""),
    ],
)
def test_main_reports_errors(tmp_path, monkeypatch, exc, code, detail):
    def fake_run(*args, **kwargs):
        raise exc

    monkeypatch.setattr(download, "run", fake_run)
    monkeypatch.setattr(worker, "new_process_group", lambda: None)
    conn = FakeConn()
    worker.main(spec(tmp_path), conn)

    message = conn.sent[-1]
    assert message["t"] == "error"
    assert message["code"] == code
    if detail is not None:
        assert message["detail"] == detail
    assert conn.closed


def test_main_stops_quietly_when_the_server_is_gone(tmp_path, monkeypatch):
    def fake_run(settings, job_dir, option_id, options, report, *, url=None):
        report.stage("downloading", "x")
        raise AssertionError("not reached")

    monkeypatch.setattr(download, "run", fake_run)
    monkeypatch.setattr(worker, "new_process_group", lambda: None)
    conn = FakeConn(broken=True)
    worker.main(spec(tmp_path), conn)
    assert conn.closed


def test_new_process_group_calls_setsid(monkeypatch):
    calls = []
    monkeypatch.setattr(os, "setsid", lambda: calls.append("setsid"), raising=False)
    worker.new_process_group()
    assert calls == ["setsid"]


def test_new_process_group_is_a_no_op_without_setsid(monkeypatch):
    monkeypatch.delattr(os, "setsid", raising=False)
    worker.new_process_group()  # Windows: nothing to do


def test_context_matches_the_platform():
    ctx = worker.context()
    expected = "spawn" if os.name == "nt" else "forkserver"
    assert ctx.get_start_method() == expected


# --- process-tree control ----------------------------------------------------------------------


@pytest.fixture
def posix(monkeypatch):
    """Pretend to be POSIX and record os.killpg / os.kill calls."""
    calls: list[tuple] = []
    monkeypatch.setattr(worker, "WINDOWS", False)
    monkeypatch.setattr(
        os, "killpg", lambda pid, sig: calls.append(("killpg", pid, sig)), raising=False
    )
    monkeypatch.setattr(os, "kill", lambda pid, sig: calls.append(("kill", pid, sig)))
    return calls


def test_posix_terminate_signals_the_whole_group(posix):
    worker.terminate_tree(4321)
    assert posix == [("killpg", 4321, signal.SIGTERM)]


def test_posix_kill_signals_the_whole_group(posix):
    worker.kill_tree(4321)
    assert posix == [("killpg", 4321, SIGKILL)]


def test_posix_falls_back_to_the_worker_alone(monkeypatch, posix):
    def no_group(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(os, "killpg", no_group, raising=False)
    worker.terminate_tree(4321)  # before setsid: no group yet, never signal our own
    assert posix == [("kill", 4321, signal.SIGTERM)]


def test_posix_ignores_a_worker_that_is_already_gone(monkeypatch):
    def gone(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(worker, "WINDOWS", False)
    monkeypatch.setattr(os, "killpg", gone, raising=False)
    monkeypatch.setattr(os, "kill", gone)
    worker.kill_tree(4321)


def test_windows_kills_the_tree_with_taskkill(monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "WINDOWS", True)
    monkeypatch.setattr(worker.subprocess, "run", lambda args, **kw: calls.append((args, kw)))
    worker.terminate_tree(4321)
    worker.kill_tree(4321)
    assert len(calls) == 2
    args, kwargs = calls[0]
    assert args[0].lower().endswith("taskkill.exe")
    assert args[1:] == ["/PID", "4321", "/T", "/F"]
    assert kwargs["check"] is False


def test_cancel_escalates_from_sigterm_to_sigkill(tmp_path, monkeypatch):
    """The POSIX cancel sequence: SIGTERM, SIGKILL after the grace, SIGKILL for stragglers."""
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(worker, "WINDOWS", False)
    monkeypatch.setattr(worker, "terminate_tree", lambda pid: calls.append(("term", pid)))
    monkeypatch.setattr(worker, "kill_tree", lambda pid: calls.append(("kill", pid)))
    monkeypatch.setattr(manager_module, "TERM_GRACE_S", 0.05)
    monkeypatch.setattr(manager_module, "KILL_WAIT_S", 0.05)

    async def scenario():
        manager = manager_module.JobManager(Settings(data_dir=tmp_path), probe=None)
        job = Job(id="j_x", dir=tmp_path / "j_x", option_id="a:mp3:320", created=0.0, pid=4321)
        job.task = asyncio.create_task(asyncio.sleep(10))  # a worker that ignores SIGTERM
        try:
            await manager._stop_worker(job)
        finally:
            job.task.cancel()

    asyncio.run(scenario())
    assert calls == [("term", 4321), ("kill", 4321), ("kill", 4321)]


def test_cancel_needs_no_sigkill_when_the_worker_stops(tmp_path, monkeypatch):
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(worker, "WINDOWS", True)
    monkeypatch.setattr(worker, "terminate_tree", lambda pid: calls.append(("term", pid)))
    monkeypatch.setattr(worker, "kill_tree", lambda pid: calls.append(("kill", pid)))

    async def scenario():
        manager = manager_module.JobManager(Settings(data_dir=tmp_path), probe=None)
        job = Job(id="j_x", dir=tmp_path / "j_x", option_id="a:mp3:320", created=0.0, pid=4321)
        job.task = asyncio.create_task(asyncio.sleep(0))
        await manager._stop_worker(job)

    asyncio.run(scenario())
    assert calls == [("term", 4321)]
