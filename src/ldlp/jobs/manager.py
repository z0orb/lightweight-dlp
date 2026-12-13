"""Job registry, download slots, worker lifecycle and event fan-out (ADR-0002, ADR-0004).

- At most ``MAX_CONCURRENT_JOBS`` workers run at once; other jobs wait in line (``queued`` with a
  ``position``, 1 = next).
- Each running job has a worker process and a reader thread. The thread receives the worker's
  messages and hands them to the event loop with ``call_soon_threadsafe``; everything that changes
  a job happens on the event loop.
- A job moves forward only (``FLOW``); end states are final.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
import multiprocessing.connection
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable
from multiprocessing.connection import Connection
from multiprocessing.context import BaseContext
from pathlib import Path
from typing import Any

from ldlp.config import Settings
from ldlp.jobs import worker
from ldlp.jobs.janitor import Janitor, free_disk, remove_tree
from ldlp.jobs.models import FLOW, Job, JobState
from ldlp.urls import site_name
from ldlp.ytdlp import guard
from ldlp.ytdlp.download import INFO_FILE
from ldlp.ytdlp.errors import ERRORS, LdlpError
from ldlp.ytdlp.params import (
    JobOptions,
    check_option,
    check_options,
    job_ext,
    name_template,
    parse_option,
    suggested_name,
)
from ldlp.ytdlp.probe import ProbeService

log = logging.getLogger("ldlp.jobs")

TERM_GRACE_S = 3.0  # SIGTERM → SIGKILL
KILL_WAIT_S = 10.0  # after SIGKILL, how long to wait for the worker to be gone
_WORKER_STAGES = {"preparing", "downloading", "processing"}
_PROGRESS_KEYS = ("pct", "bytes", "total", "speed", "eta")


def new_job_id() -> str:
    return "j_" + secrets.token_urlsafe(16)  # 128 random bits (04-security.md)


class JobManager:
    def __init__(
        self,
        settings: Settings,
        probe: ProbeService,
        *,
        worker_target: Callable[[worker.WorkerSpec, Connection], None] | None = None,
        mp_context: BaseContext | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.jobs_dir = settings.data_dir / "jobs"
        self.jobs: dict[str, Job] = {}
        self.janitor = Janitor(self, job_ttl_s=settings.job_ttl_min * 60)
        self._probe = probe
        self._target = worker_target or worker.main
        self._ctx = mp_context or worker.context()
        self._slots = max(1, settings.max_concurrent_jobs)
        self._running: set[Job] = set()
        self._waiting: deque[Job] = deque()
        self._background: set[asyncio.Task] = set()
        self._janitor_task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.accepting = True  # False while the server waits to restart after a yt-dlp update

    # --- lifecycle -----------------------------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._prepare_jobs_dir)
        self._janitor_task = asyncio.create_task(self.janitor.run(), name="ldlp-janitor")

    async def stop(self) -> None:
        if self._janitor_task is not None:
            self._janitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._janitor_task
        self._waiting.clear()
        running = list(self._running)
        for job in running:
            job.cancel_requested = True
            if job.pid is not None:
                await asyncio.to_thread(worker.kill_tree, job.pid)
        tasks = [job.task for job in running if job.task is not None]
        if tasks:
            await asyncio.wait(tasks, timeout=10)
        if self._background:
            await asyncio.wait(self._background, timeout=10)
        await asyncio.to_thread(self.janitor.startup_sweep)

    def _prepare_jobs_dir(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.janitor.startup_sweep()

    # --- public API ----------------------------------------------------------------------------

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    @property
    def busy(self) -> bool:
        """Whether a job is running or waiting (a restart waits for this to become false)."""
        return bool(self._running or self._waiting)

    async def create(
        self,
        *,
        option_id: object,
        options: object = None,
        probe_id: str | None = None,
        url: str | None = None,
    ) -> Job:
        """Validate a job request, prepare its folder and queue it. Raises :class:`LdlpError`."""
        if not self.accepting:
            raise LdlpError("restarting")
        option = parse_option(option_id)
        job_options = JobOptions.from_json(options)
        # The user's yt-dlp flags: checked here so a bad one is refused at once (the worker
        # checks them again when it builds its params).
        user = None
        if job_options.argv:
            user = await asyncio.to_thread(guard.require, list(job_options.argv))
        info = None
        if probe_id is not None:
            info = self._probe.get_info(probe_id)
            if info is None:
                raise LdlpError("probe_expired")
            check_option(option, info)
        elif url is None:
            raise LdlpError("bad_request", "send probe_id or url")
        check_options(option, job_options, info)
        self._check_disk()

        job_id = new_job_id()
        job = Job(
            id=job_id,
            dir=self.jobs_dir / job_id,
            option_id=option.id,
            created=self.clock(),
            options=job_options,
            probe_id=probe_id,
            url=None if info is not None else url,
            source=(info or {}).get("webpage_url") or url,
        )
        self.jobs[job_id] = job  # registered first, so the janitor never sees an orphan folder
        try:
            job.suggested_name = await asyncio.to_thread(
                self._prepare_job_dir, job, info, option, user
            )
        except BaseException:
            self.jobs.pop(job_id, None)
            await asyncio.to_thread(remove_tree, job.dir)
            raise
        log.info("job %s created: %s", job_id, option.id)
        self._enqueue(job)
        return job

    async def cancel(self, job: Job) -> None:
        """``DELETE /api/jobs/{id}``: stop a queued or running job, or discard a finished one."""
        if job.state.is_active:
            job.cancel_requested = True
            if job in self._waiting:
                self._waiting.remove(job)
                self._update_positions()
            elif job.task is not None:
                await self._stop_worker(job)
            self._end(job, JobState.CANCELLED)
            log.info("job %s cancelled", job.id)
        elif job.state is JobState.READY:
            self._end(job, JobState.CANCELLED)
        await asyncio.to_thread(remove_tree, job.dir)

    def mark_delivered(self, job: Job) -> None:
        """The file endpoint sent the last byte."""
        if job.state is not JobState.READY:
            return
        job.state = JobState.DELIVERED
        job.delivered_at = job.ended_at = self.clock()
        job.publish("state", {"state": str(job.state)})
        job.publish("delivered", {})
        log.info("job %s delivered", job.id)

    def expire(self, job: Job) -> None:
        """Called by the janitor: a ready file nobody fetched within ``JOB_TTL_MIN``."""
        if job.state is JobState.READY:
            self._end(job, JobState.EXPIRED)
            log.info("job %s expired", job.id)

    def drop(self, job: Job) -> None:
        """Called by the janitor: forget an old record."""
        self.jobs.pop(job.id, None)

    # --- slots and queue -----------------------------------------------------------------------

    def _enqueue(self, job: Job) -> None:
        if not self._waiting and len(self._running) < self._slots:
            job.position = 0
            self._publish_queued(job)
            self._launch(job)
        else:
            self._waiting.append(job)
            job.position = len(self._waiting)
            self._publish_queued(job)

    def _launch(self, job: Job) -> None:
        self._running.add(job)
        job.task = asyncio.create_task(self._run(job), name=f"ldlp-{job.id}")

    def _slot_freed(self) -> None:
        while self._waiting and len(self._running) < self._slots:
            self._launch(self._waiting.popleft())
        self._update_positions()

    def _update_positions(self) -> None:
        for position, job in enumerate(self._waiting, 1):
            if job.position != position:
                job.position = position
                self._publish_queued(job)

    def _publish_queued(self, job: Job) -> None:
        if job.position:
            ahead = job.position - 1 + len(self._running)
            label = f"Waiting in line ({ahead} ahead)"
        else:
            label = "Starting"
        job.stage = {"stage": "queued", "label": label}
        job.publish("state", {"state": "queued", "position": job.position})
        job.publish("stage", job.stage)

    # --- running a job -------------------------------------------------------------------------

    async def _run(self, job: Job) -> None:
        try:
            await self._execute(job)
        except Exception as exc:
            log.exception("job %s failed in the server", job.id)
            if not job.cancel_requested and not job.state.is_end:
                self._fail(job, LdlpError("internal", str(exc)))
        finally:
            self._running.discard(job)
            job.pid = None
            self._slot_freed()

    async def _execute(self, job: Job) -> None:
        if job.cancel_requested:  # cancelled before its task got to run
            return
        if free_disk(self.jobs_dir) < self.settings.min_free_disk:
            self._fail(job, LdlpError("disk_full"))
            return
        if job.url is not None:
            self._advance(job, JobState.PREPARING, "Getting video info")
        else:
            self._advance(job, JobState.DOWNLOADING, f"Downloading from {site_name(job.source)}")

        spec = worker.WorkerSpec(
            job_id=job.id,
            job_dir=str(job.dir),
            settings=self.settings,
            option_id=job.option_id,
            options=dataclasses.asdict(job.options),
            url=job.url,
        )
        reader, writer = self._ctx.Pipe(duplex=False)
        process = self._ctx.Process(
            target=self._target, args=(spec, writer), name=f"ldlp-{job.id}", daemon=True
        )
        try:
            await asyncio.to_thread(process.start)
        except BaseException:
            reader.close()
            raise
        finally:
            writer.close()  # the child has its own copy; ours must go for EOF to arrive
        job.pid = process.pid
        log.info("job %s: worker %s started", job.id, process.pid)
        if job.cancel_requested:  # cancelled while the process was starting
            await asyncio.to_thread(worker.kill_tree, process.pid)

        eof = asyncio.get_running_loop().create_future()
        threading.Thread(
            target=self._read,
            args=(job, reader, process.sentinel, eof),
            name=f"ldlp-reader-{job.id}",
            daemon=True,
        ).start()
        await eof
        await asyncio.to_thread(process.join, 10)
        if process.exitcode is None:  # closed its pipe but didn't exit
            await asyncio.to_thread(worker.kill_tree, process.pid)
            await asyncio.to_thread(process.join, 5)
        exitcode = process.exitcode
        log.info("job %s: worker exited with %s", job.id, exitcode)
        self._finish(job, exitcode)

    def _read(self, job: Job, conn: Connection, sentinel: int, eof: asyncio.Future) -> None:
        """Reader thread: worker messages → event loop, until the worker is gone.

        It waits for the pipe *or* the process: EOF alone isn't enough on Windows, where the server
        holds a duplicate of the worker's pipe handle until the child has unpickled it, so a worker
        killed while starting never closes its end.
        """
        loop = eof.get_loop()

        def forward(message: Any) -> None:
            loop.call_soon_threadsafe(self._on_message, job, message)

        try:
            while True:
                ready = multiprocessing.connection.wait([conn, sentinel])
                if conn not in ready:  # the process ended: take what it managed to send
                    while _poll(conn):
                        message = _recv(conn, job)
                        if message is _GONE:
                            break
                        forward(message)
                    break
                message = _recv(conn, job)
                if message is _GONE:
                    break
                forward(message)
        finally:
            conn.close()
            with contextlib.suppress(RuntimeError):  # the loop is already closed
                loop.call_soon_threadsafe(_resolve, eof)

    def _on_message(self, job: Job, message: Any) -> None:
        if job.cancel_requested or job.state.is_end or not isinstance(message, dict):
            return
        kind = message.get("t")
        if kind == "stage" and message.get("stage") in _WORKER_STAGES:
            self._advance(job, JobState(message["stage"]), str(message.get("label") or ""))
        elif kind == "progress" and job.state is JobState.DOWNLOADING:
            job.progress = {key: message.get(key) for key in _PROGRESS_KEYS}
            job.publish("progress", {"stage": "downloading", **job.progress})
        elif kind == "log":
            job.publish(
                "log",
                {
                    "level": str(message.get("level") or "info"),
                    "msg": str(message.get("msg") or ""),
                    "ts": message.get("ts"),
                },
            )
        elif kind in ("done", "error"):
            job.outcome = message

    def _finish(self, job: Job, exitcode: int | None) -> None:
        if job.cancel_requested or job.state.is_end:
            return  # cancel() decides the end state
        outcome = job.outcome or {}
        if outcome.get("t") == "done":
            self._ready(job, outcome)
        elif outcome.get("t") == "error":
            code = outcome.get("code")
            self._fail(
                job,
                LdlpError(
                    code if code in ERRORS else "internal",
                    str(outcome.get("detail") or ""),
                    outcome.get("message"),
                    outcome.get("hint"),
                ),
            )
        else:
            self._fail(
                job,
                LdlpError(
                    "internal", f"The download process stopped unexpectedly (exit code {exitcode})."
                ),
            )

    async def _stop_worker(self, job: Job) -> None:
        """SIGTERM to the worker's group (POSIX) or taskkill (Windows); SIGKILL after 3 s."""
        task = job.task
        pid = job.pid
        if pid is not None:
            await asyncio.to_thread(worker.terminate_tree, pid)
        done, _ = await asyncio.wait({task}, timeout=TERM_GRACE_S)
        if not done:
            pid = job.pid or pid
            if pid is not None:
                await asyncio.to_thread(worker.kill_tree, pid)
            await asyncio.wait({task}, timeout=KILL_WAIT_S)
        if pid is not None and not worker.WINDOWS:
            # Children that outlived the worker (still in its group) go too.
            await asyncio.to_thread(worker.kill_tree, pid)

    # --- state changes -------------------------------------------------------------------------

    def _advance(self, job: Job, state: JobState, label: str) -> None:
        """Move forward along the happy path and publish ``state``/``stage`` events."""
        if FLOW.index(state) < FLOW.index(job.state):
            return
        if state is not job.state:
            job.state = state
            job.position = 0
            if state is not JobState.DOWNLOADING:
                job.progress = None
            job.publish("state", {"state": str(state)})
        stage = {"stage": str(state), "label": label}
        if job.stage != stage:
            job.stage = stage
            job.publish("stage", stage)

    def _ready(self, job: Job, outcome: dict[str, Any]) -> None:
        path = Path(str(outcome.get("path") or ""))
        try:
            valid = path.is_file() and path.resolve().is_relative_to(job.dir.resolve())
        except OSError:
            valid = False
        if not valid:
            self._fail(job, LdlpError("internal", "The finished file is missing."))
            return
        job.file_path = path
        job.filename = path.name
        job.size = path.stat().st_size
        job.ready_at = self.clock()
        self._advance(job, JobState.READY, "Ready")
        job.publish(
            "ready",
            {"filename": job.filename, "size": job.size, "file_url": f"/api/jobs/{job.id}/file"},
        )
        log.info("job %s ready: %s (%s bytes)", job.id, job.filename, job.size)

    def _fail(self, job: Job, error: LdlpError) -> None:
        if job.state.is_end:
            return
        job.state = JobState.ERROR
        job.error = error.to_dict()
        job.ended_at = self.clock()
        job.progress = None
        job.publish("state", {"state": str(job.state)})
        job.publish("error", job.error)
        log.warning("job %s failed: %s", job.id, error)
        self._remove_dir_soon(job)

    def _end(self, job: Job, state: JobState) -> None:
        if job.state.is_end:
            return
        job.state = state
        job.ended_at = self.clock()
        job.progress = None
        job.position = 0
        job.publish("state", {"state": str(state)})
        if state is JobState.CANCELLED:
            job.publish("cancelled", {})

    def _remove_dir_soon(self, job: Job) -> None:
        task = asyncio.create_task(asyncio.to_thread(remove_tree, job.dir))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    # --- helpers -------------------------------------------------------------------------------

    def _check_disk(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        free = free_disk(self.jobs_dir)
        if free < self.settings.min_free_disk:
            raise LdlpError("disk_full", f"{free} bytes free, {self.settings.min_free_disk} needed")

    def _prepare_job_dir(
        self, job: Job, info: dict[str, Any] | None, option, user: guard.Checked | None
    ) -> str | None:
        job.dir.mkdir(parents=True)
        if info is None:
            return None
        with (job.dir / INFO_FILE).open("w", encoding="utf-8") as file:
            json.dump(info, file, separators=(",", ":"))
        ext = job_ext(option, job.options, info, user)
        return suggested_name(info, ext, name_template(job.options, user))


_GONE = object()


def _poll(conn: Connection) -> bool:
    try:
        return conn.poll()
    except EOFError, OSError:
        return False


def _recv(conn: Connection, job: Job) -> Any:
    """One message, or ``_GONE`` once the pipe is closed or broken."""
    try:
        return conn.recv()
    except EOFError, OSError:
        return _GONE
    except Exception:
        log.exception("job %s: unreadable worker message", job.id)
        return _GONE


def _resolve(future: asyncio.Future) -> None:
    if not future.done():
        future.set_result(None)
