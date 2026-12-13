"""Command line entry point: ``python -m ldlp <command>``.

Nothing here imports yt-dlp at module level: :func:`use_pylib` must run first, so that a yt-dlp
installed into ``<data>/pylib`` by the in-app updater (Phase 5) wins over the one in the image.
A staged update or reset is carried out just before that (``ldlp.pylib``).
"""

import argparse
import copy
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from ldlp import __version__, pylib, restart
from ldlp.config import Settings

SHUTDOWN_GRACE_S = 3
# The bgutil PO-token provider's yt-dlp plugin, installed in the image outside the venv (Phase 5):
# put on sys.path only when LDLP_POT_PROVIDER_URL is set, so it costs nothing when unused.
POT_PLUGIN_DIR = Path("/app/yt-dlp-plugins")


def data_dir(environ: Mapping[str, str] | None = None) -> Path:
    """``LDLP_DATA_DIR``, read straight from the environment (no full settings parse)."""
    env = os.environ if environ is None else environ
    return Path(env.get("LDLP_DATA_DIR") or Settings().data_dir).resolve()


def pylib_dir(environ: Mapping[str, str] | None = None) -> Path:
    """``<LDLP_DATA_DIR>/pylib``."""
    return pylib.live_dir(data_dir(environ))


def apply_pending_pylib(environ: Mapping[str, str] | None = None) -> str | None:
    """Swap in a staged yt-dlp update, or remove ``pylib`` after a reset (before any import)."""
    try:
        done = pylib.apply_pending(data_dir(environ))
    except OSError as exc:
        print(f"ldlp: couldn't apply the staged yt-dlp change: {exc}", file=sys.stderr)
        return None
    if done == "update":
        print("ldlp: using the updated yt-dlp from the data folder", file=sys.stderr)
    elif done == "reset":
        print("ldlp: reset to the bundled yt-dlp", file=sys.stderr)
    return done


def plugin_dir(environ: Mapping[str, str] | None = None) -> Path | None:
    """The PO-token plugin folder when ``LDLP_POT_PROVIDER_URL`` is set, else ``None``."""
    env = os.environ if environ is None else environ
    if not env.get("LDLP_POT_PROVIDER_URL"):
        return None
    return Path(env.get("LDLP_POT_PLUGIN_DIR") or POT_PLUGIN_DIR)


def use_pylib(path: Path) -> bool:
    """Put ``path`` first on ``sys.path`` when it is a folder. Must run before yt-dlp is imported.

    The forkserver and spawned workers inherit ``sys.path`` from this process, so they load the
    same yt-dlp. Returns whether the folder was added.
    """
    if not path.is_dir():
        return False
    entry = str(path)
    if entry in sys.path:
        sys.path.remove(entry)
    sys.path.insert(0, entry)
    return True


def use_plugins(path: Path | None) -> bool:
    """Append a yt-dlp plugin folder (``yt_dlp_plugins`` namespace) to ``sys.path``."""
    if path is None or not path.is_dir():
        return False
    entry = str(path)
    if entry not in sys.path:
        sys.path.append(entry)
    return True


def _serve(args: argparse.Namespace) -> int:
    import uvicorn  # imported lazily: other commands don't need the server

    settings = Settings.from_env()
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config["loggers"]["ldlp"] = {
        "handlers": ["default"],
        "level": settings.log_level.upper(),
        "propagate": False,
    }
    options = {
        "factory": True,
        "host": args.host or settings.host,
        "port": args.port or settings.port,
        "workers": 1,  # job state lives in this process (ADR-0002)
        "loop": args.loop,
        "http": args.http,
        "access_log": not args.no_access_log,
        "log_level": settings.log_level,
        "log_config": log_config,
        # open event streams would block the shutdown forever
        "timeout_graceful_shutdown": SHUTDOWN_GRACE_S,
    }
    if args.reload:
        uvicorn.run(
            "ldlp.app:create_app",
            **options,
            reload=True,
            reload_dirs=[str(Path(__file__).parent)],
            reload_includes=["*.py", "*.html", "*.css", "*.js", "*.svg"],
        )
        return 0
    server = uvicorn.Server(uvicorn.Config("ldlp.app:create_app", **options))
    restart.set_handler(lambda: setattr(server, "should_exit", True))
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        restart.set_handler(None)
    if not server.started:
        return 1
    # 3 after a yt-dlp update or reset: Docker's restart policy starts the new version (Phase 5).
    return restart.exit_code()


def _dump_options(args: argparse.Namespace) -> int:
    import json

    from ldlp.ytdlp import catalog  # after use_pylib: the catalog of the yt-dlp in use

    text = json.dumps(catalog.build(), ensure_ascii=False, indent=1 if args.pretty else None)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"{args.output}: {catalog.parser_option_count()} options", file=sys.stderr)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ldlp", description="lightweight-dlp web GUI for yt-dlp")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="run the web server")
    serve.add_argument("--host", help="bind address (default: LDLP_HOST or 127.0.0.1)")
    serve.add_argument("--port", type=int, help="port (default: LDLP_PORT or 8000)")
    serve.add_argument("--reload", action="store_true", help="restart on code changes (dev only)")
    serve.add_argument(
        "--loop", choices=["auto", "asyncio", "uvloop"], default="auto", help="event loop"
    )
    serve.add_argument(
        "--http", choices=["auto", "h11", "httptools"], default="auto", help="HTTP parser"
    )
    serve.add_argument("--no-access-log", action="store_true", help="don't log every request")
    serve.set_defaults(handler=_serve)

    dump = commands.add_parser("dump-options", help="print yt-dlp's option catalog as JSON")
    dump.add_argument("-o", "--output", help="write to this file instead of standard output")
    dump.add_argument("--pretty", action="store_true", help="indent the JSON")
    dump.set_defaults(handler=_dump_options)
    return parser


def main(argv: list[str] | None = None) -> int:
    apply_pending_pylib()
    use_pylib(pylib_dir())
    use_plugins(plugin_dir())
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
