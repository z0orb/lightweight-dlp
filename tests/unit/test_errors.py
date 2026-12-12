import pytest
from yt_dlp.utils import (
    DownloadError,
    ExtractorError,
    GeoRestrictedError,
    UnsupportedError,
    UserNotLive,
)

from ldlp.ytdlp.errors import ERRORS, LdlpError, classify_message, from_exception

# Real-world yt-dlp error messages (as raised by DownloadError) and the code each must map to.
SAMPLES = [
    (
        "ERROR: Unsupported URL: https://example.com/not-a-video",
        "unsupported",
    ),
    (
        "ERROR: [generic] 'htps://x' is not a valid URL. Set --default-search \"ytsearch\" …",
        "unsupported",
    ),
    (
        "ERROR: [youtube] dQw4w9WgXcQ: Video unavailable",
        "unavailable",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Video unavailable. This video has been removed by the "
        "uploader",
        "unavailable",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Video unavailable. This video is no longer available "
        "because the YouTube account associated with this video has been terminated.",
        "unavailable",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Join this channel to get access to members-only content "
        "like this video, and other exclusive perks.",
        "unavailable",
    ),
    (
        "ERROR: [generic] Unable to download webpage: HTTP Error 404: Not Found",
        "unavailable",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Private video. Sign in if you've been granted access to "
        "this video. Use --cookies-from-browser or --cookies for the authentication.",
        "private",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Sign in to confirm your age. This video may be "
        "inappropriate for some users. Use --cookies-from-browser or --cookies for the "
        "authentication.",
        "age_restricted",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Sign in to confirm you\u2019re not a bot. Use "
        "--cookies-from-browser or --cookies for the authentication.",
        "bot_check",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Sign in to confirm you're not a bot. This helps protect "
        "our community.",
        "bot_check",
    ),
    (
        "ERROR: [youtube] abcdefghijk: This content isn't available, try again later. The "
        "current session has been rate-limited by YouTube for up to an hour.",
        "bot_check",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Unable to download API page: HTTP Error 429: Too Many "
        "Requests",
        "bot_check",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Video unavailable. YouTube is requiring a captcha "
        "challenge before playback",
        "bot_check",
    ),
    (
        "ERROR: [youtube] abcdefghijk: This live event will begin in 3 hours.",
        "not_started",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Premieres in 2 days",
        "not_started",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Premiere will begin shortly",
        "not_started",
    ),
    (
        "ERROR: [twitch:stream] somechannel: The channel is not currently live",
        "not_started",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Video unavailable. The uploader has not made this video "
        "available in your country",
        "geo_blocked",
    ),
    (
        "ERROR: [vimeo] 123: This video is not available from your location due to geo restriction",
        "geo_blocked",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Unable to download webpage: <urlopen error [Errno 11001] "
        "getaddrinfo failed> (caused by TransportError('<urlopen error [Errno 11001] getaddrinfo "
        "failed>'))",
        "network",
    ),
    (
        "ERROR: [youtube] abcdefghijk: Unable to download webpage: The read operation timed out",
        "network",
    ),
    (
        "ERROR: [generic] Unable to download webpage: HTTP Error 503: Service Unavailable",
        "network",
    ),
    (
        "ERROR: [download] File is larger than max-filesize (5000000000 bytes > 4294967296 bytes)."
        " Aborting.",
        "too_large",
    ),
    (
        "ERROR: unable to write data: [Errno 28] No space left on device",
        "disk_full",
    ),
    (
        "ERROR: Something nobody has seen before",
        "internal",
    ),
]


@pytest.mark.parametrize(("message", "code"), SAMPLES)
def test_classify_message(message, code):
    assert classify_message(message) == code


@pytest.mark.parametrize(("message", "code"), SAMPLES)
def test_download_error_maps_through_message(message, code):
    error = from_exception(DownloadError(message))
    assert error.code == code
    assert not error.detail.startswith("ERROR:")


def test_every_extraction_code_has_a_sample():
    extraction_codes = {
        "unsupported",
        "unavailable",
        "private",
        "age_restricted",
        "bot_check",
        "not_started",
        "geo_blocked",
        "network",
        "too_large",
        "disk_full",
        "internal",
    }
    assert extraction_codes <= {code for _, code in SAMPLES}


@pytest.mark.parametrize(
    ("cause", "code"),
    [
        (GeoRestrictedError("blocked somewhere"), "geo_blocked"),
        (UnsupportedError("https://example.com/x"), "unsupported"),
        (UserNotLive(video_id="someone"), "not_started"),
        (ExtractorError("Private video", expected=True), "private"),
    ],
)
def test_wrapped_exception_types(cause, code):
    error = DownloadError(f"ERROR: {cause}", exc_info=(type(cause), cause, None))
    assert from_exception(error).code == code


def test_os_error_disk_full():
    assert from_exception(OSError(28, "No space left on device")).code == "disk_full"


def test_ldlp_error_passes_through():
    original = LdlpError("busy")
    assert from_exception(original) is original


def test_error_body_shape():
    body = LdlpError("bot_check", "Sign in to confirm you're not a bot").to_dict()
    assert body == {
        "code": "bot_check",
        "message": ERRORS["bot_check"][1],
        "hint": ERRORS["bot_check"][2],
        "detail": "Sign in to confirm you're not a bot",
    }
    assert LdlpError("bot_check").status == 422


def test_message_override_and_no_detail():
    body = LdlpError("unsupported", message="Custom.", hint="Do this.").to_dict()
    assert body == {"code": "unsupported", "message": "Custom.", "hint": "Do this."}


def test_long_detail_is_trimmed():
    error = from_exception(DownloadError("ERROR: " + "x" * 2000))
    assert len(error.detail) == 500


def test_ansi_colour_codes_are_removed():
    error = from_exception(DownloadError("\x1b[0;31mERROR:\x1b[0m Video unavailable"))
    assert error.detail == "Video unavailable"
    assert error.code == "unavailable"
