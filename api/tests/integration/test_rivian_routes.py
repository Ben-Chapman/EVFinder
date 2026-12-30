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

"""FastAPI integration tests for Rivian Shop inventory, detail, R2 disabled, and SSR routes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from evfinder.adapters.rivian import RIVIAN_IMAGE_HOST, RivianAdapter
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamResponse
from tests.support.cassettes import CassetteTransport
from tests.support.rivian_cassettes import (
    RIVIAN_DETAIL_ID,
    RIVIAN_HOST,
    RIVIAN_UNLISTED_ID,
    register_rivian_routes,
)


def _build_client(
    tmp_path: Path,
    *,
    register_routes: bool = True,
) -> tuple[TestClient, CassetteTransport]:
    web_dir = tmp_path / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    (web_dir / "index.html").write_text(
        "<!doctype html><html><head><!--EVF_HEAD--></head><body>app</body></html>",
        encoding="utf-8",
    )
    transport = CassetteTransport()
    if register_routes:
        register_rivian_routes(transport, synthesize_detail=True)
    cfg = Settings(
        env="test",
        version="2.4.0-test",
        edge_auth_enabled=False,
        web_dir=web_dir,
        site_origin="https://theevfinder.com",
    )
    app = create_app(
        settings=cfg,
        clock=FixedClock(datetime(2026, 12, 27, 15, 0, tzinfo=UTC)),
        transport=transport,
    )
    return TestClient(app), transport


def _search_calls(transport: CassetteTransport) -> int:
    return sum(
        1 for req in transport.requests_for(host=RIVIAN_HOST) if req.url.endswith("/shop/search")
    )


def test_r1s_radius_independent_cache_direct_seller_and_csp(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        r1 = client.get("/api/v1/inventory/rivian/r1s?zip=90210&radius=10")
        assert r1.status_code == 200
        body = r1.json()
        assert body["query"] == {"make": "rivian", "model": "r1s", "zip": "90210", "radius": 10}
        assert body["dealers"] == {}
        assert body["meta"]["returned"] == 30
        assert body["meta"]["complete"] is False
        assert body["meta"]["radiusApplied"] is False
        assert body["meta"]["scopeLabel"] == RivianAdapter.policy.scope_label
        assert body["meta"]["disclaimers"] == list(RivianAdapter.policy.required_disclaimers)

        cap_warning = next(
            (w for w in body["meta"]["warnings"] if w["code"] == "UPSTREAM_WINDOW_CAP"), None
        )
        assert cap_warning is not None
        assert cap_warning["params"]["distanceOrdered"] is False
        assert "first 30" in cap_warning["message"].lower()
        assert "nearest" not in cap_warning["message"].lower()

        first = body["vehicles"][0]
        assert first["id"] == RIVIAN_DETAIL_ID
        assert first["vin"] is None
        assert first["seller"]["type"] == "MANUFACTURER_DIRECT"
        assert first["dealerCode"] is None
        assert first["distanceMiles"] is None
        assert first["links"]["onlineSales"].startswith(
            f"https://rivian.com/configurations/inventory/new/{RIVIAN_DETAIL_ID}/build"
        )

        # Radius-independent caching: querying radius=250 reuses the cached 90210 bucket (1 call).
        r2 = client.get("/api/v1/inventory/rivian/r1s?zip=90210&radius=250")
        assert r2.status_code == 200
        assert r2.json()["query"]["radius"] == 250
        assert r2.json()["meta"]["returned"] == 30
        assert r2.json()["meta"]["radiusApplied"] is False
        assert _search_calls(transport) == 1

        # HTML page CSP img-src allows Rivian compositor image host.
        page = client.get("/inventory/rivian/r1s", follow_redirects=False)
        assert page.status_code == 200
        assert RIVIAN_IMAGE_HOST in page.headers.get("content-security-policy", "")


def test_r1t_inventory_and_r2_disabled_zero_upstream_calls(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        r1t = client.get("/api/v1/inventory/rivian/r1t?zip=90210&radius=50")
        assert r1t.status_code == 200
        assert r1t.json()["meta"]["returned"] == 30
        assert _search_calls(transport) == 1

        r2 = client.get("/api/v1/inventory/rivian/r2?zip=90210&radius=25")
        assert r2.status_code == 503
        assert r2.json()["error"]["code"] == "MODEL_DISABLED"
        assert _search_calls(transport) == 1

        cat = client.get("/api/v1/catalog").json()
        rivian = next(m for m in cat["makes"] if m["slug"] == "rivian")
        r1s_cat = next(m for m in rivian["models"] if m["slug"] == "r1s")
        r2_cat = next(m for m in rivian["models"] if m["slug"] == "r2")
        assert r1s_cat["enabled"] is True
        assert r1s_cat["capabilities"]["directSales"] is True
        assert r2_cat["enabled"] is False
        assert r2_cat["notice"]["url"] == "https://rivian.com/r2"


def test_no_dc_returns_cached_empty_without_tripping_breaker(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        for _ in range(6):
            resp = client.get("/api/v1/inventory/rivian/r1s?zip=99701&radius=25")
            assert resp.status_code == 200
            body = resp.json()
            assert body["vehicles"] == []
            assert body["meta"]["complete"] is True
        # Cached after first NO_DC response, and breaker stays closed for 90210.
        assert _search_calls(transport) == 1
        ok = client.get("/api/v1/inventory/rivian/r1s?zip=90210&radius=25")
        assert ok.status_code == 200
        assert ok.json()["meta"]["returned"] == 30


def test_non_no_dc_400_returns_502_and_trips_breaker(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path, register_routes=False)
    transport.register_handler(
        RIVIAN_HOST,
        lambda _req: UpstreamResponse(
            status_code=400,
            headers={"content-type": "application/json"},
            body=b'{"error":"Invalid request","code":"INVALID_REQUEST"}',
        ),
        make="rivian",
    )
    with client:
        for _ in range(5):
            r = client.get("/api/v1/inventory/rivian/r1s?zip=90210&radius=25")
            assert r.status_code == 502
            assert r.json()["error"]["code"] == "UPSTREAM_ERROR"
        # 6th call hits open circuit breaker (503 CIRCUIT_OPEN).
        tripped = client.get("/api/v1/inventory/rivian/r1s?zip=90210&radius=25")
        assert tripped.status_code == 503
        assert tripped.json()["error"]["code"] == "CIRCUIT_OPEN"


def test_rivian_detail_validation_and_ssr_share_preview(tmp_path: Path) -> None:
    client, _transport = _build_client(tmp_path)
    with client:
        # Uppercase hex32 is normalized to lowercase and resolves detail.
        det = client.get(f"/api/v1/vin/rivian/{RIVIAN_DETAIL_ID.upper()}")
        assert det.status_code == 200
        body = det.json()
        assert body["id"] == RIVIAN_DETAIL_ID
        assert body["vin"] is None
        assert body["listing"]["id"] == RIVIAN_DETAIL_ID
        assert body["listing"]["vin"] is None
        assert body["listing"]["seller"]["type"] == "MANUFACTURER_DIRECT"
        assert len(body["items"]) >= 5
        assert body["media"]["angles"] and len(body["media"]["angles"]) == 5

        # Unlisted hex32 returns 404 VIN_NOT_LISTED.
        nf = client.get(f"/api/v1/vin/rivian/{RIVIAN_UNLISTED_ID}")
        assert nf.status_code == 404
        assert nf.json()["error"]["code"] == "VIN_NOT_LISTED"

        # Malformed Rivian ID returns 422; 32-hex on VIN-only make returns 422.
        assert client.get("/api/v1/vin/rivian/SHORTVIN").status_code == 422
        assert client.get(f"/api/v1/vin/hyundai/{RIVIAN_DETAIL_ID}").status_code == 422

        # SSR share preview for Rivian listing with make=rivian renders vehicle OG tags.
        share = client.get(f"/search?vin={RIVIAN_DETAIL_ID}&make=rivian", follow_redirects=False)
        assert share.status_code == 200
        assert "2026 Rivian R1S" in share.text
        assert "direct from Rivian" in share.text
        assert RIVIAN_IMAGE_HOST in share.text

        # Bare hex32 without make cannot resolve via WMI -> 301 to /.
        bare = client.get(f"/search?vin={RIVIAN_DETAIL_ID}", follow_redirects=False)
        assert bare.status_code == 301
        assert bare.headers["location"] == "/"

        # Direct-sales model page copy avoids "hundreds of car dealers".
        page = client.get("/inventory/rivian/r1s", follow_redirects=False)
        assert page.status_code == 200
        assert "direct delivery" in page.text.lower()
        assert "hundreds of car dealers" not in page.text.lower()
