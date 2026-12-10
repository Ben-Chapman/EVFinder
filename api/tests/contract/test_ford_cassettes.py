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

"""Offline Ford cassette contract tests validated against api.schema.json ([TST-003], [MFR-FRD], [RES-001], [API-003], [API-004], [API-006], [UPS-010], [UPS-011])."""

from __future__ import annotations

from typing import Any

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.ford import (
    FORD_AGENT_BASE_URL,
    FORD_IMAGE_ATTRIBUTION,
    FORD_PRICING_DISCLAIMER,
    FORD_SCOPE_LABEL,
    FordAdapter,
    FordColorsCache,
)
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import (
    RecordingTransport,
    load_cassette_bytes,
    make_test_settings,
    schema_validator,
)
from tests.support.ford_fixture import enable_ford_catalog


def _ford_cassette_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
    # Guardrail: server must never fetch FordDirect window sticker PDFs (MFR-FRD).
    assert "windowsticker.forddirect.com" not in req.url, (
        f"Server must never fetch window sticker PDFs: {req.url}"
    )

    if req.url == f"{FORD_AGENT_BASE_URL}/colors":
        np = (req.params or {}).get("nameplate", "")
        if np == "mach-e":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/colors_mache.json"),
            )
        if np == "e-transit":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/colors_etransit.json"),
            )

    if req.url == f"{FORD_AGENT_BASE_URL}/nameplates":
        return UpstreamResponse(
            200, {"content-type": "application/json"}, load_cassette_bytes("ford/nameplates.json")
        )

    if req.url == f"{FORD_AGENT_BASE_URL}/vehicles":
        params = req.params or {}
        assert "year" not in params, "Ford search must omit 'year' to fetch all years in one call"
        assert "color" not in params, "Ford search must not perform color-partition fan-out"
        np = params.get("nameplate")
        zip_code = params.get("postalCode")
        page_size = params.get("pageSize")
        cursor = params.get("cursor")

        if np == "e-transit" and page_size == "10":
            name = (
                "ford/etransit_90210_ps10_p2.json"
                if cursor == "MTA="
                else "ford/etransit_90210_ps10_p1.json"
            )
            return UpstreamResponse(
                200, {"content-type": "application/json"}, load_cassette_bytes(name)
            )

        if np == "e-transit":
            if zip_code == "48124":
                return UpstreamResponse(
                    200,
                    {"content-type": "application/json"},
                    load_cassette_bytes("ford/etransit_48124_r250.json"),
                )
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/etransit_90210_r250.json"),
            )

        if np == "mach-e":
            metro_map = {
                "90210": "ford/mache_90210_r50.json",
                "10001": "ford/mache_10001_r50.json",
                "60601": "ford/mache_60601_r50.json",
                "33101": "ford/mache_33101_r50.json",
                "98101": "ford/mache_98101_r50.json",
                "59001": "ford/mache_59001_r250.json",
            }
            if zip_code in metro_map:
                return UpstreamResponse(
                    200,
                    {"content-type": "application/json"},
                    load_cassette_bytes(metro_map[zip_code]),
                )
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/mache_empty.json"),
            )

    if req.url.startswith(f"{FORD_AGENT_BASE_URL}/vehicles/"):
        vin = req.url.rsplit("/", 1)[-1]
        if vin == "3FMTK3R77TMA11633":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/mache_vin_detail.json"),
            )
        if vin == "3FMTK3SU0TMA01882":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("ford/mache_vin_detail_ny.json"),
            )
        return UpstreamResponse(
            404,
            {"content-type": "application/json"},
            load_cassette_bytes("ford/vin_not_found.json"),
        )

    raise AssertionError(f"Unexpected upstream request: {req.method} {req.url} params={req.params}")


async def test_ford_inventory_window_cap_terms_policy_multi_model_and_vin_cassettes(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = RecordingTransport(_ford_cassette_handler)
    colors_cache = FordColorsCache(clock=fixed_clock)
    ford_adapter = FordAdapter(colors_cache=colors_cache)

    # Warm background /colors cache out-of-band before user requests arrive (MFR-FRD).
    await ford_adapter.refresh_colors(transport=transport)
    assert len(transport.calls) == 2
    transport.calls.clear()

    registry = AdapterRegistry([HyundaiAdapter(), ford_adapter])
    assert "https://build.ford.com" in registry.image_hosts()

    app = create_app(
        settings=make_test_settings(),
        catalog=enable_ford_catalog(catalog),
        clock=fixed_clock,
        transport=transport,
        registry=registry,
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    cat_validator = schema_validator(api_schema, "CatalogResponse")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Catalog validates against schema, excludes retired F-150 Lightning, leaks no upstream codes.
        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_data = cat_res.json()
        cat_validator.validate(cat_data)
        ford_make_out = next(m for m in cat_data["makes"] if m["slug"] == "ford")
        assert [m["slug"] for m in ford_make_out["models"]] == ["mustang-mach-e", "e-transit"]
        assert '"mach-e"' not in cat_res.text

        # 2. Retired F-150 Lightning returns 404 with ZERO upstream calls (CAT-006).
        ret_res = await client.get("/api/v1/inventory/ford/f-150-lightning?zip=90210&radius=50")
        assert ret_res.status_code == 404
        assert len(transport.calls) == 0

        # 3. Radius > 250 rejected with 422 and ZERO upstream calls (SRCH-003, MFR-FRD).
        bad_rad = await client.get("/api/v1/inventory/ford/mustang-mach-e?zip=90210&radius=251")
        assert bad_rad.status_code == 422
        assert len(transport.calls) == 0

        # 4. Mach-E 90210 search: 1 upstream call, 50-window cap, <= 15 min cache TTL, decoded colors, disclaimer & scope label.
        inv_res = await client.get("/api/v1/inventory/ford/mustang-mach-e?zip=90210&radius=50")
        assert inv_res.status_code == 200
        assert len(transport.calls) == 1
        assert inv_res.headers["cache-control"] == "public, max-age=900"
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)

        assert inv_data["meta"]["complete"] is False
        assert inv_data["meta"]["totalsAllowed"] is False
        assert inv_data["meta"]["totalReported"] is None
        assert inv_data["meta"]["returned"] == len(inv_data["vehicles"]) == 50
        assert inv_data["meta"]["unreportedFields"] == ["interiorColor", "upstreamDaysOnLot"]
        assert inv_data["meta"]["warnings"] == [
            {
                "code": "UPSTREAM_WINDOW_CAP",
                "message": "Showing the nearest 50 vehicles.",
                "params": {"returned": 50, "cap": 50},
            }
        ]

        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced

        first = inv_data["vehicles"][0]
        assert first["vin"] == "3FMTK3R77TMA11633"
        assert first["exteriorColor"] == "Glacier Gray Metallic Tri-Coat"
        assert first["exteriorColorFamily"] is not None
        assert all(v["exteriorColor"] is not None for v in inv_data["vehicles"])
        assert all(v["exteriorColorFamily"] is not None for v in inv_data["vehicles"])
        assert first["interiorColor"] is None
        assert first["upstreamDaysOnLot"] is None
        assert first["msrp"] == 49975
        assert first["pricing"]["advertised"] is None
        assert first["dealerCode"] == "ford:00969"
        assert inv_data["dealers"]["ford:00969"]["code"] == "00969"
        assert inv_data["dealers"]["ford:00969"]["zip"] == "90404"
        assert inv_data["dealers"]["ford:00969"]["state"] == "CA"
        assert inv_data["dealers"]["ford:00969"]["geo"]["precision"] == "ADDRESS"
        assert first["media"]["primary"]["url"].startswith("https://build.ford.com/")
        assert first["media"]["primary"]["kind"] == "RENDER"
        assert first["media"]["hotlinkOnly"] is True
        assert first["media"]["attribution"] == FORD_IMAGE_ATTRIBUTION
        assert (
            first["links"]["dealerVehiclePage"]
            == "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3R77TMA11633/USA%7C00969%7CF71026%7CF/90404"
        )
        assert (
            first["links"]["windowSticker"]
            == "https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=3FMTK3R77TMA11633"
        )
        assert first["attribution"] == {"disclaimer": FORD_PRICING_DISCLAIMER}
        assert inv_data["meta"]["disclaimers"] == [FORD_PRICING_DISCLAIMER]
        assert inv_data["meta"]["scopeLabel"] == FORD_SCOPE_LABEL

        # 5. Multi-model Ford search (Mach-E + E-Transit at 90210 r=250) issues EXACTLY 2 /vehicles calls,
        # returns both 2026 and 2027 E-Transit vehicles in one call, and decodes E-Transit paint codes.
        transport.calls.clear()
        mache_250 = await client.get("/api/v1/inventory/ford/mustang-mach-e?zip=90210&radius=250")
        et_250 = await client.get("/api/v1/inventory/ford/e-transit?zip=90210&radius=250")
        assert mache_250.status_code == 200 and et_250.status_code == 200
        assert len(transport.calls) == 2
        assert all(c.params is not None and c.params["radius"] == "250" for c in transport.calls)
        assert all("year" not in (c.params or {}) for c in transport.calls)

        et_data = et_250.json()
        inv_validator.validate(et_data)
        assert et_data["meta"]["complete"] is True  # 46 < 50 window cap
        assert et_data["meta"]["warnings"] == []
        assert {v["modelYear"] for v in et_data["vehicles"]} == {2026, 2027}
        assert et_data["vehicles"][0]["exteriorColor"] == "Oxford White"
        assert et_data["vehicles"][0]["dealerCode"] == "ford:05162"
        assert et_data["dealers"]["ford:05162"]["zip"] == "90601"

        # 5b. E-Transit 48124 cassette decodes both Agate Black Metallic (.PUM.) and Oxford White (.PYZ.).
        et_48124 = await client.get("/api/v1/inventory/ford/e-transit?zip=48124&radius=250")
        assert et_48124.status_code == 200
        et_48_data = et_48124.json()
        inv_validator.validate(et_48_data)
        assert {v["exteriorColor"] for v in et_48_data["vehicles"]} == {
            "Agate Black Metallic",
            "Oxford White",
        }

        # 6. Rural under-cap (59001 r=250 -> 23 vehicles, complete=True) & Empty (99701 -> 0 vehicles).
        rural_res = await client.get("/api/v1/inventory/ford/mustang-mach-e?zip=59001&radius=250")
        assert rural_res.status_code == 200
        rural_data = rural_res.json()
        inv_validator.validate(rural_data)
        assert rural_data["meta"]["complete"] is True
        assert rural_data["meta"]["returned"] == 23

        empty_res = await client.get("/api/v1/inventory/ford/mustang-mach-e?zip=99701&radius=50")
        assert empty_res.status_code == 200
        empty_data = empty_res.json()
        inv_validator.validate(empty_data)
        assert empty_data["vehicles"] == []
        assert empty_data["dealers"] == {}
        assert empty_data["meta"]["complete"] is True

        # 8. Standalone VIN detail with ref AND bare VIN-only detail (empty VIN index) + 404 VIN_NOT_LISTED.
        app.state.container.vin_index.clear()
        transport.calls.clear()

        vin_res = await client.get(
            f"/api/v1/vin/ford/{first['vin']}", params={"ref": first["detailRef"]}
        )
        assert vin_res.status_code == 200
        assert vin_res.headers["cache-control"] == "public, max-age=900"
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == "3FMTK3R77TMA11633"
        assert vin_data["listing"]["exteriorColor"] == "Glacier Gray Metallic Tri-Coat"
        assert vin_data["listing"]["pricing"]["advertised"] is None
        assert vin_data["listing"]["dealer"]["address"] == "1402 Santa Monica Blvd."
        assert vin_data["listing"]["dealer"]["zip"] == "90404"
        assert vin_data["listing"]["dealer"]["geo"]["precision"] == "ADDRESS"
        assert (
            vin_data["links"]["windowSticker"]
            == "https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=3FMTK3R77TMA11633"
        )
        assert "90210" not in str(transport.calls[-1].url)

        # Bare VIN-only lookup (no ref) for NYC Starks Ford of Queens cassette
        bare_res = await client.get("/api/v1/vin/ford/3FMTK3SU0TMA01882")
        assert bare_res.status_code == 200
        bare_data = bare_res.json()
        vin_validator.validate(bare_data)
        assert bare_data["listing"]["dealer"]["address"] == "57-15 Northern Boulevard"
        assert bare_data["listing"]["dealer"]["state"] == "NY"
        assert bare_data["listing"]["dealer"]["zip"] == "11377"
        assert bare_data["listing"]["dealer"]["geo"]["precision"] == "ADDRESS"

        # 404 VEHICLE_NOT_FOUND -> 404 VIN_NOT_LISTED, Cache-Control: no-store
        gone_res = await client.get("/api/v1/vin/ford/3FMTK3R77TMA00000")
        assert gone_res.status_code == 404
        assert gone_res.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert gone_res.headers["cache-control"] == "no-store"


async def test_ford_multipage_cursor_replay_and_multi_metro_overture_geo_resolution(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    """Verify opaque cursor pagination (pageSize=10) and Overture dealer geo across 5 metros + rural MT."""
    transport = RecordingTransport(_ford_cassette_handler)
    colors_cache = FordColorsCache(clock=fixed_clock)
    paged_adapter = FordAdapter(page_size=10, colors_cache=colors_cache)
    await paged_adapter.refresh_colors(transport=transport)
    transport.calls.clear()

    inv_validator = schema_validator(api_schema, "InventoryResponse")

    paged_app = create_app(
        settings=make_test_settings(),
        catalog=enable_ford_catalog(catalog),
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([paged_adapter]),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=paged_app), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/ford/e-transit?zip=90210&radius=250")
        assert res.status_code == 200
        data = res.json()
        inv_validator.validate(data)
        assert len(transport.calls) == 2
        assert transport.calls[1].params is not None
        assert transport.calls[1].params.get("cursor") == "MTA="
        assert data["meta"]["returned"] == 20

    # Multi-metro Overture resolution across 5 US metros + rural Montana (90210, 10001, 60601, 33101, 98101, 59001)
    full_adapter = FordAdapter(colors_cache=colors_cache)
    metro_app = create_app(
        settings=make_test_settings(),
        catalog=enable_ford_catalog(catalog),
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([full_adapter]),
    )
    metro_bounds: list[tuple[str, int, tuple[float, float, float, float]]] = [
        ("90210", 50, (33.5, 34.7, -119.0, -117.5)),
        ("10001", 50, (40.1, 41.6, -75.1, -73.1)),
        ("60601", 50, (41.2, 42.6, -88.6, -87.0)),
        ("33101", 50, (25.4, 26.7, -80.6, -79.9)),
        ("98101", 50, (47.0, 48.2, -122.8, -121.8)),
        ("59001", 250, (42.5, 48.5, -115.0, -104.0)),
    ]

    unique_dealers: dict[str, dict[str, Any]] = {}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=metro_app), base_url="http://testserver"
    ) as client:
        for zip_code, radius, (min_lat, max_lat, min_lon, max_lon) in metro_bounds:
            res = await client.get(
                f"/api/v1/inventory/ford/mustang-mach-e?zip={zip_code}&radius={radius}"
            )
            assert res.status_code == 200
            data = res.json()
            inv_validator.validate(data)
            assert len(data["dealers"]) >= 1
            for code, dealer in data["dealers"].items():
                geo = dealer["geo"]
                assert geo["lat"] is not None, f"{zip_code} {code} ({dealer['name']}) missing lat"
                assert geo["lon"] is not None, f"{zip_code} {code} ({dealer['name']}) missing lon"
                assert geo["precision"] in {"ADDRESS", "ZIP"}, (
                    f"{zip_code} {code} unexpected precision {geo['precision']}"
                )
                assert min_lat <= geo["lat"] <= max_lat, (
                    f"{zip_code} {code} lat {geo['lat']} out of bounds"
                )
                assert min_lon <= geo["lon"] <= max_lon, (
                    f"{zip_code} {code} lon {geo['lon']} out of bounds"
                )
                unique_dealers[code] = dealer

    address_matches = sum(1 for d in unique_dealers.values() if d["geo"]["precision"] == "ADDRESS")
    # Pinned: any change to the Ford Overture registry or its website patterns must keep every live
    # dealer matched except the known Overture gap (Fette Ford, Clifton NJ -> ZIP precision).
    assert (address_matches, len(unique_dealers)) == (40, 41)
