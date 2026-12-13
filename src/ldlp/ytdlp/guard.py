"""The yt-dlp option guard (``04-security.md`` → yt-dlp option guard, ADR-0008).

User-supplied command-line options (the "All yt-dlp options" dialog and its raw-flags box) are
checked in two passes:

1. **First pass:** yt-dlp's own parser (``create_parser()``) reads the arguments, with every option
   wrapped so the guard sees each one that is used: abbreviations (``--exe`` → ``--exec``) and the
   options a preset alias (``-t mp3``) expands to included. A denied option is refused *before* it
   is processed, so nothing it would do happens: ``--version`` doesn't exit, ``--config-locations``
   reads no file. Output templates are checked here too.
2. **Second pass:** only when nothing was refused, ``yt_dlp.parse_options()`` turns the arguments
   into ``YoutubeDL`` params, exactly as yt-dlp's CLI does. Config files are never read (yt-dlp
   skips them when the arguments are given explicitly). The result is compared with the defaults
   (``parse_options([])``) so only what the user changed is kept.

The server still overwrites the keys it controls (``params.merge_user_params``).
"""

import contextlib
import io
import optparse
import re
import threading
from dataclasses import dataclass, field
from typing import Any

import yt_dlp
from yt_dlp.options import create_parser

from ldlp.ytdlp.errors import LdlpError

MAX_ARGS = 200
MAX_ARG_LEN = 2000

_RUNS_COMMANDS = "Runs commands on the server."
_READS_FILES = "Reads files from the server's disk."
_WRITES_FILES = "Writes files outside the download folder."
_ONLY_LISTS = "Only lists information, so there would be nothing to download."

# Denied by ``dest``, so every spelling and its --no-… twin is covered.
DENIED_DESTS: dict[str, str] = {
    "exec_cmd": _RUNS_COMMANDS,
    "exec_before_dl_cmd": _RUNS_COMMANDS,
    "add_postprocessors": "Can load any postprocessor, including one that runs commands.",
    "external_downloader": "Runs another program on the server.",
    "external_downloader_args": "Passes arguments to another program on the server.",
    "postprocessor_args": (
        "Passes raw arguments to ffmpeg, which could read or write any file on the server."
    ),
    "config_locations": _READS_FILES,
    "plugin_dirs": "Loads code from the server's disk.",
    "js_runtimes": "The server sets up the JavaScript runtime YouTube needs (Deno).",
    "remote_components": "Downloads code to run; the server ships the components YouTube needs.",
    "paths": "The server picks the download folder.",
    "batchfile": "Reads links from a file on the server; paste the link instead.",
    "load_info_filename": _READS_FILES,
    "cookiefile": "Upload a cookies file in Settings instead.",
    "cookiesfrombrowser": "There is no browser on the server; upload a cookies file in Settings.",
    "cachedir": "The server manages yt-dlp's cache.",
    "rm_cachedir": "The server manages yt-dlp's cache.",
    "ffmpeg_location": "Points yt-dlp at another program on the server.",
    "print_to_file": _WRITES_FILES,
    "download_archive": _WRITES_FILES,
    "write_pages": _WRITES_FILES,
    "load_pages": _READS_FILES,
    "usenetrc": "Reads passwords from the server's disk.",
    "netrc_location": "Reads passwords from the server's disk.",
    "netrc_cmd": _RUNS_COMMANDS,
    "client_certificate": _READS_FILES,
    "client_certificate_key": _READS_FILES,
    "client_certificate_password": "Only used with --client-certificate, which is turned off.",
    "enable_file_urls": "Lets yt-dlp read files on the server.",
    "update_self": "Update yt-dlp in Settings instead.",
    "proxy": (
        "Set the proxy in Settings: the video info is fetched through it, and stream links "
        "only work from the same address."
    ),
    "print_help": "Prints yt-dlp's help; this list shows every option instead.",
    "list_extractors": _ONLY_LISTS,
    "list_extractor_descriptions": _ONLY_LISTS,
    "list_impersonate_targets": _ONLY_LISTS,
    "ap_list_mso": _ONLY_LISTS,
    "listformats": _ONLY_LISTS,
    "listformats_table": _ONLY_LISTS,
    "listsubtitles": _ONLY_LISTS,
    "list_thumbnails": _ONLY_LISTS,
}
# Denied by flag where the dest is shared or missing.
DENIED_FLAGS: dict[str, str] = {
    "--version": "Prints yt-dlp's version; Settings shows it.",
    "--alias": "Defines new options; type the options themselves instead.",
    "--no-windows-filenames": (
        "File names always stay valid on Windows, where the browser may save them."
    ),
}

# What the page's format choice decides (the UI wins unless "override the format" is on).
FORMAT_KEYS = frozenset(
    {
        "format",
        "format_sort",
        "format_sort_force",
        "merge_output_format",
        "final_ext",
        "allow_multiple_video_streams",
        "allow_multiple_audio_streams",
    }
)
FORMAT_PPS = frozenset({"FFmpegExtractAudio", "FFmpegVideoRemuxer", "FFmpegVideoConvertor"})
_FORMAT_DESTS = frozenset(
    FORMAT_KEYS | {"extractaudio", "audioformat", "audioquality", "remuxvideo", "recodevideo"}
)
_NO_FILE = "These options only print information, so there would be no file to download."
_EXPANDS = ("--preset-alias", "--alias")
_DRIVE = re.compile(r"^[A-Za-z]:")
_ERROR_PREFIX = re.compile(r"^.*?error:\s*", re.DOTALL)


def canonical_flag(option: optparse.Option) -> str:
    """The long form when there is one (``-o`` → ``--output``)."""
    return option.get_opt_string()


def deny_reason(option: optparse.Option) -> str | None:
    """Why an option is denied, or ``None`` when it's allowed."""
    for flag in option._long_opts + option._short_opts:
        if flag in DENIED_FLAGS:
            return DENIED_FLAGS[flag]
    return DENIED_DESTS.get(option.dest) if option.dest else None


def check_template(template: str, *, folders: bool = True) -> str | None:
    """Problems with an output template, or ``None``.

    Field values and fallback texts are sanitized by yt-dlp (a slash becomes a look-alike), so
    only the template's literal text can point outside the job folder.
    """
    if not template.strip():
        return "The file name template is empty."
    if len(template) > 255 or "\0" in template:
        return "The file name template is too long."
    path = template.replace("\\", "/")
    if path.startswith(("/", "~")) or _DRIVE.match(path):
        return "Use a file name, not a path: files always go into the download's own folder."
    parts = path.split("/")
    if ".." in parts:
        return "Use a file name without “..”: files always go into the download's own folder."
    if not folders and len(parts) > 1:
        return "Use a file name without folders (no / or \\)."
    return None


@dataclass(frozen=True, slots=True)
class Problem:
    flag: str | None
    message: str

    def to_dict(self) -> dict[str, str | None]:
        return {"flag": self.flag, "message": self.message}


@dataclass(slots=True)
class Checked:
    """The result of checking a user argument list."""

    argv: list[str] = field(default_factory=list)  # canonical flags, preset expansions folded
    errors: list[Problem] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)  # changed YoutubeDL params, without PPs
    postprocessors: list[dict[str, Any]] = field(default_factory=list)
    format_flags: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def changes_format(self) -> bool:
        return bool(FORMAT_KEYS & self.params.keys()) or any(
            pp.get("key") in FORMAT_PPS for pp in self.postprocessors
        )

    @property
    def ext(self) -> str | None:
        """The final extension the options force, if yt-dlp can tell (``-x --audio-format``…)."""
        ext = self.params.get("final_ext")
        return str(ext) if ext else None

    @property
    def extra_files(self) -> bool:
        """Whether the options make yt-dlp keep more than the one media file."""
        p = self.params
        if any(
            p.get(key)
            for key in (
                "writeinfojson",
                "writedescription",
                "writelink",
                "writeurllink",
                "writewebloclink",
                "writedesktoplink",
                "writeannotations",
                "keepvideo",
            )
        ):
            return True
        subs = self._pp("FFmpegEmbedSubtitle")
        if (p.get("writesubtitles") or p.get("writeautomaticsub")) and (
            subs is None or subs.get("already_have_subtitle")
        ):
            return True
        thumb = self._pp("EmbedThumbnail")
        if p.get("writethumbnail") and (thumb is None or thumb.get("already_have_thumbnail")):
            return True
        return self._pp("FFmpegSplitChapters") is not None

    def _pp(self, key: str) -> dict[str, Any] | None:
        return next((pp for pp in self.postprocessors if pp.get("key") == key), None)

    def summary(self) -> dict[str, Any]:
        """The ``POST /api/options/validate`` answer (without the notes the caller adds)."""
        return {
            "ok": self.ok,
            "argv": self.argv,
            "errors": [problem.to_dict() for problem in self.errors],
            "warnings": self.warnings,
            "changes_format": self.changes_format,
            "format_flags": self.format_flags,
            "ext": self.ext,
            "extra_files": self.extra_files,
        }


def check(argv: object) -> Checked:
    """Check a user argument list; never raises for bad input (problems are in ``errors``)."""
    result = Checked()
    if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv):
        result.errors.append(Problem(None, "argv must be a list of strings."))
        return result
    if len(argv) > MAX_ARGS or any(len(arg) > MAX_ARG_LEN or "\0" in arg for arg in argv):
        result.errors.append(Problem(None, "Too many or too long options."))
        return result
    if not argv:
        return result
    values = _first_pass(argv, result)
    if not result.ok or values is None:
        return result
    _second_pass(argv, result)
    return result


def require(argv: object) -> Checked:
    """:func:`check` for a job: any problem is an ``invalid_option`` error."""
    result = check(argv)
    if not result.ok:
        problem = result.errors[0]
        text = f"{problem.flag}: {problem.message}" if problem.flag else problem.message
        raise LdlpError(
            "invalid_option",
            text,
            f"This yt-dlp option isn't allowed: {text}",
            "Change it in “All yt-dlp options” (under More options).",
        )
    return result


# --- first pass: which options are used --------------------------------------------------------


def _first_pass(argv: list[str], result: Checked) -> optparse.Values | None:
    parser = create_parser()
    floors: list[int] = []  # remaining-argument counts at which a preset expansion ends
    format_flags: list[str] = []

    def wrap(option: optparse.Option):
        original = option.process

        def process(opt, value, values, parser_):
            remaining = len(parser_.rargs)
            while floors and remaining < floors[-1]:
                floors.pop()
            expanded = bool(floors)
            flag = canonical_flag(option)
            reason = deny_reason(option)
            if reason is not None:
                result.errors.append(Problem(flag, reason))
                return  # its value is already consumed: skip it, keep checking the rest
            if option.dest in _FORMAT_DESTS and flag not in format_flags:
                format_flags.append(flag)
            original(opt, value, values, parser_)
            if flag in _EXPANDS and len(parser_.rargs) > remaining:
                floors.append(remaining)
            if not expanded:
                result.argv.extend(_serialize(flag, option, value))

        return process

    for option in {*parser._short_opt.values(), *parser._long_opt.values()}:
        option.process = wrap(option)

    try:
        values, positional = parser.parse_args(list(argv))
    except optparse.OptParseError as exc:
        result.errors.append(Problem(None, _parse_message(exc)))
        return None
    except SystemExit:  # pragma: no cover - every exiting option is denied above
        result.errors.append(Problem(None, "That option isn't allowed here."))
        return None
    for arg in positional:
        result.errors.append(
            Problem(arg[:80], "Only options belong here; the link goes in the link box.")
        )
    for kind, template in (getattr(values, "outtmpl", None) or {}).items():
        problem = check_template(str(template))
        if problem:
            flag = "--output" if kind == "default" else f"--output {kind}:"
            result.errors.append(Problem(flag, problem))
    result.format_flags = format_flags
    return values


def _serialize(flag: str, option: optparse.Option, value: Any) -> list[str]:
    if not option.takes_value():
        return [flag]
    if isinstance(value, tuple):
        return [flag, *map(str, value)]
    return [flag, str(value)]


def _parse_message(exc: optparse.OptParseError) -> str:
    text = _ERROR_PREFIX.sub("", str(exc.msg)).strip()
    return text[:1].upper() + text[1:] if text else "These options can't be read."


# --- second pass: yt-dlp's own interpretation ---------------------------------------------------

_defaults_lock = threading.Lock()
_defaults: dict[str, Any] | None = None


def _default_params() -> dict[str, Any]:
    global _defaults
    with _defaults_lock:
        if _defaults is None:
            _defaults = _parse([])
        return _defaults


def _parse(argv: list[str]) -> dict[str, Any]:
    # yt-dlp writes its config debug output to stderr with -v; it's not wanted in the server log
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return yt_dlp.parse_options(argv).ydl_opts


def _second_pass(argv: list[str], result: Checked) -> None:
    defaults = _default_params()
    try:
        opts = _parse(list(argv))
    except optparse.OptParseError as exc:
        result.errors.append(Problem(None, _parse_message(exc)))
        return
    except SystemExit, Exception:  # yt-dlp bugs or exits: report, never crash the server
        result.errors.append(Problem(None, "yt-dlp couldn't read these options."))
        return
    if opts.get("simulate") or opts.get("skip_download"):
        result.errors.append(Problem(None, _NO_FILE))
        return
    result.params = {
        key: value
        for key, value in opts.items()
        if key != "postprocessors" and _differs(value, defaults.get(key))
    }
    # FFmpegConcat is on by default and only joins playlist items; jobs are single videos.
    result.postprocessors = [
        pp for pp in opts.get("postprocessors") or [] if pp.get("key") != "FFmpegConcat"
    ]
    result.warnings = _warnings(argv)


def _warnings(argv: list[str]) -> list[str]:
    """yt-dlp's own warnings about the options (deprecations, odd combinations)."""
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            parsed = yt_dlp.options.parseOpts(list(argv))
            warnings, deprecations = yt_dlp.validate_options(parsed[1])
    except Exception:
        return []
    return [str(w) for w in [*warnings, *deprecations]][:10]


def _differs(value: Any, default: Any) -> bool:
    try:
        return bool(value != default)
    except Exception:
        return True
