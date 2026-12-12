"""Server-Sent Events for job progress (ADR-0004).

- A new connection gets every buffered event; a reconnect with ``Last-Event-ID`` only the newer
  ones (the job keeps its last 500 events).
- A ``: ping`` comment every 15 s keeps proxies from closing an idle stream.
- The stream ends after the job's final event (``delivered``, ``error``, ``cancelled``, or the
  ``expired`` state). A reconnect after that gets ``204 No Content``, which tells ``EventSource``
  to stop reconnecting.
- Starlette cancels the generator when the client disconnects.
"""

import asyncio
from collections.abc import AsyncIterator

from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from ldlp.jobs.models import Job

PING_INTERVAL_S = 15.0
PING = b": ping\n\n"


def last_event_id(request: Request) -> int:
    raw = request.headers.get("last-event-id", "").strip()
    return int(raw) if raw.isdigit() and len(raw) < 16 else 0


def job_events(job: Job, last_id: int = 0, *, ping_interval: float = PING_INTERVAL_S) -> Response:
    if job.state.is_end and job.events.last_id <= last_id:
        return Response(status_code=204)
    return StreamingResponse(
        stream(job, last_id, ping_interval=ping_interval),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


async def stream(
    job: Job, last_id: int = 0, *, ping_interval: float = PING_INTERVAL_S
) -> AsyncIterator[bytes]:
    cursor = last_id
    while True:
        for event in job.events.after(cursor):
            yield event.encode()
            cursor = event.id
        # A job's end state and its final events are recorded together, so once the state is
        # final and the buffer is drained, nothing else will come.
        if job.state.is_end:
            return
        try:
            async with asyncio.timeout(ping_interval):
                await job.events.wait(cursor)
        except TimeoutError:
            yield PING
