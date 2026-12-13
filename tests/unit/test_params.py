"""Job spec → YoutubeDL params for every option-ID family: a:orig, a:<codec>, v:<h>:<c>, v:best."""

from pathlib import Path

import pytest

from conftest import load_fixture
from ldlp.ytdlp import guard, params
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
        ({"argv": "--exec x"}, "bad_request"),
        ({"surprise": True}, "invalid_option"),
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


# --- More options (Phase 6) --------------------------------------------------------------------


def test_more_options_from_json():
    options = JobOptions.from_json(
        {
            "trim": {"start": 0, "end": 90},
            "sponsorblock": ["sponsor", "music_offtopic", "sponsor"],
            "filename_tpl": "%(artist,uploader)s - %(title)s",
            "subtitles": {"langs": ["en", "de", "en"], "mode": "embed"},
            "split_chapters": False,
            "argv": ["-v"],
            "override_format": True,
        }
    )
    assert options == JobOptions(
        trim_start=None,  # 0 is the start anyway
        trim_end=90.0,
        sponsorblock=("music_offtopic", "sponsor"),
        filename_tpl="%(artist,uploader)s - %(title)s.%(ext)s",
        subs_langs=("en", "de"),
        subs_mode="embed",
        argv=("-v",),
        override_format=True,
    )
    assert JobOptions.from_json({"filename_tpl": params.OUTTMPL}).filename_tpl is None


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"trim": [1, 2]}, "bad_request"),
        ({"trim": {"start": "1:00"}}, "bad_request"),
        ({"trim": {"start": True}}, "bad_request"),
        ({"trim": {"start": float("nan")}}, "bad_request"),
        ({"trim": {"start": -1}}, "invalid_option"),
        ({"trim": {"start": 30, "end": 30}}, "invalid_option"),
        ({"trim": {"start": 1, "middle": 2}}, "bad_request"),
        ({"sponsorblock": "sponsor"}, "bad_request"),
        ({"sponsorblock": ["ads"]}, "invalid_option"),
        ({"filename_tpl": 5}, "bad_request"),
        ({"filename_tpl": "/etc/%(title)s"}, "invalid_option"),
        ({"filename_tpl": "sub/%(title)s"}, "invalid_option"),
        ({"filename_tpl": "../%(title)s"}, "invalid_option"),
        ({"subtitles": {"langs": ["en"], "mode": "burn"}}, "bad_request"),
        ({"subtitles": {"langs": [], "mode": "embed"}}, "invalid_option"),
        ({"subtitles": {"langs": ["all"], "mode": "file"}}, "invalid_option"),
        ({"subtitles": {"langs": ["en]"], "mode": "file"}}, "invalid_option"),
        ({"split_chapters": "yes"}, "bad_request"),
        ({"override_format": 1}, "bad_request"),
    ],
)
def test_more_options_reject_bad_values(raw, code):
    with pytest.raises(LdlpError) as caught:
        JobOptions.from_json(raw)
    assert caught.value.code == code


def test_trim_cuts_the_downloaded_file():
    plan = plan_for("a:orig:251", trim_start=30.0, trim_end=95.5)
    assert "download_ranges" not in plan.params  # a whole download, cut exactly afterwards
    modify = pp(plan, "ModifyChapters")
    assert modify["remove_ranges"] == [(0.0, 30.0), (95.5, float("inf"))]
    assert modify["remove_sponsor_segments"] == set()
    assert plan.labels["ModifyChapters"] == "Trimming"
    assert pp(plan_for("a:orig:251", trim_start=30.0), "ModifyChapters")["remove_ranges"] == [
        (0.0, 30.0)
    ]
    assert pp(plan_for("a:orig:251", trim_end=10.0), "ModifyChapters")["remove_ranges"] == [
        (10.0, float("inf"))
    ]
    assert "ModifyChapters" not in pp_keys(plan_for("a:orig:251"))


def test_trim_and_sponsorblock_share_one_cut():
    plan = plan_for("a:mp3:320", trim_end=60.0, sponsorblock=("sponsor",))
    assert pp_keys(plan).count("ModifyChapters") == 1
    modify = pp(plan, "ModifyChapters")
    assert modify["remove_ranges"] == [(60.0, float("inf"))]
    assert modify["remove_sponsor_segments"] == {"sponsor"}
    assert plan.labels["ModifyChapters"] == "Trimming and removing non-music parts"


def test_sponsorblock_adds_both_postprocessors_in_order():
    plan = plan_for("a:mp3:320", sponsorblock=("music_offtopic", "sponsor"))
    assert pp_keys(plan) == [
        "SponsorBlock",
        "FFmpegThumbnailsConvertor",
        "FFmpegExtractAudio",
        "ModifyChapters",
        "FFmpegMetadata",
        "EmbedThumbnail",
    ]
    assert pp(plan, "SponsorBlock")["categories"] == {"music_offtopic", "sponsor"}
    assert pp(plan, "SponsorBlock")["when"] == "after_filter"
    assert pp(plan, "ModifyChapters")["remove_sponsor_segments"] == {"music_offtopic", "sponsor"}
    assert plan.labels["ModifyChapters"] == "Removing non-music parts"


def test_subtitles_embedded_or_as_files():
    embed = plan_for("v:360:mp4", subs_langs=("en",), subs_mode="embed")
    assert embed.params["writesubtitles"] is True
    assert embed.params["writeautomaticsub"] is True
    assert embed.params["subtitleslangs"] == ["en"]
    assert "FFmpegEmbedSubtitle" in pp_keys(embed)
    assert embed.ext == "mp4"
    assert not embed.multi_file
    files = plan_for("v:360:mp4", subs_langs=("en", "de"), subs_mode="file")
    assert pp(files, "FFmpegSubtitlesConvertor") == {
        "key": "FFmpegSubtitlesConvertor",
        "format": "srt",
        "when": "before_dl",
    }
    assert files.multi_file
    assert files.ext == "zip"


def test_subtitles_are_refused_for_audio():
    with pytest.raises(LdlpError) as caught:
        params.check_options(
            parse_option("a:mp3:320"), JobOptions(subs_langs=("en",), subs_mode="file"), MUSIC
        )
    assert caught.value.code == "invalid_option"


def test_trim_start_past_the_end_is_refused():
    option = parse_option("a:mp3:320")
    params.check_options(option, JobOptions(trim_start=MUSIC["duration"] - 1), MUSIC)
    with pytest.raises(LdlpError):
        params.check_options(option, JobOptions(trim_start=MUSIC["duration"]), MUSIC)
    params.check_options(
        option, JobOptions(trim_start=10_000.0), None
    )  # unknown: the worker checks


def test_split_chapters():
    plan = plan_for("a:orig:251", split_chapters=True)
    assert pp_keys(plan)[-1] == "FFmpegSplitChapters"
    assert plan.params["outtmpl"]["chapter"] == params.CHAPTER_OUTTMPL
    assert plan.multi_file
    assert plan.drop_unsplit
    assert plan.ext == "zip"


def test_filename_template():
    tpl = "%(channel,uploader)s - %(title)s.%(ext)s"
    plan = plan_for("a:mp3:320", filename_tpl=tpl)
    assert plan.params["outtmpl"]["default"] == tpl
    assert plan.template == tpl
    name = params.suggested_name(MUSIC, "mp3", tpl)
    assert name == f"{MUSIC['channel']} - {MUSIC['title']}.mp3"


def test_postprocessor_order_matches_yt_dlp():
    plan = plan_for(
        "v:360:mkv",
        embed_meta=True,
        embed_thumb=True,
        sponsorblock=("sponsor",),
        subs_langs=("en",),
        subs_mode="embed",
        split_chapters=True,
    )
    keys = pp_keys(plan)
    assert keys == sorted(keys, key=params.PP_ORDER.index)


# --- the user's flags (guard + merge) ----------------------------------------------------------


def user_plan(option_id: str, argv: list[str], **options):
    user = guard.require(argv)
    option = parse_option(option_id)
    return build_plan(option, JobOptions(argv=tuple(argv), **options), JOB_DIR, MUSIC, user)


def test_user_flags_are_merged():
    plan = user_plan(
        "a:mp3:320", ["--embed-chapters", "-N", "4", "--parse-metadata", "title:%(artist)s"]
    )
    assert plan.params["concurrent_fragment_downloads"] == 4
    assert pp_keys(plan)[0] == "MetadataParser"
    assert pp(plan, "FFmpegExtractAudio")["preferredcodec"] == "mp3"


def test_page_format_wins_unless_override():
    argv = ["-f", "worstaudio", "-x", "--audio-format", "flac"]
    plan = user_plan("a:mp3:320", argv)
    assert plan.params["format"] == "bestaudio/best"
    assert pp(plan, "FFmpegExtractAudio")["preferredcodec"] == "mp3"
    assert plan.ext == "mp3"
    over = user_plan("a:mp3:320", argv, override_format=True)
    assert over.params["format"] == "worstaudio"
    assert pp(over, "FFmpegExtractAudio")["preferredcodec"] == "flac"
    assert [k for k in pp_keys(over) if k == "FFmpegExtractAudio"] == ["FFmpegExtractAudio"]
    assert over.ext == "flac"
    assert user_plan("a:orig:251", ["-f", "ba"], override_format=True).ext is None


def test_server_keys_are_never_taken_from_flags():
    checked = guard.check(["--quiet", "--no-progress"])
    checked.params.update({"paths": {"home": "/"}, "cookiefile": "/x", "noplaylist": False})
    plan = build_plan(parse_option("a:mp3:320"), JobOptions(), JOB_DIR, MUSIC, checked)
    assert plan.params["paths"] == {"home": str(JOB_DIR), "temp": str(JOB_DIR)}
    for key in ("cookiefile", "noplaylist", "quiet", "noprogress"):
        assert key not in plan.params


def test_user_output_template_names_the_file():
    plan = user_plan("a:mp3:320", ["-o", "%(id)s.%(ext)s"])
    assert plan.params["outtmpl"]["default"] == "%(id)s.%(ext)s"
    assert plan.template == "%(id)s.%(ext)s"


def test_user_flags_that_keep_files_make_a_zip():
    plan = user_plan("a:mp3:320", ["--write-info-json"])
    assert plan.multi_file
    assert plan.ext == "zip"
    assert not plan.drop_unsplit


def test_page_cut_and_flag_cut_combine():
    plan = user_plan(
        "a:mp3:320",
        ["--sponsorblock-remove", "intro", "--remove-chapters", "Ad", "--force-keyframes-at-cuts"],
        trim_end=60.0,
        sponsorblock=("sponsor",),
    )
    assert pp_keys(plan).count("ModifyChapters") == 1
    assert pp_keys(plan).count("SponsorBlock") == 1
    cut = pp(plan, "ModifyChapters")
    assert cut["remove_sponsor_segments"] == {"sponsor", "intro"}
    assert [p.pattern for p in cut["remove_chapters_patterns"]] == ["Ad"]
    assert cut["remove_ranges"] == [(60.0, float("inf"))]
    assert cut["force_keyframes"] is True
    assert pp(plan, "SponsorBlock")["categories"] == {"sponsor", "intro"}


def test_download_sections_replace_the_trim():
    plan = user_plan("a:mp3:320", ["--download-sections", "*0:10-0:20"], trim_start=5.0)
    assert pp(plan, "ModifyChapters")["remove_ranges"] == []
    assert plan.params["download_ranges"].ranges == [[10, 20]]
