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

"""Offline contract tests for remaining Hyundai models (ioniq-5n, ioniq-6, ioniq-9, kona-ev) ([TST-003], [MFR-HYU], [CAT-001])."""

from __future__ import annotations

import re
from typing import Any

import httpx2

from evfinder.app import create_app
from evfinder.clock import FixedClock
from tests.conftest import CASSETTES_DIR, make_test_settings, schema_validator
from tests.e2e_fixture_server import register_hyundai_e2e_routes
from tests.support.cassettes import CassetteTransport

_NEW_HYUNDAI_CASSETTES = (
    "ioniq5n_10001_p1.json",
    "ioniq6_90210_empty.json",
    "kona_ev_90210_empty.json",
    "ioniq9_90210_p1.json",
    "ioniq9_90210_p2.json",
    "ioniq9_10001_p1.json",
    "ioniq9_60601_p1.json",
    "ioniq9_33101_p1.json",
    "ioniq9_vin_detail.json",
)


def _hyundai_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_hyundai_e2e_routes(transport)
    return transport


async def test_hyundai_remaining_models_cassettes_validate_against_schema(
    fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _hyundai_transport()
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    cat_validator = schema_validator(api_schema, "CatalogResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Catalog validates and exposes zero internal BSI model codes.
        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_data = cat_res.json()
        cat_validator.validate(cat_data)
        for code in ("5004", "5008", "A004", "7004", "Q004"):
            assert code not in cat_res.text

        hyu_make = next(m for m in cat_data["makes"] if m["slug"] == "hyundai")
        by_slug = {m["slug"]: m for m in hyu_make["models"]}
        assert by_slug["ioniq-5n"]["supportedYears"] == [2025, 2026, 2027]
        assert by_slug["ioniq-6"]["lifecycle"] == "winding-down"
        assert by_slug["ioniq-6"]["supportedYears"] == [2025]
        assert by_slug["ioniq-9"]["supportedYears"] == [2026, 2027]
        assert by_slug["kona-ev"]["supportedYears"] == [2025, 2027]

        # 2. IONIQ 5 N (5008) at 10001 (250 mi -> 1 MY2026 vehicle at 191.6 mi; 50 mi -> 0).
        r_5n = await client.get("/api/v1/inventory/hyundai/ioniq-5n?zip=10001&radius=250")
        assert r_5n.status_code == 200
        d_5n = r_5n.json()
        inv_validator.validate(d_5n)
        last_body = transport.calls[-1].request.json_body or {}
        assert last_body["modelName"] == [{"code": "5008", "trims": []}]
        assert last_body["modelYear"] == [2025, 2026, 2027]
        assert d_5n["meta"]["returned"] == len(d_5n["vehicles"]) == 1
        v_5n = d_5n["vehicles"][0]
        assert v_5n["vin"] == "KM8KNDA80TU011126"
        assert v_5n["modelYear"] == 2026
        assert v_5n["trim"] == "N"
        assert v_5n["exteriorSwatchHex"] == "#fcfcfc"
        assert v_5n["interiorColor"] == "Black"
        assert v_5n["media"]["primary"]["url"].startswith(
            "https://s7d1.scene7.com/is/image/hyundai/"
        )
        assert v_5n["links"]["dealerVehiclePage"].startswith("https://")

        r_5n_near = await client.get("/api/v1/inventory/hyundai/ioniq-5n?zip=10001&radius=50")
        assert r_5n_near.status_code == 200
        inv_validator.validate(r_5n_near.json())
        assert r_5n_near.json()["vehicles"] == []

        # 3. IONIQ 6 (A004, winding-down, MY2025 only) returns valid empty InventoryResponse.
        r_i6 = await client.get("/api/v1/inventory/hyundai/ioniq-6?zip=90210&radius=100")
        assert r_i6.status_code == 200
        d_i6 = r_i6.json()
        inv_validator.validate(d_i6)
        last_body = transport.calls[-1].request.json_body or {}
        assert last_body["modelName"] == [{"code": "A004", "trims": []}]
        assert last_body["modelYear"] == [2025]
        assert d_i6["meta"]["years"] == [2025]
        assert d_i6["vehicles"] == []
        assert d_i6["dealers"] == {}
        assert d_i6["meta"]["origin"]["zip"] == "90210"

        # 4. Kona Electric (Q004, MY2025 + MY2027; MY2026 skipped) returns valid empty response.
        r_kona = await client.get("/api/v1/inventory/hyundai/kona-ev?zip=90210&radius=100")
        assert r_kona.status_code == 200
        d_kona = r_kona.json()
        inv_validator.validate(d_kona)
        last_body = transport.calls[-1].request.json_body or {}
        assert last_body["modelName"] == [{"code": "Q004", "trims": []}]
        assert last_body["modelYear"] == [2025, 2027]
        assert d_kona["meta"]["years"] == [2025, 2027]
        assert d_kona["vehicles"] == []
        assert d_kona["dealers"] == {}

        # 5. IONIQ 9 (7004) multi-page 90210 search replays p1 + p2 (14 vehicles).
        before = len(transport.calls)
        r_i9 = await client.get("/api/v1/inventory/hyundai/ioniq-9?zip=90210&radius=50")
        assert r_i9.status_code == 200
        d_i9 = r_i9.json()
        inv_validator.validate(d_i9)
        assert len(transport.calls) - before == 2
        last_body = transport.calls[-1].request.json_body or {}
        assert last_body["modelName"] == [{"code": "7004", "trims": []}]
        assert last_body["modelYear"] == [2026, 2027]
        assert d_i9["meta"]["returned"] == len(d_i9["vehicles"]) == 14
        assert d_i9["meta"]["complete"] is True
        first_i9 = d_i9["vehicles"][0]
        assert first_i9["vin"] == "7YAMTFS35TY009911"
        assert first_i9["exteriorSwatchHex"] == "#9a9fa3"
        assert first_i9["media"]["primary"]["url"].startswith(
            "https://s7d1.scene7.com/is/image/hyundai/"
        )

        # 6. Upstream 503 error -> 502 ErrorEnvelope.
        r_err = await client.get("/api/v1/inventory/hyundai/ioniq-9?zip=99950&radius=50")
        assert r_err.status_code == 502
        err_validator.validate(r_err.json())
        assert r_err.headers["cache-control"] == "no-store"

        # 7. IONIQ 9 standalone VIN detail (empty VIN index) sends the declared details-page
        # Referer and the IONIQ 9 model name, and maps the recorded detail payload.
        app.state.container.vin_index.clear()
        vin_res = await client.get(
            f"/api/v1/vin/hyundai/{first_i9['vin']}", params={"ref": first_i9["detailRef"]}
        )
        assert vin_res.status_code == 200
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["listing"]["modelSlug"] == "ioniq-9"
        assert vin_data["listing"]["modelYear"] == 2026
        assert vin_data["listing"]["trim"] == "SE"
        assert vin_data["listing"]["msrp"] == 62765
        detail_req = transport.calls[-1].request
        assert detail_req.params == {
            "model": "Ioniq 9",
            "year": "2026",
            "vin": first_i9["vin"],
            "brand": "hyundai",
        }
        assert detail_req.headers["Referer"].startswith(
            "https://www.hyundaiusa.com/us/en/inventory-search/details?"
        )

        # 8. Unknown VIN -> 404 VIN_NOT_LISTED.
        gone = await client.get(
            "/api/v1/vin/hyundai/7YAMTFS35TY000000", params={"ref": first_i9["detailRef"]}
        )
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "VIN_NOT_LISTED"


async def test_hyundai_ioniq9_multi_metro_cassettes_resolve_dealer_coordinates(
    fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _hyundai_transport()
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)
    inv_validator = schema_validator(api_schema, "InventoryResponse")

    metro_bounds: list[tuple[str, int, tuple[float, float, float, float]]] = [
        ("90210", 50, (33.5, 34.7, -119.0, -117.5)),
        ("10001", 250, (39.5, 43.5, -75.5, -71.5)),
        ("60601", 250, (40.8, 43.6, -89.0, -87.0)),
        ("33101", 250, (25.4, 28.6, -82.8, -79.9)),
    ]
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for zip_code, radius, (min_lat, max_lat, min_lon, max_lon) in metro_bounds:
            res = await client.get(
                f"/api/v1/inventory/hyundai/ioniq-9?zip={zip_code}&radius={radius}"
            )
            assert res.status_code == 200
            data = res.json()
            inv_validator.validate(data)
            assert len(data["dealers"]) >= 1
            for code, dealer in data["dealers"].items():
                geo = dealer["geo"]
                assert geo["lat"] is not None, f"{zip_code} {code} missing lat"
                assert geo["lon"] is not None, f"{zip_code} {code} missing lon"
                assert geo["precision"] == "ADDRESS", (
                    f"{zip_code} {code} ({dealer['name']}) expected ADDRESS"
                )
                assert min_lat <= geo["lat"] <= max_lat, (
                    f"{zip_code} {code} lat {geo['lat']} out of bounds"
                )
                assert min_lon <= geo["lon"] <= max_lon, (
                    f"{zip_code} {code} lon {geo['lon']} out of bounds"
                )


def test_hyundai_new_model_cassettes_are_scrubbed_of_pii_and_challenges() -> None:
    hyu_dir = CASSETTES_DIR / "hyundai"
    for name in _NEW_HYUNDAI_CASSETTES:
        path = hyu_dir / name
        assert path.is_file(), f"Missing cassette {name}"
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        assert "<!doctype html" not in low
        assert "attention required" not in low
        assert '"phone":' not in low
        assert not re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", text)
