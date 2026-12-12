"""Live probe against YouTube (Phase 1 acceptance). Run manually: ``uv run pytest -m live``."""

import asyncio
import time
from pathlib import Path

import pytest

from ldlp.config import Settings
from ldlp.urls import normalize
from ldlp.ytdlp.probe import ProbeService

pytestmark = pytest.mark.live

URL = "https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3"


def test_live_probe_and_cache_hit(tmp_path: Path):
    service = ProbeService(Settings(data_dir=tmp_path))

    async def go():
        started = time.perf_counter()
        first = await service.probe(normalize(URL))
        cold = time.perf_counter() - started
        started = time.perf_counter()
        second = await service.probe(normalize(URL))
        warm = time.perf_counter() - started
        return first, second, cold, warm

    try:
        first, second, cold, warm = asyncio.run(go())
    finally:
        service.close()
    print(f"\ncold probe {cold:.2f}s, cached probe {warm * 1000:.1f}ms")
    assert first["canonical_url"] == "https://www.youtube.com/watch?v=FUyIG3jXTwg"
    assert first["playlist_hint"] == {"id": "RDFUyIG3jXTwg", "is_mix": True}
    assert sum(row["best"] for row in first["audio"]) == 1
    assert first["video"]
    assert second["probe_id"] == first["probe_id"]
    assert cold < 5.0
    assert warm < 0.05
