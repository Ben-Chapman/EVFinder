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

"""Offline Kia cassette contract tests validated against api.schema.json ([TST-003], [MFR-KIA], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

import re
from typing import Any

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.kia import KiaAdapter
from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from tests.conftest import CASSETTES_DIR, make_test_settings, schema_validator
from tests.support.cassettes import CassetteTransport
from tests.support.e2e_kia import OUTAGE_ZIP, register_kia_e2e_routes


def _kia_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_kia_e2e_routes(transport)
    return transport


async def test_kia_multiyear_multipage_empty_error_and_vin_cassettes_validate_against_schema(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _kia_transport()
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([KiaAdapter()]),
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    cat_validator = schema_validator(api_schema, "CatalogResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Catalog validates and exposes zero upstream series codes.
        cat_res = await client.get("/api/v1/catalog")
        assert cat_res.status_code == 200
        cat_validator.validate(cat_res.json())
        for code in ("9AE", "NAE", "PAE", "GAE"):
            assert code not in cat_res.text

        # 2. Multi-year EV6 at 90210 (3 concurrent per-year requests: 2025 out-of-radius Indiana
        # fallback dropped server-side; 2026 + 2027 local vehicles merged and distance-sorted).
        inv_res = await client.get("/api/v1/inventory/kia/ev6?zip=90210&radius=100")
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert len(transport.calls) == 3
        assert inv_data["meta"]["years"] == [2025, 2026, 2027]
        assert {v["modelYear"] for v in inv_data["vehicles"]} == {2026, 2027}
        assert all(v["distanceMiles"] <= 100.0 for v in inv_data["vehicles"])
        assert inv_data["meta"]["complete"] is True
        dists = [v["distanceMiles"] for v in inv_data["vehicles"]]
        assert dists == sorted(dists)

        # 2b. Multi-year EV6 at 60601 (250 mi) merges real in-radius vehicles from all 3 years!
        inv_chi = await client.get("/api/v1/inventory/kia/ev6?zip=60601&radius=250")
        assert inv_chi.status_code == 200
        chi_data = inv_chi.json()
        inv_validator.validate(chi_data)
        assert {v["modelYear"] for v in chi_data["vehicles"]} == {2025, 2026, 2027}
        assert all(v["distanceMiles"] <= 250.0 for v in chi_data["vehicles"])

        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced
        for dc, dealer in inv_data["dealers"].items():
            assert dealer["geo"]["precision"] == "EXACT", f"{dc} expected EXACT coordinates"
            assert dealer["websiteUrl"].startswith("https://")

        v_target = next(v for v in inv_data["vehicles"] if v["vin"] == "5XYC3DJC6TG016805")
        assert v_target["media"]["primary"]["url"].startswith(
            "https://www.kia.com/us/content/dam/kia/"
        )
        assert v_target["media"]["primary"]["kind"] == "RENDER"
        assert v_target["exteriorSwatchHex"] == "#515357"
        assert v_target["detailRef"] is not None

        # Same vehicle across different search radius carries identical detailRef (API-004).
        inv_25 = await client.get("/api/v1/inventory/kia/ev6?zip=90210&radius=25")
        assert inv_25.status_code == 200
        v_25 = next(v for v in inv_25.json()["vehicles"] if v["vin"] == "5XYC3DJC6TG016805")
        assert v_25["detailRef"] == v_target["detailRef"]

        # 3. Multi-page replay (total=10 > pageSize=6 -> fetches p1 + p2 and returns all 10).
        calls_before = len(transport.calls)
        mp_res = await client.get("/api/v1/inventory/kia/ev6?zip=98101&radius=250")
        assert mp_res.status_code == 200
        mp_data = mp_res.json()
        inv_validator.validate(mp_data)
        assert mp_data["meta"]["returned"] == len(mp_data["vehicles"]) == 10
        # 3 per-year initial calls + 1 follow-up page 2 call = 4 calls
        assert len(transport.calls) - calls_before == 4

        # 4. EV3 (9AE, 1 year), EV9 (PAE, 3 years), Niro EV (GAE, 2 years with out-of-radius drop).
        for slug, expected_calls in [("ev3", 1), ("ev9", 3), ("niro-ev", 2)]:
            before = len(transport.calls)
            r_m = await client.get(f"/api/v1/inventory/kia/{slug}?zip=90210&radius=250")
            assert r_m.status_code == 200
            m_data = r_m.json()
            inv_validator.validate(m_data)
            assert len(transport.calls) - before == expected_calls
            assert len(m_data["vehicles"]) >= 1
            assert all(v["distanceMiles"] <= 250.0 for v in m_data["vehicles"])

        # 5. Empty forms: no-dealers (59001), plain-text non-JSON 200 per year (EV6-only ZIP
        # 10001 queried for Niro EV), rural out-of-radius fallback (99701).
        for empty_slug, empty_zip in (("ev6", "59001"), ("niro-ev", "10001"), ("ev6", "99701")):
            r_emp = await client.get(
                f"/api/v1/inventory/kia/{empty_slug}?zip={empty_zip}&radius=25"
            )
            assert r_emp.status_code == 200
            emp_data = r_emp.json()
            inv_validator.validate(emp_data)
            assert emp_data["vehicles"] == []
            assert emp_data["dealers"] == {}
            assert emp_data["meta"]["complete"] is True

        # 6. Upstream error -> 502 ErrorEnvelope, no-store, no hostname leak.
        r_err = await client.get(f"/api/v1/inventory/kia/ev6?zip={OUTAGE_ZIP}&radius=25")
        assert r_err.status_code == 502
        err_validator.validate(r_err.json())
        assert r_err.headers["cache-control"] == "no-store"
        assert "kia.com" not in r_err.json()["error"]["message"]

        # 7. Standalone VIN detail with empty VIN index and dealer-ZIP ref (zero searcher ZIP leak).
        app.state.container.vin_index.clear()
        vin_res = await client.get(
            f"/api/v1/vin/kia/{v_target['vin']}", params={"ref": v_target["detailRef"]}
        )
        assert vin_res.status_code == 200
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == "5XYC3DJC6TG016805"
        assert vin_data["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        detail_call = transport.calls[-1].request
        assert "/vinInfo/90404/5XYC3DJC6TG016805" in detail_call.url
        assert "90210" not in detail_call.url

        # 8. Unlisted VIN cassette -> 404 VIN_NOT_LISTED.
        gone = await client.get(
            "/api/v1/vin/kia/5XYC3DJC6TG000000", params={"ref": v_target["detailRef"]}
        )
        assert gone.status_code == 404
        assert gone.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert gone.headers["cache-control"] == "no-store"


async def test_kia_multi_metro_cassettes_resolve_exact_dealer_coordinates(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _kia_transport()
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([KiaAdapter()]),
    )
    inv_validator = schema_validator(api_schema, "InventoryResponse")

    metro_bounds: list[tuple[str, int, tuple[float, float, float, float]]] = [
        ("90210", 100, (33.3, 34.8, -119.3, -117.0)),
        ("10001", 100, (39.8, 41.8, -75.5, -72.8)),
        ("60601", 100, (41.1, 42.9, -89.0, -86.8)),
        ("33101", 100, (25.3, 27.1, -80.9, -79.9)),
    ]
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for zip_code, radius, (min_lat, max_lat, min_lon, max_lon) in metro_bounds:
            res = await client.get(f"/api/v1/inventory/kia/ev6?zip={zip_code}&radius={radius}")
            assert res.status_code == 200
            data = res.json()
            inv_validator.validate(data)
            assert len(data["dealers"]) >= 1
            for code, dealer in data["dealers"].items():
                geo = dealer["geo"]
                assert geo["precision"] == "EXACT", f"{zip_code} {code} expected EXACT"
                assert min_lat <= geo["lat"] <= max_lat
                assert min_lon <= geo["lon"] <= max_lon


def test_kia_cassettes_are_scrubbed_of_pii_and_challenges() -> None:
    kia_dir = CASSETTES_DIR / "kia"
    files = list(kia_dir.iterdir())
    assert len(files) >= 12
    for path in files:
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        assert "<!doctype html" not in low
        assert "attention required" not in low
        assert '"phones":' not in low
        assert '"phone":' not in low
        assert not re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", text)
