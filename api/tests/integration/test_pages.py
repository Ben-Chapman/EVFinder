# Copyright (C) 2023 - 2026 Ben Chapman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Integration tests for static bundle delivery, head injection, sitemap and security headers."""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx2
import pytest
from pydantic import SecretStr

from evfinder.app import create_app
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel, Photo
from evfinder.clock import FixedClock
from evfinder.routes.pages import (
    build_csp_header,
    build_pages_router,
    map_csp_origins,
)
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import FAKE_RELAY_SETTINGS

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CATALOG_DIR = _REPO_ROOT / "catalog"

_SAMPLE_SHELL = """<!doctype html>
<html lang="en">
<head>
\t<meta charset="utf-8" />
\t<script src="/theme-init.js"></script>
\t<!--evf:head-->
</head>
<body>
\t<div style="display: contents">
\t\t<script>window.__BOOT__ = { base: "" };</script>
\t</div>
</body>
</html>
"""


class _NoopTransport:
    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        raise AssertionError(f"Unexpected upstream call: {request.url}")

    async def close(self) -> None:
        return None

    def is_ready(self) -> bool:
        return True


def _make_web_dir(tmp_path: Path) -> Path:
    web = tmp_path / "web_build"
    (web / "_app" / "immutable" / "entry").mkdir(parents=True)
    (web / "brand").mkdir(parents=True)
    (web / "200.html").write_text(_SAMPLE_SHELL, encoding="utf-8")
    (web / "index.html").write_text(_SAMPLE_SHELL, encoding="utf-8")
    (web / "_app" / "immutable" / "entry" / "start.abc123.js").write_text(
        "console.log('ok');", encoding="utf-8"
    )
    (web / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    (web / "theme-init.js").write_text("/* theme */", encoding="utf-8")
    (web / "brand" / "EVFinder-Logo.svg").write_text("<svg></svg>", encoding="utf-8")
    return web


def _make_settings(
    web_dir: Path,
    *,
    env: str = "test",
    edge_auth_enabled: bool = False,
    edge_auth_header: str | None = None,
    edge_auth_secret: str | None = None,
    map_style_url_light: str | None = None,
    map_style_url_dark: str | None = None,
) -> Settings:
    extra: dict[str, str] = {}
    if map_style_url_light is not None:
        extra["map_style_url_light"] = map_style_url_light
    if map_style_url_dark is not None:
        extra["map_style_url_dark"] = map_style_url_dark
    return Settings(
        env=env,  # type: ignore[arg-type]
        version="2.0.0-test",
        catalog_dir=_CATALOG_DIR,
        web_dir=web_dir,
        edge_auth_enabled=edge_auth_enabled,
        edge_auth_header=edge_auth_header,
        edge_auth_secret=SecretStr(edge_auth_secret) if edge_auth_secret else None,
        site_origin="https://theevfinder.com",
        analytics_host="https://plausible.io",
        **FAKE_RELAY_SETTINGS,  # type: ignore[arg-type]
        **extra,  # type: ignore[arg-type]
    )


async def _client(app) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=app)
    return httpx2.AsyncClient(transport=transport, base_url="https://theevfinder.com")


async def test_home_page_head_and_strict_csp(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        res = await client.get("/")
        assert res.status_code == 200
        assert "<title>The EV Finder | Find Your New Electric Vehicle</title>" in res.text
        assert '<meta property="og:site_name" content="The EV Finder" />' in res.text
        assert (
            '<meta property="og:title" content="The EV Finder | Find Your New Electric Vehicle" />'
            in res.text
        )
        assert '<link rel="canonical" href="https://theevfinder.com/" />' in res.text
        # The description should advertise an enabled make's current catalog model.
        make = next(make for make in load_catalog(_CATALOG_DIR).makes if make.enabled)
        model = next(model for model in make.models if model.lifecycle != "retired")
        description = next(
            line for line in res.text.splitlines() if '<meta name="description"' in line
        )
        assert html.escape(f"{make.name} {model.display_name}", quote=True) in description
        assert res.headers["cache-control"] == "public, max-age=0, s-maxage=3600"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "strict-transport-security" not in res.headers

        csp = res.headers["content-security-policy"]
        script_directive = next(p for p in csp.split("; ") if p.startswith("script-src "))
        connect_directive = next(p for p in csp.split("; ") if p.startswith("connect-src "))
        img_directive = next(p for p in csp.split("; ") if p.startswith("img-src "))
        assert "'unsafe-inline'" not in script_directive
        assert "'sha256-" in script_directive
        assert "https://plausible.io" in script_directive
        assert "https://plausible.io" in connect_directive
        assert "https://basemaps.cartocdn.com" in connect_directive
        assert "https://tiles.basemaps.cartocdn.com" in connect_directive
        for sub in ("a", "b", "c", "d"):
            assert f"https://{sub}.basemaps.cartocdn.com" in connect_directive
            assert f"https://{sub}.basemaps.cartocdn.com" in img_directive
        assert "https://basemaps.cartocdn.com" in img_directive
        assert "https://tiles.basemaps.cartocdn.com" in img_directive
        assert "blob:" in img_directive
        assert "https://s7d1.scene7.com" in img_directive
        assert "https://www.hyundaiusa.com" in img_directive
        assert "frame-ancestors 'none'" in csp

        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_map = cat_res.json().get("map")
        assert cat_map is not None
        assert cat_map["styleLight"].startswith("https://basemaps.cartocdn.com/")
        assert cat_map["styleDark"].startswith("https://basemaps.cartocdn.com/")

        head_res = await client.head("/")
        assert head_res.status_code == 200


async def test_csp_map_origins_from_config_and_unconfigured_adds_no_hosts(
    tmp_path: Path,
) -> None:
    # Unit checks for map_csp_origins & build_csp_header.
    assert map_csp_origins("", "  ", "/tiles/light.json", "invalid-url") == ()
    assert map_csp_origins("https://maps.example.org/style.json") == ("https://maps.example.org",)
    assert map_csp_origins(
        "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
        "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
    ) == (
        "https://basemaps.cartocdn.com",
        "https://tiles.basemaps.cartocdn.com",
        "https://a.basemaps.cartocdn.com",
        "https://b.basemaps.cartocdn.com",
        "https://c.basemaps.cartocdn.com",
        "https://d.basemaps.cartocdn.com",
    )
    csp_none = build_csp_header(analytics_host="https://plausible.io", image_hosts=())
    assert "cartocdn" not in csp_none
    assert "blob:" not in next(p for p in csp_none.split("; ") if p.startswith("img-src "))

    web_dir = _make_web_dir(tmp_path)

    # 1. Unconfigured map styles add ZERO hosts to connect-src/img-src and omit catalog.map.
    app_unconfigured = create_app(
        settings=_make_settings(web_dir, map_style_url_light="", map_style_url_dark=""),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app_unconfigured) as client:
        res = await client.get("/")
        csp = res.headers["content-security-policy"]
        connect = next(p for p in csp.split("; ") if p.startswith("connect-src "))
        img = next(p for p in csp.split("; ") if p.startswith("img-src "))
        assert connect == "connect-src 'self' https://plausible.io"
        assert "cartocdn" not in img
        assert "blob:" not in img
        cat = (await client.get("/api/v1/catalog")).json()
        assert "map" not in cat

    # 2. Custom non-Carto style URL adds strictly its origin and zero Carto hosts.
    app_custom = create_app(
        settings=_make_settings(
            web_dir,
            map_style_url_light="https://tiles.example.org/styles/light.json",
            map_style_url_dark="/tiles/dark.json",
        ),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app_custom) as client:
        res = await client.get("/")
        csp = res.headers["content-security-policy"]
        connect = next(p for p in csp.split("; ") if p.startswith("connect-src "))
        img = next(p for p in csp.split("; ") if p.startswith("img-src "))
        assert connect == "connect-src 'self' https://plausible.io https://tiles.example.org"
        assert "https://tiles.example.org" in img
        assert "blob:" in img
        assert "cartocdn" not in csp
        cat = (await client.get("/api/v1/catalog")).json()
        assert cat["map"] == {
            "styleLight": "https://tiles.example.org/styles/light.json",
            "styleDark": "/tiles/dark.json",
        }

    # 3. Defense-in-depth: map_csp_origins directly ignores malformed/injection inputs
    # and constructs origins strictly from validated scheme, host, and port.
    assert (
        map_csp_origins(
            "https://evil.example;sandbox/style.json",
            "https://evil.example,default-src/style.json",
            "\r\nhttps://evil.example/style.json\r\n",
            "https://user:pass@evil.example/style.json",
            "https://evil.example:abc/style.json",
            "/tiles/local.json",
            "",
        )
        == ()
    )
    assert map_csp_origins(
        "https://Tiles.Example.Org:8443/styles/light.json",
        "https://[::1]:8443/styles/dark.json",
    ) == ("https://tiles.example.org:8443", "https://[::1]:8443")


async def test_single_model_deep_link_and_preload_links(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        # Without query string: no preload header, exact SEO metadata.
        res_no_qs = await client.get("/inventory/hyundai/ioniq-5")
        assert res_no_qs.status_code == 200
        assert "<title>Hyundai IONIQ 5 Inventory | The EV Finder</title>" in res_no_qs.text
        assert '<meta property="og:site_name" content="The EV Finder" />' in res_no_qs.text
        assert (
            '<meta property="og:title" content="Hyundai IONIQ 5 Inventory | The EV Finder" />'
            in res_no_qs.text
        )
        assert (
            '<link rel="canonical" href="https://theevfinder.com/inventory/hyundai/ioniq-5" />'
            in res_no_qs.text
        )
        # og:image is the selected model's catalog showcase photo, not a pinned filename.
        ioniq5 = load_catalog(_CATALOG_DIR).model("hyundai", "ioniq-5")
        assert ioniq5 is not None and ioniq5.showcase
        showcase_file = quote(ioniq5.showcase[0].file, safe="-_.")
        assert (
            f'content="https://theevfinder.com/img/models/{showcase_file}-960.webp"'
            in res_no_qs.text
        )
        assert "link" not in res_no_qs.headers

        # With valid zip and radius: emits preload Link header.
        res_qs = await client.get("/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert res_qs.status_code == 200
        assert res_qs.headers.get_list("link") == [
            (
                "</api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25>; "
                "rel=preload; as=fetch; crossorigin"
            )
        ]

        # Legacy zipcode alias + leading zero + default radius 25.
        res_alias = await client.get("/inventory/hyundai/ioniq-5?zipcode=01010")
        assert res_alias.status_code == 200
        assert res_alias.headers.get_list("link") == [
            (
                "</api/v1/inventory/hyundai/ioniq-5?zip=01010&radius=25>; "
                "rel=preload; as=fetch; crossorigin"
            )
        ]

        # Invalid zip or radius: still 200, zero preload headers.
        res_bad_zip = await client.get("/inventory/hyundai/ioniq-5?zip=abc&radius=25")
        assert res_bad_zip.status_code == 200
        assert res_bad_zip.headers.get_list("link") == []

        res_bad_rad = await client.get("/inventory/hyundai/ioniq-5?zip=90210&radius=300")
        assert res_bad_rad.status_code == 200
        assert res_bad_rad.headers.get_list("link") == []


async def test_legacy_year_paths_and_normalization(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        # In-window legacy year returns 200 with yearless canonical.
        res_ok = await client.get("/inventory/2026/bmw/ix?zipcode=90210&radius=10")
        assert res_ok.status_code == 200
        assert "<title>BMW iX Inventory | The EV Finder</title>" in res_ok.text
        assert (
            '<link rel="canonical" href="https://theevfinder.com/inventory/bmw/ix" />'
            in res_ok.text
        )
        # BMW iX is enabled, so its valid legacy search can preload inventory.
        assert res_ok.headers.get_list("link") == [
            "</api/v1/inventory/bmw/ix?zip=90210&radius=10>; rel=preload; as=fetch; crossorigin"
        ]

        # Out-of-window legacy year returns 301 preserving query string.
        res_old = await client.get(
            "/inventory/2023/hyundai/ioniq-5?zipcode=90210&radius=25", follow_redirects=False
        )
        assert res_old.status_code == 301
        assert res_old.headers["location"] == "/inventory/hyundai/ioniq-5?zipcode=90210&radius=25"

        # Out-of-window legacy year with trailing slash and uppercase resolves in a SINGLE 301 hop.
        res_old_chain = await client.get("/inventory/2024/Hyundai/Ioniq-5/", follow_redirects=False)
        assert res_old_chain.status_code == 301
        assert res_old_chain.headers["location"] == "/inventory/hyundai/ioniq-5"

        res_old_chain_qs = await client.get(
            "/inventory/2024/Hyundai/Ioniq-5/?zipcode=90210&radius=25", follow_redirects=False
        )
        assert res_old_chain_qs.status_code == 301
        assert (
            res_old_chain_qs.headers["location"]
            == "/inventory/hyundai/ioniq-5?zipcode=90210&radius=25"
        )

        # Bare in-window legacy year (no query string) consolidates in a single 301 hop.
        for bare_year in ("/inventory/2026/hyundai/ioniq-5", "/inventory/2026/Hyundai/Ioniq-5/"):
            r_bare = await client.get(bare_year, follow_redirects=False)
            assert r_bare.status_code == 301
            assert r_bare.headers["location"] == "/inventory/hyundai/ioniq-5"

        # Case + trailing slash on in-window search -> single 301 to lowercase slash-less path.
        res_norm = await client.get(
            "/inventory/2026/Hyundai/Ioniq-5/?zipcode=90210&radius=25", follow_redirects=False
        )
        assert res_norm.status_code == 301
        assert (
            res_norm.headers["location"]
            == "/inventory/2026/hyundai/ioniq-5?zipcode=90210&radius=25"
        )

        # Invalid 4-segment year, unknown model, and mismatched make/model -> real HTTP 404 (no soft 404 redirect).
        for bad in (
            "/inventory/abcd/hyundai/ioniq-5",
            "/inventory/2026/chevrolet/bolt-lightning",
            "/inventory/2026/Chevrolet/Bolt-Lightning/",
            "/inventory/kia/ioniq-5",
            "/inventory/kia/ioniq-5/",
        ):
            r = await client.get(bad, follow_redirects=False)
            assert r.status_code == 404
            assert '<meta name="robots" content="noindex" />' in r.text

        # Legacy pre-path `m=` API codes: never collide with UI picker aliases.
        for legacy_qs, expected_loc in (
            ("/?y=2023&m=Ioniq%25205&z=90241&r=5", "/inventory/hyundai/ioniq-5?zip=90241&radius=5"),
            (
                "/?y=2026&m=Ioniq%25205&z=90241&r=5",
                "/inventory/hyundai/ioniq-5?zip=90241&radius=5&years=2026",
            ),
            ("/?y=2026&m=N&z=90210&r=25", "/inventory/kia/ev6?zip=90210&radius=25&years=2026"),
            ("/?m=P", "/inventory/kia/ev9"),
            ("/?m=V", "/inventory/kia/niro-ev"),
            ("/?m=q4", "/inventory/audi/q4-etron"),
            ("/?m=9", "/inventory/bmw/ix"),
            ("/?m=ioniq-5", "/inventory/hyundai/ioniq-5"),
            ("/?m=not-a-car", "/"),
        ):
            r_pre = await client.get(legacy_qs, follow_redirects=False)
            assert r_pre.status_code == 301
            assert r_pre.headers["location"] == expected_loc

        # Repeated slashes on valid models normalize in one hop; bad segment counts return 404.
        r_dbl = await client.get("/inventory//hyundai//ioniq-5", follow_redirects=False)
        assert r_dbl.status_code == 301
        assert r_dbl.headers["location"] == "/inventory/hyundai/ioniq-5"

        r_slash = await client.get("/inventory/hyundai/ioniq-5/", follow_redirects=False)
        assert r_slash.status_code == 301
        assert r_slash.headers["location"] == "/inventory/hyundai/ioniq-5"

        for bad_inv in (
            "/inventory",
            "/inventory/",
            "/inventory/hyundai",
            "/inventory/2026/hyundai/ioniq-5/extra",
        ):
            r_bad_inv = await client.get(bad_inv, follow_redirects=False)
            assert r_bad_inv.status_code == 404


async def test_multi_model_search_and_standalone_vin_link(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        # 2-model search -> noindex,follow, multi-model title, 2 preload headers.
        r2 = await client.get("/search?models=hyundai/ioniq-5,hyundai/ioniq-9&zip=90210&radius=25")
        assert r2.status_code == 200
        assert (
            "<title>Hyundai IONIQ 5 + Hyundai IONIQ 9 Inventory | The EV Finder</title>" in r2.text
        )
        assert '<meta name="robots" content="noindex,follow" />' in r2.text
        assert (
            '<link rel="canonical" href="https://theevfinder.com/search?models=hyundai/ioniq-5,hyundai/ioniq-9" />'
            in r2.text
        )
        assert len(r2.headers.get_list("link")) == 2

        # 3-model search -> "+ 1 More Inventory" title.
        r3 = await client.get(
            "/search?models=hyundai/ioniq-5,hyundai/ioniq-9,hyundai/kona-ev,hyundai/ioniq-5"
        )
        assert r3.status_code == 200
        assert (
            "<title>Hyundai IONIQ 5, Hyundai IONIQ 9 + 1 More Inventory | The EV Finder</title>"
            in r3.text
        )

        # Single-model /search canonicalizes to /inventory/{make}/{model}.
        r1 = await client.get("/search?models=hyundai/ioniq-5")
        assert r1.status_code == 200
        assert (
            '<link rel="canonical" href="https://theevfinder.com/inventory/hyundai/ioniq-5" />'
            in r1.text
        )

        # Standalone VIN link: generic home head, noindex, no preload, no leak.
        r_vin = await client.get("/search?vin=KM8KRDDF0SU123456&make=hyundai&ref=opaque-secret-ref")
        assert r_vin.status_code == 200
        assert "<title>The EV Finder | Find Your New Electric Vehicle</title>" in r_vin.text
        assert '<meta name="robots" content="noindex,follow" />' in r_vin.text
        assert '<link rel="canonical" href="https://theevfinder.com/" />' in r_vin.text
        assert r_vin.headers.get_list("link") == []
        assert "KM8KRDDF0SU123456" not in r_vin.text
        assert "opaque-secret-ref" not in r_vin.text

        # Malformed VIN or empty /search (including trailing slash / uppercase) -> single-hop 301 to /.
        for bad in (
            "/search?vin=BAD",
            "/search/?vin=BAD",
            "/search",
            "/Search/",
            "/search?models=unknown/model",
        ):
            rb = await client.get(bad, follow_redirects=False)
            assert rb.status_code == 301
            assert rb.headers["location"] == "/"

        # Valid /search with trailing slash or uppercase normalizes in one hop.
        r_search_norm = await client.get("/Search/?models=hyundai/ioniq-5", follow_redirects=False)
        assert r_search_norm.status_code == 301
        assert r_search_norm.headers["location"] == "/search?models=hyundai/ioniq-5"


async def test_retired_model_noindex_and_excluded_from_sitemap(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    catalog = Catalog(
        year_first=2025,
        year_last=2027,
        radius_buckets=(25, 50, 100, 250),
        max_radius=250,
        makes=(
            CatalogMake(
                slug="hyundai",
                name="Hyundai",
                brand_color="#002c5f",
                adapter="hyundai",
                enabled=True,
                notice=None,
                models=(
                    CatalogModel(
                        make_slug="hyundai",
                        slug="ioniq-5",
                        display_name="IONIQ 5",
                        body_style="SUV",
                        lifecycle="active",
                        commercial=False,
                        supported_years=(2026,),
                        showcase=(Photo(file="2023-ioniq5-2", focus="50% 50%"),),
                    ),
                    CatalogModel(
                        make_slug="hyundai",
                        slug="ioniq-old",
                        display_name="IONIQ Classic",
                        body_style="Sedan",
                        lifecycle="retired",
                        commercial=False,
                        supported_years=(),
                    ),
                    CatalogModel(
                        make_slug="hyundai",
                        slug="ioniq-paused",
                        display_name="IONIQ Paused",
                        body_style="Van",
                        lifecycle="winding-down",
                        commercial=True,
                        supported_years=(2025,),
                        enabled=False,
                    ),
                ),
            ),
            CatalogMake(
                slug="disabled-make",
                name="Disabled Make",
                brand_color="#111111",
                adapter="hyundai",
                enabled=False,
                notice=None,
                models=(
                    CatalogModel(
                        make_slug="disabled-make",
                        slug="model-x",
                        display_name="Model X",
                        body_style="SUV",
                        lifecycle="active",
                        commercial=False,
                        supported_years=(2026,),
                    ),
                ),
            ),
        ),
    )
    app = create_app(
        settings=_make_settings(web_dir),
        catalog=catalog,
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        for path in (
            "/inventory/hyundai/ioniq-old?zip=90210&radius=25",
            "/inventory/2023/hyundai/ioniq-old",
            "/inventory/hyundai/ioniq-paused",
            "/inventory/2025/hyundai/ioniq-paused?zip=90210&radius=25",
            "/inventory/disabled-make/model-x",
        ):
            r = await client.get(path)
            assert r.status_code == 200
            assert '<meta name="robots" content="noindex,follow" />' in r.text
            assert r.headers.get_list("link") == []

        sm = await client.get("/sitemap.xml")
        assert sm.status_code == 200
        assert "ioniq-5" in sm.text
        assert "ioniq-old" not in sm.text
        assert "ioniq-paused" not in sm.text
        assert "disabled-make" not in sm.text
        assert "<lastmod>" not in sm.text


async def test_sitemap_lists_every_active_model_and_all_return_200(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    cat = load_catalog(_CATALOG_DIR)
    app = create_app(
        settings=_make_settings(web_dir),
        catalog=cat,
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        res = await client.get("/sitemap.xml")
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-cache"
        assert "application/xml" in res.headers["content-type"]
        assert "<lastmod>" not in res.text

        root = ET.fromstring(res.text)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [el.text for el in root.findall("s:url/s:loc", ns) if el.text]

        expected_models = sum(
            1
            for mk in cat.makes
            if mk.enabled
            for md in mk.models
            if md.enabled and md.lifecycle != "retired"
        )
        assert len(locs) == 2 + expected_models
        assert locs[0] == "https://theevfinder.com/"
        assert locs[1] == "https://theevfinder.com/models"

        for loc in locs:
            path = loc.removeprefix("https://theevfinder.com")
            page = await client.get(path)
            assert page.status_code == 200
            assert "<title>" in page.text
            assert 'name="robots"' not in page.text


async def test_models_directory_route_prerender_redirects_and_404(tmp_path: Path) -> None:
    import base64
    import hashlib

    web_dir = _make_web_dir(tmp_path)
    models_script = "window.__MODELS__ = true;"
    (web_dir / "models.html").write_text(
        _SAMPLE_SHELL.replace('window.__BOOT__ = { base: "" };', models_script).replace(
            "<body>", "<body><h1>Supported electric vehicles</h1>"
        ),
        encoding="utf-8",
    )
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    digest = base64.b64encode(hashlib.sha256(models_script.encode()).digest()).decode()
    async with await _client(app) as client:
        res = await client.get("/models")
        assert res.status_code == 200
        assert "<title>Supported Electric Vehicles | The EV Finder</title>" in res.text
        assert '<link rel="canonical" href="https://theevfinder.com/models" />' in res.text
        assert "<h1>Supported electric vehicles</h1>" in res.text
        assert res.text.count("<title>") == 1
        assert f"'sha256-{digest}'" in res.headers["content-security-policy"]
        assert res.headers["cache-control"] == "public, max-age=0, s-maxage=3600"

        # Query string disables edge caching.
        res_qs = await client.get("/models?utm_source=test")
        assert res_qs.status_code == 200
        assert res_qs.headers["cache-control"] == "no-cache"

        # Trailing slash / uppercase normalize in a single 301 hop.
        for variant in ("/models/", "/Models", "/Models/"):
            r_norm = await client.get(variant, follow_redirects=False)
            assert r_norm.status_code == 301
            assert r_norm.headers["location"] == "/models"

        # Unknown subpaths and raw .html file return real 404.
        for bad in ("/models/extra", "/models.html"):
            r_bad = await client.get(bad, follow_redirects=False)
            assert r_bad.status_code == 404


def test_static_robots_txt_declares_sitemap() -> None:
    robots = (_REPO_ROOT / "web" / "static" / "robots.txt").read_text(encoding="utf-8")
    assert "User-agent: *" in robots
    assert "Sitemap: https://theevfinder.com/sitemap.xml" in robots


async def test_static_assets_404_and_injection_defense(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        # Hashed asset: 1 year immutable.
        imm = await client.get("/_app/immutable/entry/start.abc123.js")
        assert imm.status_code == 200
        assert imm.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert imm.headers["x-content-type-options"] == "nosniff"

        # Unhashed asset: 1 day.
        rob = await client.get("/robots.txt")
        assert rob.status_code == 200
        assert rob.headers["cache-control"] == "public, max-age=86400"

        # Raw SPA shells and path traversal never exposed.
        for forbidden in ("/200.html", "/index.html", "/../pyproject.toml"):
            r = await client.get(forbidden)
            assert r.status_code == 404

        # Unknown /api/* returns JSON 404 envelope, never HTML.
        api_404 = await client.get("/api/does-not-exist")
        assert api_404.status_code == 404
        assert api_404.headers["cache-control"] == "no-store"
        assert api_404.json()["error"]["code"] == "NOT_FOUND"

        # Wrong HTTP method on a POST-only /api/* route preserves 405 JSON envelope.
        api_405 = await client.get("/api/v1/client-errors")
        assert api_405.status_code == 405
        assert api_405.headers["cache-control"] == "no-store"
        assert "POST" in api_405.headers["allow"]
        assert api_405.json()["error"]["code"] == "METHOD_NOT_ALLOWED"

        # Unknown non-app path returns branded standalone 404.
        nf = await client.get("/does-not-exist")
        assert nf.status_code == 404
        assert '<meta name="robots" content="noindex" />' in nf.text
        assert 'content="5;url=/"' in nf.text
        assert "wrong turn" in nf.text
        assert "<title>Page Not Found | The EV Finder</title>" in nf.text
        assert "/brand/EVFinder-Logo.svg" in nf.text
        assert 'alt="The EVFinder Logo"' in nf.text
        assert "<h1>The EVFinder</h1>" in nf.text
        assert "/_app/immutable" not in nf.text

        # Injection defense: HTML and CR/LF never injected.
        xss = await client.get("/inventory/hyundai/ioniq-5?zip=%3Cscript%3Ealert(1)%3C/script%3E")
        assert xss.status_code == 200
        assert "<script>alert(1)</script>" not in xss.text

        crlf = await client.get(
            "/inventory/2023/hyundai/ioniq-5?zip=90210%0d%0aX-Injected:1",
            follow_redirects=False,
        )
        assert crlf.status_code == 301
        assert "x-injected" not in crlf.headers


async def test_production_edge_auth_hsts_and_cross_site_navigation(tmp_path: Path) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(
            web_dir,
            env="production",
            edge_auth_enabled=True,
            edge_auth_header="X-Test-Edge-Gate",
            edge_auth_secret="synthetic-test-value",
        ),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    auth = {"X-Test-Edge-Gate": "synthetic-test-value"}
    async with await _client(app) as client:
        # Missing auth header -> 403 empty body on pages and API.
        for path in ("/", "/inventory/hyundai/ioniq-5", "/sitemap.xml", "/api/v1/catalog"):
            denied = await client.get(path)
            assert denied.status_code == 403
            assert denied.content == b""
            assert denied.headers["content-length"] == "0"

        # Health endpoints remain exempt.
        assert (await client.get("/api/liveness")).status_code == 200
        assert (await client.get("/api/readiness")).status_code == 200

        # Valid auth header -> 200 + HSTS in production.
        ok_home = await client.get("/", headers=auth)
        assert ok_home.status_code == 200
        assert "max-age=31536000" in ok_home.headers["strict-transport-security"]

        # Cross-site page navigation allowed, cross-site API call rejected.
        nav = await client.get(
            "/inventory/hyundai/ioniq-5",
            headers={**auth, "Sec-Fetch-Site": "cross-site"},
        )
        assert nav.status_code == 200

        cross_api = await client.get(
            "/api/v1/catalog",
            headers={**auth, "Sec-Fetch-Site": "cross-site"},
        )
        assert cross_api.status_code == 403


def test_build_pages_router_raises_when_shell_missing(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(FileNotFoundError):
        build_pages_router(
            catalog=load_catalog(_CATALOG_DIR),
            image_hosts=("https://s7d1.scene7.com",),
            settings=_make_settings(empty_dir),
            web_dir=empty_dir,
        )


async def test_pages_edge_cases_index_fallback_symlink_and_empty_catalog(tmp_path: Path) -> None:
    # index.html fallback without <!--evf:head--> marker, plus symlink escape guard.
    web = tmp_path / "index_only"
    web.mkdir()
    (web / "index.html").write_text(
        "<!doctype html><html><head></head><body><script></script></body></html>",
        encoding="utf-8",
    )
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (web / "escape.txt").symlink_to(outside)

    empty_catalog = Catalog(
        year_first=2025,
        year_last=2027,
        radius_buckets=(25, 50, 100, 250),
        max_radius=250,
        makes=(),
    )
    app = create_app(
        settings=_make_settings(web),
        catalog=empty_catalog,
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        home = await client.get("/")
        assert home.status_code == 200
        assert "every major manufacturer" in home.text

        # Symlink escaping web_root must return 404.
        esc = await client.get("/escape.txt")
        assert esc.status_code == 404

        # Empty `m=` legacy query redirects to `/`.
        empty_m = await client.get("/?m=", follow_redirects=False)
        assert empty_m.status_code == 301
        assert empty_m.headers["location"] == "/"

        # Unknown model in an empty catalog returns 404 directly (never redirects to a 404).
        slash = await client.get("/inventory/hyundai/ioniq-5/", follow_redirects=False)
        assert slash.status_code == 404


async def test_search_caps_at_five_models_and_serves_real_web_build_if_present(
    tmp_path: Path,
) -> None:
    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    async with await _client(app) as client:
        # 6 valid models -> capped to 5 ("+ 3 More Inventory").
        r6 = await client.get(
            "/search?models=hyundai/ioniq-5,hyundai/ioniq-5n,hyundai/ioniq-6,"
            "hyundai/ioniq-9,hyundai/kona-ev,bmw/ix,bad-token"
        )
        assert r6.status_code == 200
        assert "+ 3 More Inventory | The EV Finder" in r6.text

    real_build = _REPO_ROOT / "web" / "build"
    if (real_build / "200.html").is_file():
        real_app = create_app(
            settings=_make_settings(real_build),
            clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
            transport=_NoopTransport(),
        )
        async with await _client(real_app) as client:
            r = await client.get("/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert r.status_code == 200
            assert "<title>Hyundai IONIQ 5 Inventory | The EV Finder</title>" in r.text
            assert '<meta property="og:site_name" content="The EV Finder" />' in r.text
            assert "'sha256-" in r.headers["content-security-policy"]
            manifest = await client.get("/site.webmanifest")
            assert manifest.status_code == 200
            assert manifest.json()["name"] == "The EV Finder"


async def test_single_vehicle_share_link_uses_vehicle_image_for_link_preview(
    tmp_path: Path,
) -> None:
    from types import SimpleNamespace

    web_dir = _make_web_dir(tmp_path)
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    primary = SimpleNamespace(
        url="https://img.example/small.png",
        variants=[
            SimpleNamespace(width=480, url="https://img.example/480.png"),
            SimpleNamespace(width=1600, url="https://img.example/1600.png"),
        ],
    )
    listing = SimpleNamespace(
        model_year=2026,
        make="Hyundai",
        model="IONIQ 5",
        trim="SEL",
        exterior_color="Gravity Gray",
        dealer=SimpleNamespace(name="Example Hyundai"),
        media=SimpleNamespace(primary=None),
    )
    detail = SimpleNamespace(listing=listing, media=SimpleNamespace(primary=primary))
    calls: list[dict] = []

    async def fake_get_detail(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(response=detail)

    app.state.container.vin_detail_service.get_detail = fake_get_detail
    async with await _client(app) as client:
        r = await client.get("/search?vin=KM8KRDDF0SU123456&make=hyundai&ref=opaque-secret-ref")
        assert r.status_code == 200
        assert '<meta property="og:image" content="https://img.example/1600.png" />' in r.text
        assert '<meta name="twitter:image" content="https://img.example/1600.png" />' in r.text
        assert "<title>2026 Hyundai IONIQ 5 SEL | The EV Finder</title>" in r.text
        assert '<meta name="robots" content="noindex,follow" />' in r.text
        assert "KM8KRDDF0SU123456" not in r.text
        assert "opaque-secret-ref" not in r.text
        assert calls[0]["make_slug"] == "hyundai"
        assert calls[0]["raw_ref"] == "opaque-secret-ref"


async def test_prerendered_pages_get_head_injection_and_their_own_csp_hash(
    tmp_path: Path,
) -> None:
    import base64
    import hashlib

    web_dir = _make_web_dir(tmp_path)
    page_script = 'window.__DATA__ = {"model":"ioniq-5"};'
    (web_dir / "inventory" / "hyundai").mkdir(parents=True)
    (web_dir / "inventory" / "hyundai" / "ioniq-5.html").write_text(
        _SAMPLE_SHELL.replace('window.__BOOT__ = { base: "" };', page_script).replace(
            "<body>", "<body><h1>IONIQ 5</h1>"
        ),
        encoding="utf-8",
    )
    app = create_app(
        settings=_make_settings(web_dir),
        clock=FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC)),
        transport=_NoopTransport(),
    )
    digest = base64.b64encode(hashlib.sha256(page_script.encode()).digest()).decode()
    async with await _client(app) as client:
        r = await client.get("/inventory/hyundai/ioniq-5")
        assert r.status_code == 200
        assert "<h1>IONIQ 5</h1>" in r.text
        assert r.text.count("<title>") == 1
        assert f"'sha256-{digest}'" in r.headers["content-security-policy"]

        # Edge-cacheable only without a query string; results URLs and other pages stay no-cache.
        assert r.headers["cache-control"] == "public, max-age=0, s-maxage=3600"
        r_results = await client.get("/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_results.headers["cache-control"] == "no-cache"

        # A runnable search (valid ZIP and radius) gets the client shell, never the prerendered landing,
        # and still preloads its inventory request.
        assert "<h1>IONIQ 5</h1>" not in r_results.text
        assert f"'sha256-{digest}'" not in r_results.headers["content-security-policy"]
        assert any(
            "/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25" in link
            for link in r_results.headers.get_list("link")
        )
        assert r_results.text.count("<title>") == 1

        # A link that cannot run (invalid ZIP or radius) and tracking-only queries keep the prerendered
        # page, which hydrates into the landing form, with no preload and no edge caching.
        for unrunnable in (
            "/inventory/hyundai/ioniq-5?zip=abc&radius=25",
            "/inventory/hyundai/ioniq-5?zip=90210&radius=999",
            "/inventory/hyundai/ioniq-5?utm_source=x",
        ):
            r_landing = await client.get(unrunnable)
            assert r_landing.status_code == 200, unrunnable
            assert "<h1>IONIQ 5</h1>" in r_landing.text, unrunnable
            assert f"'sha256-{digest}'" in r_landing.headers["content-security-policy"], unrunnable
            assert r_landing.headers["cache-control"] == "no-cache", unrunnable
            assert "link" not in r_landing.headers, unrunnable
        assert (await client.get("/?utm_source=x")).headers["cache-control"] == "no-cache"
        assert (await client.get("/inventory/hyundai/ioniq-9")).headers[
            "cache-control"
        ] == "no-cache"
        assert (await client.get("/inventory/2026/hyundai/ioniq-5?zip=90210&radius=25")).headers[
            "cache-control"
        ] == "no-cache"

        # Bare in-window legacy year redirects 301 to the prerendered yearless route.
        r_bare_year = await client.get("/inventory/2026/hyundai/ioniq-5", follow_redirects=False)
        assert r_bare_year.status_code == 301
        assert r_bare_year.headers["location"] == "/inventory/hyundai/ioniq-5"

        # The year search route and non-prerendered models keep the generic client-rendered shell.
        r_year = await client.get("/inventory/2026/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_year.status_code == 200
        assert "<h1>IONIQ 5</h1>" not in r_year.text
        assert f"'sha256-{digest}'" not in r_year.headers["content-security-policy"]
        r_other = await client.get("/inventory/hyundai/ioniq-9")
        assert "<h1>" not in r_other.text

        # Raw prerendered files are never served as static assets.
        for raw in ("/inventory/hyundai/ioniq-5.html", "/index.html"):
            r_raw = await client.get(raw, follow_redirects=False)
            assert "<title>" not in r_raw.text or r_raw.status_code != 200

        # Standalone VIN link with an unknown make still serves 200 (client falls back to WMI).
        r_bogus_make = await client.get(
            "/search?vin=7YAKR4DA8VY083865&make=bogus", follow_redirects=False
        )
        assert r_bogus_make.status_code == 200
        # Bare 32-hex configId with an unknown make redirects 301 to / (not a 17-char VIN).
        r_bogus_hex = await client.get(
            "/search?vin=945da45599a047cbd4a0c7144fa2b497&make=bogus", follow_redirects=False
        )
        assert r_bogus_hex.status_code == 301
