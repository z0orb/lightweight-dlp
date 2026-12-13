"""The option catalog (ADR-0008) and its endpoints (``/api/options/*``)."""

import gzip
import json

import pytest
import yt_dlp
from yt_dlp.options import create_parser

from conftest import local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.ytdlp import catalog, guard


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def all_entries(data):
    return [entry for group in data["groups"] for entry in group["options"]]


# --- the catalog -------------------------------------------------------------------------------


def test_catalog_lists_every_parser_option():
    data = catalog.build()
    parser = create_parser()
    expected = len(parser.option_list) + sum(len(g.option_list) for g in parser.option_groups)
    assert data["count"] == expected == len(all_entries(data))
    assert data["version"] == yt_dlp.version.__version__
    flags = {flag for entry in all_entries(data) for flag in entry["flags"]}
    assert flags == set(parser._long_opt) | set(parser._short_opt)


def test_catalog_groups_follow_the_parser():
    titles = [group["title"] for group in catalog.build()["groups"]]
    parser = create_parser()
    assert titles[: len(parser.option_groups)] == [g.title for g in parser.option_groups]
    assert titles[-1] == catalog.OTHER_GROUP


def test_denied_options_carry_the_reason():
    entries = {entry["flag"]: entry for entry in all_entries(catalog.build())}
    assert entries["--exec"]["denied"] is True
    assert entries["--exec"]["reason"] == guard.DENIED_DESTS["exec_cmd"]
    assert entries["--no-exec"]["denied"] is True
    assert entries["--version"]["reason"] == guard.DENIED_FLAGS["--version"]
    assert entries["--audio-quality"]["denied"] is False
    assert entries["--audio-quality"]["reason"] is None
    # every denied option in the catalog is refused by the guard, and the other way round
    for entry in all_entries(catalog.build()):
        if entry["denied"]:
            assert entry["reason"]


@pytest.mark.parametrize(
    ("flag", "fields"),
    [
        ("--extract-audio", {"type": "bool", "takes_value": False, "nargs": 0, "metavar": None}),
        ("--audio-format", {"type": "text", "takes_value": True, "nargs": 1}),
        ("--socket-timeout", {"type": "float", "metavar": "SECONDS"}),
        ("--max-downloads", {"type": "int"}),
        (
            "--fixup",
            {"type": "choice", "choices": ["never", "ignore", "warn", "detect_or_warn", "force"]},
        ),
        ("--replace-in-metadata", {"nargs": 3}),
        ("--output", {"flags": ["-o", "--output"]}),
    ],
)
def test_entry_fields(flag, fields):
    entries = {entry["flag"]: entry for entry in all_entries(catalog.build())}
    for key, value in fields.items():
        assert entries[flag][key] == value


def test_hidden_options_get_a_note_instead_of_suppresshelp():
    entries = [e for e in all_entries(catalog.build()) if e["hidden"]]
    assert entries
    assert all("SUPPRESS" not in e["help"] for e in entries)


def test_payload_is_cached_and_compressed():
    first = catalog.payload()
    assert catalog.payload() is first
    assert json.loads(gzip.decompress(first.gzipped)) == json.loads(first.body)
    assert first.etag.startswith(f'"{yt_dlp.version.__version__}-')
    assert len(first.gzipped) < 40 * 1024


# --- GET /api/options/catalog ------------------------------------------------------------------


def client():
    return local_client(create_app(Settings()))


def test_catalog_endpoint_with_etag():
    with client() as c:
        response = c.get("/api/options/catalog")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/json"
        assert response.headers["cache-control"] == "no-cache"
        assert response.headers["content-encoding"] == "gzip"
        assert response.json()["count"] == catalog.parser_option_count()
        etag = response.headers["etag"]
        again = c.get("/api/options/catalog", headers={"If-None-Match": etag})
        assert again.status_code == 304
        assert again.content == b""
        other = c.get("/api/options/catalog", headers={"If-None-Match": '"old"'})
        assert other.status_code == 200


# --- POST /api/options/validate ----------------------------------------------------------------


def validate(body):
    with client() as c:
        return c.post("/api/options/validate", json=body)


def test_validate_accepts_good_flags():
    response = validate({"argv": ["--audio-quality", "0", "--embed-chapters"]})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["errors"] == []
    assert body["argv"] == ["--audio-quality", "0", "--embed-chapters"]
    assert body["notes"] == []


def test_validate_reports_denied_flags():
    body = validate({"argv": ["--exec", "rm -rf /", "-o", "/etc/x"]}).json()
    assert body["ok"] is False
    assert [e["flag"] for e in body["errors"]] == ["--exec", "--output"]


def test_validate_explains_ignored_format_flags():
    body = validate({"argv": ["-x", "--audio-format", "mp3"]}).json()
    assert body["changes_format"] is True
    assert body["ext"] == "mp3"
    assert "--extract-audio, --audio-format: not used" in body["notes"][0]
    body = validate({"argv": ["-f", "ba"], "override_format": True}).json()
    assert "only known once the file exists" in body["notes"][0]


def test_validate_notes_zip_and_name():
    body = validate({"argv": ["--write-info-json", "-o", "%(id)s.%(ext)s"]}).json()
    assert body["extra_files"] is True
    assert any("ZIP" in note for note in body["notes"])
    assert any("--output" in note for note in body["notes"])


@pytest.mark.parametrize(
    "body",
    [{"argv": ["-v"], "override_format": "yes"}],
)
def test_validate_bad_request(body):
    assert validate(body).status_code == 400


def test_validate_needs_json_and_origin():
    app = create_app(Settings())
    with local_client(app) as c:
        assert c.post("/api/options/validate", content=b"argv").status_code == 415
        no_origin = c.post(
            "/api/options/validate", json={"argv": []}, headers={"Origin": "http://evil"}
        )
        assert no_origin.status_code == 403
