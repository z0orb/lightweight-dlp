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


# --- contrast (WCAG 2.1 AA) ----------------------------------------------------------------------


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", block))


def _themes() -> dict[str, dict[str, str]]:
    css = (pages.STATIC_DIR / "app.css").read_text(encoding="utf-8")
    dark = _tokens(css.split("@media (prefers-color-scheme: light)")[0])
    light = _tokens(css.split("@media (prefers-color-scheme: light)")[1].split("}\n}")[0])
    return {"dark": dark, "light": light}


def _luminance(hex_color: str) -> float:
    def channel(c: int) -> float:
        s = c / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# (foreground, background, minimum): text needs 4.5:1, graphics such as the done check 3:1.
PAIRS = [
    ("text", "bg", 4.5),
    ("text", "surface", 4.5),
    ("text", "surface-2", 4.5),
    ("muted", "bg", 4.5),
    ("muted", "surface", 4.5),
    ("muted", "surface-2", 4.5),
    ("accent", "surface", 4.5),  # Best badge, links
    ("accent", "surface-2", 4.5),  # Best badge on the selected row
    ("accent", "bg", 4.5),
    ("accent-ink", "accent", 4.5),  # primary button
    ("danger", "bg", 4.5),  # log errors
    ("danger", "surface", 3.0),  # error icon
    ("warning", "bg", 4.5),  # log warnings
    ("success", "surface", 3.0),  # done check circle
    ("bg", "success", 3.0),  # the check mark on it
]


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize(("fg", "bg", "minimum"), PAIRS)
def test_token_contrast(theme, fg, bg, minimum):
    tokens = _themes()[theme]
    ratio = contrast(tokens[fg], tokens[bg])
    assert ratio >= minimum, f"{theme}: --{fg} on --{bg} is {ratio:.2f}:1"


def test_the_settings_module_loads_lazily(built):
    assert "js/settings.js" in built.assets
    assert "js/settings.js" not in built.first_load()
    assert "settings.js" not in built.index.body.decode()


@pytest.mark.parametrize("module", ["js/settings.js", "js/options.js", "js/playlist.js"])
def test_dialogs_and_the_playlist_view_load_lazily(built, module):
    assert module in built.assets
    assert module not in built.first_load()
    assert module.removeprefix("js/") not in built.index.body.decode()
