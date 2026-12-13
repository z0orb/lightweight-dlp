"""Job registry, download slots, worker lifecycle and event fan-out (ADR-0002, ADR-0004).

- At most ``MAX_CONCURRENT_JOBS`` workers run at once; other jobs wait in line (``queued`` with a
  ``position``, 1 = next).
- Each running job has a worker process and a reader thread. The thread receives the worker's
  messages and hands them to the event loop with ``call_soon_threadsafe``; everything that changes
  a job happens on the event loop.
- A job moves forward only (``FLOW``); end states are final.
- A playlist job (Phase 7) keeps one :class:`Item` per selected item. Its worker downloads them in
  turn; each finished item is offered at ``/api/jobs/{id}/items/{n}/file`` (or taken by the ZIP
  stream) and its folder deleted once delivered. The job is ``ready`` when the worker is done and
  ``delivered`` when no finished item is left to fetch.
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
from ldlp.jobs.models import FLOW, ITEM_FLOW, Item, ItemState, Job, JobState
from ldlp.urls import site_name
from ldlp.ytdlp import guard
from ldlp.ytdlp.download import INFO_FILE, PLAYLIST_FILE, item_dir
from ldlp.ytdlp.errors import ERRORS, LdlpError
from ldlp.ytdlp.params import (
    JobOptions,
    check_option,
    check_options,
    job_ext,
    name_template,
    parse_option,
    playlist_template,
    suggested_name,
)
from ldlp.ytdlp.probe import ProbeService

log = logging.getLogger("ldlp.jobs")

TERM_GRACE_S = 3.0  # SIGTERM → SIGKILL
KILL_WAIT_S = 10.0  # after SIGKILL, how long to wait for the worker to be gone
_WORKER_STAGES = {"preparing", "downloading", "processing"}
_PLAYLIST_FAMILIES = {"bestaudio", "convert", "video"}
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
            if info.get("_type") == "playlist":
                return await self._create_playlist(option, job_options, info, probe_id, user)
        if job_options.items:
            raise LdlpError("invalid_option", "items is only for playlists")
        if info is not None:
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

    async def _create_playlist(
        self,
        option,
        options: JobOptions,
        info: dict[str, Any],
        probe_id: str,
        user: guard.Checked | None,
    ) -> Job:
        """A playlist job: the selected items, one after another, in one worker."""
        if option.family not in _PLAYLIST_FAMILIES:
            raise LdlpError("invalid_option", "Choose one of the playlist's formats.")
        check_options(option, options, None)
        entries = {int(e["index"]): e for e in info.get("entries") or []}
        wanted = options.items or tuple(entries)
        if not wanted:
            raise LdlpError("invalid_option", "This playlist has no items.")
        missing = [n for n in wanted if n not in entries]
        if missing:
            raise LdlpError("invalid_option", f"Item {missing[0]} isn't in the playlist.")
        user_template = user is not None and (user.params.get("outtmpl") or {}).get("default")
        if options.filename_tpl is None and not user_template:
            options = dataclasses.replace(options, filename_tpl=playlist_template(len(entries)))
        self._check_disk()

        title = str(info.get("title") or info.get("id") or "Playlist")
        job_id = new_job_id()
        job = Job(
            id=job_id,
            dir=self.jobs_dir / job_id,
            option_id=option.id,
            created=self.clock(),
            options=options,
            probe_id=probe_id,
            source=info.get("webpage_url"),
            playlist={"id": info.get("id"), "title": title, "count": len(wanted)},
            items={n: Item(n, entries[n].get("title")) for n in wanted},
        )
        job.suggested_name = suggested_name({"title": title, "id": "playlist"}, "zip")
        listing = {
            "id": info.get("id"),
            "title": title,
            "count": len(entries),
            "entries": [entries[n] for n in wanted],
        }
        self.jobs[job_id] = job
        try:
            await asyncio.to_thread(self._write_playlist, job, listing)
        except BaseException:
            self.jobs.pop(job_id, None)
            await asyncio.to_thread(remove_tree, job.dir)
            raise
        log.info("job %s created: playlist of %d items, %s", job_id, len(wanted), option.id)
        self._enqueue(job)
        return job

    def _write_playlist(self, job: Job, listing: dict[str, Any]) -> None:
        job.dir.mkdir(parents=True)
        with (job.dir / PLAYLIST_FILE).open("w", encoding="utf-8") as file:
            json.dump(listing, file, separators=(",", ":"))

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

    def mark_item_delivered(self, job: Job, index: int, *, finish: bool = True) -> None:
        """A playlist item's last byte went out (single file or ZIP): its folder goes, so the
        worker may start the next item. ``finish``: deliver the job once nothing is left."""
        item = job.items.get(index)
        if item is None or item.state is not ItemState.READY:
            return
        item.state = ItemState.DELIVERED
        item.path = None
        job.publish("item", {"index": index, "state": str(item.state)})
        self._remove_soon(item_dir(job.dir, index))
        if finish:
            self._playlist_settled(job)

    def _playlist_settled(self, job: Job) -> None:
        """Deliver a finished playlist job once every finished item has been fetched."""
        if job.state is not JobState.READY or job.zip_open:
            return
        if not any(item.state is ItemState.READY for item in job.items.values()):
            self.mark_delivered(job)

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
        if job.is_playlist:
            self._advance(job, JobState.DOWNLOADING, f"Downloading {len(job.items)} items")
        elif job.url is not None:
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
            playlist=job.is_playlist,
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
        if kind == "stage" and message.get("stage") in _WORKER_STAGES and not job.is_playlist:
            self._advance(job, JobState(message["stage"]), str(message.get("label") or ""))
        elif kind == "item" and job.is_playlist:
            self._on_item(job, message)
        elif kind == "progress" and job.state is JobState.DOWNLOADING:
            job.progress = {key: message.get(key) for key in _PROGRESS_KEYS}
            data = {"stage": "downloading", **job.progress}
            if job.is_playlist and message.get("item") in job.items:
                data["item"] = message["item"]
            job.publish("progress", data)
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

    def _on_item(self, job: Job, message: dict[str, Any]) -> None:
        index = message.get("index")
        item = job.items.get(index) if isinstance(index, int) else None
        if item is None or item.state.is_end or item.state is ItemState.READY:
            return
        state = message.get("state")
        if state in _WORKER_STAGES:
            new = ItemState(state)
            if ITEM_FLOW.index(new) < ITEM_FLOW.index(item.state):
                return
            item.state = new
            item.label = str(message.get("label") or "")
            job.publish("item", {"index": index, "state": state, "label": item.label})
        elif state == "ready":
            path = Path(str(message.get("path") or ""))
            try:
                valid = path.is_file() and path.resolve().is_relative_to(job.dir.resolve())
            except OSError:
                valid = False
            if not valid:
                self._item_failed(job, item, LdlpError("internal", "The finished file is missing."))
                return
            item.state = ItemState.READY
            item.path = path
            item.filename = path.name
            item.size = path.stat().st_size
            job.publish(
                "item",
                {
                    "index": index,
                    "state": "ready",
                    "filename": item.filename,
                    "size": item.size,
                    "file_url": f"/api/jobs/{job.id}/items/{index}/file",
                },
            )
            log.info("job %s: item %d ready: %s", job.id, index, item.filename)
        elif state == "error":
            code = message.get("code")
            error = LdlpError(
                code if code in ERRORS else "internal",
                str(message.get("detail") or ""),
                message.get("message"),
                message.get("hint"),
            )
            self._item_failed(job, item, error)

    def _item_failed(self, job: Job, item: Item, error: LdlpError) -> None:
        item.state = ItemState.ERROR
        item.error = error.to_dict()
        job.publish("item", {"index": item.index, "state": "error", "error": item.error})
        log.info("job %s: item %d failed: %s", job.id, item.index, error)

    def _playlist_done(self, job: Job) -> None:
        """The worker went through every item."""
        for item in job.items.values():
            if item.state not in (ItemState.READY, ItemState.DELIVERED, ItemState.ERROR):
                self._item_failed(job, item, LdlpError("internal", "The item wasn't downloaded."))
        states = [item.state for item in job.items.values()]
        finished = sum(s in (ItemState.READY, ItemState.DELIVERED) for s in states)
        failed = states.count(ItemState.ERROR)
        if not finished:
            self._fail(job, LdlpError("playlist_failed", f"{failed} of {failed} items failed"))
            return
        job.ready_at = self.clock()
        job.filename = job.suggested_name
        self._advance(job, JobState.READY, "Ready")
        job.publish(
            "ready",
            {
                "finished": finished,
                "failed": failed,
                "filename": job.suggested_name,
                "zip_url": f"/api/jobs/{job.id}/zip",
            },
        )
        log.info("job %s ready: %d items, %d failed", job.id, finished, failed)
        self._playlist_settled(job)

    def _finish(self, job: Job, exitcode: int | None) -> None:
        if job.cancel_requested or job.state.is_end:
            return  # cancel() decides the end state
        outcome = job.outcome or {}
        if outcome.get("t") == "done" and job.is_playlist:
            self._playlist_done(job)
        elif outcome.get("t") == "done":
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
        self._remove_soon(job.dir)

    def _remove_soon(self, path: Path) -> None:
        task = asyncio.create_task(asyncio.to_thread(remove_tree, path))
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
