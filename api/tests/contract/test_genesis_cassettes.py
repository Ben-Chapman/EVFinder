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

"""Offline Genesis cassette contract tests validated against api.schema.json ([TST-003], [MFR-GEN], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

import re
from typing import Any

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.genesis import GenesisAdapter
from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from tests.conftest import CASSETTES_DIR, make_test_settings, schema_validator
from tests.support.cassettes import CassetteTransport
from tests.support.e2e_genesis import OUTAGE_ZIP, register_genesis_e2e_routes


def _genesis_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_genesis_e2e_routes(transport)
    return transport


async def test_genesis_multiyear_magma_empty_error_and_vin_cassettes_validate_against_schema(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _genesis_transport()
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([GenesisAdapter(clock=fixed_clock)]),
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    cat_validator = schema_validator(api_schema, "CatalogResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Catalog validates, includes retired electrified-g80, and leaks no extraCodes keys.
        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_json = cat_res.json()
        cat_validator.validate(cat_json)
        assert "gv60-magma" not in cat_res.text
        gen_make = next(m for m in cat_json["makes"] if m["slug"] == "genesis")
        assert {m["slug"] for m in gen_make["models"]} == {
            "gv60",
            "electrified-gv70",
        }

        # 2. GV60 at 90210 merges model=gv60 (10) + model=gv60-magma (6) in 2 concurrent calls.
        inv_res = await client.get("/api/v1/inventory/genesis/gv60?zip=90210&radius=100")
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert len(transport.calls) == 2
        assert {c.request.params["model"] for c in transport.calls if c.request.params} == {
            "gv60",
            "gv60-magma",
        }
        assert inv_data["meta"]["returned"] == len(inv_data["vehicles"]) == 16
        assert inv_data["meta"]["complete"] is True
        dists = [v["distanceMiles"] for v in inv_data["vehicles"]]
        assert dists == sorted(dists)

        magma_units = [v for v in inv_data["vehicles"] if v.get("modelVariant") == "GV60 Magma"]
        std_units = [v for v in inv_data["vehicles"] if v.get("modelVariant") is None]
        assert len(magma_units) == 6
        assert len(std_units) == 10

        v_std = next(v for v in inv_data["vehicles"] if v["vin"] == "KMUKB4SA8VU034801")
        v_magma = next(v for v in inv_data["vehicles"] if v["vin"] == "KMUKCDSD8VU033753")
        assert "vehicleModel=gv60" in v_std["links"]["windowSticker"]
        assert "vehicleModel=gv60-magma" not in v_std["links"]["windowSticker"]
        assert "vehicleModel=gv60-magma" in v_magma["links"]["windowSticker"]

        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced

        # Same vehicle across different search radius has identical detailRef (API-004).
        inv_25 = await client.get("/api/v1/inventory/genesis/gv60?zip=90210&radius=25")
        assert inv_25.status_code == 200
        v_25 = next(v for v in inv_25.json()["vehicles"] if v["vin"] == "KMUKB4SA8VU034801")
        assert v_25["detailRef"] == v_std["detailRef"]

        # 3. GV60 at 10001 returns all 3 model years {2025, 2026, 2027} + Magma.
        before = len(transport.calls)
        nyc_res = await client.get("/api/v1/inventory/genesis/gv60?zip=10001&radius=100")
        assert nyc_res.status_code == 200
        nyc_data = nyc_res.json()
        inv_validator.validate(nyc_data)
        assert len(transport.calls) - before == 2
        assert {v["modelYear"] for v in nyc_data["vehicles"]} == {2025, 2026, 2027}
        assert any(v.get("modelVariant") == "GV60 Magma" for v in nyc_data["vehicles"])

        # 4. Electrified GV70 makes 1 upstream call and returns multi-year inventory.
        before = len(transport.calls)
        gv70_la = await client.get(
            "/api/v1/inventory/genesis/electrified-gv70?zip=90210&radius=100"
        )
        assert gv70_la.status_code == 200
        gv70_la_data = gv70_la.json()
        inv_validator.validate(gv70_la_data)
        assert len(transport.calls) - before == 1
        v_gv70 = next(v for v in gv70_la_data["vehicles"] if v["vin"] == "KMUMDET11VU014333")
        assert "vehicleModel=electrified-gv70" in v_gv70["links"]["windowSticker"]

        gv70_nyc = await client.get(
            "/api/v1/inventory/genesis/electrified-gv70?zip=10001&radius=100"
        )
        assert gv70_nyc.status_code == 200
        gv70_nyc_data = gv70_nyc.json()
        inv_validator.validate(gv70_nyc_data)
        assert {v["modelYear"] for v in gv70_nyc_data["vehicles"]} == {2025, 2026, 2027}

        # 5. Retired Electrified G80 returns 404 UNKNOWN_MODEL with zero upstream calls (CAT-006).
        before = len(transport.calls)
        g80_res = await client.get("/api/v1/inventory/genesis/electrified-g80?zip=90210&radius=100")
        assert g80_res.status_code == 404
        err_validator.validate(g80_res.json())
        assert g80_res.json()["error"]["code"] == "UNKNOWN_MODEL"
        assert len(transport.calls) == before

        # 6. Empty (59001) and rural nationwide out-of-radius fallback (99701 at 25 mi) -> [].
        for empty_zip in ("59001", "99701"):
            emp_res = await client.get(f"/api/v1/inventory/genesis/gv60?zip={empty_zip}&radius=25")
            assert emp_res.status_code == 200
            emp_data = emp_res.json()
            inv_validator.validate(emp_data)
            assert emp_data["vehicles"] == []
            assert emp_data["dealers"] == {}
            assert emp_data["meta"]["complete"] is True

        # 7. Upstream 503 error -> 502 ErrorEnvelope, no-store, no hostname leak.
        err_res = await client.get(f"/api/v1/inventory/genesis/gv60?zip={OUTAGE_ZIP}&radius=25")
        assert err_res.status_code == 502
        err_validator.validate(err_res.json())
        assert err_res.headers["cache-control"] == "no-store"
        assert "genesis.com" not in err_res.json()["error"]["message"]

        # 8. Standalone VIN detail with empty VIN index uses dealer ZIP 90404 (zero 90210 leak).
        for target, expected_ws_model, expected_variant in (
            (v_std, "gv60", None),
            (v_magma, "gv60-magma", "GV60 Magma"),
            (v_gv70, "electrified-gv70", None),
        ):
            app.state.container.vin_index.clear()
            vin_res = await client.get(
                f"/api/v1/vin/genesis/{target['vin']}",
                params={"ref": target["detailRef"]},
            )
            assert vin_res.status_code == 200
            vin_data = vin_res.json()
            vin_validator.validate(vin_data)
            assert vin_data["vin"] == target["vin"]
            assert vin_data["listing"].get("modelVariant") == expected_variant
            assert vin_data["listing"]["dealer"]["geo"]["precision"] == "EXACT"
            assert vin_data["links"]["dealerVehiclePage"].startswith("https://")
            assert f"vehicleModel={expected_ws_model}" in vin_data["links"]["windowSticker"]
            assert vin_data["media"]["primary"]["url"].startswith(
                "https://www.genesis.com/content/dam/genesis/"
            )
            assert len(vin_data["media"]["angles"]) == 4
            assert all(it["value"].lower() not in {"null", "tbd", "na"} for it in vin_data["items"])
            detail_call = transport.calls[-1].request
            assert (detail_call.params or {}).get("zip") == "90404"
            assert "90210" not in str(detail_call.params)

        # 9. Unlisted VIN cassette -> 404 VIN_NOT_LISTED.
        gone = await client.get(
            "/api/v1/vin/genesis/KMUKB4SA8VU000000",
            params={"ref": v_std["detailRef"]},
        )
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert gone.headers["cache-control"] == "no-store"


async def test_genesis_multi_metro_cassettes_resolve_dealer_zip_coordinates(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _genesis_transport()
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([GenesisAdapter(clock=fixed_clock)]),
    )
    inv_validator = schema_validator(api_schema, "InventoryResponse")

    metro_bounds: list[tuple[str, int, tuple[float, float, float, float]]] = [
        ("90210", 100, (33.3, 34.8, -119.3, -117.0)),
        ("10001", 100, (39.5, 42.2, -75.6, -72.0)),
        ("60601", 100, (41.1, 43.2, -89.2, -86.5)),
        ("33101", 100, (25.3, 27.2, -80.9, -79.9)),
    ]
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for zip_code, radius, (min_lat, max_lat, min_lon, max_lon) in metro_bounds:
            res = await client.get(f"/api/v1/inventory/genesis/gv60?zip={zip_code}&radius={radius}")
            assert res.status_code == 200
            data = res.json()
            inv_validator.validate(data)
            assert len(data["dealers"]) >= 1
            for code, dealer in data["dealers"].items():
                geo = dealer["geo"]
                assert geo["lat"] is not None, f"{zip_code} {code} missing geo.lat"
                assert geo["lon"] is not None, f"{zip_code} {code} missing geo.lon"
                assert geo["precision"] in {"ZIP", "ADDRESS"}, (
                    f"{zip_code} {code} unexpected precision {geo['precision']}"
                )
                assert min_lat <= geo["lat"] <= max_lat
                assert min_lon <= geo["lon"] <= max_lon


def test_genesis_cassettes_are_scrubbed_of_pii_and_challenges() -> None:
    gen_dir = CASSETTES_DIR / "genesis"
    files = list(gen_dir.iterdir())
    assert len(files) >= 16
    for path in files:
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        assert "<!doctype html" not in low
        assert "attention required" not in low
        assert "principalnm" not in low
        assert "generalmanager" not in low
        assert '"phone":' not in low
        assert '"fax":' not in low
        assert not re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", text)
