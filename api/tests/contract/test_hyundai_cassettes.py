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

"""Offline Hyundai cassette contract tests validated against api.schema.json ([TST-003], [MFR-HYU], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

from typing import Any

import httpx2

from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import (
    RecordingTransport,
    load_cassette_bytes,
    make_test_settings,
    schema_validator,
)


def _cassette_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
    if req.url.endswith("/inventory/item/v2/search"):
        body = req.json_body or {}
        zip_code = body.get("zipCode")
        page = body.get("page", 1)
        if zip_code == "90210":
            name = "hyundai/ioniq5_90210_p1.json" if page == 1 else "hyundai/ioniq5_90210_p2.json"
            return UpstreamResponse(
                200, {"content-type": "application/json"}, load_cassette_bytes(name)
            )
        if zip_code in {"00501", "10001", "60601", "33101"}:
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes(f"hyundai/ioniq5_{zip_code}_p1.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("hyundai/ioniq5_empty.json"),
        )

    if "vehicleDetails.vin.json" in req.url:
        vin = (req.params or {}).get("vin", "")
        if vin == "7YAKR4DA8VY083865":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("hyundai/ioniq5_vin_detail.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("hyundai/ioniq5_vin_not_found.json"),
        )

    raise AssertionError(f"Unexpected upstream request: {req.url}")


async def test_hyundai_multipage_empty_and_vin_cassettes_validate_against_schema(
    fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = RecordingTransport(_cassette_handler)
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    cat_validator = schema_validator(api_schema, "CatalogResponse")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Catalog validates against schema and exposes no upstream codes.
        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_data = cat_res.json()
        cat_validator.validate(cat_data)
        assert "5004" not in cat_res.text

        # 2. Multi-page 90210 inventory search replays 2 cassette pages offline.
        inv_res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert inv_data["meta"]["complete"] is True
        assert inv_data["meta"]["returned"] == len(inv_data["vehicles"]) == 14
        assert inv_data["meta"]["origin"]["zip"] == "90210"
        assert 34.0 <= inv_data["meta"]["origin"]["lat"] <= 34.2
        assert -118.5 <= inv_data["meta"]["origin"]["lng"] <= -118.3
        assert len(transport.calls) == 2

        # Every vehicle dealerCode resolves in dealers; no unreferenced dealers.
        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced

        # UPS-011: every 90210 Hyundai dealer resolves non-null coordinates from the offline registry.
        assert len(inv_data["dealers"]) >= 1
        for dealer_code, dealer in inv_data["dealers"].items():
            geo = dealer["geo"]
            assert geo["lat"] is not None, f"{dealer_code} missing geo.lat"
            assert geo["lon"] is not None, f"{dealer_code} missing geo.lon"
            assert geo["precision"] == "ADDRESS", f"{dealer_code} expected ADDRESS precision"
            assert 33.5 <= geo["lat"] <= 34.6
            assert -119.0 <= geo["lon"] <= -117.5

        # Check canonical media, swatch, VDP, pricing from real Hyundai recording.
        first = inv_data["vehicles"][0]
        assert first["vin"] == "7YAKR4DA8VY083865"
        assert first["exteriorSwatchHex"] == "#203c40"
        assert first["interiorColor"] == "Dark Green"
        assert first["interiorSwatchHex"] == "#2f3d34"
        assert all(v["interiorSwatchHex"] is not None for v in inv_data["vehicles"])
        interior_hexes = {v["interiorColor"]: v["interiorSwatchHex"] for v in inv_data["vehicles"]}
        assert interior_hexes == {
            "Dark Green": "#2f3d34",
            "Gray": "#8d9094",
            "Black": "#1c1d20",
        }
        primary_media = first["media"]["primary"]
        assert primary_media["url"].startswith("https://s7d1.scene7.com/is/image/hyundai/")
        assert "wid=960" in primary_media["url"]
        assert "fmt=webp-alpha" in primary_media["url"]
        assert [v["width"] for v in primary_media["variants"]] == [480, 640, 960, 1280, 1600]
        assert [v["width"] for v in primary_media["profileVariants"]] == [480, 640, 960, 1280, 1600]
        assert first["media"]["hotlinkOnly"] is True
        assert first["links"]["dealerVehiclePage"].startswith("https://")
        assert first["detailRef"] is not None

        # 3. Same vehicle found via different radius has identical detailRef and preserves meta.origin (API-004, VIEW-004).
        inv_10 = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=10")
        assert inv_10.status_code == 200
        inv_10_data = inv_10.json()
        assert inv_10_data["vehicles"][0]["detailRef"] == first["detailRef"]
        assert inv_10_data["meta"]["origin"] == inv_data["meta"]["origin"]

        # 4. 00501 cassette filters radius=10 down to vehicles <= 10 mi (2 out of 11).
        z_10 = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=00501&radius=10")
        assert z_10.status_code == 200
        z_data = z_10.json()
        inv_validator.validate(z_data)
        assert z_data["meta"]["returned"] == 2
        assert all(v["distanceMiles"] <= 10.0 for v in z_data["vehicles"])

        # 5. Empty cassette returns 200 with vehicles: [] and dealers: {}, never {}.
        emp = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=99950&radius=25")
        assert emp.status_code == 200
        emp_data = emp.json()
        inv_validator.validate(emp_data)
        assert emp_data["vehicles"] == []
        assert emp_data["dealers"] == {}
        assert emp_data["meta"]["complete"] is True
        assert "origin" not in emp_data["meta"]

        # 5b. Empty cassette for a known ZCTA ZIP still carries meta.origin for map framing (VIEW-004).
        emp_known = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=10036&radius=25")
        assert emp_known.status_code == 200
        emp_known_data = emp_known.json()
        inv_validator.validate(emp_known_data)
        assert emp_known_data["vehicles"] == []
        assert emp_known_data["meta"]["origin"]["zip"] == "10036"
        assert 40.7 <= emp_known_data["meta"]["origin"]["lat"] <= 40.85
        assert -74.05 <= emp_known_data["meta"]["origin"]["lng"] <= -73.95

        # 6. Standalone VIN detail with empty VIN index and valid ref succeeds (API-004).
        app.state.container.vin_index.clear()
        vin_res = await client.get(
            f"/api/v1/vin/hyundai/{first['vin']}", params={"ref": first["detailRef"]}
        )
        assert vin_res.status_code == 200
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == first["vin"]
        assert vin_data["listing"]["interiorColor"] == "Dark Green"
        assert vin_data["listing"]["interiorSwatchHex"] == "#2f3d34"
        assert vin_data["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert vin_data["listing"]["retrievedAt"] is not None
        assert len(vin_data["items"]) > 5
        # DET-003: dates pre-formatted as MMM DD YYYY, and no TBD/placeholder values emitted.
        assert all(it["value"].lower() != "tbd" for it in vin_data["items"])
        date_items = [
            it["value"] for it in vin_data["items"] if it["label"] == "Planned Delivery Date"
        ]
        assert date_items == ["Nov 30 2026"]
        # Ensure no searcher ZIP leaked into upstream detail request.
        detail_call = transport.calls[-1]
        assert "zip" not in (detail_call.params or {})
        assert "90210" not in str(detail_call.params)

        # 7. Unlisted VIN cassette -> 404 VIN_NOT_LISTED.
        gone = await client.get(
            "/api/v1/vin/hyundai/KM8KRDDF0SU000000", params={"ref": first["detailRef"]}
        )
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert gone.headers["cache-control"] == "no-store"


async def test_hyundai_multi_metro_cassettes_resolve_overture_dealer_coordinates(
    fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    """UPS-011 / Q37: offline cassettes across 5 US metros resolve nationwide dealer pins."""
    transport = RecordingTransport(_cassette_handler)
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)
    inv_validator = schema_validator(api_schema, "InventoryResponse")

    metro_bounds: list[tuple[str, int, tuple[float, float, float, float]]] = [
        ("90210", 25, (33.5, 34.7, -119.0, -117.5)),
        ("00501", 25, (40.5, 41.1, -73.8, -72.8)),
        ("10001", 50, (40.1, 41.6, -75.1, -73.1)),
        ("60601", 50, (41.3, 42.6, -88.6, -87.1)),
        ("33101", 50, (25.5, 26.7, -80.6, -79.9)),
    ]

    unique_dealers: dict[str, dict[str, Any]] = {}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for zip_code, radius, (min_lat, max_lat, min_lon, max_lon) in metro_bounds:
            res = await client.get(
                f"/api/v1/inventory/hyundai/ioniq-5?zip={zip_code}&radius={radius}"
            )
            assert res.status_code == 200
            data = res.json()
            inv_validator.validate(data)
            assert len(data["dealers"]) >= 1
            for code, dealer in data["dealers"].items():
                geo = dealer["geo"]
                assert geo["lat"] is not None, f"{zip_code} {code} ({dealer['name']}) missing lat"
                assert geo["lon"] is not None, f"{zip_code} {code} ({dealer['name']}) missing lon"
                assert geo["precision"] == "ADDRESS", f"{zip_code} {code} expected ADDRESS"
                assert min_lat <= geo["lat"] <= max_lat, (
                    f"{zip_code} {code} lat {geo['lat']} out of bounds"
                )
                assert min_lon <= geo["lon"] <= max_lon, (
                    f"{zip_code} {code} lon {geo['lon']} out of bounds"
                )
                unique_dealers[code] = dealer

    assert len(unique_dealers) >= 35
    assert app.state.container.drift.events == [] or all(
        ev["driftKind"] != "DEALER_GEO_UNMATCHED" for ev in app.state.container.drift.events
    )
