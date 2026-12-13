"""Worker process: entry point, pipe protocol and process-tree control (ADR-0002).

A worker runs exactly one download. It talks to the server through a one-way ``Pipe`` with small
dicts (``t`` is the message type):

- ``{"t": "stage", "stage": "processing", "label": "Converting to MP3"}``
- ``{"t": "progress", "pct": 42.1, "bytes": …, "total": …, "speed": …, "eta": …}`` (≤ 4 per second)
- ``{"t": "log", "level": "info", "msg": "…", "ts": 1765540000.1}``
- ``{"t": "done", "path": "<job>/Song.mp3", "size": 4120000}`` — last message on success
- ``{"t": "error", "code": "network", "detail": "…", "message": None, "hint": None}`` — on failure
- playlist jobs (Phase 7): ``{"t": "item", "index": 3, "state": …}`` per item (see
  ``ldlp.ytdlp.download.run_playlist``), progress with ``"item"``, and at the end
  ``{"t": "done", "finished": 9, "failed": 1}``

On POSIX the worker starts its own process group (``os.setsid``), so cancel can signal it together
with its ffmpeg and Deno children. On Windows (development only) cancel kills the process tree with
``taskkill /T /F``.

This module imports yt-dlp only inside :func:`main`: the forkserver preloads it anyway, and a
spawned child (Windows) can unpickle a :class:`WorkerSpec` without paying for the import.
"""

import contextlib
import multiprocessing
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from multiprocessing.connection import Connection
from multiprocessing.context import BaseContext
from pathlib import Path
from typing import Any

from ldlp.config import Settings

PROGRESS_INTERVAL_S = 0.25  # ≤ 4 progress events per second
WINDOWS = os.name == "nt"
_SIGKILL = getattr(signal, "SIGKILL", 9)
_TASKKILL = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"


@dataclass(frozen=True, slots=True)
class WorkerSpec:
    """Everything a worker needs; pickled into the child process."""

    job_id: str
    job_dir: str
    settings: Settings
    option_id: str
    options: dict[str, Any]  # ldlp.ytdlp.params.JobOptions fields
    url: str | None = None  # set: no probe info, extract first
    playlist: bool = False  # a playlist job: <job>/playlist.json lists the items


class ParentGone(BaseException):
    """The server end of the pipe is closed: stop working. A ``BaseException``, so neither a
    playlist's per-item error handling nor yt-dlp swallows it."""


class PipeReporter:
    """Sends worker events over the pipe; throttles progress to ``PROGRESS_INTERVAL_S``."""

    def __init__(self, conn: Connection, clock=time.monotonic) -> None:
        self._conn = conn
        self._clock = clock
        self._last_progress = float("-inf")

    def send(self, message: dict[str, Any]) -> None:
        try:
            self._conn.send(message)
        except BrokenPipeError, EOFError, OSError:
            raise ParentGone from None

    def stage(self, stage: str, label: str) -> None:
        self.send({"t": "stage", "stage": stage, "label": label})

    def progress(self, data: dict[str, Any], *, force: bool = False) -> None:
        now = self._clock()
        if not force and now - self._last_progress < PROGRESS_INTERVAL_S:
            return
        self._last_progress = now
        self.send({"t": "progress", **data})

    def log(self, level: str, msg: str) -> None:
        self.send({"t": "log", "level": level, "msg": msg, "ts": round(time.time(), 2)})


def main(spec: WorkerSpec, conn: Connection) -> None:
    """Child process entry point."""
    new_process_group()
    reporter = PipeReporter(conn)
    try:
        from ldlp.ytdlp import download
        from ldlp.ytdlp.params import JobOptions

        options = JobOptions(**spec.options)
        if spec.playlist:
            finished, failed = download.run_playlist(
                spec.settings, Path(spec.job_dir), spec.option_id, options, reporter
            )
            reporter.send({"t": "done", "finished": finished, "failed": failed})
            return
        path = download.run(
            spec.settings, Path(spec.job_dir), spec.option_id, options, reporter, url=spec.url
        )
        reporter.send({"t": "done", "path": str(path), "size": path.stat().st_size})
    except ParentGone:
        pass
    except BaseException as exc:  # report everything, including KeyboardInterrupt
        from ldlp.ytdlp.errors import from_exception

        error = from_exception(exc)
        with contextlib.suppress(ParentGone):
            reporter.send(
                {
                    "t": "error",
                    "code": error.code,
                    "detail": error.detail,
                    "message": error.message,
                    "hint": error.hint,
                }
            )
    finally:
        conn.close()


def new_process_group() -> None:
    """POSIX: become the leader of a new session and process group (no-op on Windows)."""
    setsid = getattr(os, "setsid", None)
    if setsid is not None:
        setsid()


def context() -> BaseContext:
    """``forkserver`` with yt-dlp preloaded on Linux (the container), else ``spawn``."""
    if "forkserver" in multiprocessing.get_all_start_methods():
        ctx = multiprocessing.get_context("forkserver")
        # yt-dlp is imported once in the fork server and shared copy-on-write by every worker.
        ctx.set_forkserver_preload(["ldlp.ytdlp.download", "ldlp.jobs.worker"])
        return ctx
    return multiprocessing.get_context("spawn")


# --- process-tree control (called from the server process) ------------------------------------


def terminate_tree(pid: int) -> None:
    """Ask the worker and its children to stop: SIGTERM to the group (POSIX), taskkill (Windows)."""
    if WINDOWS:
        _taskkill(pid)
    else:
        _signal_group(pid, signal.SIGTERM)


def kill_tree(pid: int) -> None:
    """Kill the worker and its children now: SIGKILL to the group (POSIX), taskkill (Windows)."""
    if WINDOWS:
        _taskkill(pid)
    else:
        _signal_group(pid, _SIGKILL)


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        # No group with that ID: the worker is gone, or hasn't called setsid yet (then it has no
        # children either). Never signal our own group.
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, sig)


def _taskkill(pid: int) -> None:
    # /T: the whole tree (ffmpeg, Deno), /F: force. Exit code 128 = already gone; ignored.
    subprocess.run(  # noqa: S603 - fixed executable, integer argument
        [str(_TASKKILL), "/PID", str(int(pid)), "/T", "/F"],
        capture_output=True,
        timeout=15,
        check=False,
    )
