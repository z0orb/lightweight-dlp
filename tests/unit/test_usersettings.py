"""``settings.json`` (``ldlp.usersettings``)."""

from ldlp.config import Settings
from ldlp.usersettings import SettingsFile, UserSettings, effective


def test_missing_file_gives_defaults(tmp_path):
    assert SettingsFile(tmp_path / "settings.json").load() == UserSettings()


def test_round_trip_keeps_unknown_keys(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"proxy": "http://p:1", "channel": "nightly", "future": 1}', "utf-8")
    store = SettingsFile(path)
    loaded = store.load()
    assert (loaded.proxy, loaded.channel, loaded.extra) == ("http://p:1", "nightly", {"future": 1})
    store.save(loaded)
    again = store.load()
    assert again == loaded
    assert not path.with_name("settings.json.tmp").exists()


def test_broken_or_odd_values_are_ignored(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json", "utf-8")
    assert SettingsFile(path).load() == UserSettings()
    path.write_text('{"proxy": 5, "channel": "beta", "cookies": [], "update_check": 3}', "utf-8")
    assert SettingsFile(path).load() == UserSettings()
    path.write_text("[1, 2]", "utf-8")
    assert SettingsFile(path).load() == UserSettings()


def test_environment_proxy_wins():
    user = UserSettings(proxy="http://user:1")
    assert effective(Settings(), user).proxy == "http://user:1"
    assert effective(Settings(proxy="http://env:2"), user).proxy == "http://env:2"
    assert effective(Settings(), UserSettings()).proxy is None
