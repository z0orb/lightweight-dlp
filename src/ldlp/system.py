"""Settings and maintenance behind the Settings dialog (Phase 5, ``02-api.md`` → System).

- Versions of the app and its tools, and whether a newer yt-dlp is on PyPI (checked at most once
  per 24 h, and only when the page asks: the check runs while the UI is open).
- The yt-dlp updater: ``pip install --upgrade --target <data>/pylib.next …`` with a live log, then
  a restart once no download is running (``ldlp.pylib``, ``ldlp.restart``). Reset goes back to the
  version in the image the same way.
- The cookies file and the proxy. Both apply to the next probe or job; cached probe info is
  dropped, since it was extracted under the old ones.
"""

import asyncio
import contextlib
import importlib.metadata
import logging
import platform
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ldlp import __version__, pylib, restart
from ldlp.config import Settings
from ldlp.jobs.janitor import free_disk
from ldlp.jobs.manager import JobManager
from ldlp.usersettings import CHANNELS, SettingsFile, effective
from ldlp.ytdlp import cookies, proxy, update
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.probe import ProbeService

log = logging.getLogger("ldlp.system")

CHECK_EVERY_S = 24 * 3600
RETRY_FAILED_CHECK_S = 3600
PIP_TIMEOUT_S = 600
MAX_LOG_LINES = 1000
RESTART_POLL_S = 0.5
POT_PLUGIN = "bgutil-ytdlp-pot-provider"


@dataclass(slots=True)
class UpdateRun:
    """The updater's state, polled by the Settings dialog."""

    state: str = "idle"  # idle | running | installed | restarting | failed | unchanged
    action: str | None = None  # update | reset
    channel: str | None = None
    version: str | None = None  # what was installed
    error: dict[str, str] | None = None
    lines: list[str] = field(default_factory=list)
    first: int = 0  # index of lines[0] since the run started (old lines are dropped)

    @property
    def busy(self) -> bool:
        return self.state in ("running", "installed", "restarting")

    def add(self, line: str) -> None:
        self.lines.append(line)
        if len(self.lines) > MAX_LOG_LINES:
            drop = len(self.lines) - MAX_LOG_LINES
            del self.lines[:drop]
            self.first += drop

    def to_json(self, after: int = 0) -> dict[str, Any]:
        start = max(after, self.first) - self.first
        return {
            "state": self.state,
            "action": self.action,
            "channel": self.channel,
            "version": self.version,
            "error": self.error,
            "lines": self.lines[start:],
            "next": self.first + len(self.lines),
        }


class SystemService:
    def __init__(
        self,
        env: Settings,
        probe: ProbeService,
        jobs: JobManager,
        *,
        latest: Callable[[], dict[str, str | None]] = update.latest_from_pypi,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.env = env
        self.data_dir = env.data_dir
        self.file = SettingsFile(env.data_dir / "settings.json")
        self.user = self.file.load()
        self.boot_id = secrets.token_urlsafe(8)
        self.run = UpdateRun()
        self._probe = probe
        self._jobs = jobs
        self._latest = latest
        self._clock = clock
        self._versions: dict[str, Any] | None = None
        self._check_task: asyncio.Task | None = None
        self._run_task: asyncio.Task | None = None
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.settings = effective(env, self.user)
        self._apply()

    # --- settings ------------------------------------------------------------------------------

    def _apply(self) -> None:
        self.settings = effective(self.env, self.user)
        self._probe.apply_settings(self.settings)
        self._jobs.settings = self.settings

    def _save(self) -> None:
        self.file.save(self.user)

    def settings_json(self) -> dict[str, Any]:
        source = "env" if self.env.proxy else ("settings" if self.user.proxy else None)
        return {
            "proxy": proxy.mask(self.settings.proxy),
            "proxy_source": source,
            "channel": self.user.channel,
        }

    async def update_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        unknown = set(body) - {"proxy", "channel"}
        if unknown:
            raise LdlpError("bad_request", f"unknown settings: {', '.join(sorted(unknown))}")
        if "channel" in body:
            if body["channel"] not in CHANNELS:
                raise LdlpError("bad_request", "channel must be stable or nightly")
            self.user.channel = body["channel"]
        if "proxy" in body:
            if self.env.proxy:
                raise LdlpError("setting_locked", "LDLP_PROXY is set")
            value = body["proxy"]
            # The page shows the address with its password masked; sending that back unchanged
            # keeps the stored address.
            if not (value and value == proxy.mask(self.user.proxy)):
                try:
                    new = proxy.normalize(value)
                except proxy.ProxyError as exc:
                    raise LdlpError("invalid_proxy", hint=str(exc)) from None
                if new != self.user.proxy:
                    self.user.proxy = new
                    self._apply()
                    log.info("proxy %s", "set" if new else "removed")
        await asyncio.to_thread(self._save)
        return self.settings_json()

    async def test_proxy(self, value: object) -> dict[str, Any]:
        if value is None or (isinstance(value, str) and value == proxy.mask(self.settings.proxy)):
            address = self.settings.proxy
        else:
            try:
                address = proxy.normalize(value)
            except proxy.ProxyError as exc:
                raise LdlpError("invalid_proxy", hint=str(exc)) from None
        if not address:
            raise LdlpError("invalid_proxy", hint="Enter a proxy address first.")
        return await asyncio.to_thread(proxy.test, address)

    # --- cookies -------------------------------------------------------------------------------

    def cookies_json(self) -> dict[str, Any]:
        if not cookies.present(self.settings):
            return {"present": False}
        summary = self.user.cookies or {}
        return {
            "present": True,
            "count": summary.get("count"),
            "youtube": summary.get("youtube"),
            "uploaded_at": summary.get("uploaded_at"),
        }

    async def store_cookies(self, raw: bytes) -> dict[str, Any]:
        try:
            summary = await asyncio.to_thread(cookies.store, self.settings, raw, self._clock)
        except cookies.CookieFileError as exc:
            raise LdlpError("invalid_cookies", hint=str(exc)) from None
        self.user.cookies = summary.to_json()
        await asyncio.to_thread(self._save)
        self._apply()
        log.info("cookies file uploaded (%d cookies)", summary.count)
        return self.cookies_json()

    async def delete_cookies(self) -> None:
        await asyncio.to_thread(cookies.delete, self.settings)
        self.user.cookies = None
        await asyncio.to_thread(self._save)
        self._apply()
        log.info("cookies file deleted")

    # --- versions and the update check ---------------------------------------------------------

    def _tool_versions(self) -> dict[str, Any]:
        running = update.running(pylib.live_dir(self.data_dir))
        return {
            "app": __version__,
            "ytdlp": running["version"],
            "ytdlp_channel": running["channel"],
            "ytdlp_source": running["source"],
            "ffmpeg": _tool_version(["ffmpeg", "-version"], 2),
            "deno": _tool_version(["deno", "--version"], 1),
            "python": platform.python_version(),
            "pot_plugin": _dist_version(POT_PLUGIN),
        }

    async def versions(self) -> dict[str, Any]:
        if self._versions is None:
            self._versions = await asyncio.to_thread(self._tool_versions)
        return self._versions

    def _check_due(self) -> bool:
        check = self.user.update_check
        if not check or not isinstance(check.get("at"), int | float):
            return True
        wait = RETRY_FAILED_CHECK_S if check.get("error") else CHECK_EVERY_S
        return self._clock() - check["at"] >= wait

    def start_check(self) -> bool:
        """Start a PyPI check if the last one is older than 24 h. Returns whether one runs."""
        if self._check_task is not None and not self._check_task.done():
            return True
        if not self._check_due():
            return False
        self._check_task = asyncio.create_task(self._check(), name="ldlp-update-check")
        return True

    async def _check(self) -> None:
        try:
            latest = await asyncio.to_thread(self._latest)
            self.user.update_check = {"at": self._clock(), **latest, "error": None}
            log.info("update check: stable %s, nightly %s", latest["stable"], latest["nightly"])
        except Exception as exc:
            log.warning("update check failed: %s", exc)
            previous = self.user.update_check or {}
            self.user.update_check = {
                "at": self._clock(),
                "stable": previous.get("stable"),
                "nightly": previous.get("nightly"),
                "error": str(exc)[:200],
            }
        await asyncio.to_thread(self._save)

    async def info(self) -> dict[str, Any]:
        """``GET /api/system``."""
        versions = await self.versions()
        checking = self.start_check()
        check = self.user.update_check or {}
        latest = {"stable": check.get("stable"), "nightly": check.get("nightly")}
        channel = self.user.channel
        return {
            "boot_id": self.boot_id,
            "versions": versions,
            "ytdlp": {
                "channel": channel,
                "latest": latest,
                "available": update.update_available(
                    versions["ytdlp"], versions["ytdlp_channel"], channel, latest
                ),
                "checked_at": check.get("at"),
                "checking": checking,
                "check_error": check.get("error"),
                "pending": pylib.pending(self.data_dir),
            },
            "updater": self.run.to_json(after=1 << 30),  # the state, without log lines
            "auto_restart": self.env.auto_restart,
            "cookies": self.cookies_json(),
            "settings": self.settings_json(),
            "pot": {"url": self.settings.pot_provider_url, "plugin": versions["pot_plugin"]},
            "disk_free": await asyncio.to_thread(free_disk, self.data_dir),
        }

    # --- updater -------------------------------------------------------------------------------

    def start_update(self, channel: object) -> dict[str, Any]:
        if channel is None:
            channel = self.user.channel
        if channel not in CHANNELS:
            raise LdlpError("bad_request", "channel must be stable or nightly")
        self._claim("update", channel)
        self._run_task = asyncio.create_task(self._update(channel), name="ldlp-ytdlp-update")
        return self.run.to_json()

    def start_reset(self) -> dict[str, Any]:
        self._claim("reset", None)
        self._run_task = asyncio.create_task(self._reset(), name="ldlp-ytdlp-reset")
        return self.run.to_json()

    def _claim(self, action: str, channel: str | None) -> None:
        if self.run.busy:
            raise LdlpError("update_running")
        self.run = UpdateRun(state="running", action=action, channel=channel)

    async def _update(self, channel: str) -> None:
        run = self.run
        staged = pylib.next_dir(self.data_dir)
        tmp = self.data_dir / "cache" / "pip-tmp"
        try:
            self.user.channel = channel
            await asyncio.to_thread(self._save)
            await asyncio.to_thread(self._prepare_install, tmp)
            command = update.pip_command(staged, channel)
            pre = " --pre" if channel == "nightly" else ""
            run.add(f"$ pip install --upgrade --target pylib{pre} {update.PACKAGE}")
            code = await asyncio.to_thread(self._pip, command, update.pip_env(tmp), run)
            if code != 0:
                raise LdlpError("update_failed", f"pip exited with code {code}")
            version = await asyncio.to_thread(update.staged_version, staged)
            run.version = version
            current = (await self.versions())["ytdlp"]
            if update.same_version(version, current):
                await asyncio.to_thread(pylib.discard_next, self.data_dir)
                run.add(f"yt-dlp {version} is already in use; nothing changes.")
                run.state = "unchanged"
                return
            await asyncio.to_thread(pylib.mark_complete, self.data_dir)
            run.add(f"Installed yt-dlp {version} ({channel}).")
            log.info("yt-dlp %s installed (%s), restart pending", version, channel)
            await self._restart_when_idle(run)
        except LdlpError as exc:
            await self._fail(run, exc)
        except Exception as exc:
            log.exception("yt-dlp update failed")
            await self._fail(run, LdlpError("update_failed", str(exc)[:500]))
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp, True)

    async def _reset(self) -> None:
        run = self.run
        try:
            live = pylib.live_dir(self.data_dir)
            versions = await self.versions()
            if versions["ytdlp_source"] != "updated" and not live.exists():
                await asyncio.to_thread(pylib.discard_next, self.data_dir)
                run.add(f"The bundled yt-dlp {versions['ytdlp']} is already in use.")
                run.state = "unchanged"
                return
            await asyncio.to_thread(pylib.request_reset, self.data_dir)
            run.add("The updated yt-dlp will be removed; the bundled version takes over.")
            await self._restart_when_idle(run)
        except Exception as exc:
            log.exception("yt-dlp reset failed")
            await self._fail(run, LdlpError("update_failed", str(exc)[:500]))

    async def _fail(self, run: UpdateRun, error: LdlpError) -> None:
        await asyncio.to_thread(pylib.discard_next, self.data_dir)
        run.error = error.to_dict()
        run.add(f"ERROR: {error.detail or error.to_dict()['message']}")
        run.state = "failed"
        self._jobs.accepting = True

    def _prepare_install(self, tmp: Path) -> None:
        pylib.discard_next(self.data_dir)
        pylib.cancel_reset(self.data_dir)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)

    def _pip(self, command: list[str], env: dict[str, str], run: UpdateRun) -> int:
        """Run pip, forwarding its output line by line (blocking; runs on a thread)."""
        started = time.monotonic()
        with self._lock:
            self._process = subprocess.Popen(  # noqa: S603 - fixed command, our interpreter
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        process = self._process
        timer = threading.Timer(PIP_TIMEOUT_S, process.kill)
        timer.start()
        try:
            for line in process.stdout or ():
                text = line.rstrip()
                if text:
                    run.add(text)
            code = process.wait()
        finally:
            timer.cancel()
            with self._lock:
                self._process = None
        if time.monotonic() - started >= PIP_TIMEOUT_S:
            run.add(f"pip took longer than {PIP_TIMEOUT_S} s and was stopped.")
        return code

    async def _restart_when_idle(self, run: UpdateRun) -> None:
        run.state = "installed"
        if not self.env.auto_restart:
            run.add("Restart the server to use it.")
            return
        self._jobs.accepting = False
        if self._jobs.busy:
            run.add("Restarting once the running download has finished…")
            while self._jobs.busy:  # noqa: ASYNC110 - a rare wait; jobs keep no idle event
                await asyncio.sleep(RESTART_POLL_S)
        run.state = "restarting"
        run.add("Restarting the server…")
        log.info("restarting to switch yt-dlp")
        await asyncio.sleep(0.2)  # let a waiting poll see "restarting"
        restart.request()

    def update_log(self, after: int) -> dict[str, Any]:
        return self.run.to_json(after)

    async def close(self) -> None:
        with self._lock:
            if self._process is not None:
                with contextlib.suppress(OSError):
                    self._process.kill()
        for task in (self._check_task, self._run_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task


def _tool_version(command: list[str], token: int) -> str | None:
    """``ffmpeg -version`` → ``"9.1-full_build-www.gyan.dev"``; ``None`` if it can't run."""
    path = shutil.which(command[0])
    if path is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - a tool found on PATH, fixed arguments
            [path, *command[1:]], capture_output=True, text=True, timeout=10, check=False
        )
    except OSError, subprocess.SubprocessError:
        return None
    words = (result.stdout or "").split()
    return words[token] if len(words) > token else None


def _dist_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None
