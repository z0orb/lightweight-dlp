"""Contract tests: option building against recorded yt-dlp info (ADR-0009)."""

import json
import re

import pytest

from conftest import YOUTUBE_FIXTURES, load_fixture
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.formats import CONTAINERS, MAX_PRIMARY, build_options

ID_PATTERN = re.compile(r"a:orig:[\w-]+|a:(mp3|m4a|opus|vorbis|flac|wav):[\w-]+|v:(\d+|best):\w+")


def formats_by_id(info: dict) -> dict[str, dict]:
    return {f["format_id"]: f for f in info["formats"]}


@pytest.mark.parametrize("name", YOUTUBE_FIXTURES)
def test_best_audio_matches_ytdlp_bestaudio(name):
    info = load_fixture(name)
    options = build_options(info)
    best = [row for row in options["audio"] if row["best"]]
    assert len(best) == 1
    assert best[0]["id"] == f"a:orig:{info['_ldlp']['bestaudio']}"
    assert best[0]["group"] == "primary"
    assert options["audio"][0] is best[0]  # listed first


@pytest.mark.parametrize("name", YOUTUBE_FIXTURES)
def test_every_option_has_size_and_correct_estimate_flag(name):
    info = load_fixture(name)
    by_id = formats_by_id(info)
    options = build_options(info)
    for row in options["audio"]:
        assert isinstance(row["size"], int)
        assert row["size"] > 0
        if row["id"].startswith("a:orig:"):
            fmt = by_id[row["id"].removeprefix("a:orig:")]
            assert row["size_estimated"] is (not fmt.get("filesize"))
        else:
            assert row["size_estimated"] is True
    for row in options["video"]:
        assert isinstance(row["size"], int)
        assert row["size"] > 0
        assert isinstance(row["size_estimated"], bool)
        for alt in row["alt"].values():
            assert alt is None or (alt["size"] > 0 and isinstance(alt["size_estimated"], bool))


def test_video_size_is_sum_of_selected_formats():
    info = load_fixture("youtube_music")
    by_id = formats_by_id(info)
    row = next(r for r in build_options(info)["video"] if r["id"] == "v:1080:mp4")
    # 1080p H.264 (137) + AAC (140), both with exact sizes.
    assert row["size"] == by_id["137"]["filesize"] + by_id["140"]["filesize"]
    assert row["size_estimated"] is False
    assert row["detail"] == "H.264 + AAC"


def test_converted_size_uses_target_bitrate():
    info = load_fixture("youtube_music")
    rows = {r["id"]: r for r in build_options(info)["audio"]}
    assert rows["a:mp3:320"]["size"] == 320 * 1000 // 8 * info["duration"]
    assert rows["a:mp3:v0"]["size"] == 245 * 1000 // 8 * info["duration"]
    assert rows["a:wav:-"]["size"] == 1411 * 1000 // 8 * info["duration"]


@pytest.mark.parametrize("name", YOUTUBE_FIXTURES)
def test_shape_groups_and_ids(name):
    options = build_options(load_fixture(name))
    for kind in ("audio", "video"):
        rows = options[kind]
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids))
        assert all(ID_PATTERN.fullmatch(i) for i in ids), ids
        primary = [r for r in rows if r["group"] == "primary"]
        assert 1 <= len(primary) <= MAX_PRIMARY
        # primary rows come before "more" rows
        groups = [r["group"] for r in rows]
        assert groups == sorted(groups, key=lambda g: g != "primary")
    assert not any("drc" in r["id"] for r in options["audio"])
    assert options["containers"] == list(CONTAINERS)
    video_best = [r for r in options["video"] if r["best"]]
    assert video_best == options["video"][:1]


def test_conversions_skip_codecs_already_offered_as_originals():
    ids = {r["id"] for r in build_options(load_fixture("youtube_music"))["audio"]}
    assert "a:m4a:-" not in ids  # AAC original exists
    assert "a:opus:-" not in ids  # Opus original exists
    assert {"a:orig:251", "a:orig:140", "a:mp3:320", "a:flac:-", "a:wav:-"} <= ids


def test_aac_original_is_primary():
    rows = {r["id"]: r for r in build_options(load_fixture("youtube_music"))["audio"]}
    assert rows["a:orig:140"]["group"] == "primary"
    assert rows["a:orig:139"]["group"] == "more"


def test_multilang_defaults_to_original_language():
    options = build_options(load_fixture("youtube_multilang"))
    assert options["lang"] == "en"
    assert len(options["languages"]) == 22
    assert options["languages"][0] == {"code": "en", "label": "English", "original": True}
    assert sum(lang["original"] for lang in options["languages"]) == 1
    # Only English streams are listed as originals.
    originals = [r["id"] for r in options["audio"] if r["id"].startswith("a:orig:")]
    assert originals and all(i.endswith("-21") for i in originals)


def test_multilang_other_language():
    options = build_options(load_fixture("youtube_multilang"), lang="de")
    assert options["lang"] == "de"
    best = [r for r in options["audio"] if r["best"]]
    assert [r["id"] for r in best] == ["a:orig:251-0"]  # German Opus


def test_multilang_unknown_language_falls_back():
    assert build_options(load_fixture("youtube_multilang"), lang="xx")["lang"] == "en"


def test_single_language_has_no_picker():
    options = build_options(load_fixture("youtube_music"))
    assert options["languages"] == []
    assert options["lang"] is None


def test_short_uses_short_side_for_labels():
    rows = build_options(load_fixture("youtube_short"))["video"]
    assert rows[0]["id"] == "v:1920:mp4"
    assert rows[0]["label"] == "1080p"


def test_webm_marked_unavailable_without_vp9():
    rows = {r["id"]: r for r in build_options(load_fixture("youtube_music"))["video"]}
    assert rows["v:1080:mp4"]["alt"]["webm"] is None
    assert rows["v:360:mp4"]["alt"]["webm"]["detail"] == "VP9 + Opus"


def test_upcoming_live_stream_is_not_started():
    with pytest.raises(LdlpError) as caught:
        build_options(load_fixture("youtube_upcoming"))
    assert caught.value.code == "not_started"


def test_no_formats_is_unavailable():
    info = load_fixture("youtube_music")
    info["formats"] = []
    with pytest.raises(LdlpError) as caught:
        build_options(info)
    assert caught.value.code == "unavailable"


def test_generic_direct_file():
    options = build_options(load_fixture("generic_direct"))
    best = [r for r in options["audio"] if r["best"]]
    assert [r["id"] for r in best] == ["a:orig:ogg"]
    assert best[0]["label"] == "Original file · OGG"
    # No duration and no file size: sizes are unknown, and flagged as estimates.
    assert all(r["size"] is None and r["size_estimated"] for r in options["audio"])
    assert options["video"] == []
    assert options["containers"] == []


def test_generic_direct_video_file():
    info = load_fixture("generic_direct")
    info["formats"][0].update(format_id="mp4", ext="mp4", filesize=1234)
    options = build_options(info)
    assert options["video"] == [
        {
            "id": "v:best:mp4",
            "label": "Original file",
            "detail": "MP4",
            "ext": "mp4",
            "size": 1234,
            "size_estimated": False,
            "best": True,
            "group": "primary",
        }
    ]
    assert options["containers"] == ["mp4"]


@pytest.mark.parametrize("name", YOUTUBE_FIXTURES)
def test_options_are_json_and_compact(name):
    text = json.dumps(build_options(load_fixture(name)), separators=(",", ":"))
    assert len(text.encode()) < 7 * 1024
