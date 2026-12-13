import asyncio
import json
import threading

import pytest
from yt_dlp.utils import DownloadError

from conftest import load_fixture
from ldlp.config import Settings
from ldlp.urls import normalize
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.probe import CACHE_SIZE, ProbeService

MUSIC = "https://www.youtube.com/watch?v=FUyIG3jXTwg"


class FakeExtractor:
    """Stands in for yt-dlp: returns a fixture for any URL and counts calls."""

    def __init__(self, fixture: str = "youtube_music", *, error: Exception | None = None):
        self.fixture = fixture
        self.error = error
        self.calls: list[str] = []
        self.gate: threading.Event | None = None

    def __call__(self, url: str):
        self.calls.append(url)
        if self.gate is not None:
            self.gate.wait(5)
        if self.error is not None:
            raise self.error
        info = load_fixture(self.fixture)
        info["webpage_url"] = url
        return info, ["a warning"]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make_service(extractor=None, clock=None, **settings) -> ProbeService:
    return ProbeService(
        Settings(**settings), extractor=extractor or FakeExtractor(), clock=clock or Clock()
    )


def run(coro):
    return asyncio.run(coro)


def test_probe_response_shape():
    service = make_service()
    body = run(service.probe(normalize(MUSIC + "&list=RDFUyIG3jXTwg&index=3")))
    assert body["probe_id"].startswith("p_")
    assert body["canonical_url"] == MUSIC
    assert body["playlist_hint"] == {"id": "RDFUyIG3jXTwg", "is_mix": True}
    assert body["kind"] == "video"
    assert body["meta"] == {
        "id": "FUyIG3jXTwg",
        "title": "The Deadfire Shanties ~ Aim Spirente",
        "channel": "Nils Brown Music",
        "duration": 119,
        "thumbnail": "https://i.ytimg.com/vi/FUyIG3jXTwg/mqdefault.jpg",
        "artist": None,
        "track": None,
    }
    assert body["warnings"] == ["a warning"]
    assert body["audio"][0]["best"] is True
    assert list(body) == [
        "probe_id",
        "canonical_url",
        "playlist_hint",
        "kind",
        "meta",
        "audio",
        "video",
        "containers",
        "languages",
        "lang",
        "warnings",
    ]


@pytest.mark.parametrize("fixture", ["youtube_music", "youtube_short", "youtube_multilang"])
def test_response_is_under_8_kb(fixture):
    service = make_service(FakeExtractor(fixture))
    body = run(service.probe(normalize(MUSIC)))
    assert len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()) < 8 * 1024


def test_cache_hit_reuses_extraction_and_probe_id():
    extractor = FakeExtractor()
    service = make_service(extractor)

    async def go():
        first = await service.probe(normalize(MUSIC))
        second = await service.probe(normalize("https://youtu.be/FUyIG3jXTwg?si=x"))
        return first, second

    first, second = run(go())
    assert extractor.calls == [MUSIC]
    assert second["probe_id"] == first["probe_id"]


def test_playlist_hint_is_per_request_on_cache_hit():
    service = make_service()

    async def go():
        with_hint = await service.probe(normalize(MUSIC + "&list=PLabc12345"))
        without = await service.probe(normalize(MUSIC))
        return with_hint, without

    with_hint, without = run(go())
    assert with_hint["playlist_hint"] == {"id": "PLabc12345", "is_mix": False}
    assert without["playlist_hint"] is None


def test_concurrent_probes_share_one_extraction():
    extractor = FakeExtractor()
    extractor.gate = threading.Event()
    service = make_service(extractor)

    async def go():
        tasks = [asyncio.create_task(service.probe(normalize(MUSIC))) for _ in range(3)]
        await asyncio.sleep(0.05)
        extractor.gate.set()
        return await asyncio.gather(*tasks)

    results = run(go())
    assert len(extractor.calls) == 1
    assert len({r["probe_id"] for r in results}) == 1


def test_cancelled_caller_does_not_cancel_shared_extraction():
    extractor = FakeExtractor()
    extractor.gate = threading.Event()
    service = make_service(extractor)

    async def go():
        first = asyncio.create_task(service.probe(normalize(MUSIC)))
        second = asyncio.create_task(service.probe(normalize(MUSIC)))
        await asyncio.sleep(0.05)
        first.cancel()
        extractor.gate.set()
        return await second

    assert run(go())["probe_id"].startswith("p_")
    assert len(extractor.calls) == 1


def test_ttl_expiry_extracts_again():
    extractor, clock = FakeExtractor(), Clock()
    service = make_service(extractor, clock, probe_ttl_min=15)

    async def go():
        first = await service.probe(normalize(MUSIC))
        clock.now += 15 * 60 - 1
        assert service.get_info(first["probe_id"]) is not None
        clock.now += 2
        assert service.get_info(first["probe_id"]) is None
        second = await service.probe(normalize(MUSIC))
        return first, second

    first, second = run(go())
    assert len(extractor.calls) == 2
    assert first["probe_id"] != second["probe_id"]


def test_get_info_keeps_full_info():
    service = make_service()
    body = run(service.probe(normalize(MUSIC)))
    info = service.get_info(body["probe_id"])
    assert info is not None
    assert len(info["formats"]) == 19
    assert service.get_info("p_unknown") is None


def test_lru_evicts_oldest():
    extractor = FakeExtractor()
    service = make_service(extractor)
    urls = [f"https://example.com/v{i}.mp4" for i in range(CACHE_SIZE + 1)]

    async def go():
        ids = [(await service.probe(normalize(u)))["probe_id"] for u in urls]
        await service.probe(normalize(urls[-1]))  # still cached
        return ids

    ids = run(go())
    assert len(extractor.calls) == CACHE_SIZE + 1
    assert service.get_info(ids[0]) is None
    assert service.get_info(ids[1]) is not None


def test_busy_when_too_many_extractions_wait():
    extractor = FakeExtractor()
    extractor.gate = threading.Event()
    service = make_service(extractor, max_probes=1)  # 4 waiting extractions allowed

    async def go():
        tasks = [
            asyncio.create_task(service.probe(normalize(f"https://example.com/{i}.mp4")))
            for i in range(4)
        ]
        await asyncio.sleep(0.05)
        with pytest.raises(LdlpError) as caught:
            await service.probe(normalize("https://example.com/extra.mp4"))
        extractor.gate.set()
        await asyncio.gather(*tasks)
        return caught.value

    assert run(go()).code == "busy"


def test_extraction_errors_are_mapped():
    extractor = FakeExtractor(error=DownloadError("ERROR: [youtube] x: Private video. Sign in"))
    service = make_service(extractor)
    with pytest.raises(LdlpError) as caught:
        run(service.probe(normalize(MUSIC)))
    assert caught.value.code == "private"
    assert "Private video" in caught.value.detail


def test_failed_extraction_is_not_cached():
    extractor = FakeExtractor(error=DownloadError("ERROR: timed out"))
    service = make_service(extractor)
    for _ in range(2):
        with pytest.raises(LdlpError):
            run(service.probe(normalize(MUSIC)))
    assert len(extractor.calls) == 2


def test_playlist_link_is_listed():
    extractor = FakeExtractor("youtube_playlist")
    service = make_service(extractor)
    body = run(service.probe(normalize("https://www.youtube.com/playlist?list=PLabc12345")))
    assert extractor.calls == ["https://www.youtube.com/playlist?list=PLabc12345"]
    assert body["kind"] == "playlist"
    assert body["playlist_hint"] is None
    playlist = body["playlist"]
    assert playlist["count"] == playlist["total"] == 100
    assert playlist["is_mix"] is False
    assert len(playlist["items"]) == len(playlist["durations"]) == 100
    assert playlist["items"][0] == {
        "index": 1,
        "id": "B402rKl4bUg",
        "title": "Olivia Rodrigo - the cure (Official Music Video)",
        "duration": 315,
    }
    assert body["meta"]["thumbnail"] == "https://i.ytimg.com/vi/B402rKl4bUg/mqdefault.jpg"
    assert body["meta"]["duration"] == sum(d for d in playlist["durations"] if d)
    assert [row["id"] for row in body["audio"]][:3] == ["a:best:orig", "a:mp3:320", "a:mp3:192"]
    assert body["video"][0]["id"] == "v:1080:mp4"


def test_video_link_asks_for_its_playlist():
    extractor = FakeExtractor("youtube_mix")
    service = make_service(extractor)
    link = normalize("https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg&index=3")
    body = run(service.probe(link, playlist=True))
    # a mix lives next to its seed video
    assert extractor.calls == ["https://www.youtube.com/watch?v=FUyIG3jXTwg&list=RDFUyIG3jXTwg"]
    assert body["kind"] == "playlist"
    assert body["playlist"]["is_mix"] is True
    assert body["playlist"]["count"] == 50


def test_playlist_needs_a_list():
    with pytest.raises(LdlpError) as caught:
        run(make_service().probe(normalize(MUSIC), playlist=True))
    assert caught.value.code == "bad_request"


def test_language_switch_reuses_cached_info():
    extractor = FakeExtractor("youtube_multilang")
    service = make_service(extractor)

    async def go():
        first = await service.probe(normalize(MUSIC))
        german = await service.probe(normalize(MUSIC), lang="de")
        english = await service.probe(normalize(MUSIC), lang="en")
        return first, german, english

    first, german, english = run(go())
    assert len(extractor.calls) == 1
    assert first["lang"] == "en"
    assert german["lang"] == "de"
    assert german["probe_id"] == first["probe_id"]
    assert english is not first  # copies: the per-request hint never leaks into the cache
    assert english["audio"] == first["audio"]


def test_upcoming_stream_error_surfaces():
    service = make_service(FakeExtractor("youtube_upcoming"))
    with pytest.raises(LdlpError) as caught:
        run(service.probe(normalize(MUSIC)))
    assert caught.value.code == "not_started"
