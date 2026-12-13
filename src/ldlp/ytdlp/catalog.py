"""The option catalog: every option of yt-dlp's parser as JSON (ADR-0008).

Generated from ``yt_dlp.options.create_parser()``, so a yt-dlp update brings its new options along
by itself. Denied options are listed too, disabled, with the guard's reason. Options outside any
group (deprecated spellings yt-dlp still accepts) form a last group, so the catalog's count always
matches the parser's.

The catalog is built on first use and kept in memory per process: a yt-dlp update restarts the
process (Phase 5), so it can't go stale.
"""

import gzip
import hashlib
import json
import optparse
import threading
from dataclasses import dataclass
from typing import Any

import yt_dlp
from yt_dlp.options import create_parser

from ldlp import __version__
from ldlp.ytdlp.guard import canonical_flag, deny_reason

OTHER_GROUP = "Other (deprecated spellings)"
_HIDDEN_HELP = "Deprecated or hidden option; yt-dlp shows no help for it."
_TYPES = {"int": "int", "float": "float", "choice": "choice"}


def option_entry(option: optparse.Option, parser: optparse.OptionParser) -> dict[str, Any]:
    """One catalog entry."""
    hidden = option.help is None or option.help == optparse.SUPPRESS_HELP
    help_text = _HIDDEN_HELP if hidden else _help(option, parser)
    takes_value = option.takes_value()
    reason = deny_reason(option)
    return {
        "flags": [*option._short_opts, *option._long_opts],
        "flag": canonical_flag(option),
        "dest": option.dest,
        "help": help_text,
        "metavar": option.metavar if takes_value else None,
        "choices": list(option.choices) if option.choices else None,
        "type": _TYPES.get(option.type or "", "text") if takes_value else "bool",
        "takes_value": takes_value,
        "nargs": (option.nargs or 1) if takes_value else 0,
        "hidden": hidden,
        "denied": reason is not None,
        "reason": reason,
    }


def build() -> dict[str, Any]:
    """The catalog: ``{version, count, groups: [{title, options: [...]}]}``."""
    parser = create_parser()
    groups = [
        {"title": group.title, "options": [option_entry(o, parser) for o in group.option_list]}
        for group in parser.option_groups
    ]
    loose = [option_entry(o, parser) for o in parser.option_list]
    if loose:
        groups.append({"title": OTHER_GROUP, "options": loose})
    return {
        "version": yt_dlp.version.__version__,
        "count": sum(len(group["options"]) for group in groups),
        "groups": groups,
    }


def parser_option_count() -> int:
    """How many options yt-dlp's parser has (in groups and outside them)."""
    parser = create_parser()
    return len(parser.option_list) + sum(len(g.option_list) for g in parser.option_groups)


def _help(option: optparse.Option, parser: optparse.OptionParser) -> str:
    text = " ".join(str(option.help).split())
    if "%default" in text:
        default = parser.defaults.get(option.dest)
        text = text.replace("%default", str(default))
    return text


@dataclass(frozen=True, slots=True)
class Payload:
    """The catalog as served: JSON bytes, gzipped bytes and the ``ETag``."""

    body: bytes
    gzipped: bytes
    etag: str


_lock = threading.Lock()
_payload: Payload | None = None


def payload() -> Payload:
    """The served catalog, built once per process."""
    global _payload
    with _lock:
        if _payload is None:
            catalog = build()
            body = json.dumps(catalog, ensure_ascii=False, separators=(",", ":")).encode()
            # The deny-list lives in this app, so the app version is part of the tag too.
            tag = hashlib.sha256(f"{catalog['version']}|{__version__}".encode() + body)
            etag = f'"{catalog["version"]}-{tag.hexdigest()[:10]}"'
            _payload = Payload(body, gzip.compress(body, compresslevel=9, mtime=0), etag)
        return _payload
