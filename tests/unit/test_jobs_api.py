"""Jobs endpoints through the HTTP layer, with fake worker processes."""

import json
import time

import fake_workers
import pytest
from starlette.testclient import TestClient

from conftest import load_fixture, local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.jobs.manager import JobManager
from ldlp.ytdlp.probe import ProbeService

URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg"


def make_client(tmp_path, target=fake_workers.succeed, **overrides) -> TestClient:
    settings = Settings(data_dir=tmp_path, **({"min_free_disk": 0} | overrides))
    probe = ProbeService(settings, extractor=lambda url: (load_fixture("youtube_music"), []))
    manager = JobManager(settings, probe, worker_target=target)
    return local_client(create_app(settings, probe, manager))


def probe_id(client: TestClient) -> str:
    response = client.post("/api/probe", json={"url": URL})
    assert response.status_code == 200
    return response.json()["probe_id"]


def start_job(client: TestClient, option_id: str = "a:mp3:320") -> dict:
    response = client.post("/api/jobs", json={"probe_id": probe_id(client), "option_id": option_id})
    assert response.status_code == 202, response.text
    return response.json()


def wait_state(client: TestClient, job_id: str, *states: str, timeout: float = 20) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = client.get(f"/api/jobs/{job_id}").json()
        if snapshot["state"] in states:
            return snapshot
        time.sleep(0.05)
    raise AssertionError(f"job never reached {states}: {snapshot}")


def parse_sse(text: str) -> list[dict]:
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith(":")
        )
        events.append({"id": int(fields["id"]), "event": fields["event"],
                       "data": json.loads(fields["data"])})  # fmt: skip
    return events


def test_create_job(tmp_path):
    with make_client(tmp_path) as client:
        job = start_job(client)
    assert set(job) == {"job_id", "events_url", "file_url", "suggested_name"}
    assert job["job_id"].startswith("j_")
    assert len(job["job_id"]) == 24  # "j_" + 128 bits in URL-safe base64
    assert job["events_url"] == f"/api/jobs/{job['job_id']}/events"
    assert job["file_url"] == f"/api/jobs/{job['job_id']}/file"
    assert job["suggested_name"] == "The Deadfire Shanties ~ Aim Spirente.mp3"


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"option_id": "a:mp3:320"}, 400, "bad_request"),
        ({"probe_id": "PROBE", "url": URL, "option_id": "a:mp3:320"}, 400, "bad_request"),
        ({"probe_id": "../../etc", "option_id": "a:mp3:320"}, 400, "bad_request"),
        ({"probe_id": 5, "option_id": "a:mp3:320"}, 400, "bad_request"),
        ({"probe_id": "p_unknownunknown", "option_id": "a:mp3:320"}, 404, "probe_expired"),
        ({"probe_id": "PROBE", "option_id": "a:mp3:999"}, 422, "invalid_option"),
        ({"probe_id": "PROBE", "option_id": "v:4320:mp4"}, 422, "invalid_option"),
        ({"probe_id": "PROBE", "option_id": "a:mp3:320", "options": {"exec": "x"}}, 422,
         "invalid_option"),
        ({"probe_id": "PROBE", "option_id": "a:mp3:320", "options": {"lang": "x]"}}, 400,
         "bad_request"),
        ({"url": "not a link", "option_id": "a:mp3:320"}, 400, "invalid_url"),
        ({"url": "https://www.youtube.com/playlist?list=PLx1", "option_id": "a:mp3:320"}, 422,
         "playlist_unsupported"),
    ],
)  # fmt: skip
def test_create_job_rejects_bad_requests(tmp_path, body, status, code):
    with make_client(tmp_path) as client:
        if body.get("probe_id") == "PROBE":
            body = body | {"probe_id": probe_id(client)}
        response = client.post("/api/jobs", json=body)
    assert response.status_code == status, response.text
    assert response.json()["error"]["code"] == code


def test_create_job_needs_a_json_object(tmp_path):
    with make_client(tmp_path) as client:
        json_type = {"Content-Type": "application/json"}
        assert client.post("/api/jobs", content=b"x", headers=json_type).status_code == 400
        assert client.post("/api/jobs", json=[1]).status_code == 400


def test_create_job_refuses_when_the_disk_is_full(tmp_path):
    with make_client(tmp_path, min_free_disk=10**18) as client:
        response = client.post(
            "/api/jobs", json={"probe_id": probe_id(client), "option_id": "a:mp3:320"}
        )
    assert response.status_code == 507
    assert response.json()["error"]["code"] == "disk_full"


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/jobs/j_missing"),
        ("GET", "/api/jobs/j_missing/events"),
        ("GET", "/api/jobs/j_missing/file"),
        ("DELETE", "/api/jobs/j_missing"),
    ],
)
def test_unknown_job(tmp_path, method, path):
    with make_client(tmp_path) as client:
        response = client.request(method, path)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_job_runs_and_the_file_is_delivered(tmp_path):
    with make_client(tmp_path) as client:
        job = start_job(client)
        job_id = job["job_id"]
        snapshot = wait_state(client, job_id, "ready", "error")
        assert snapshot == {
            "job_id": job_id,
            "state": "ready",
            "stage": {"stage": "ready", "label": "Ready"},
            "progress": None,
            "position": None,
            "filename": "Song title.mp3",
            "size": 1000,
            "error": None,
        }

        response = client.get(job["file_url"])
        assert response.status_code == 200
        assert response.content == b"ID3" + b"\0" * 997
        assert response.headers["content-type"] == "audio/mpeg"
        assert response.headers["content-length"] == "1000"
        assert response.headers["content-disposition"] == (
            "attachment; filename=\"Song title.mp3\"; filename*=UTF-8''Song%20title.mp3"
        )
        assert client.get(f"/api/jobs/{job_id}").json()["state"] == "delivered"

        # The event stream replays everything and ends with the job.
        stream = client.get(job["events_url"])
        assert stream.headers["content-type"].startswith("text/event-stream")
        events = parse_sse(stream.text)
        states = [e["data"]["state"] for e in events if e["event"] == "state"]
        assert states == ["queued", "downloading", "processing", "ready", "delivered"]
        assert events[-1]["event"] == "delivered"
        ready = next(e for e in events if e["event"] == "ready")
        assert ready["data"] == {
            "filename": "Song title.mp3",
            "size": 1000,
            "file_url": job["file_url"],
        }

        # A reconnect gets only what it missed …
        missed = parse_sse(
            client.get(job["events_url"], headers={"Last-Event-ID": str(ready["id"])}).text
        )
        assert [e["event"] for e in missed] == ["state", "delivered"]
        assert all(e["id"] > ready["id"] for e in missed)
        # … and nothing at all once it has seen the end (EventSource stops on 204).
        last = client.get(job["events_url"], headers={"Last-Event-ID": str(events[-1]["id"])})
        assert last.status_code == 204

        # A browser retry within the grace period still gets the file; "delivered" isn't repeated.
        assert client.get(job["file_url"]).status_code == 200
        replay = parse_sse(client.get(job["events_url"]).text)
        assert [e["event"] for e in replay].count("delivered") == 1


def test_head_request_does_not_count_as_delivered(tmp_path):
    with make_client(tmp_path) as client:
        job = start_job(client)
        wait_state(client, job["job_id"], "ready")
        head = client.head(job["file_url"])
        assert head.status_code == 200
        assert head.headers["content-length"] == "1000"
        assert client.get(f"/api/jobs/{job['job_id']}").json()["state"] == "ready"


def test_file_before_ready_and_after_cancel(tmp_path):
    with make_client(tmp_path, fake_workers.hang) as client:
        job = start_job(client)
        wait_state(client, job["job_id"], "downloading")
        early = client.get(job["file_url"])
        assert early.status_code == 409
        assert early.json()["error"]["code"] == "not_ready"

        assert client.delete(f"/api/jobs/{job['job_id']}").status_code == 204
        snapshot = client.get(f"/api/jobs/{job['job_id']}").json()
        assert snapshot["state"] == "cancelled"
        gone = client.get(job["file_url"])
        assert gone.status_code == 410
        assert gone.json()["error"]["code"] == "expired"
        events = parse_sse(client.get(job["events_url"]).text)
        assert [e["event"] for e in events][-2:] == ["state", "cancelled"]
        # Deleting again only cleans up; it's not an error.
        assert client.delete(f"/api/jobs/{job['job_id']}").status_code == 204


def test_worker_crash_is_a_job_error_and_the_server_stays_up(tmp_path):
    with make_client(tmp_path, fake_workers.crash) as client:
        job = start_job(client)
        snapshot = wait_state(client, job["job_id"], "error")
        assert snapshot["error"]["code"] == "internal"
        assert "exit code 1" in snapshot["error"]["detail"]
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get(job["file_url"]).status_code == 410


def test_second_job_is_queued_behind_the_first(tmp_path):
    with make_client(tmp_path, fake_workers.hang, max_concurrent_jobs=1) as client:
        first = start_job(client)
        wait_state(client, first["job_id"], "downloading")
        second = start_job(client)
        snapshot = client.get(f"/api/jobs/{second['job_id']}").json()
        assert snapshot["state"] == "queued"
        assert snapshot["position"] == 1
        assert snapshot["stage"] == {"stage": "queued", "label": "Waiting in line (1 ahead)"}


def test_job_from_a_url(tmp_path):
    with make_client(tmp_path, fake_workers.record_spec) as client:
        response = client.post(
            "/api/jobs",
            json={
                "url": "https://youtu.be/FUyIG3jXTwg?si=abc",
                "option_id": "a:mp3:320",
                "options": {"embed_meta": False},
            },
        )
        assert response.status_code == 202
        job = response.json()
        assert job["suggested_name"] is None
        wait_state(client, job["job_id"], "ready")
        body = client.get(job["file_url"]).text
    # The worker gets the cleaned link and extracts it itself.
    assert body.endswith("|https://www.youtube.com/watch?v=FUyIG3jXTwg")
    assert "embed_meta=False" in body


def test_job_with_a_denied_flag_is_refused(tmp_path):
    with make_client(tmp_path, fake_workers.record_spec) as client:
        response = client.post(
            "/api/jobs",
            json={
                "url": "https://youtu.be/FUyIG3jXTwg",
                "option_id": "a:mp3:320",
                "options": {"argv": ["--exec", "rm -rf /"]},
            },
        )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_option"
    assert "--exec" in error["message"]
