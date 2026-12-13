"""The proxy setting (``ldlp.ytdlp.proxy``) and its effect on yt-dlp's parameters."""

import pytest

from ldlp.config import Settings
from ldlp.ytdlp import proxy
from ldlp.ytdlp.base import POT_EXTRACTOR, CollectingLogger, base_params


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("socks5://127.0.0.1:1080", "socks5://127.0.0.1:1080"),
        ("  SOCKS5H://proxy.example:1080/ ", "socks5h://proxy.example:1080"),
        ("http://user:p%40ss@proxy.example:3128", "http://user:p%40ss@proxy.example:3128"),
        ("https://proxy.example", "https://proxy.example"),
        ("socks4://[::1]:1080", "socks4://[::1]:1080"),
        ("", None),
        (None, None),
    ],
)
def test_normalize_accepts(value, expected):
    assert proxy.normalize(value) == expected


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("ftp://proxy.example:21", "Start the proxy"),
        ("proxy.example:1080", "Start the proxy"),
        ("socks5://proxy.example:99999", "port"),
        ("socks5://:1080", "needs a host"),
        ("http://proxy.example/path", "only scheme://host:port"),
        ("http://proxy.example?x=1", "only scheme://host:port"),
        ("http://proxy example:80", "spaces"),
        (42, "must be text"),
    ],
)
def test_normalize_rejects(value, reason):
    with pytest.raises(proxy.ProxyError, match=reason):
        proxy.normalize(value)


def test_mask_hides_only_the_password():
    assert proxy.mask("socks5://user:secret@host:1080") == "socks5://user:•••@host:1080"
    assert proxy.mask("http://host:3128") == "http://host:3128"
    assert proxy.mask("http://user@host:3128") == "http://user@host:3128"
    assert proxy.mask(None) is None


def test_test_reports_a_refused_connection():
    result = proxy.test("socks5://127.0.0.1:9", timeout=5)
    assert result["ok"] is False
    assert result["message"]


def test_base_params_pot_provider(tmp_path):
    settings = Settings(data_dir=tmp_path, pot_provider_url="http://pot-provider:4416")
    params = base_params(settings, CollectingLogger())
    assert params["extractor_args"] == {POT_EXTRACTOR: {"base_url": ["http://pot-provider:4416"]}}


def test_base_params_without_pot_provider(tmp_path):
    assert "extractor_args" not in base_params(Settings(data_dir=tmp_path), CollectingLogger())
