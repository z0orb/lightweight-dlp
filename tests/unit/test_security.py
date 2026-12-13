"""Local safety baseline: Host allow-list, Origin check, JSON-only API POSTs."""

import pytest
from starlette.testclient import TestClient

from conftest import LOCAL_ORIGIN, load_fixture, local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.web.security import split_host
from ldlp.ytdlp.probe import ProbeService

URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg"
JSON = {"Content-Type": "application/json"}


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def make_app(**overrides):
    settings = Settings(**overrides)
    probe = ProbeService(settings, extractor=lambda url: (load_fixture("youtube_music"), []))
    return create_app(settings, probe)


def error_code(response) -> str:
    return response.json()["error"]["code"]


# --- Host allow-list -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.0.0.1:8000", "localhost", "localhost:8000", "LOCALHOST:1234"]
)
def test_local_hosts_are_allowed(host):
    with TestClient(make_app()) as client:
        response = client.get("/healthz", headers={"Host": host})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8000", "127.0.0.1.evil.example", "", "localhost:abc", "[::1"],
)
def test_other_hosts_are_rejected(host):
    with TestClient(make_app()) as client:
        response = client.get("/", headers={"Host": host})
    assert response.status_code == 400
    assert error_code(response) == "bad_host"


def test_host_check_covers_the_api_and_sse():
    with TestClient(make_app()) as client:
        headers = {"Host": "evil.example", "Origin": "http://evil.example"} | JSON
        assert client.post("/api/probe", json={"url": URL}, headers=headers).status_code == 400
        assert client.get("/api/jobs/j_x/events", headers=headers).status_code == 400


def test_allowed_hosts_setting_adds_names():
    with TestClient(make_app(allowed_hosts=("dlp.example.org",))) as client:
        ok = client.get("/healthz", headers={"Host": "dlp.example.org"})
        bad = client.get("/healthz", headers={"Host": "other.example.org"})
    assert ok.status_code == 200
    assert bad.status_code == 400


def test_allowed_hosts_is_read_from_the_environment():
    settings = Settings.from_env({"LDLP_ALLOWED_HOSTS": " Dlp.Example.org, other.test ,"})
    assert settings.allowed_hosts == ("dlp.example.org", "other.test")
    with pytest.raises(ValueError, match="LDLP_ALLOWED_HOSTS"):
        Settings.from_env({"LDLP_ALLOWED_HOSTS": "http://x.test/"})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("127.0.0.1:8000", ("127.0.0.1", "8000")),
        ("LocalHost", ("localhost", "")),
        ("[::1]:8000", ("[::1]", "8000")),
        ("[::1]", ("[::1]", "")),
        ("[::1", ("", "")),
    ],
)
def test_split_host(value, expected):
    assert split_host(value) == expected


# --- Origin check --------------------------------------------------------------------------------


def test_post_from_another_origin_is_forbidden():
    """The acceptance criterion: POST /api/jobs with Origin: https://evil.example → 403."""
    with local_client(make_app()) as client:
        response = client.post(
            "/api/jobs",
            json={"url": URL, "option_id": "a:mp3:320"},
            headers={"Origin": "https://evil.example"},
        )
    assert response.status_code == 403
    assert error_code(response) == "forbidden_origin"


@pytest.mark.parametrize(
    "origin",
    [
        "http://127.0.0.1:9999",  # same name, other port
        "http://localhost:8000",  # other name for the same server
        "null",
        "file://",
        "http://127.0.0.1:8000@evil.example",
    ],
)
def test_mismatching_origins_are_forbidden(origin):
    with local_client(make_app()) as client:
        response = client.post("/api/probe", json={"url": URL}, headers={"Origin": origin})
    assert response.status_code == 403


def test_missing_origin_and_referer_is_forbidden():
    with TestClient(make_app(), base_url=LOCAL_ORIGIN) as client:
        response = client.post("/api/probe", json={"url": URL})
    assert response.status_code == 403


def test_referer_is_the_fallback_for_a_missing_origin():
    with TestClient(make_app(), base_url=LOCAL_ORIGIN) as client:
        good = client.post("/api/probe", json={"url": URL}, headers={"Referer": LOCAL_ORIGIN + "/"})
        bad = client.post(
            "/api/probe", json={"url": URL}, headers={"Referer": "https://evil.example/page"}
        )
    assert good.status_code == 200
    assert bad.status_code == 403


def test_delete_from_another_origin_is_forbidden():
    with local_client(make_app()) as client:
        response = client.delete("/api/jobs/j_x", headers={"Origin": "https://evil.example"})
        same = client.delete("/api/jobs/j_x")
    assert response.status_code == 403
    assert same.status_code == 404  # passed the check, the job just doesn't exist


def test_get_requests_need_no_origin():
    with TestClient(make_app(), base_url=LOCAL_ORIGIN) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/jobs/j_x").status_code == 404


# --- JSON-only API POSTs -------------------------------------------------------------------------


def test_form_encoded_post_is_rejected():
    """The acceptance criterion: a form-encoded POST to the API → 415."""
    with local_client(make_app()) as client:
        response = client.post("/api/probe", data={"url": URL})
    assert response.status_code == 415
    assert error_code(response) == "unsupported_media_type"


@pytest.mark.parametrize("content_type", [None, "text/plain", "multipart/form-data; boundary=x"])
def test_api_posts_need_json(content_type):
    headers = {"Content-Type": content_type} if content_type else {}
    with local_client(make_app()) as client:
        response = client.post("/api/jobs", content=b'{"url": "x"}', headers=headers)
    assert response.status_code == 415


def test_json_with_charset_is_accepted():
    with local_client(make_app()) as client:
        response = client.post(
            "/api/probe",
            content=b'{"url": "%s"}' % URL.encode(),
            headers={"Content-Type": "Application/JSON; charset=utf-8"},
        )
    assert response.status_code == 200


def test_preflight_requests_are_not_answered():
    with local_client(make_app()) as client:
        response = client.options(
            "/api/jobs",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
        )
    assert response.status_code == 405
    assert "access-control-allow-origin" not in response.headers
