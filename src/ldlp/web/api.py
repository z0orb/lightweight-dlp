"""JSON API endpoints (``docs/spec/02-api.md``)."""

import json
import logging
import re

from starlette.requests import Request
from starlette.responses import JSONResponse

from ldlp.urls import InvalidUrl, normalize
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.probe import ProbeService

log = logging.getLogger("ldlp.api")

MAX_BODY = 16 * 1024
_LANG = re.compile(r"[A-Za-z0-9-]{1,20}")


def error_response(error: LdlpError) -> JSONResponse:
    headers = {"Retry-After": "5"} if error.code == "busy" else None
    return JSONResponse({"error": error.to_dict()}, status_code=error.status, headers=headers)


async def _json_body(request: Request) -> dict:
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > MAX_BODY):
        raise LdlpError("bad_request", "request body too large")
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise LdlpError("bad_request", "request body too large")
    try:
        body = json.loads(raw)
    except ValueError:
        raise LdlpError("bad_request", "body is not valid JSON") from None
    if not isinstance(body, dict):
        raise LdlpError("bad_request", "body must be a JSON object")
    return body


async def probe(request: Request) -> JSONResponse:
    """``POST /api/probe`` — clean the link, extract (or reuse) its info, return the options."""
    service: ProbeService = request.app.state.probe
    try:
        body = await _json_body(request)
        lang = body.get("lang")
        if lang is not None and not (isinstance(lang, str) and _LANG.fullmatch(lang)):
            raise LdlpError("bad_request", "lang must be a language code")
        if body.get("playlist", False) is not False:
            raise LdlpError("playlist_unsupported")
        try:
            url = normalize(body.get("url"))
        except InvalidUrl as exc:
            raise LdlpError("invalid_url", str(exc)) from None
        result = await service.probe(url, lang)
    except LdlpError as exc:
        if exc.status >= 500:
            log.warning("probe failed: %s", exc)
        return error_response(exc)
    except Exception:
        log.exception("probe crashed")
        return error_response(LdlpError("internal"))
    return JSONResponse(result)
