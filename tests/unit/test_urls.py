import pytest

from ldlp.urls import MAX_URL_LENGTH, InvalidUrl, normalize, site_name

W = "https://www.youtube.com/watch?v="
ID = "FUyIG3jXTwg"

# (input, canonical, playlist_id, is_mix)
CASES = [
    # The example from the spec: a Mix link.
    (f"https://www.youtube.com/watch?v={ID}&list=RD{ID}&index=3", W + ID, f"RD{ID}", True),
    # watch?v= variants
    (f"https://www.youtube.com/watch?v={ID}", W + ID, None, False),
    (f"http://www.youtube.com/watch?v={ID}", W + ID, None, False),
    (f"https://youtube.com/watch?v={ID}", W + ID, None, False),
    (f"https://m.youtube.com/watch?v={ID}&feature=share", W + ID, None, False),
    (f"https://music.youtube.com/watch?v={ID}&si=abcDEF123", W + ID, None, False),
    (f"https://WWW.YouTube.com/watch?v={ID}", W + ID, None, False),
    (f"https://www.youtube.com/watch?feature=youtu.be&v={ID}", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&t=42s", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}#t=1m2s", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&ab_channel=NilsBrownMusic", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&pp=ygUFaGVsbG8%3D", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&utm_source=x&utm_medium=y", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&app=desktop", W + ID, None, False),
    (f"https://www.youtube.com/watch?v={ID}&start=30", W + ID, None, False),
    # Regular playlist hint (not a mix)
    (f"https://www.youtube.com/watch?v={ID}&list=PLabc_-123", W + ID, "PLabc_-123", False),
    (f"https://music.youtube.com/watch?v={ID}&list=RDAMVM{ID}", W + ID, f"RDAMVM{ID}", True),
    # youtu.be
    (f"https://youtu.be/{ID}", W + ID, None, False),
    (f"https://youtu.be/{ID}?si=Ab12Cd34", W + ID, None, False),
    (f"https://youtu.be/{ID}?t=30", W + ID, None, False),
    (f"https://youtu.be/{ID}?list=PLxyz12345", W + ID, "PLxyz12345", False),
    # Path forms
    (f"https://www.youtube.com/shorts/{ID}", W + ID, None, False),
    (f"https://youtube.com/shorts/{ID}?feature=share", W + ID, None, False),
    (f"https://www.youtube.com/live/{ID}?si=xyz", W + ID, None, False),
    (f"https://www.youtube.com/embed/{ID}?start=10", W + ID, None, False),
    (f"https://www.youtube-nocookie.com/embed/{ID}", W + ID, None, False),
    (f"https://www.youtube.com/v/{ID}", W + ID, None, False),
    (f"https://www.youtube.com/e/{ID}", W + ID, None, False),
    # Pasted without a scheme, or with surrounding whitespace
    (f"youtu.be/{ID}", W + ID, None, False),
    (f"www.youtube.com/watch?v={ID}", W + ID, None, False),
    (f"  https://youtu.be/{ID}\n", W + ID, None, False),
    # Pure playlists stay playlists
    (
        "https://www.youtube.com/playlist?list=PLabcdefGHIJ&si=abc",
        "https://www.youtube.com/playlist?list=PLabcdefGHIJ",
        "PLabcdefGHIJ",
        False,
    ),
    (
        "https://www.youtube.com/watch?list=PLabcdefGHIJ",
        "https://www.youtube.com/playlist?list=PLabcdefGHIJ",
        "PLabcdefGHIJ",
        False,
    ),
    # Other YouTube pages keep their path, minus tracking extras
    (
        "https://www.youtube.com/@NilsBrownMusic/videos?si=abc",
        "https://www.youtube.com/@NilsBrownMusic/videos",
        None,
        False,
    ),
    # Non-YouTube links pass through untouched (only trimmed)
    (
        " https://vimeo.com/76979871?share=copy ",
        "https://vimeo.com/76979871?share=copy",
        None,
        False,
    ),
    (
        "https://upload.wikimedia.org/wikipedia/commons/c/c8/Example.ogg",
        "https://upload.wikimedia.org/wikipedia/commons/c/c8/Example.ogg",
        None,
        False,
    ),
]


@pytest.mark.parametrize(("raw", "canonical", "playlist_id", "is_mix"), CASES)
def test_normalize(raw, canonical, playlist_id, is_mix):
    result = normalize(raw)
    assert result.canonical == canonical
    assert result.playlist_id == playlist_id
    assert result.is_mix is is_mix


def test_spec_example_details():
    result = normalize(f"https://www.youtube.com/watch?v={ID}&list=RD{ID}&index=3")
    assert result.site == "youtube"
    assert result.video_id == ID
    assert result.removed_parts == ("list", "index")
    assert not result.is_playlist_only


def test_removed_parts_include_fragment():
    result = normalize(f"https://youtu.be/{ID}?si=x#t=5")
    assert result.removed_parts == ("si", "#t=5")


def test_playlist_only_link():
    result = normalize("https://www.youtube.com/playlist?list=PLabcdefGHIJ")
    assert result.is_playlist_only
    assert result.video_id is None


def test_non_youtube_site_name():
    result = normalize("https://www.example.com/a.mp3")
    assert result.site == "example.com"
    assert not result.is_youtube
    assert result.video_id is None


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not a link",
        "hello",
        "ftp://example.com/file.mp3",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "https://",
        "https://localhost",
        "https://example.com:99999/x",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=FUyIG3jXTwg<script>",
        "https://www.youtube.com/watch",
        "https://youtu.be/",
        "https://youtu.be/abc",
        "https://www.youtube.com/shorts/x",
        "https://example.com/" + "a" * MAX_URL_LENGTH,
        "https://example.com/a b",
    ],
)
def test_invalid_links(raw):
    with pytest.raises(InvalidUrl):
        normalize(raw)


def test_non_string_input_is_invalid():
    with pytest.raises(InvalidUrl):
        normalize(None)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("url", "name"),
    [
        ("https://www.youtube.com/watch?v=FUyIG3jXTwg", "YouTube"),
        ("https://youtu.be/FUyIG3jXTwg", "YouTube"),
        ("https://music.youtube.com/watch?v=FUyIG3jXTwg", "YouTube"),
        ("https://www.example.org/a.mp3", "example.org"),
        ("http://127.0.0.1:8080/tone.wav", "127.0.0.1"),
        ("not a link", "the site"),
        (None, "the site"),
    ],
)
def test_site_name(url, name):
    assert site_name(url) == name
