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

"""Offline BMW cassette contract tests validated against api.schema.json ([TST-003], [MFR-BMW], [NFR-003], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

from typing import Any

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.bmw import BmwAdapter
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
from tests.support.euro_app import enable_makes


def _bmw_cassette_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
    assert req.url == "https://www.bmwusa.com/inventory/graphql"
    lower_hdrs = {k.lower() for k in req.headers}
    assert "referer" not in lower_hdrs
    assert "origin" not in lower_hdrs

    body = req.json_body or {}
    op = body.get("operationName")
    variables = body.get("variables") or {}

    # 1. VIN detail lookup via parameterized getInventoryByIdentifier($identifier: String!).
    if op == "GetInventoryByIdentifier":
        vin = variables.get("identifier")
        assert isinstance(vin, str) and vin not in body.get("query", "")
        if vin == "WBY63HG07VCY49603":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("bmw/vin_detail.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("bmw/vin_not_found.json"),
        )

    assert op == "GetInventory"
    zip_code = variables.get("zip")
    filt = variables.get("filter") or {}
    series = filt.get("series")
    page_idx = int((variables.get("pagination") or {}).get("pageIndex", 1))

    # Parameterized variables check: user ZIP never appears in GraphQL query string.
    assert str(zip_code) not in body.get("query", "")

    # Fault trigger: i7 routes to upstream_error.json.
    if series == "i7":
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("bmw/upstream_error.json"),
        )

    if series == "i3":
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("bmw/i3_90210_p1.json"),
        )

    if series == "iX3":
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("bmw/ix3_90210_p1.json"),
        )

    if zip_code == "90210":
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"bmw/i5_90210_p{page_idx}.json"),
        )
    if zip_code in {"10001", "60601", "33101", "98101"}:
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"bmw/i5_{zip_code}_p1.json"),
        )
    return UpstreamResponse(
        200,
        {"content-type": "application/json"},
        load_cassette_bytes("bmw/i5_99701_empty.json"),
    )


async def test_bmw_multipage_multiyear_metros_neue_klasse_empty_error_vin_and_injection_cassettes(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = RecordingTransport(_bmw_cassette_handler)
    app = create_app(
        settings=make_test_settings(),
        catalog=enable_makes(catalog, "bmw"),
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([BmwAdapter()]),
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. 3-page + multi-year 90210 i5 search replays 3 pages (64 rows -> 45 unique VINs).
        inv_res = await client.get("/api/v1/inventory/bmw/i5?zip=90210&radius=50")
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert len(transport.calls) == 3
        assert inv_data["meta"]["complete"] is True
        assert inv_data["meta"]["totalReported"] == 64
        assert (
            inv_data["meta"]["returned"]
            == len(inv_data["vehicles"])
            == len({v["vin"] for v in inv_data["vehicles"]})
            == 45
        )
        assert {v["modelYear"] for v in inv_data["vehicles"]} == {2026, 2027}
        assert inv_data["meta"]["unreportedFields"] == ["pricing.advertised"]

        # Distance sort verified in GraphQL variables; EXACT dealer coordinates verified.
        first_vars = (transport.calls[0].json_body or {})["variables"]
        assert first_vars["sorting"][0] == {
            "order": "ASC",
            "criteria": "DISTANCE_TO_LOCATOR_ZIP",
        }
        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced
        assert all(d["geo"]["precision"] == "EXACT" for d in inv_data["dealers"].values())

        first_v = inv_data["vehicles"][0]
        assert first_v["pricing"]["advertised"] is None
        assert first_v["media"]["primary"]["kind"] == "RENDER"
        assert "prod.cosy.bmw.cloud" in first_v["media"]["primary"]["url"]

        # 2. Multi-metro cassettes (10001, 60601, 33101, 98101) validate against schema.
        for zip_code, expected_count in (("10001", 1), ("60601", 2), ("33101", 4), ("98101", 3)):
            m_res = await client.get(f"/api/v1/inventory/bmw/i5?zip={zip_code}&radius=50")
            assert m_res.status_code == 200
            m_data = m_res.json()
            inv_validator.validate(m_data)
            assert m_data["meta"]["returned"] == expected_count
            assert all(d["geo"]["precision"] == "EXACT" for d in m_data["dealers"].values())

        # 3. Neue Klasse i3 (orderStatus 3/4 -> IN_TRANSIT / IN_PRODUCTION) & iX3 (orderStatus 1/2/3).
        i3_res = await client.get("/api/v1/inventory/bmw/i3?zip=90210&radius=100")
        assert i3_res.status_code == 200
        i3_data = i3_res.json()
        inv_validator.validate(i3_data)
        assert i3_data["meta"]["returned"] == 12
        assert {v["availability"]["status"] for v in i3_data["vehicles"]} == {
            "IN_TRANSIT",
            "IN_PRODUCTION",
        }

        ix3_res = await client.get("/api/v1/inventory/bmw/ix3?zip=90210&radius=250")
        assert ix3_res.status_code == 200
        ix3_data = ix3_res.json()
        inv_validator.validate(ix3_data)
        assert ix3_data["meta"]["returned"] == 27
        assert {v["availability"]["status"] for v in ix3_data["vehicles"]} == {
            "IN_STOCK",
            "IN_TRANSIT",
        }

        # 4. Fairbanks AK 99701 empty cassette -> 200 with vehicles: [] and dealers: {}.
        emp_res = await client.get("/api/v1/inventory/bmw/i5?zip=99701&radius=50")
        assert emp_res.status_code == 200
        emp_data = emp_res.json()
        inv_validator.validate(emp_data)
        assert emp_data["vehicles"] == []
        assert emp_data["dealers"] == {}

        # 5. Upstream GraphQL error cassette -> 502 UPSTREAM_ERROR.
        err_res = await client.get("/api/v1/inventory/bmw/i7?zip=90210&radius=50")
        assert err_res.status_code == 502
        err_data = err_res.json()
        err_validator.validate(err_data)
        assert err_data["error"]["code"] == "UPSTREAM_ERROR"

        # 6. Standalone VIN-only detail with empty VIN index and NO ref parameter succeeds!
        app.state.container.vin_index.clear()
        vin_res = await client.get("/api/v1/vin/bmw/WBY63HG07VCY49603")
        assert vin_res.status_code == 200
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == "WBY63HG07VCY49603"
        assert vin_data["listing"]["modelSlug"] == "i5"
        assert vin_data["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert len(vin_data["media"]["angles"]) >= 4
        pkg_rows = [
            it["value"]
            for it in vin_data["items"]
            if it["section"] == "Options & packages" and it["label"] == "Package"
        ]
        # Repeated live BMW package rows are deduplicated cleanly.
        assert len(pkg_rows) == len(set(pkg_rows)) == 3

        # 7. Unlisted VIN cassette (BMW live INTERNAL_ERROR) -> 404 VIN_NOT_LISTED.
        nf_res = await client.get("/api/v1/vin/bmw/WBY63HG07VCY00000")
        assert nf_res.status_code == 404
        nf_data = nf_res.json()
        err_validator.validate(nf_data)
        assert nf_data["error"]["code"] == "VIN_NOT_LISTED"
        assert nf_res.headers["cache-control"] == "no-store"

        # 8. NFR-003: VIN injection payloads are rejected at validation with ZERO upstream calls.
        calls_before = len(transport.calls)
        for bad_vin in ('WBY73AW08"RFR8234', "WBY73AW08}RFR8234"):
            inj_res = await client.get(f"/api/v1/vin/bmw/{bad_vin}")
            assert inj_res.status_code == 422
            inj_data = inj_res.json()
            err_validator.validate(inj_data)
            assert inj_data["error"]["code"] == "VALIDATION_ERROR"
        assert len(transport.calls) == calls_before
