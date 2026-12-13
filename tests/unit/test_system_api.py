"""System endpoints and the service behind the Settings dialog (Phase 5)."""

import json
import sys
import time
from pathlib import Path

import fake_workers
import pytest
from starlette.testclient import TestClient

from conftest import load_fixture, local_client
from ldlp import pylib, restart
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.jobs.manager import JobManager
from ldlp.system import SystemService
from ldlp.ytdlp import update
from ldlp.ytdlp.base import cookie_file
from ldlp.ytdlp.probe import ProbeService

URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg"
LATEST = {"stable": "2026.12.12", "nightly": "2026.12.12.235104.dev0"}
COOKIES = "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\tsecret42\n"

# A stand-in for pip: writes a yt_dlp package into --target and prints a few lines.
FAKE_PIP = """
import sys, time
from pathlib import Path
target = Path(sys.argv[sys.argv.index("--target") + 1])
version, code, delay = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
print("Collecting yt-dlp[default]", flush=True)
time.sleep(delay)
if code:
    print("ERROR: no matching distribution", flush=True)
    sys.exit(code)
(target / "yt_dlp").mkdir(parents=True)
(target / "yt_dlp" / "__init__.py").write_text("")
(target / "yt_dlp" / "version.py").write_text(f"__version__ = {version!r}\\n")
print(f"Successfully installed yt-dlp-{version}", flush=True)
"""


class Env:
    def __init__(self, tmp_path: Path, **overrides):
        self.settings = Settings(data_dir=tmp_path, **({"min_free_disk": 0} | overrides))
        self.calls: list[str] = []
        self.extract_settings: list[Settings] = []

        def extractor(url):
            self.calls.append(url)
            return load_fixture("youtube_music"), []

        self.probe = ProbeService(self.settings, extractor=extractor)
        self.jobs = JobManager(self.settings, self.probe, worker_target=fake_workers.succeed)
        self.latest_calls = 0

        def latest():
            self.latest_calls += 1
            return dict(LATEST)

        self.clock = [1_000_000.0]
        self.system = SystemService(
            self.settings, self.probe, self.jobs, latest=latest, clock=lambda: self.clock[0]
        )

    def client(self) -> TestClient:
        return local_client(create_app(self.settings, self.probe, self.jobs, self.system))


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def fake_pip(monkeypatch, tmp_path):
    script = tmp_path / "fake_pip.py"
    script.write_text(FAKE_PIP, encoding="utf-8")
    options = {"version": "2099.1.1", "code": 0, "delay": 0.0}

    def command(target, channel):
        return [
            sys.executable, str(script), options["version"], str(options["code"]),
            str(options["delay"]), "--target", str(target), channel,
        ]  # fmt: skip

    monkeypatch.setattr(update, "pip_command", command)
    return options


@pytest.fixture
def restarts(monkeypatch):
    requested: list[bool] = []
    original = restart.request

    def fake(*, send_signal=True):
        requested.append(True)
        original(send_signal=False)

    monkeypatch.setattr("ldlp.system.restart.request", fake)
    yield requested
    restart.reset_for_tests()


def wait_run(client: TestClient, *states: str, timeout: float = 30) -> dict:
    deadline = time.monotonic() + timeout
    lines: list[str] = []
    after = 0
    while time.monotonic() < deadline:
        run = client.get(f"/api/system/ytdlp/update?after={after}").json()
        lines += run["lines"]
        after = run["next"]
        if run["state"] in states:
            return run | {"all_lines": lines}
        time.sleep(0.05)
    raise AssertionError(f"updater never reached {states}: {run}")


# --- GET /api/system ---------------------------------------------------------------------------


def test_info_reports_versions_and_starts_one_check(env):
    with env.client() as client:
        info = client.get("/api/system").json()
        assert info["versions"]["ytdlp"] == update.running(Path("x"))["version"]
        assert info["versions"]["ytdlp_source"] == "bundled"
        assert info["versions"]["python"].startswith("3.14")
        assert info["ytdlp"]["checking"] is True
        assert info["cookies"] == {"present": False}
        assert info["settings"] == {"proxy": None, "proxy_source": None, "channel": "stable"}
        assert info["pot"] == {"url": None, "plugin": None}
        assert info["updater"]["state"] == "idle"
        assert info["auto_restart"] is False
        deadline = time.monotonic() + 5
        while (info := client.get("/api/system").json())["ytdlp"]["checking"]:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert info["ytdlp"]["latest"] == LATEST
        assert info["ytdlp"]["available"] is True
        assert info["ytdlp"]["checked_at"] == env.clock[0]
    assert env.latest_calls == 1
    saved = json.loads((env.settings.data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["update_check"]["stable"] == "2026.12.12"


def test_the_check_runs_at_most_once_a_day(env):
    env.system.user.update_check = {"at": env.clock[0] - 3600, **LATEST, "error": None}
    with env.client() as client:
        assert client.get("/api/system").json()["ytdlp"]["checking"] is False
        env.clock[0] += 22 * 3600
        assert client.get("/api/system").json()["ytdlp"]["checking"] is False
        env.clock[0] += 3600
        assert client.get("/api/system").json()["ytdlp"]["checking"] is True
    assert env.latest_calls == 1


def test_a_failed_check_is_retried_after_an_hour(tmp_path):
    env = Env(tmp_path)

    def broken():
        raise OSError("no network")

    env.system._latest = broken
    with env.client() as client:
        client.get("/api/system")
        deadline = time.monotonic() + 5
        while (info := client.get("/api/system").json())["ytdlp"]["checking"]:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert info["ytdlp"]["check_error"] == "no network"
        assert info["ytdlp"]["available"] is False
        env.clock[0] += 3600
        assert client.get("/api/system").json()["ytdlp"]["checking"] is True


# --- settings and proxy ------------------------------------------------------------------------


def test_proxy_is_saved_masked_and_applied(env):
    with env.client() as client:
        client.post("/api/probe", json={"url": URL})
        assert env.calls == [URL]
        response = client.put(
            "/api/system/settings", json={"proxy": "socks5://me:pw@10.0.0.2:1080"}
        )
        assert response.json() == {
            "proxy": "socks5://me:•••@10.0.0.2:1080",
            "proxy_source": "settings",
            "channel": "stable",
        }
        assert env.probe.settings.proxy == "socks5://me:pw@10.0.0.2:1080"
        assert env.jobs.settings.proxy == "socks5://me:pw@10.0.0.2:1080"
        # cached info was extracted without the proxy: the next probe extracts again
        client.post("/api/probe", json={"url": URL})
        assert env.calls == [URL, URL]
        # sending the masked value back keeps the stored address
        client.put("/api/system/settings", json={"proxy": "socks5://me:•••@10.0.0.2:1080"})
        assert env.jobs.settings.proxy == "socks5://me:pw@10.0.0.2:1080"
        assert "pw" not in client.get("/api/system").text
        client.put("/api/system/settings", json={"proxy": None})
        assert env.jobs.settings.proxy is None
    saved = json.loads((env.settings.data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["proxy"] is None


def test_proxy_survives_a_restart(tmp_path):
    with Env(tmp_path).client() as client:
        client.put("/api/system/settings", json={"proxy": "http://10.0.0.2:3128"})
    again = Env(tmp_path)
    assert again.jobs.settings.proxy == "http://10.0.0.2:3128"
    assert again.probe.settings.proxy == "http://10.0.0.2:3128"


def test_jobs_get_the_proxy(tmp_path):
    env = Env(tmp_path)
    env.jobs = JobManager(env.settings, env.probe, worker_target=fake_workers.record_proxy)
    env.system = SystemService(env.settings, env.probe, env.jobs, latest=lambda: dict(LATEST))
    with env.client() as client:
        client.put("/api/system/settings", json={"proxy": "http://10.0.0.2:3128"})
        probe_id = client.post("/api/probe", json={"url": URL}).json()["probe_id"]
        job = client.post("/api/jobs", json={"probe_id": probe_id, "option_id": "a:mp3:320"})
        assert job.status_code == 202
        record = env.jobs.get(job.json()["job_id"])
        deadline = time.monotonic() + 20
        while record.state.is_active:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        file = client.get(f"/api/jobs/{record.id}/file")
    assert file.content == b"http://10.0.0.2:3128"


def test_invalid_proxy(env):
    with env.client() as client:
        response = client.put("/api/system/settings", json={"proxy": "ftp://x"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_proxy"
    assert "http://" in response.json()["error"]["hint"]


def test_proxy_from_the_environment_is_locked(tmp_path):
    env = Env(tmp_path, proxy="http://env-proxy:3128")
    with env.client() as client:
        assert client.get("/api/system/settings").json()["proxy_source"] == "env"
        response = client.put("/api/system/settings", json={"proxy": "http://other:1"})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "setting_locked"
    assert env.jobs.settings.proxy == "http://env-proxy:3128"


def test_settings_reject_unknown_keys_and_channels(env):
    with env.client() as client:
        assert client.put("/api/system/settings", json={"color": "red"}).status_code == 400
        assert client.put("/api/system/settings", json={"channel": "beta"}).status_code == 400
        assert (
            client.put("/api/system/settings", json={"channel": "nightly"}).json()["channel"]
            == "nightly"
        )


def test_proxy_test_needs_an_address(env):
    with env.client() as client:
        response = client.post("/api/system/proxy-test", json={})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_proxy"


def test_proxy_test_reports_failure(env):
    with env.client() as client:
        result = client.post("/api/system/proxy-test", json={"proxy": "socks5://127.0.0.1:9"})
    assert result.status_code == 200
    assert result.json()["ok"] is False


def test_settings_file_is_private(env):
    import os
    import stat

    with env.client() as client:
        client.put("/api/system/settings", json={"proxy": "http://u:p@10.0.0.2:1"})
    path = env.settings.data_dir / "settings.json"
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


# --- cookies -----------------------------------------------------------------------------------


def test_cookies_upload_summary_and_delete(env):
    with env.client() as client:
        client.post("/api/probe", json={"url": URL})
        response = client.put("/api/system/cookies", content=COOKIES.encode())
        assert response.status_code == 200
        body = response.json()
        assert body == {
            "present": True,
            "count": 1,
            "youtube": True,
            "uploaded_at": env.clock[0],
        }
        assert cookie_file(env.settings).is_file()
        client.post("/api/probe", json={"url": URL})
        assert len(env.calls) == 2  # cache dropped: info is extracted with the cookies
        for path in ("/api/system", "/api/system/settings"):
            assert "secret42" not in client.get(path).text
        assert client.delete("/api/system/cookies").status_code == 204
        assert client.get("/api/system").json()["cookies"] == {"present": False}
    assert not cookie_file(env.settings).exists()


def test_invalid_cookies_are_rejected(env):
    with env.client() as client:
        response = client.put("/api/system/cookies", content=b'[{"name": "SID"}]')
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_cookies"
    assert "JSON export" in error["hint"]
    assert not cookie_file(env.settings).exists()


def test_cookies_over_one_megabyte(env):
    with env.client() as client:
        response = client.put("/api/system/cookies", content=b"#" * (1024 * 1024 + 1))
    assert response.status_code == 422
    assert "1 MB" in response.json()["error"]["hint"]


def test_cookies_need_a_matching_origin(env):
    with env.client() as client:
        response = client.put(
            "/api/system/cookies",
            content=COOKIES.encode(),
            headers={"Origin": "https://evil.example"},
        )
    assert response.status_code == 403
    assert not cookie_file(env.settings).exists()


# --- updater -----------------------------------------------------------------------------------


def test_update_installs_into_the_staging_folder(env, fake_pip, restarts):
    with env.client() as client:
        response = client.post("/api/system/ytdlp/update", json={"channel": "nightly"})
        assert response.status_code == 202
        assert response.json()["state"] == "running"
        run = wait_run(client, "installed", "failed")
    assert run["state"] == "installed", run
    assert run["version"] == "2099.1.1"
    assert run["channel"] == "nightly"
    assert any("Collecting" in line for line in run["all_lines"])
    assert "Restart the server to use it." in run["all_lines"]
    assert pylib.pending(env.settings.data_dir) == "update"
    assert not (env.settings.data_dir / "cache" / "pip-tmp").exists()
    assert restarts == []  # LDLP_AUTO_RESTART is off: the server isn't stopped
    assert env.system.user.channel == "nightly"


def test_a_second_update_is_refused_while_one_runs(env, fake_pip, restarts):
    fake_pip["delay"] = 1.0
    with env.client() as client:
        assert client.post("/api/system/ytdlp/update", json={}).status_code == 202
        second = client.post("/api/system/ytdlp/update", json={})
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "update_running"
        assert client.post("/api/system/ytdlp/reset", json={}).status_code == 409
        wait_run(client, "installed", "failed")


def test_a_failed_install_keeps_the_current_version(env, fake_pip, restarts):
    fake_pip["code"] = 1
    with env.client() as client:
        client.post("/api/system/ytdlp/update", json={"channel": "stable"})
        run = wait_run(client, "failed", "installed")
    assert run["state"] == "failed"
    assert run["error"]["code"] == "update_failed"
    assert "ERROR: no matching distribution" in run["all_lines"]
    assert pylib.pending(env.settings.data_dir) is None
    assert not pylib.next_dir(env.settings.data_dir).exists()
    assert restarts == []


def test_installing_the_running_version_changes_nothing(env, fake_pip, restarts):
    fake_pip["version"] = update.running(Path("x"))["version"]
    with env.client() as client:
        client.post("/api/system/ytdlp/update", json={})
        run = wait_run(client, "unchanged", "installed", "failed")
    assert run["state"] == "unchanged"
    assert pylib.pending(env.settings.data_dir) is None


def test_auto_restart_waits_for_running_jobs(tmp_path, fake_pip, restarts):
    env = Env(tmp_path, auto_restart=True)
    env.jobs = JobManager(env.settings, env.probe, worker_target=fake_workers.hang)
    env.system = SystemService(env.settings, env.probe, env.jobs, latest=lambda: dict(LATEST))
    with env.client() as client:
        probe_id = client.post("/api/probe", json={"url": URL}).json()["probe_id"]
        job = client.post("/api/jobs", json={"probe_id": probe_id, "option_id": "a:mp3:320"})
        assert job.status_code == 202
        client.post("/api/system/ytdlp/update", json={})
        run = wait_run(client, "installed")
        assert restarts == []  # a download is running
        refused = client.post("/api/jobs", json={"probe_id": probe_id, "option_id": "a:mp3:320"})
        assert refused.status_code == 503
        assert refused.json()["error"]["code"] == "restarting"
        client.delete(f"/api/jobs/{job.json()['job_id']}")
        run = wait_run(client, "restarting")
        deadline = time.monotonic() + 5
        while not restarts:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    assert "Restarting the server…" in run["all_lines"]
    assert restart.exit_code() == restart.EXIT_RESTART


def test_reset_when_already_bundled(env, restarts):
    with env.client() as client:
        assert client.post("/api/system/ytdlp/reset", json={}).status_code == 202
        run = wait_run(client, "unchanged", "installed", "failed")
    assert run["state"] == "unchanged"
    assert pylib.pending(env.settings.data_dir) is None


def test_reset_removes_an_updated_version_at_the_next_start(tmp_path, restarts):
    (tmp_path / "pylib" / "yt_dlp").mkdir(parents=True)
    env = Env(tmp_path, auto_restart=True)
    with env.client() as client:
        client.post("/api/system/ytdlp/reset", json={})
        wait_run(client, "restarting")
        deadline = time.monotonic() + 5
        while not restarts:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    assert pylib.pending(tmp_path) == "reset"
    assert pylib.apply_pending(tmp_path) == "reset"
    assert not (tmp_path / "pylib").exists()


def test_update_rejects_an_unknown_channel(env):
    with env.client() as client:
        response = client.post("/api/system/ytdlp/update", json={"channel": "beta"})
    assert response.status_code == 400


def test_update_needs_json(env):
    with env.client() as client:
        response = client.post(
            "/api/system/ytdlp/update",
            content=b"channel=nightly",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    assert response.status_code == 415
