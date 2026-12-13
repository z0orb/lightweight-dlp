"""Page and asset serving (ADR-0006), the frontend budget (NFR-P3) and contrast (NFR-U4)."""

import gzip
import re
import runpy
from pathlib import Path

import pytest

from conftest import local_client
from ldlp.app import create_app
from ldlp.config import Settings
from ldlp.web import pages

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


@pytest.fixture(scope="module")
def built() -> pages.Pages:
    return pages.build()


def client():
    return local_client(create_app(Settings()))


def test_index_refers_to_versioned_assets(built):
    html = built.index.body.decode()
    assert "/static/" not in html
    assert f'href="/assets/{built.version}/app.css"' in html
    assert f'src="/assets/{built.version}/js/main.js"' in html
    assert re.fullmatch(r"[0-9a-f]{12}", built.version)


def test_index_inlines_the_icon_sprite(built):
    html = built.index.body.decode()
    assert "<!-- icons -->" not in html
    for name in ["link", "music", "video", "download", "check", "x", "chevron", "gear", "star"]:
        assert f'<symbol id="i-{name}"' in html
    assert "icons.svg" not in built.assets


def test_every_module_import_resolves(built):
    for name, asset in built.assets.items():
        if not name.endswith(".js"):
            continue
        for target in re.findall(r"from '\./([\w.]+)'", asset.body.decode()):
            assert f"js/{target}" in built.assets, f"{name} imports a missing module {target}"


def test_markup_has_no_inline_script_style_or_handlers(built):
    """The Phase 8 CSP (script-src/style-src 'self') must not need any exception."""
    html = built.index.body.decode()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert "<style" not in html
    assert not re.search(r"\sstyle=", html)
    assert not re.search(r"\son[a-z]+=", html)
    for name, asset in built.assets.items():
        if name.endswith(".js"):
            text = asset.body.decode()
            assert "innerHTML" not in text, name
            assert "setAttribute('style'" not in text, name


def test_version_changes_with_the_content(tmp_path):
    static = tmp_path / "static"
    (static / "js").mkdir(parents=True)
    (static / "index.html").write_text('<link href="/static/a.css"><!-- icons -->')
    (static / "a.css").write_text("a{}")
    (static / "icons.svg").write_text('<?xml version="1.0"?>\n<svg><symbol id="i-x"/></svg>')
    first = pages.build(static)
    assert (
        first.index.body
        == f'<link href="/assets/{first.version}/a.css"><svg><symbol id="i-x"/></svg>'.encode()
    )
    (static / "a.css").write_text("b{}")
    assert pages.build(static).version != first.version


def test_a_missing_asset_reference_fails_the_build(tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text('<script src="/static/gone.js"></script>')
    with pytest.raises(ValueError, match=r"gone\.js"):
        pages.build(static)


def test_index_is_not_cached_and_compressed():
    with client() as c:
        response = c.get("/", headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["content-encoding"] == "gzip"
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert "Paste a link" in response.text


def test_assets_are_immutable(built):
    with client() as c:
        css = c.get(f"/assets/{built.version}/app.css")
        js = c.get(f"/assets/{built.version}/js/main.js", headers={"Accept-Encoding": "identity"})
    assert css.status_code == 200
    assert css.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert css.headers["content-type"] == "text/css; charset=utf-8"
    assert js.headers["content-type"] == "text/javascript; charset=utf-8"
    assert "content-encoding" not in js.headers
    assert js.content == built.assets["js/main.js"].body


@pytest.mark.parametrize(
    "path", ["/assets/000000000000/app.css", "/assets/{v}/nope.css", "/assets/{v}/../pages.py"]
)
def test_unknown_assets_are_not_found(built, path):
    with client() as c:
        response = c.get(path.format(v=built.version))
    assert response.status_code == 404


def test_gzip_bodies_match(built):
    for asset in built.first_load().values():
        assert gzip.decompress(asset.gzipped) == asset.body


def test_first_load_is_within_budget():
    budget = runpy.run_path(str(ROOT / "scripts" / "check_budget.py"))
    total = sum(packed for _, packed in budget["measure"]().values())
    assert total <= budget["BUDGET"] == 30 * 1024
