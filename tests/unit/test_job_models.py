import asyncio
from pathlib import Path

import pytest

from ldlp.jobs.models import EVENT_BUFFER, Event, EventLog, Job, JobState


def test_event_encoding():
    event = Event(7, "progress", {"pct": 42.1, "label": "Lädt"})
    assert event.encode() == (
        'id: 7\nevent: progress\ndata: {"pct":42.1,"label":"Lädt"}\n\n'.encode()
    )


def test_ids_increase_and_after_returns_newer_events():
    log = EventLog()
    first = log.append("state", {"state": "queued"})
    second = log.append("log", {"msg": "a"})
    third = log.append("state", {"state": "downloading"})
    assert [first.id, second.id, third.id] == [1, 2, 3]
    assert log.last_id == 3
    assert log.after(1) == [second, third]
    assert log.after(0) == [first, second, third]
    assert log.after(3) == []


def test_buffer_keeps_the_last_500_events():
    log = EventLog()
    for i in range(EVENT_BUFFER + 100):
        log.append("log", {"n": i})
    kept = log.after(0)
    assert len(kept) == EVENT_BUFFER
    assert kept[0].id == 101
    assert kept[-1].id == EVENT_BUFFER + 100


def test_consecutive_progress_events_are_coalesced():
    log = EventLog()
    log.append("state", {"state": "downloading"})
    log.append("progress", {"pct": 1})
    log.append("progress", {"pct": 2})
    last = log.append("progress", {"pct": 3})
    assert [(e.type, e.data) for e in log] == [
        ("state", {"state": "downloading"}),
        ("progress", {"pct": 3}),
    ]
    assert last.id == 4  # IDs still count every event, so Last-Event-ID stays meaningful
    assert log.after(2) == [last]


def test_progress_after_another_event_is_kept():
    log = EventLog()
    log.append("progress", {"pct": 1})
    log.append("log", {"msg": "x"})
    log.append("progress", {"pct": 2})
    assert [e.type for e in log] == ["progress", "log", "progress"]


def test_wait_wakes_up_on_a_new_event():
    async def scenario():
        log = EventLog()
        log.append("state", {})
        waiter = asyncio.create_task(log.wait(1))
        await asyncio.sleep(0.01)
        assert not waiter.done()
        log.append("log", {})
        await asyncio.wait_for(waiter, 1)

    asyncio.run(scenario())


def test_wait_returns_at_once_when_newer_events_exist():
    async def scenario():
        log = EventLog()
        log.append("state", {})
        log.append("state", {})
        await asyncio.wait_for(log.wait(1), 0.1)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("state", "active", "working", "end"),
    [
        (JobState.QUEUED, True, False, False),
        (JobState.PREPARING, True, True, False),
        (JobState.DOWNLOADING, True, True, False),
        (JobState.PROCESSING, True, True, False),
        (JobState.READY, False, False, False),
        (JobState.DELIVERED, False, False, True),
        (JobState.ERROR, False, False, True),
        (JobState.CANCELLED, False, False, True),
        (JobState.EXPIRED, False, False, True),
    ],
)
def test_state_groups(state, active, working, end):
    assert state.is_active is active
    assert state.is_working is working
    assert state.is_end is end


def test_snapshot():
    job = Job(id="j_x", dir=Path("j_x"), option_id="a:mp3:320", created=0.0, position=2)
    assert job.snapshot() == {
        "job_id": "j_x",
        "state": "queued",
        "stage": None,
        "progress": None,
        "position": 2,
        "filename": None,
        "size": None,
        "error": None,
    }
    job.state = JobState.DOWNLOADING
    assert job.snapshot()["position"] is None  # only meaningful while waiting


def test_jobs_compare_by_identity():
    a = Job(id="j_x", dir=Path("j_x"), option_id="a:mp3:320", created=0.0)
    b = Job(id="j_x", dir=Path("j_x"), option_id="a:mp3:320", created=0.0)
    assert a != b
    assert len({a, b}) == 2
