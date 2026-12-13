"""JSON API endpoints (``docs/spec/02-api.md``)."""

import json
import logging
import re

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ldlp.jobs.manager import JobManager
from ldlp.jobs.models import ItemState, Job, JobState
from ldlp.urls import InvalidUrl, normalize
from ldlp.web import sse
from ldlp.web.delivery import FileDelivery
from ldlp.web.zipstream import ZipDelivery
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.probe import ProbeService

log = logging.getLogger("ldlp.api")

MAX_BODY = 16 * 1024
_LANG = re.compile(r"[A-Za-z0-9-]{1,20}")
_PROBE_ID = re.compile(r"p_[A-Za-z0-9_-]{1,32}")


def error_response(error: LdlpError) -> JSONResponse:
    headers = {"Retry-After": "5"} if error.code == "busy" else None
    return JSONResponse({"error": error.to_dict()}, status_code=error.status, headers=headers)


async def json_body(request: Request) -> dict:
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
        body = await json_body(request)
        lang = body.get("lang")
        if lang is not None and not (isinstance(lang, str) and _LANG.fullmatch(lang)):
            raise LdlpError("bad_request", "lang must be a language code")
        playlist = body.get("playlist", False)
        if not isinstance(playlist, bool):
            raise LdlpError("bad_request", "playlist must be true or false")
        try:
            url = normalize(body.get("url"))
        except InvalidUrl as exc:
            raise LdlpError("invalid_url", str(exc)) from None
        result = await service.probe(url, lang, playlist=playlist)
    except LdlpError as exc:
        if exc.status >= 500:
            log.warning("probe failed: %s", exc)
        return error_response(exc)
    except Exception:
        log.exception("probe crashed")
        return error_response(LdlpError("internal"))
    return JSONResponse(result)


# --- jobs (Phase 2) ----------------------------------------------------------------------------


def _job(request: Request) -> Job:
    manager: JobManager = request.app.state.jobs
    job = manager.get(request.path_params["job_id"])
    if job is None:
        raise LdlpError("not_found")
    return job


def _url_for(job: Job, what: str) -> str:
    return f"/api/jobs/{job.id}/{what}"


async def create_job(request: Request) -> JSONResponse:
    """``POST /api/jobs`` — validate, prepare the job folder and queue the download."""
    manager: JobManager = request.app.state.jobs
    try:
        body = await json_body(request)
        probe_id, url = body.get("probe_id"), body.get("url")
        if (probe_id is None) == (url is None):
            raise LdlpError("bad_request", "send either probe_id or url")
        if probe_id is not None:
            if not (isinstance(probe_id, str) and _PROBE_ID.fullmatch(probe_id)):
                raise LdlpError("bad_request", "probe_id is malformed")
        else:
            try:
                link = normalize(url)
            except InvalidUrl as exc:
                raise LdlpError("invalid_url", str(exc)) from None
            if link.is_playlist_only:
                raise LdlpError("playlist_unsupported")
            url = link.canonical
        job = await manager.create(
            option_id=body.get("option_id"),
            options=body.get("options"),
            probe_id=probe_id,
            url=url,
        )
    except LdlpError as exc:
        return error_response(exc)
    except Exception:
        log.exception("creating a job crashed")
        return error_response(LdlpError("internal"))
    body = {
        "job_id": job.id,
        "events_url": _url_for(job, "events"),
        "file_url": None if job.is_playlist else _url_for(job, "file"),
        "suggested_name": job.suggested_name,
    }
    if job.is_playlist:
        body |= {"kind": "playlist", "zip_url": _url_for(job, "zip"), "items": list(job.items)}
    return JSONResponse(body, status_code=202)


async def get_job(request: Request) -> JSONResponse:
    """``GET /api/jobs/{id}`` — a snapshot of the job."""
    try:
        return JSONResponse(_job(request).snapshot())
    except LdlpError as exc:
        return error_response(exc)


async def job_events(request: Request) -> Response:
    """``GET /api/jobs/{id}/events`` — Server-Sent Events."""
    try:
        job = _job(request)
    except LdlpError as exc:
        return error_response(exc)
    return sse.job_events(job, sse.last_event_id(request))


async def job_file(request: Request) -> Response:
    """``GET /api/jobs/{id}/file`` — the finished file as an attachment."""
    manager: JobManager = request.app.state.jobs
    try:
        job = _job(request)
        if job.state.is_active:
            raise LdlpError("not_ready")
        path = job.file_path
        if job.state not in (JobState.READY, JobState.DELIVERED) or path is None:
            raise LdlpError("expired")
        if not path.is_file():
            raise LdlpError("expired")
    except LdlpError as exc:
        return error_response(exc)
    return FileDelivery(path, job.filename or path.name, lambda: manager.mark_delivered(job))


async def item_file(request: Request) -> Response:
    """``GET /api/jobs/{id}/items/{n}/file`` — one finished playlist item (Phase 7). Its folder
    is deleted once the last byte went out."""
    manager: JobManager = request.app.state.jobs
    try:
        job = _job(request)
        item = job.items.get(request.path_params["index"])
        if item is None:
            raise LdlpError("not_found")
        if item.state not in (ItemState.READY, ItemState.DELIVERED, ItemState.ERROR):
            raise LdlpError("not_ready")
        path = item.path
        if item.state is not ItemState.READY or item.claimed or path is None:
            raise LdlpError("expired")
        if not path.is_file():
            raise LdlpError("expired")
    except LdlpError as exc:
        return error_response(exc)
    return FileDelivery(
        path, item.filename or path.name, lambda: manager.mark_item_delivered(job, item.index)
    )


async def job_zip(request: Request) -> Response:
    """``GET /api/jobs/{id}/zip`` — a playlist job's items as one ZIP, streamed (Phase 7)."""
    manager: JobManager = request.app.state.jobs
    try:
        job = _job(request)
        if not job.is_playlist:
            raise LdlpError("not_found")
        if job.state.is_end:
            raise LdlpError("expired")
        if job.zip_open:
            raise LdlpError("zip_busy")
    except LdlpError as exc:
        return error_response(exc)
    return ZipDelivery(job, manager)


async def delete_job(request: Request) -> Response:
    """``DELETE /api/jobs/{id}`` — cancel a running job or discard a finished one."""
    manager: JobManager = request.app.state.jobs
    try:
        job = _job(request)
        await manager.cancel(job)
    except LdlpError as exc:
        return error_response(exc)
    return Response(status_code=204)
