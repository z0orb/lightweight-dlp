"""Application settings, read once from ``LDLP_*`` environment variables.

The variables and defaults are specified in ``docs/spec/01-architecture.md`` (Configuration).
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

_SIZE_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def parse_size(value: str) -> int:
    """Parse a human size such as ``4G``, ``512M`` or ``1048576`` into bytes."""
    text = value.strip().upper().removesuffix("B").removesuffix("I")
    unit = text[-1] if text and text[-1] in _SIZE_UNITS else ""
    number = text[: -len(unit)] if unit else text
    try:
        amount = float(number)
    except ValueError:
        raise ValueError(f"invalid size: {value!r}") from None
    if amount < 0:
        raise ValueError(f"size must not be negative: {value!r}")
    return int(amount * _SIZE_UNITS[unit])


def parse_hosts(value: str) -> tuple[str, ...]:
    """Parse a comma-separated list of host names (``LDLP_ALLOWED_HOSTS``), lower-cased."""
    hosts = tuple(part.strip().lower() for part in value.split(",") if part.strip())
    for host in hosts:
        if any(c in host for c in "/@ ") or host.startswith("."):
            raise ValueError(f"invalid host name: {host!r}")
    return hosts


def parse_bool(value: str) -> bool:
    text = value.strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"invalid boolean: {value!r}")


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path = Path("data")
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_hosts: tuple[str, ...] = ()
    log_level: str = "info"
    max_concurrent_jobs: int = 1
    max_probes: int = 2
    probe_ttl_min: int = 15
    job_ttl_min: int = 30
    max_filesize: int = 4 * 1024**3
    min_free_disk: int = 1024**3
    proxy: str | None = None
    pot_provider_url: str | None = None
    auto_restart: bool = False
    ssrf_guard: bool = True
    secure_cookies: bool = True
    password_hash: str | None = field(default=None, repr=False)
    secret_key: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ

        def get(name: str) -> str | None:
            value = env.get(f"LDLP_{name}")
            return value if value not in (None, "") else None

        values: dict[str, object] = {}
        converters = {
            "data_dir": Path,
            "host": str,
            "port": int,
            "allowed_hosts": parse_hosts,
            "log_level": lambda v: v.lower(),
            "max_concurrent_jobs": int,
            "max_probes": int,
            "probe_ttl_min": int,
            "job_ttl_min": int,
            "max_filesize": parse_size,
            "min_free_disk": parse_size,
            "proxy": str,
            "pot_provider_url": str,
            "auto_restart": parse_bool,
            "ssrf_guard": parse_bool,
            "secure_cookies": parse_bool,
            "password_hash": str,
            "secret_key": str,
        }
        for name, convert in converters.items():
            raw = get(name.upper())
            if raw is not None:
                try:
                    values[name] = convert(raw)
                except ValueError as exc:
                    raise ValueError(f"LDLP_{name.upper()}: {exc}") from None
        return replace(cls(), **values)
