"""Job spec → YoutubeDL params for every option-ID family: a:orig, a:<codec>, v:<h>:<c>, v:best."""

from pathlib import Path

import pytest

from conftest import load_fixture
from ldlp.ytdlp import params
from ldlp.ytdlp.errors import LdlpError
from ldlp.ytdlp.formats import VIDEO_FORMAT, VIDEO_FORMAT_WEBM
from ldlp.ytdlp.params import JobOptions, build_plan, check_option, final_ext, parse_option

JOB_DIR = Path("data") / "jobs" / "j_test"
MUSIC = load_fixture("youtube_music")
DIRECT = load_fixture("generic_direct")


def plan_for(option_id: str, info=MUSIC, **options):
    option = parse_option(option_id)
    check_option(option, info)
    return build_plan(option, JobOptions(**options), JOB_DIR, info)


def pp_keys(plan) -> list[str]:
    return [pp["key"] for pp in plan.params["postprocessors"]]


def pp(plan, key: str) -> dict:
    return next(p for p in plan.params["postprocessors"] if p["key"] == key)


# --- parsing -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("option_id", "family", "fields"),
    [
        ("a:orig:251", "orig", {"format_id": "251"}),
        ("a:orig:251-drc", "orig", {"format_id": "251-drc"}),
        ("a:orig:hls-128.0", "orig", {"format_id": "hls-128.0"}),
        ("a:mp3:320", "convert", {}),
        ("a:mp3:v0", "convert", {}),
        ("a:flac:-", "convert", {}),
        ("v:1080:mp4", "video", {"height": 1080, "container": "mp4"}),
        ("v:2160:webm", "video", {"height": 2160, "container": "webm"}),
        ("v:144:mkv", "video", {"height": 144, "container": "mkv"}),
        ("v:best:ogg", "file", {"container": "ogg"}),
    ],
)
def test_parse_valid_options(option_id, family, fields):
    option = parse_option(option_id)
    assert option.id == option_id
    assert option.family == family
    for name, value in fields.items():
        assert getattr(option, name) == value


@pytest.mark.parametrize(
    "option_id",
    [
        None,
        42,
        "",
        "a:mp3",
        "a:mp3:320:x",
        "a:mp3:999",  # not in the conversion table
        "a:aac:-",
        "a:orig:",
        "a:orig:251+140",  # format-spec syntax must not get through
        "a:orig:bestaudio/best",
        "a:orig:251[abr>0]",
        "v:1080:avi",
        "v:0:mp4",
        "v:99999:mp4",
        "v:-1:mp4",
        "v:\uff11\uff10\uff18\uff10:mp4",  # full-width digits
        "v:best:",
        "v:best:MP4",
        "v:best:../x",
        "x:mp3:320",
        "a:orig:" + "1" * 65,
    ],
)
def test_parse_rejects_anything_else(option_id):
    with pytest.raises(LdlpError) as caught:
        parse_option(option_id)
    assert caught.value.code == "invalid_option"


@pytest.mark.parametrize(
    ("option_id", "info"),
    [
        ("a:orig:999", MUSIC),  # no such format
        ("a:orig:269", MUSIC),  # video only, no audio
        ("a:orig:sb0", MUSIC),  # storyboard
        ("v:2160:mp4", MUSIC),  # no such height
        ("v:best:mp4", DIRECT),  # the direct file is OGG
        ("v:1080:mp4", DIRECT),
        ("a:mp3:320", {"formats": []}),
    ],
)
def test_check_rejects_options_the_video_lacks(option_id, info):
    with pytest.raises(LdlpError) as caught:
        check_option(parse_option(option_id), info)
    assert caught.value.code == "invalid_option"


# --- output location (always forced into the job folder) ---------------------------------------


@pytest.mark.parametrize("option_id", ["a:orig:251", "a:mp3:320", "v:720:mkv"])
def test_output_is_forced_into_the_job_folder(option_id):
    plan = plan_for(option_id)
    assert plan.params["paths"] == {"home": str(JOB_DIR), "temp": str(JOB_DIR)}
    assert plan.params["outtmpl"] == {"default": params.OUTTMPL}
    assert plan.params["overwrites"] is True
    assert plan.params["updatetime"] is False


# --- a:orig ------------------------------------------------------------------------------------


def test_original_stream_is_remuxed_not_converted():
    plan = plan_for("a:orig:251")
    assert plan.params["format"] == "251"
    assert pp(plan, "FFmpegExtractAudio") == {"key": "FFmpegExtractAudio", "preferredcodec": "best"}
    assert plan.ext == "opus"
    assert plan.labels["ExtractAudio"] == "Extracting the audio"


@pytest.mark.parametrize(
    ("format_id", "ext"),
    [("251", "opus"), ("140", "m4a"), ("139", "m4a"), ("18", "m4a")],
)
def test_original_stream_extension(format_id, ext):
    assert final_ext(parse_option(f"a:orig:{format_id}"), MUSIC) == ext


def test_original_direct_file_keeps_its_extension():
    plan = plan_for("a:orig:ogg", DIRECT)
    assert plan.ext == "ogg"
    assert plan.params["format"] == "ogg"


def test_audio_embeds_cover_art_and_tags_by_default():
    plan = plan_for("a:orig:251")
    assert pp_keys(plan) == [
        "FFmpegThumbnailsConvertor",
        "FFmpegExtractAudio",
        "FFmpegMetadata",
        "EmbedThumbnail",
    ]
    assert plan.params["writethumbnail"] is True
    assert pp(plan, "FFmpegThumbnailsConvertor") == {
        "key": "FFmpegThumbnailsConvertor",
        "format": "jpg",
        "when": "before_dl",
    }
    assert pp(plan, "FFmpegMetadata")["add_metadata"] is True
    assert pp(plan, "EmbedThumbnail")["already_have_thumbnail"] is False
    assert plan.labels["Metadata"] == plan.labels["EmbedThumbnail"] == "Adding cover art & tags"


def test_audio_embedding_can_be_turned_off():
    plan = plan_for("a:orig:251", embed_meta=False, embed_thumb=False)
    assert pp_keys(plan) == ["FFmpegExtractAudio"]
    assert "writethumbnail" not in plan.params
    plan = plan_for("a:orig:251", embed_thumb=False)
    assert pp_keys(plan) == ["FFmpegExtractAudio", "FFmpegMetadata"]
    assert plan.labels["Metadata"] == "Adding tags"


# --- a:<codec>:<quality> -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("option_id", "codec", "quality", "ext", "label"),
    [
        ("a:mp3:320", "mp3", "320", "mp3", "Converting to MP3"),
        ("a:mp3:192", "mp3", "192", "mp3", "Converting to MP3"),
        ("a:mp3:128", "mp3", "128", "mp3", "Converting to MP3"),
        ("a:mp3:v0", "mp3", "0", "mp3", "Converting to MP3"),  # ≤ 10 means VBR quality: V0
        ("a:m4a:-", "m4a", "160", "m4a", "Converting to M4A"),
        ("a:opus:-", "opus", "128", "opus", "Converting to Opus"),
        ("a:vorbis:-", "vorbis", "160", "ogg", "Converting to Vorbis"),
        ("a:flac:-", "flac", None, "flac", "Converting to FLAC"),
        ("a:wav:-", "wav", None, "wav", "Converting to WAV"),
    ],
)
def test_conversions(option_id, codec, quality, ext, label):
    plan = plan_for(option_id)
    assert plan.params["format"] == "bestaudio/best"
    assert pp(plan, "FFmpegExtractAudio") == {
        "key": "FFmpegExtractAudio",
        "preferredcodec": codec,
        "preferredquality": quality,
    }
    assert plan.ext == ext
    assert plan.labels["ExtractAudio"] == label


def test_conversion_bitrates_match_the_size_estimates():
    for conv in params.CONVERSIONS:
        plan = plan_for(conv.id)
        quality = pp(plan, "FFmpegExtractAudio")["preferredquality"]
        if conv.codec in ("flac", "wav") or conv.quality == "v0":
            continue
        assert float(quality) == conv.kbps, conv.id


def test_wav_gets_tags_but_no_cover_art():
    plan = plan_for("a:wav:-")
    assert pp_keys(plan) == ["FFmpegExtractAudio", "FFmpegMetadata"]
    assert "writethumbnail" not in plan.params


def test_conversion_prefers_the_chosen_language():
    plan = plan_for("a:mp3:320", lang="de")
    assert plan.params["format"] == "bestaudio[language=de]/bestaudio/best"


# --- v:<height>:<container> --------------------------------------------------------------------


def test_mp4_video():
    plan = plan_for("v:1080:mp4")
    assert plan.params["format"] == VIDEO_FORMAT.format(h=1080)
    assert plan.params["format_sort"] == ["res", "fps", "vcodec:h264", "acodec:m4a"]
    assert plan.params["merge_output_format"] == "mp4"
    assert plan.labels == {"Merger": "Merging video and audio"}
    assert pp_keys(plan) == []  # no embedding for video unless asked
    assert plan.ext == "mp4"


def test_mkv_video_uses_the_default_order():
    plan = plan_for("v:720:mkv")
    assert plan.params["format"] == VIDEO_FORMAT.format(h=720)
    assert "format_sort" not in plan.params
    assert plan.params["merge_output_format"] == "mkv"


def test_webm_video_requires_webm_codecs():
    plan = plan_for("v:360:webm")
    assert plan.params["format"] == VIDEO_FORMAT_WEBM.format(h=360)
    assert plan.params["format_sort"] == ["res", "fps", "vcodec:vp9", "acodec:opus"]
    assert plan.params["merge_output_format"] == "webm"


def test_video_language_falls_back_to_the_default_track():
    plan = plan_for("v:1080:mp4", lang="es-US")
    spec = VIDEO_FORMAT.format(h=1080)
    assert plan.params["format"] == ("bv*[height<=1080]+ba[language=es-US]/b[height<=1080]/" + spec)
    webm = plan_for("v:360:webm", lang="es").params["format"]
    assert webm.startswith("bv*[height<=360][vcodec~='^(vp0?9|av0?1)']+ba[language=es][acodec~=")
    assert webm.endswith("/" + VIDEO_FORMAT_WEBM.format(h=360))


def test_video_embedding_on_request():
    plan = plan_for("v:1080:mkv", embed_meta=True, embed_thumb=True)
    assert pp_keys(plan) == ["FFmpegThumbnailsConvertor", "FFmpegMetadata", "EmbedThumbnail"]
    # WebM can't carry cover art: the thumbnail is skipped instead of failing the job.
    plan = plan_for("v:360:webm", embed_meta=True, embed_thumb=True)
    assert pp_keys(plan) == ["FFmpegMetadata"]


# --- v:best:<ext> ------------------------------------------------------------------------------


def test_direct_file_is_kept_as_it_is():
    plan = plan_for("v:best:ogg", DIRECT)
    assert plan.params["format"] == "best"
    assert pp_keys(plan) == []
    assert "merge_output_format" not in plan.params


# --- options and names -------------------------------------------------------------------------


def test_job_options_from_json():
    assert JobOptions.from_json(None) == JobOptions()
    assert JobOptions.from_json({"embed_meta": False, "lang": "pt-BR"}) == JobOptions(
        embed_meta=False, lang="pt-BR"
    )


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ([], "bad_request"),
        ({"embed_meta": "yes"}, "bad_request"),
        ({"embed_thumb": 1}, "bad_request"),
        ({"lang": "de]/best"}, "bad_request"),
        ({"lang": 5}, "bad_request"),
        ({"argv": ["--exec", "x"]}, "invalid_option"),
    ],
)
def test_job_options_reject_bad_values(raw, code):
    with pytest.raises(LdlpError) as caught:
        JobOptions.from_json(raw)
    assert caught.value.code == code


def test_suggested_name_uses_the_output_template():
    assert params.suggested_name(MUSIC, "mp3") == "The Deadfire Shanties ~ Aim Spirente.mp3"
    assert params.suggested_name({"id": "abc"}, "opus") == "abc.opus"
    assert params.suggested_name(MUSIC, None) is None


def test_suggested_name_is_valid_on_windows():
    name = params.suggested_name({"id": "x", "title": 'A/B: "C" <d>? *e* | f\\g'}, "mp3")
    assert not set('<>:"/\\|?*') & set(name)
    assert name.endswith(".mp3")


def test_suggested_name_is_cut_to_120_bytes():
    name = params.suggested_name({"id": "x", "title": "é" * 200}, "mp3")
    assert len(name.removesuffix(".mp3").encode()) <= 120
