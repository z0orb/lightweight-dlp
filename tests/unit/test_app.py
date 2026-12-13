import pytest
from starlette.testclient import TestClient

from conftest import local_client
from ldlp.app import create_app
from ldlp.config import Settings


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """The app's lifespan sweeps <data>/jobs; keep it away from the repo's own data folder."""
    monkeypatch.chdir(tmp_path)


def make_client() -> TestClient:
    return local_client(create_app(Settings()))


def test_healthz_reports_ok():
    with make_client() as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_is_served_without_caching():
    with make_client() as client:
        response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"
    assert "lightweight-dlp" in response.text


def test_settings_are_attached_to_app():
    settings = Settings(port=9999)
    app = create_app(settings)
    assert app.state.settings is settings
