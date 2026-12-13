"""The playlist ZIP: one stored (uncompressed) ZIP, streamed while the items arrive (Phase 7).

``GET /api/jobs/{id}/zip`` starts at once, even before the first item is ready: the browser's own
download (the fallback without a folder picker, e.g. Firefox) shows it at the click. Each finished
item is added as soon as it is ready and its folder is deleted right after, so the server's disk
holds about one item. Python's ``zipfile`` writes into an unseekable sink (sizes and CRC go into a
data descriptor after each file; ZIP64 where needed), and the sink's bytes are sent on.

The job is ``delivered`` once the ZIP's last byte went out with the client still connected. If the
browser stops the download, the job is cancelled: the rest of the ZIP could never be fetched.
If the job ends early (cancelled, failed), the response ends without the ZIP's closing bytes, so
the browser reports the download as failed instead of saving a truncated archive.
"""

import asyncio
import contextlib
import logging
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import TYPE_CHECKING

from starlette.types import Receive, Scope, Send

from ldlp.jobs.models import Item, ItemState, Job, JobState
from ldlp.web.delivery import CHUNK_SIZE, content_disposition

if TYPE_CHECKING:
    from ldlp.jobs.manager import JobManager

log = logging.getLogger("ldlp.zip")

WAIT_S = 15.0  # how long to wait for the next event before looking again


class _Sink:
    """A write-only, unseekable file for ``zipfile``: collects the bytes until they are sent."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = b"".join(self._parts)
        self._parts.clear()
        return data


class JobEnded(Exception):
    """The job ended before the ZIP was complete."""


async def chunks(
    job: Job, manager: JobManager, chunk_size: int = CHUNK_SIZE
) -> AsyncIterator[tuple[bytes, Item | None]]:
    """The ZIP's bytes; each item's last chunk comes with the item (to mark it delivered once
    sent). Raises :class:`JobEnded` when the job ends without finishing the playlist."""
    sink = _Sink()
    archive = zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True)
    while True:
        item = _next_ready(job)
        if item is not None:
            item.claimed = True
            async for data in _add(archive, sink, item, chunk_size):
                yield data, None
            yield sink.take(), item
            continue
        if job.state is JobState.READY:  # the worker is done and every item was added
            break
        if job.state.is_end:
            raise JobEnded(str(job.state))
        last = job.events.last_id
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(WAIT_S):
                await job.events.wait(last)
    archive.close()  # the central directory
    yield sink.take(), None


def _next_ready(job: Job) -> Item | None:
    for item in job.items.values():  # in playlist order
        if item.state is ItemState.READY and not item.claimed and item.path is not None:
            return item
    return None


async def _add(
    archive: zipfile.ZipFile, sink: _Sink, item: Item, chunk_size: int
) -> AsyncIterator[bytes]:
    path: Path = item.path
    info = await asyncio.to_thread(zipfile.ZipInfo.from_file, path, item.filename or path.name)
    info.compress_type = zipfile.ZIP_STORED
    source = await asyncio.to_thread(path.open, "rb")
    try:
        with archive.open(info, "w") as target:  # writes the local header
            yield sink.take()
            while data := await asyncio.to_thread(source.read, chunk_size):
                target.write(data)
                yield sink.take()
        # closing the entry wrote its data descriptor; sent with the item's last chunk
    finally:
        await asyncio.to_thread(source.close)


class ZipDelivery:
    """ASGI response streaming a playlist job's ZIP (see the module docstring)."""

    def __init__(self, job: Job, manager: JobManager, chunk_size: int = CHUNK_SIZE) -> None:
        self.job = job
        self.manager = manager
        self.chunk_size = chunk_size

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        job = self.job
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/zip"),
                    (b"content-disposition", content_disposition(job.suggested_name).encode()),
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            }
        )
        if scope.get("method") == "HEAD":
            await send({"type": "http.response.body", "body": b""})
            return
        job.zip_open = True
        disconnected = asyncio.Event()

        async def listen() -> None:
            while True:
                if (await receive())["type"] == "http.disconnect":
                    disconnected.set()
                    return

        listener = asyncio.create_task(listen())
        complete = False
        try:
            async with contextlib.aclosing(chunks(job, self.manager, self.chunk_size)) as stream:
                async for data, item in stream:
                    if disconnected.is_set():
                        break
                    if data:
                        await send({"type": "http.response.body", "body": data, "more_body": True})
                    if item is not None and not disconnected.is_set():
                        self.manager.mark_item_delivered(job, item.index, finish=False)
                else:
                    # Checked before the closing message: after it the server reports a
                    # "disconnect" to every receive() call.
                    complete = not disconnected.is_set()
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
        except JobEnded as exc:
            log.info("job %s: ZIP stopped, the job ended (%s)", job.id, exc)
        finally:
            listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await listener
            job.zip_open = False
        if complete:
            log.info("job %s: ZIP delivered", job.id)
            self.manager.mark_delivered(job)
        elif not job.state.is_end:
            log.info("job %s: the browser stopped the ZIP download; cancelling", job.id)
            await self.manager.cancel(job)
