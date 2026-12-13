"""Entry point: the ``pylib`` folder goes first on ``sys.path`` and ``serve`` options."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from ldlp import __main__ as entry


def _run(code: str, env_data_dir: Path) -> str:
    result = subprocess.run(  # noqa: S603 - our own interpreter and code
        [sys.executable, "-c", code],
        env={**_base_env(), "LDLP_DATA_DIR": str(env_data_dir)},
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return result.stdout.strip()


def _base_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("LDLP_")}


def test_pylib_dir_follows_the_data_dir(tmp_path):
    assert entry.pylib_dir({"LDLP_DATA_DIR": str(tmp_path)}) == (tmp_path / "pylib").resolve()


def test_pylib_dir_defaults_to_the_settings_data_dir():
    assert entry.pylib_dir({}) == (Path("data") / "pylib").resolve()


def test_use_pylib_puts_the_folder_first(tmp_path, monkeypatch):
    pylib = tmp_path / "pylib"
    pylib.mkdir()
    monkeypatch.setattr(sys, "path", ["a", str(pylib), "b"])
    assert entry.use_pylib(pylib) is True
    assert sys.path == [str(pylib), "a", "b"]


def test_use_pylib_ignores_a_missing_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", ["a"])
    assert entry.use_pylib(tmp_path / "pylib") is False
    assert sys.path == ["a"]


def test_importing_the_entry_point_does_not_import_ytdlp(tmp_path):
    code = "import sys, ldlp.__main__; print('yt_dlp' in sys.modules)"
    assert _run(code, tmp_path) == "False"


@pytest.mark.parametrize("module", ["yt_dlp", "ldlp.ytdlp.download"])
def test_ytdlp_from_pylib_wins_over_the_installed_one(tmp_path, module):
    fake = tmp_path / "pylib" / "yt_dlp"
    fake.mkdir(parents=True)
    (fake / "__init__.py").write_text("FROM_PYLIB = True\n", encoding="utf-8")
    code = (
        "import sys\n"
        "from ldlp.__main__ import pylib_dir, use_pylib\n"
        "use_pylib(pylib_dir())\n"
        "try:\n"
        f"    import {module}\n"
        "except Exception:\n"
        "    pass\n"  # the fake package lacks what ldlp needs; only where it came from matters
        "print(getattr(sys.modules.get('yt_dlp'), 'FROM_PYLIB', False))"
    )
    assert _run(code, tmp_path) == "True"


def test_serve_defaults():
    args = entry.build_parser().parse_args(["serve"])
    assert (args.loop, args.http, args.no_access_log, args.reload) == ("auto", "auto", False, False)


def test_serve_container_flags():
    args = entry.build_parser().parse_args(
        ["serve", "--loop", "uvloop", "--http", "httptools", "--no-access-log"]
    )
    assert (args.loop, args.http, args.no_access_log) == ("uvloop", "httptools", True)


def test_serve_passes_the_flags_to_uvicorn(monkeypatch, tmp_path):
    import uvicorn

    monkeypatch.setenv("LDLP_DATA_DIR", str(tmp_path))
    seen: dict = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: seen.update(kwargs, app=app))
    monkeypatch.setattr(entry, "use_pylib", lambda path: False)
    for name in ("LDLP_HOST", "LDLP_PORT", "LDLP_LOG_LEVEL"):
        monkeypatch.delenv(name, raising=False)

    assert entry.main(["serve", "--loop", "asyncio", "--http", "h11", "--no-access-log"]) == 0
    assert seen["app"] == "ldlp.app:create_app"
    assert seen["factory"] is True
    assert seen["workers"] == 1
    assert (seen["loop"], seen["http"], seen["access_log"]) == ("asyncio", "h11", False)
    assert seen["timeout_graceful_shutdown"] == entry.SHUTDOWN_GRACE_S
    assert seen["log_config"]["loggers"]["ldlp"]["level"] == "INFO"


def test_serve_exits_with_3_after_an_update(monkeypatch, tmp_path):
    import uvicorn

    from ldlp import restart

    monkeypatch.setenv("LDLP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: restart.request(send_signal=False))
    try:
        assert entry.main(["serve"]) == restart.EXIT_RESTART == 3
    finally:
        restart.reset_for_tests()


def test_main_applies_a_staged_update_first(monkeypatch, tmp_path):
    import uvicorn

    from ldlp import pylib

    staged = pylib.next_dir(tmp_path) / "yt_dlp"
    staged.mkdir(parents=True)
    pylib.mark_complete(tmp_path)
    monkeypatch.setenv("LDLP_DATA_DIR", str(tmp_path))
    added: list = []
    monkeypatch.setattr(entry, "use_pylib", added.append)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: None)
    entry.main(["serve"])
    assert (tmp_path / "pylib" / "yt_dlp").is_dir()
    assert added == [(tmp_path / "pylib").resolve()]


def test_plugin_dir_only_with_a_pot_provider(tmp_path):
    assert entry.plugin_dir({}) is None
    assert entry.plugin_dir({"LDLP_POT_PROVIDER_URL": "http://pot:4416"}) == entry.POT_PLUGIN_DIR
    env = {"LDLP_POT_PROVIDER_URL": "http://pot:4416", "LDLP_POT_PLUGIN_DIR": str(tmp_path)}
    assert entry.plugin_dir(env) == tmp_path


def test_use_plugins_appends_the_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", ["a"])
    assert entry.use_plugins(None) is False
    assert entry.use_plugins(tmp_path / "missing") is False
    assert entry.use_plugins(tmp_path) is True
    assert entry.use_plugins(tmp_path) is True
    assert sys.path == ["a", str(tmp_path)]
