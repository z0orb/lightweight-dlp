"""Probe service: extract info once, keep it, and answer with a compact summary (ADR-0002/0003).

- Extraction runs ``extract_info(download=False)`` on a thread pool of ``MAX_PROBES`` threads.
- The full sanitized info stays in an LRU (32 entries) + TTL cache on the server; Phase 2 writes it
  to the job folder so the download needs no second extraction.
- Concurrent probes of the same canonical URL share one extraction (in-flight dedupe).
"""

import asyncio
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from yt_dlp import YoutubeDL

from ldlp.config import Settings
from ldlp.urls import NormalizedUrl
from ldlp.ytdlp import formats
from ldlp.ytdlp.base import CollectingLogger, base_params
from ldlp.ytdlp.errors import LdlpError, from_exception

log = logging.getLogger("ldlp.probe")

CACHE_SIZE = 32
QUEUE_FACTOR = 4  # waiting extractions allowed per probe thread before answering 503 busy

Extractor = Callable[[str], tuple[dict[str, Any], list[str]]]


@dataclass(slots=True)
class ProbeEntry:
    probe_id: str
    key: str
    canonical_url: str
    info: dict[str, Any]
    warnings: list[str]
    expires: float
    summaries: dict[str | None, dict[str, Any]] = field(default_factory=dict)


class ProbeService:
    def __init__(
        self,
        settings: Settings,
        extractor: Extractor | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._extract = extractor or self._extract_with_ytdlp
        self._clock = clock
        self._ttl = settings.probe_ttl_min * 60
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, settings.max_probes), thread_name_prefix="probe"
        )
        self._max_pending = max(1, settings.max_probes) * QUEUE_FACTOR
        self._cache: OrderedDict[str, ProbeEntry] = OrderedDict()
        self._by_id: dict[str, str] = {}
        self._inflight: dict[str, asyncio.Task[ProbeEntry]] = {}

    # --- public API ----------------------------------------------------------------------------

    async def probe(self, url: NormalizedUrl, lang: str | None = None) -> dict[str, Any]:
        """Return the probe response body for a cleaned link (see ``02-api.md``)."""
        if url.is_playlist_only:
            raise LdlpError("playlist_unsupported")
        entry = await self._entry(url.canonical)
        summary = entry.summaries.get(lang)
        if summary is None:
            loop = asyncio.get_running_loop()
            summary = await loop.run_in_executor(self._pool, self._summarize, entry, url, lang)
        # The playlist hint belongs to the pasted link, not to the cached video.
        hint = {"id": url.playlist_id, "is_mix": url.is_mix} if url.playlist_id else None
        return summary | {"playlist_hint": hint}

    def get_info(self, probe_id: str) -> dict[str, Any] | None:
        """The cached full info dict for a probe, or ``None`` if it expired (used by Phase 2)."""
        key = self._by_id.get(probe_id)
        entry = self._cache.get(key) if key else None
        if entry is None or entry.expires <= self._clock():
            return None
        return entry.info

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    @property
    def settings(self) -> Settings:
        return self._settings

    def apply_settings(self, settings: Settings) -> None:
        """Use new settings (proxy, cookies) for the next extractions, and forget cached info:
        YouTube's stream links are bound to the IP that asked for them, and info extracted
        without cookies may lack formats that need them."""
        self._settings = settings
        self.clear()

    def clear(self) -> None:
        self._cache.clear()
        self._by_id.clear()

    # --- cache and in-flight dedupe ------------------------------------------------------------

    async def _entry(self, key: str) -> ProbeEntry:
        entry = self._cache.get(key)
        if entry is not None:
            if entry.expires > self._clock():
                self._cache.move_to_end(key)
                return entry
            self._drop(key)

        task = self._inflight.get(key)
        if task is None:
            if len(self._inflight) >= self._max_pending:
                raise LdlpError("busy")
            # A task of its own: a caller that goes away doesn't cancel the others' extraction.
            task = asyncio.create_task(self._fill(key))
            self._inflight[key] = task
        return await asyncio.shield(task)

    async def _fill(self, key: str) -> ProbeEntry:
        loop = asyncio.get_running_loop()
        try:
            info, warnings = await loop.run_in_executor(self._pool, self._extract, key)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise from_exception(exc) from exc
        finally:
            self._inflight.pop(key, None)
        return self._store(key, info, warnings)

    def _store(self, key: str, info: dict, warnings: list[str]) -> ProbeEntry:
        entry = ProbeEntry(
            probe_id="p_" + secrets.token_urlsafe(12),
            key=key,
            canonical_url=key,
            info=info,
            warnings=warnings,
            expires=self._clock() + self._ttl,
        )
        self._drop(key)
        self._cache[key] = entry
        self._by_id[entry.probe_id] = key
        while len(self._cache) > CACHE_SIZE:
            oldest = next(iter(self._cache))
            self._drop(oldest)
        return entry

    def _drop(self, key: str) -> None:
        entry = self._cache.pop(key, None)
        if entry is not None:
            self._by_id.pop(entry.probe_id, None)

    # --- work done on the probe threads --------------------------------------------------------

    def _extract_with_ytdlp(self, url: str) -> tuple[dict[str, Any], list[str]]:
        logger = CollectingLogger()
        params = base_params(self._settings, logger)
        # Phase 1 handles single videos only: a playlist result comes back flat (cheap) and is
        # rejected; Phase 7 lists playlists.
        params["extract_flat"] = "in_playlist"
        started = time.perf_counter()
        with YoutubeDL(params) as ydl:
            info = ydl.extract_info(url, download=False)
            info = ydl.sanitize_info(info)
        log.info("probe %s took %.2fs", url, time.perf_counter() - started)
        if info.get("_type") == "playlist":
            raise LdlpError("playlist_unsupported")
        return info, logger.warnings

    def _summarize(self, entry: ProbeEntry, url: NormalizedUrl, lang: str | None) -> dict[str, Any]:
        info = entry.info
        options = formats.build_options(info, lang)
        video_id = info.get("id")
        thumbnail = info.get("thumbnail")
        if url.is_youtube and video_id:
            thumbnail = f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg"
        summary = {
            "probe_id": entry.probe_id,
            "canonical_url": entry.canonical_url,
            "playlist_hint": None,  # filled in per request by probe()
            "kind": "video",
            "meta": {
                "id": video_id,
                "title": info.get("title"),
                "channel": info.get("channel") or info.get("uploader"),
                # for the "Artist - Title" file name the save dialog suggests (Phase 6)
                "artist": info.get("artist") or next(iter(info.get("artists") or []), None),
                "track": info.get("track"),
                "duration": info.get("duration"),
                "thumbnail": thumbnail,
            },
            **options,
            "warnings": entry.warnings,
        }
        entry.summaries[lang] = summary
        if lang is None and options["lang"] is not None:
            entry.summaries[options["lang"]] = summary
        return summary
