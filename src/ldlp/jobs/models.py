"""Job, job state and the per-job event log (architecture spec, "Job state machine").

```
queued ──▶ preparing ──▶ downloading ──▶ processing ──▶ ready ──▶ delivered
   └──────────────────────────────────────────────────────────┴──▶ error | cancelled | expired
```

Every job keeps its events in a ring buffer (the last 500) so an SSE client that reconnects with
``Last-Event-ID`` gets exactly the events it missed (ADR-0004).
"""

import asyncio
import json
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

EVENT_BUFFER = 500


class JobState(StrEnum):
    QUEUED = "queued"
    PREPARING = "preparing"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    READY = "ready"
    DELIVERED = "delivered"
    ERROR = "error"
    CANCELLED = "cancelled"
    EXPIRED = "expired"

    @property
    def is_active(self) -> bool:
        """Waiting for or holding a download slot."""
        return self in _ACTIVE

    @property
    def is_working(self) -> bool:
        """A worker process runs for the job."""
        return self in _WORKING

    @property
    def is_end(self) -> bool:
        """No further events will follow."""
        return self in _END


_WORKING = {JobState.PREPARING, JobState.DOWNLOADING, JobState.PROCESSING}
_ACTIVE = {JobState.QUEUED, *_WORKING}
_END = {JobState.DELIVERED, JobState.ERROR, JobState.CANCELLED, JobState.EXPIRED}

# Forward order of the happy path; a job never moves back along it.
FLOW = (
    JobState.QUEUED,
    JobState.PREPARING,
    JobState.DOWNLOADING,
    JobState.PROCESSING,
    JobState.READY,
    JobState.DELIVERED,
)


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    type: str
    data: dict[str, Any]

    def encode(self) -> bytes:
        """The event in ``text/event-stream`` framing."""
        payload = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
        return f"id: {self.id}\nevent: {self.type}\ndata: {payload}\n\n".encode()


class EventLog:
    """The last ``maxlen`` events of one job, plus a wake-up for subscribers.

    Consecutive ``progress`` events replace each other in the buffer: a client that reconnects only
    needs the latest one, and a long download can't push the state events out of the buffer.
    IDs keep increasing, so ``Last-Event-ID`` stays meaningful.
    """

    def __init__(self, maxlen: int = EVENT_BUFFER) -> None:
        self._events: deque[Event] = deque(maxlen=maxlen)
        self._next_id = 1
        self._signal = asyncio.Event()

    @property
    def last_id(self) -> int:
        return self._next_id - 1

    def append(self, type: str, data: dict[str, Any]) -> Event:
        if type == "progress" and self._events and self._events[-1].type == "progress":
            self._events.pop()
        event = Event(self._next_id, type, data)
        self._next_id += 1
        self._events.append(event)
        signal, self._signal = self._signal, asyncio.Event()
        signal.set()
        return event

    def after(self, last_id: int) -> list[Event]:
        """Events with an ID greater than ``last_id`` that are still in the buffer."""
        return [event for event in self._events if event.id > last_id]

    def __iter__(self):
        return iter(list(self._events))

    async def wait(self, last_id: int) -> None:
        """Wait until an event newer than ``last_id`` exists (wrap in ``asyncio.timeout``)."""
        if self.last_id > last_id:
            return
        await self._signal.wait()


@dataclass(slots=True, eq=False)  # compared and hashed by identity
class Job:
    id: str
    dir: Path
    option_id: str
    created: float
    options: Any = None  # ldlp.ytdlp.params.JobOptions (kept untyped: no yt-dlp import here)
    probe_id: str | None = None
    url: str | None = None  # set when the job extracts itself (no probe)
    source: str | None = None  # the video's page URL, for "Downloading from <site>"
    suggested_name: str | None = None
    state: JobState = JobState.QUEUED
    stage: dict[str, str] | None = None
    progress: dict[str, Any] | None = None
    position: int = 0
    filename: str | None = None
    size: int | None = None
    file_path: Path | None = None
    error: dict[str, str] | None = None
    events: EventLog = field(default_factory=EventLog)
    ready_at: float | None = None
    delivered_at: float | None = None
    ended_at: float | None = None
    cancel_requested: bool = False
    pid: int | None = None
    outcome: dict[str, Any] | None = None  # the worker's last message: "done" or "error"
    task: asyncio.Task | None = field(default=None, repr=False)

    def publish(self, type: str, data: dict[str, Any]) -> Event:
        return self.events.append(type, data)

    def snapshot(self) -> dict[str, Any]:
        """The body of ``GET /api/jobs/{id}``."""
        return {
            "job_id": self.id,
            "state": str(self.state),
            "stage": self.stage,
            "progress": self.progress,
            "position": self.position if self.state is JobState.QUEUED else None,
            "filename": self.filename,
            "size": self.size,
            "error": self.error,
        }
