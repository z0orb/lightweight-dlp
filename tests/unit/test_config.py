from pathlib import Path

import pytest

from ldlp.config import Settings, parse_bool, parse_size


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", 0),
        ("1048576", 1048576),
        ("512K", 512 * 1024),
        ("512M", 512 * 1024**2),
        ("4G", 4 * 1024**3),
        ("4g", 4 * 1024**3),
        ("1.5G", int(1.5 * 1024**3)),
        ("4GB", 4 * 1024**3),
        ("4GiB", 4 * 1024**3),
        (" 2T ", 2 * 1024**4),
    ],
)
def test_parse_size(text, expected):
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["", "G", "abc", "-1G", "4X"])
def test_parse_size_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_size(text)


@pytest.mark.parametrize(("text", "expected"), [("true", True), ("ON", True), ("0", False)])
def test_parse_bool(text, expected):
    assert parse_bool(text) is expected


def test_parse_bool_rejects_garbage():
    with pytest.raises(ValueError):
        parse_bool("maybe")


def test_defaults_without_environment():
    settings = Settings.from_env({})
    assert settings == Settings()
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.max_concurrent_jobs == 1
    assert settings.ssrf_guard is True


def test_environment_overrides_defaults():
    settings = Settings.from_env(
        {
            "LDLP_DATA_DIR": "/data",
            "LDLP_PORT": "9000",
            "LDLP_MAX_FILESIZE": "2G",
            "LDLP_SSRF_GUARD": "false",
            "LDLP_LOG_LEVEL": "DEBUG",
            "LDLP_PROXY": "socks5://proxy:1080",
            "LDLP_HOST": "",  # empty means "not set"
        }
    )
    assert settings.data_dir == Path("/data")
    assert settings.port == 9000
    assert settings.max_filesize == 2 * 1024**3
    assert settings.ssrf_guard is False
    assert settings.log_level == "debug"
    assert settings.proxy == "socks5://proxy:1080"
    assert settings.host == "127.0.0.1"


def test_invalid_value_names_the_variable():
    with pytest.raises(ValueError, match="LDLP_PORT"):
        Settings.from_env({"LDLP_PORT": "eighty"})


def test_secrets_are_hidden_from_repr():
    settings = Settings(password_hash="scrypt$secret-hash", secret_key="top-secret")
    text = repr(settings)
    assert "secret-hash" not in text
    assert "top-secret" not in text
