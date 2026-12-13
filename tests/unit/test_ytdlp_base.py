from pathlib import Path

from yt_dlp import YoutubeDL

from ldlp.config import Settings
from ldlp.ytdlp.base import CollectingLogger, base_params


def test_base_params_defaults(tmp_path: Path):
    params = base_params(Settings(data_dir=tmp_path), CollectingLogger())
    assert params["quiet"] is True
    assert params["noplaylist"] is True
    assert params["windowsfilenames"] is True
    assert params["cachedir"] == str(tmp_path / "cache")
    assert params["max_filesize"] == 4 * 1024**3
    assert params["js_runtimes"] == {"deno": {}}
    assert "proxy" not in params
    assert "cookiefile" not in params
    assert "outtmpl" not in params


def test_base_params_playlist_proxy_and_cookies(tmp_path: Path):
    cookies = tmp_path / "secrets" / "cookies.txt"
    cookies.parent.mkdir()
    cookies.write_text("# Netscape HTTP Cookie File\n")
    settings = Settings(data_dir=tmp_path, proxy="socks5://127.0.0.1:1080")
    params = base_params(settings, CollectingLogger(), playlist=True)
    assert params["noplaylist"] is False
    assert params["proxy"] == "socks5://127.0.0.1:1080"
    assert params["cookiefile"] == str(cookies)


def test_params_are_accepted_by_youtubedl(tmp_path: Path):
    logger = CollectingLogger()
    with YoutubeDL(base_params(Settings(data_dir=tmp_path), logger)) as ydl:
        assert ydl.params["js_runtimes"] == {"deno": {}}
        ydl.report_warning("something odd")
    assert logger.warnings == ["something odd"]


def test_logger_collects_and_dedupes():
    logger = CollectingLogger()
    logger.debug("[debug] internal detail")
    logger.debug("[youtube] abc: Downloading webpage")
    logger.warning("WARNING: one")
    logger.warning("one")
    for i in range(10):
        logger.warning(f"w{i}")
    logger.error("ERROR: boom")
    assert logger.warnings == ["one", "w0", "w1", "w2", "w3"]
    assert logger.errors == ["boom"]
    assert "[youtube] abc: Downloading webpage" in logger.lines
    assert not any(line.startswith("[debug]") for line in logger.lines)


def test_logger_trims_long_warnings():
    logger = CollectingLogger()
    logger.warning("x" * 1000)
    assert len(logger.warnings[0]) == 300


def test_player_cache_is_enabled():
    from yt_dlp.extractor.youtube.jsc._builtin.ejs import EJSBaseJCP

    from ldlp.ytdlp import base

    assert base.PLAYER_CACHE is True
    assert EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE is True


def test_prune_player_cache_keeps_the_newest(tmp_path):
    import os

    from ldlp.config import Settings
    from ldlp.ytdlp.base import prune_player_cache

    folder = tmp_path / "cache" / "challenge-solver"
    folder.mkdir(parents=True)
    for age, name in enumerate(["player,a.json", "player,b.json", "player,c.json", "lib.json"]):
        path = folder / name
        path.write_text("{}")
        os.utime(path, (1_000_000 - age * 100, 1_000_000 - age * 100))
    assert prune_player_cache(Settings(data_dir=tmp_path)) == 1
    assert sorted(p.name for p in folder.iterdir()) == [
        "lib.json",
        "player,a.json",
        "player,b.json",
    ]
    assert prune_player_cache(Settings(data_dir=tmp_path / "nothing")) == 0
