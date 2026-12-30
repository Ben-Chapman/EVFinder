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

"""FastAPI integration tests for Lucid Motors inventory, detail, upcoming models, and SSR routes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from evfinder.adapters.lucid import LucidAdapter
from evfinder.adapters.lucid_options import LUCID_IMAGE_HOST
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from tests.support.cassettes import CassetteTransport
from tests.support.lucid_cassettes import (
    LUCID_AIR_DETAIL_REF,
    LUCID_AIR_DETAIL_VIN,
    LUCID_GRAVITY_DETAIL_REF,
    LUCID_GRAVITY_DETAIL_VIN,
    LUCID_HOST,
    LUCID_UNLISTED_REF,
    LUCID_UNLISTED_VIN,
    register_lucid_routes,
)


def _build_client(tmp_path: Path) -> tuple[TestClient, CassetteTransport]:
    web_dir = tmp_path / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    (web_dir / "index.html").write_text(
        "<!doctype html><html><head><!--evf:head--></head><body>app</body></html>",
        encoding="utf-8",
    )
    transport = CassetteTransport()
    register_lucid_routes(transport, synthesize_detail=True)
    cfg = Settings(
        env="test",
        version="2.6.0-test",
        edge_auth_enabled=False,
        web_dir=web_dir,
        site_origin="https://theevfinder.com",
    )
    app = create_app(
        settings=cfg,
        clock=FixedClock(datetime(2026, 12, 29, 15, 0, tzinfo=UTC)),
        transport=transport,
    )
    return TestClient(app), transport


def _search_calls(transport: CassetteTransport) -> int:
    return sum(
        1
        for req in transport.requests_for(host=LUCID_HOST)
        if req.url.endswith("/vehicles") or req.url.endswith("/vehicles/gravity")
    )


def test_air_90210_radius_independent_keeps_norcal_studios_and_sanitized_hubs(
    tmp_path: Path,
) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        r25 = client.get("/api/v1/inventory/lucid/air?zip=90210&radius=25")
        assert r25.status_code == 200
        body = r25.json()
        assert body["query"] == {"make": "lucid", "model": "air", "zip": "90210", "radius": 25}
        assert body["meta"]["returned"] == 12
        assert body["meta"]["complete"] is True
        assert body["meta"]["radiusApplied"] is False
        assert body["meta"]["scopeLabel"] == LucidAdapter.policy.scope_label
        assert body["meta"]["disclaimers"] == list(LucidAdapter.policy.required_disclaimers)

        # Far NorCal vehicles (~328 mi) are preserved even at radius=25.
        far = [v for v in body["vehicles"] if (v["distanceMiles"] or 0) > 250]
        assert len(far) >= 5

        # Every vehicle is MANUFACTURER_DIRECT with valid Renderchain media.
        for v in body["vehicles"]:
            assert v["seller"]["type"] == "MANUFACTURER_DIRECT"
            assert v["media"]["primary"]["url"].startswith(LUCID_IMAGE_HOST)

        # Public studios/DCs resolve to ADDRESS precision from data/geo/dealers/lucid.json.
        dealers = body["dealers"]
        torrance = dealers["lucid:a0g1Q000019tCfhQAE"]
        assert torrance["kind"] == "DELIVERY_CENTER"
        assert torrance["geo"]["precision"] == "ADDRESS"
        millbrae = dealers["lucid:a0g1Q000019tgBPQAY"]
        assert millbrae["kind"] == "DELIVERY_CENTER"
        assert millbrae["geo"]["precision"] == "ADDRESS"

        # Storage yards are sanitized HUBs at ZIP precision with zero leaked yard names/streets.
        hub = dealers["lucid:hub-ca-burlingame"]
        assert hub["kind"] == "HUB"
        assert hub["name"] == "Lucid Delivery Hub"
        assert "address" not in hub
        assert "phone" not in hub
        assert "websiteUrl" not in hub
        assert hub["geo"]["precision"] == "ZIP"
        wire_text = r25.text.lower()
        for internal_yard in ("anza parking", "vroom&board", "st john storage", "pier 80"):
            assert internal_yard not in wire_text

        # Radius-independent caching: radius=250 reuses the cached 90210 search bucket (1 call).
        r250 = client.get("/api/v1/inventory/lucid/air?zip=90210&radius=250")
        assert r250.status_code == 200
        assert r250.json()["query"]["radius"] == 250
        assert r250.json()["meta"]["returned"] == 12
        assert r250.json()["meta"]["radiusApplied"] is False
        assert _search_calls(transport) == 1


def test_gravity_and_alaska_99701_keep_long_range_locations(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        grav = client.get("/api/v1/inventory/lucid/gravity?zip=90210&radius=25")
        assert grav.status_code == 200
        gbody = grav.json()
        assert gbody["meta"]["returned"] == 12
        assert gbody["meta"]["radiusApplied"] is False
        # Corte Madera Studio resolves to ADDRESS precision with kind=STUDIO.
        corte = gbody["dealers"]["lucid:a0g1Q00000mjYZPQA2"]
        assert corte["kind"] == "STUDIO"
        assert corte["geo"]["precision"] == "ADDRESS"
        # Vehicle with null address has dealerCode=None.
        null_veh = next(v for v in gbody["vehicles"] if v["vin"] == "7UUG1GHJ6TA009043")
        assert null_veh["dealerCode"] is None

        # 99701 Fairbanks AK keeps Seattle WA delivery hubs (~1520 mi) at radius=25.
        ak = client.get("/api/v1/inventory/lucid/air?zip=99701&radius=25")
        assert ak.status_code == 200
        ak_body = ak.json()
        assert ak_body["meta"]["returned"] == 8
        assert ak_body["meta"]["radiusApplied"] is False
        assert all((v["distanceMiles"] or 0) > 1400 for v in ak_body["vehicles"])
        seattle_hub = ak_body["dealers"]["lucid:hub-wa-seattle"]
        assert seattle_hub["kind"] == "HUB"
        assert seattle_hub["name"] == "Lucid Delivery Hub"
        assert "holgate" not in ak.text.lower()
        assert _search_calls(transport) == 2


def test_cosmos_and_earth_disabled_zero_upstream_calls(tmp_path: Path) -> None:
    client, transport = _build_client(tmp_path)
    with client:
        for slug in ("cosmos", "earth"):
            resp = client.get(f"/api/v1/inventory/lucid/{slug}?zip=90210&radius=25")
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "MODEL_DISABLED"
        assert _search_calls(transport) == 0

        cat = client.get("/api/v1/catalog").json()
        lucid = next(m for m in cat["makes"] if m["slug"] == "lucid")
        by_slug = {m["slug"]: m for m in lucid["models"]}
        assert by_slug["air"]["enabled"] is True
        assert by_slug["air"]["capabilities"]["directSales"] is True
        assert by_slug["gravity"]["enabled"] is True
        assert by_slug["cosmos"]["enabled"] is False
        assert by_slug["cosmos"]["notice"]["url"].startswith("https://")
        assert by_slug["earth"]["enabled"] is False
        assert by_slug["earth"]["notice"]["url"].startswith("https://")


def test_lucid_vin_detail_via_ref_and_vin_index_and_ssr_pages(tmp_path: Path) -> None:
    client, _transport = _build_client(tmp_path)
    with client:
        # 1. Detail via explicit detailRef (HTTP 201 upstream).
        det_air = client.get(f"/api/v1/vin/lucid/{LUCID_AIR_DETAIL_VIN}?ref={LUCID_AIR_DETAIL_REF}")
        assert det_air.status_code == 200
        body = det_air.json()
        assert body["vin"] == LUCID_AIR_DETAIL_VIN
        assert body["listing"]["seller"]["type"] == "MANUFACTURER_DIRECT"
        assert body["listing"]["dealer"]["kind"] == "DELIVERY_CENTER"
        assert len(body["items"]) >= 8
        assert body["media"]["angles"] and len(body["media"]["angles"]) >= 5

        # 2. HTTP 201 VEHICLE_NOT_FOUND -> 404 VIN_NOT_LISTED.
        nf = client.get(f"/api/v1/vin/lucid/{LUCID_UNLISTED_VIN}?ref={LUCID_UNLISTED_REF}")
        assert nf.status_code == 404
        assert nf.json()["error"]["code"] == "VIN_NOT_LISTED"

        # 3. Bare VIN without ref and not in VinIndex -> 404 VIN_UNRESOLVABLE.
        unres = client.get(f"/api/v1/vin/lucid/{LUCID_GRAVITY_DETAIL_VIN}")
        assert unres.status_code == 404
        assert unres.json()["error"]["code"] == "VIN_UNRESOLVABLE"

        # 4. After Gravity search populates VinIndex, bare VIN resolves via indexed detailRef.
        assert client.get("/api/v1/inventory/lucid/gravity?zip=90210&radius=25").status_code == 200
        det_grav = client.get(f"/api/v1/vin/lucid/{LUCID_GRAVITY_DETAIL_VIN}")
        assert det_grav.status_code == 200
        assert det_grav.json()["vin"] == LUCID_GRAVITY_DETAIL_VIN
        assert det_grav.json()["listing"]["modelSlug"] == "gravity"

        # 5. SSR inventory page: CSP allows Renderchain CDN and uses direct-sales copy.
        page = client.get("/inventory/lucid/air", follow_redirects=False)
        assert page.status_code == 200
        assert LUCID_IMAGE_HOST in page.headers.get("content-security-policy", "")
        assert "direct delivery" in page.text.lower()
        assert "hundreds of car dealers" not in page.text.lower()

        # 6. SSR share preview renders Lucid vehicle OG metadata + Renderchain image.
        share = client.get(
            f"/search?vin={LUCID_GRAVITY_DETAIL_VIN}&make=lucid&ref={LUCID_GRAVITY_DETAIL_REF}",
            follow_redirects=False,
        )
        assert share.status_code == 200
        assert "2027 Lucid Gravity" in share.text
        assert "at Lucid Costa Mesa" in share.text
        assert "delivery availability and build details" in share.text
        assert LUCID_IMAGE_HOST in share.text
