import asyncio
from pathlib import Path

import pytest
from starlette.requests import Request

from ldlp.jobs.models import Job, JobState
from ldlp.web import sse


def make_job() -> Job:
    job = Job(id="j_x", dir=Path("j_x"), option_id="a:mp3:320", created=0.0)
    job.publish("state", {"state": "queued", "position": 0})
    job.publish("stage", {"stage": "queued", "label": "Starting"})
    return job


def request_with(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw})


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 0), ("12", 12), (" 7 ", 7), ("abc", 0), ("-3", 0), ("1" * 20, 0)],
)
def test_last_event_id(value, expected):
    headers = {} if value is None else {"Last-Event-ID": value}
    assert sse.last_event_id(request_with(headers)) == expected


async def take(stream, count: int, timeout: float = 2.0) -> list[bytes]:
    out = []
    async with asyncio.timeout(timeout):
        async for chunk in stream:
            out.append(chunk)
            if len(out) == count:
                break
    return out


def test_new_connection_replays_everything():
    async def scenario():
        job = make_job()
        return await take(sse.stream(job), 2)

    chunks = asyncio.run(scenario())
    assert chunks[0].startswith(b"id: 1\nevent: state\n")
    assert chunks[1].startswith(b"id: 2\nevent: stage\n")


def test_reconnect_replays_only_missed_events():
    async def scenario():
        job = make_job()
        job.publish("log", {"msg": "a"})
        return await take(sse.stream(job, last_id=2), 1)

    (chunk,) = asyncio.run(scenario())
    assert chunk.startswith(b"id: 3\nevent: log\n")


def test_live_events_arrive_and_the_stream_ends_with_the_job():
    async def scenario():
        job = make_job()
        stream = sse.stream(job, last_id=2)

        async def later():
            await asyncio.sleep(0.05)
            job.publish("log", {"msg": "hello"})
            await asyncio.sleep(0.05)
            job.state = JobState.CANCELLED
            job.publish("state", {"state": "cancelled"})
            job.publish("cancelled", {})

        task = asyncio.create_task(later())
        async with asyncio.timeout(2):
            chunks = [chunk async for chunk in stream]  # ends on its own
        await task
        return chunks

    chunks = asyncio.run(scenario())
    assert [c.split(b"\n")[1] for c in chunks] == [
        b"event: log",
        b"event: state",
        b"event: cancelled",
    ]


def test_idle_stream_sends_pings():
    async def scenario():
        job = make_job()
        return await take(sse.stream(job, last_id=2, ping_interval=0.02), 2)

    assert asyncio.run(scenario()) == [sse.PING, sse.PING]


def test_finished_job_with_nothing_new_returns_204():
    job = make_job()
    job.state = JobState.DELIVERED
    job.publish("delivered", {})
    assert sse.job_events(job, last_id=job.events.last_id).status_code == 204
    response = sse.job_events(job, last_id=0)
    assert response.status_code == 200
    assert response.media_type == "text/event-stream"
    assert response.headers["cache-control"] == "no-cache"
