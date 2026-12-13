"""The managed cookies file (``ldlp.ytdlp.cookies``)."""

import os
import stat

import pytest

from ldlp.config import Settings
from ldlp.ytdlp import cookies
from ldlp.ytdlp.base import CollectingLogger, base_params, cookie_file

HEADER = "# Netscape HTTP Cookie File\n"
LINE = ".youtube.com\tTRUE\t/\tTRUE\t1999999999\tPREF\tf1=50000000\n"


def test_parse_counts_cookies_and_spots_youtube():
    text, count, youtube = cookies.parse((HEADER + LINE + "\n# comment\n").encode())
    assert (count, youtube) == (1, True)
    assert text.startswith(HEADER)


def test_parse_accepts_httponly_lines_and_a_bom():
    raw = ("﻿" + HEADER + "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tx\n").encode()
    assert cookies.parse(raw)[1:] == (1, True)


def test_parse_adds_a_missing_header():
    text, count, _ = cookies.parse(LINE.encode())
    assert text == HEADER + LINE
    assert count == 1


def test_parse_other_sites_only():
    _, _, youtube = cookies.parse((HEADER + LINE.replace(".youtube.com", ".example.org")).encode())
    assert youtube is False


def test_parse_crlf():
    assert cookies.parse((HEADER + LINE).replace("\n", "\r\n").encode())[1] == 1


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (b"", "empty"),
        (b"   \n", "empty"),
        (b'[{"domain": ".youtube.com"}]', "JSON export"),
        (b"\xff\xfe\x00\x01", "isn't text"),
        (HEADER.encode(), "no cookies"),
        ((HEADER + ".youtube.com TRUE / TRUE 0 PREF x\n").encode(), "Line 2 isn't a cookie"),
        ((HEADER + LINE.replace("TRUE\t/", "MAYBE\t/")).encode(), "Line 2 isn't a valid"),
        ((HEADER + LINE.replace("1999999999", "soon")).encode(), "Line 2 isn't a valid"),
        ((HEADER + LINE.replace("\t/\t", "\tx\t")).encode(), "Line 2 isn't a valid"),
        (b"x" * (cookies.MAX_SIZE + 1), "larger than 1 MB"),
    ],
)
def test_parse_rejects(raw, reason):
    with pytest.raises(cookies.CookieFileError, match=reason):
        cookies.parse(raw)


def test_store_writes_a_private_file_and_base_params_use_it(tmp_path):
    settings = Settings(data_dir=tmp_path)
    summary = cookies.store(settings, (HEADER + LINE).encode(), clock=lambda: 1000.0)
    assert summary.to_json() == {"count": 1, "youtube": True, "uploaded_at": 1000.0}
    path = cookie_file(settings)
    assert path.read_text(encoding="utf-8") == HEADER + LINE
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert cookies.present(settings)
    assert base_params(settings, CollectingLogger())["cookiefile"] == str(path)
    assert not path.with_name("cookies.txt.new").exists()


def test_store_keeps_the_old_file_on_a_bad_upload(tmp_path):
    settings = Settings(data_dir=tmp_path)
    cookies.store(settings, (HEADER + LINE).encode())
    with pytest.raises(cookies.CookieFileError):
        cookies.store(settings, b"nonsense")
    assert cookie_file(settings).read_text(encoding="utf-8") == HEADER + LINE


def test_store_rejects_what_ytdlp_cannot_load(tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)

    def refuse(path):
        raise cookies.CookieFileError("yt-dlp can't read this file: nope")

    monkeypatch.setattr(cookies, "_load_with_ytdlp", refuse)
    with pytest.raises(cookies.CookieFileError, match="yt-dlp"):
        cookies.store(settings, (HEADER + LINE).encode())
    assert not cookies.present(settings)
    assert not cookie_file(settings).with_name("cookies.txt.new").exists()


def test_delete(tmp_path):
    settings = Settings(data_dir=tmp_path)
    assert cookies.delete(settings) is False
    cookies.store(settings, (HEADER + LINE).encode())
    assert cookies.delete(settings) is True
    assert not cookies.present(settings)
    assert "cookiefile" not in base_params(settings, CollectingLogger())
