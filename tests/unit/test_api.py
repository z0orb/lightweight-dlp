import threading

import pytest
from starlette.testclient import TestClient
from yt_dlp.utils import DownloadError

from conftest import load_fixture, local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.ytdlp.probe import ProbeService


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """The app's lifespan sweeps <data>/jobs; keep it away from the repo's own data folder."""
    monkeypatch.chdir(tmp_path)


URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3"


def client_with(extractor) -> TestClient:
    settings = Settings()
    return local_client(create_app(settings, ProbeService(settings, extractor=extractor)))


def ok_extractor(url: str):
    return load_fixture("youtube_music"), []


def test_probe_ok():
    with client_with(ok_extractor) as client:
        response = client.post("/api/probe", json={"url": URL, "playlist": False})
    assert response.status_code == 200
    body = response.json()
    assert body["canonical_url"] == "https://www.youtube.com/watch?v=FUyIG3jXTwg"
    assert body["playlist_hint"] == {"id": "RDFUyIG3jXTwg", "is_mix": True}
    assert body["audio"][0]["id"] == "a:orig:251"
    assert len(response.content) < 8 * 1024


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        ({"url": "not a link"}, 400, "invalid_url"),
        ({"url": ""}, 400, "invalid_url"),
        ({}, 400, "invalid_url"),
        ({"url": 42}, 400, "invalid_url"),
        ({"url": URL, "lang": "../etc"}, 400, "bad_request"),
        ({"url": URL, "lang": 5}, 400, "bad_request"),
        (
            {"url": "https://www.youtube.com/watch?v=FUyIG3jXTwg", "playlist": True},
            400,
            "bad_request",
        ),
        ({"url": URL, "playlist": "yes"}, 400, "bad_request"),
        (["not", "an", "object"], 400, "bad_request"),
    ],
)
def test_probe_rejects_bad_input(payload, status, code):
    with client_with(ok_extractor) as client:
        response = client.post("/api/probe", json=payload)
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert error["message"]
    assert "hint" in error


def test_probe_rejects_non_json_body():
    with client_with(ok_extractor) as client:
        response = client.post(
            "/api/probe", content=b"url=x", headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"


def test_probe_rejects_huge_body():
    with client_with(ok_extractor) as client:
        response = client.post("/api/probe", json={"url": "https://e.com/" + "a" * 20000})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"


@pytest.mark.parametrize(
    ("message", "status", "code"),
    [
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot", 422, "bot_check"),
        ("ERROR: Unsupported URL: https://example.com/", 422, "unsupported"),
        ("ERROR: [youtube] x: Unable to download webpage: timed out", 502, "network"),
        ("ERROR: brand new failure", 500, "internal"),
    ],
)
def test_probe_maps_extraction_errors(message, status, code):
    def failing(url: str):
        raise DownloadError(message)

    with client_with(failing) as client:
        response = client.post("/api/probe", json={"url": URL})
    assert response.status_code == status
    error = response.json()["error"]
    assert error["code"] == code
    assert error["detail"] == message.removeprefix("ERROR: ")


def test_unexpected_crash_is_internal():
    def crashing(url: str):
        raise RuntimeError("boom")

    with client_with(crashing) as client:
        response = client.post("/api/probe", json={"url": URL})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal"


def test_busy_returns_503_with_retry_after():
    gate = threading.Event()

    def slow(url: str):
        gate.wait(5)
        return load_fixture("youtube_music"), []

    settings = Settings(max_probes=1)
    service = ProbeService(settings, extractor=slow)
    service._max_pending = 0  # every new extraction counts as saturated
    with local_client(create_app(settings, service)) as client:
        response = client.post("/api/probe", json={"url": URL})
    gate.set()
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.json()["error"]["code"] == "busy"


def test_probe_only_accepts_post():
    with client_with(ok_extractor) as client:
        assert client.get("/api/probe").status_code == 405
