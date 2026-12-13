"""``/api/options/*``: the yt-dlp option catalog and the flag check (Phase 6, ADR-0008)."""

import asyncio
import logging

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ldlp.web.api import error_response, json_body
from ldlp.ytdlp import catalog, guard
from ldlp.ytdlp.errors import LdlpError

log = logging.getLogger("ldlp.api")

# Revalidated on every open (a 304 when nothing changed): an in-app yt-dlp update changes the
# catalog without changing its URL.
CATALOG_CACHE = "no-cache"


async def get_catalog(request: Request) -> Response:
    """``GET /api/options/catalog`` — every yt-dlp option; ``ETag`` from the yt-dlp version."""
    try:
        payload = await asyncio.to_thread(catalog.payload)
    except Exception:
        log.exception("building the option catalog failed")
        return error_response(LdlpError("internal"))
    headers = {"ETag": payload.etag, "Cache-Control": CATALOG_CACHE, "Vary": "Accept-Encoding"}
    if payload.etag in _etags(request.headers.get("if-none-match", "")):
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", "").lower():
        headers["Content-Encoding"] = "gzip"
        return Response(payload.gzipped, media_type="application/json", headers=headers)
    return Response(payload.body, media_type="application/json", headers=headers)


def _etags(header: str) -> set[str]:
    return {tag.strip().removeprefix("W/") for tag in header.split(",") if tag.strip()}


async def validate(request: Request) -> JSONResponse:
    """``POST /api/options/validate {argv, override_format?}`` — check flags without a job."""
    try:
        body = await json_body(request)
        override = body.get("override_format", False)
        if not isinstance(override, bool):
            raise LdlpError("bad_request", "override_format must be true or false")
        result = await asyncio.to_thread(guard.check, body.get("argv"))
    except LdlpError as exc:
        return error_response(exc)
    except Exception:
        log.exception("checking options crashed")
        return error_response(LdlpError("internal"))
    answer = result.summary()
    answer["notes"] = notes(result, override) if result.ok else []
    return JSONResponse(answer)


def notes(result: guard.Checked, override: bool) -> list[str]:
    """What the page will do differently because of these flags, in plain words."""
    out = []
    if result.changes_format and not override:
        flags = ", ".join(result.format_flags) or "These options"
        out.append(
            f"{flags}: not used, because the format chosen on the page wins. Turn on "
            "“Let advanced options override the format” to use them."
        )
    elif result.changes_format and result.ext is None:
        out.append(
            "The file type is only known once the file exists, so the browser asks where to "
            "save it at the end."
        )
    if result.extra_files:
        out.append("These options keep more than one file, so the download comes as a ZIP.")
    if (result.params.get("outtmpl") or {}).get("default"):
        out.append("--output names the file instead of “File name” in More options.")
    if "download_ranges" in result.params:
        out.append("--download-sections replaces “Trim” in More options.")
    return out
