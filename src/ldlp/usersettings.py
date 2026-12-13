"""Settings changed in the app, kept in ``<data>/settings.json`` (ADR-0005, Phase 5).

Environment variables win: a value set through ``LDLP_*`` can't be changed in the app.
The file also remembers the last update check and the uploaded cookies file's summary.
"""

import contextlib
import json
import logging
import os
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from ldlp.config import Settings

log = logging.getLogger("ldlp.settings")

CHANNELS = ("stable", "nightly")


@dataclass(slots=True)
class UserSettings:
    proxy: str | None = None
    channel: str = "stable"
    # {"uploaded_at": epoch seconds, "count": cookies, "youtube": has YouTube cookies}
    cookies: dict[str, Any] | None = None
    # {"at": epoch seconds, "stable": "2026.12.12", "nightly": "2026.12.12.235104.dev0"}
    update_check: dict[str, Any] | None = None
    extra: dict[str, Any] = field(default_factory=dict)  # unknown keys, kept as they are

    @classmethod
    def from_json(cls, raw: object) -> UserSettings:
        if not isinstance(raw, dict):
            return cls()
        known = {"proxy", "channel", "cookies", "update_check"}
        proxy = raw.get("proxy")
        channel = raw.get("channel")
        cookies = raw.get("cookies")
        check = raw.get("update_check")
        return cls(
            proxy=proxy if isinstance(proxy, str) and proxy else None,
            channel=channel if channel in CHANNELS else "stable",
            cookies=cookies if isinstance(cookies, dict) else None,
            update_check=check if isinstance(check, dict) else None,
            extra={k: v for k, v in raw.items() if k not in known},
        )

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        extra = data.pop("extra")
        return {**extra, **data}


class SettingsFile:
    """Reads and atomically writes ``settings.json``."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> UserSettings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return UserSettings()
        except (OSError, ValueError) as exc:
            log.warning("ignoring unreadable %s: %s", self.path, exc)
            return UserSettings()
        return UserSettings.from_json(raw)

    def save(self, settings: UserSettings) -> None:
        """Write the file atomically, mode ``0600``: a proxy address can carry a password."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        body = (json.dumps(settings.to_json(), indent=2) + "\n").encode("utf-8")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(tmp, flags, 0o600), "wb") as file:
            file.write(body)
        with contextlib.suppress(OSError):  # no-op on Windows
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)


def effective(env: Settings, user: UserSettings) -> Settings:
    """The settings the app runs with: the environment's, plus what the user set in the app."""
    if env.proxy is None and user.proxy:
        return replace(env, proxy=user.proxy)
    return env
