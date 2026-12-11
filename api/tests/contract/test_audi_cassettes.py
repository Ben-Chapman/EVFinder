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

"""Offline Audi cassette contract tests validated against api.schema.json ([TST-003], [MFR-AUD], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import httpx2

from evfinder.adapters.audi import AudiAdapter
from evfinder.adapters.base import AdapterRegistry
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


def _enable_make(catalog: Catalog, slug: str) -> Catalog:
    makes = tuple(
        replace(m, enabled=True, notice=None) if m.slug == slug else m for m in catalog.makes
    )
    return replace(catalog, makes=makes)


def _audi_cassette_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
    assert req.url == "https://omnigraph.audi.com/graphql"
    assert req.headers.get("apollographql-client-name") == "audiusa"
    assert req.headers.get("apollographql-client-version") == "1.0.0"

    variables = (req.json_body or {}).get("variables") or {}
    sp = variables.get("searchParameter") or {}
    crit_by_id = {c["id"]: c["items"] for c in (sp.get("criteria") or [])}

    # 1. VIN detail lookup via t_vin criterion.
    if "t_vin" in crit_by_id:
        vin = crit_by_id["t_vin"][0]
        if vin == "WA1D4BGF1VA002329":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("audi/vin_detail.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/vin_not_found.json"),
        )

    # 2. Multi-year RS e-tron GT cassette.
    if crit_by_id.get("model-range") == ["rsetrongt"]:
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/rsetrongt_90210_multiyear.json"),
        )

    # 3. Upstream GraphQL VTP error trigger (q8-etron used as fault trigger in contract test).
    if crit_by_id.get("model-range") == ["q8etron"]:
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/upstream_error.json"),
        )

    geo = sp.get("geo") or {}
    lat = float(geo.get("latitude", 0.0))
    offset = int((sp.get("paging") or {}).get("offset", 0))

    # Route by offline ZCTA centroid latitude from data/geo/zip5.csv.gz.
    if 34.0 <= lat <= 34.2:  # 90210 (Beverly Hills, CA)
        page_num = (offset // 48) + 1
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"audi/q6etron_90210_p{page_num}.json"),
        )
    if 40.7 <= lat <= 40.8:  # 10001 (New York, NY)
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/q6etron_10001_p1.json"),
        )
    if 41.8 <= lat <= 42.0:  # 60601 (Chicago, IL)
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/q6etron_60601_p1.json"),
        )
    if 25.7 <= lat <= 25.9:  # 33101 (Miami, FL)
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/q6etron_33101_p1.json"),
        )
    if 47.5 <= lat <= 47.7:  # 98101 (Seattle, WA)
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("audi/q6etron_98101_p1.json"),
        )
    return UpstreamResponse(
        200,
        {"content-type": "application/json"},
        load_cassette_bytes("audi/q6etron_99701_empty.json"),
    )


async def test_audi_multipage_multiyear_metros_empty_error_and_vin_cassettes(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = RecordingTransport(_audi_cassette_handler)
    app = create_app(
        settings=make_test_settings(),
        catalog=_enable_make(catalog, "audi"),
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([AudiAdapter()]),
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. 3-page 90210 Q6 e-tron search replays 3 pages (48 + 48 + 11 = 107).
        inv_res = await client.get("/api/v1/inventory/audi/q6-etron?zip=90210&radius=25")
        assert inv_res.status_code == 200
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert len(transport.calls) == 3
        assert inv_data["meta"]["complete"] is True
        assert inv_data["meta"]["totalReported"] == 107
        assert inv_data["meta"]["returned"] == len(inv_data["vehicles"]) == 107
        assert inv_data["meta"]["years"] == [2025, 2026, 2027]

        # Distance sort verified in request and response; every dealerCode resolves.
        first_call_vars = (transport.calls[0].json_body or {})["variables"]
        assert first_call_vars["searchParameter"]["sort"] == {
            "id": "BY_DISTANCE",
            "direction": "ASC",
        }
        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced

        first_v = inv_data["vehicles"][0]
        assert first_v["links"]["dealerVehiclePage"].startswith("https://")
        assert first_v["media"]["primary"]["kind"] == "RENDER"
        assert "mediaservice.audi.com" in first_v["media"]["primary"]["url"]
        assert "mimetype=image/webp" in first_v["media"]["primary"]["url"]

        # 2. Multi-metro cassettes (10001, 60601, 33101, 98101) validate against schema.
        for zip_code, expected_min in (("10001", 5), ("60601", 8), ("33101", 20), ("98101", 15)):
            m_res = await client.get(f"/api/v1/inventory/audi/q6-etron?zip={zip_code}&radius=50")
            assert m_res.status_code == 200
            m_data = m_res.json()
            inv_validator.validate(m_data)
            assert m_data["meta"]["returned"] >= expected_min

        # 3. Multi-year RS e-tron GT cassette returns both MY2026 and MY2027 in one call.
        rs_res = await client.get("/api/v1/inventory/audi/rs-etron-gt?zip=90210&radius=100")
        assert rs_res.status_code == 200
        rs_data = rs_res.json()
        inv_validator.validate(rs_data)
        assert {v["modelYear"] for v in rs_data["vehicles"]} == {2026, 2027}

        # 4. Fairbanks AK 99701 empty cassette -> 200 with vehicles: [] and dealers: {}.
        emp_res = await client.get("/api/v1/inventory/audi/q6-etron?zip=99701&radius=50")
        assert emp_res.status_code == 200
        emp_data = emp_res.json()
        inv_validator.validate(emp_data)
        assert emp_data["vehicles"] == []
        assert emp_data["dealers"] == {}

        # 5. Upstream VTP GraphQL error cassette -> 502 UPSTREAM_ERROR.
        err_res = await client.get("/api/v1/inventory/audi/q8-etron?zip=90210&radius=50")
        assert err_res.status_code == 502
        err_data = err_res.json()
        err_validator.validate(err_data)
        assert err_data["error"]["code"] == "UPSTREAM_ERROR"

        # 6. Standalone VIN-only detail with empty VIN index and NO ref parameter succeeds!
        app.state.container.vin_index.clear()
        vin_res = await client.get("/api/v1/vin/audi/WA1D4BGF1VA002329")
        assert vin_res.status_code == 200
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == "WA1D4BGF1VA002329"
        assert vin_data["listing"]["modelSlug"] == "q6-sportback-etron"
        assert vin_data["listing"]["availability"]["date"] is None
        assert len(vin_data["items"]) >= 8

        # 7. Unlisted VIN cassette -> 404 VIN_NOT_LISTED with Cache-Control: no-store.
        nf_res = await client.get("/api/v1/vin/audi/WA114BGF0VA999999")
        assert nf_res.status_code == 404
        assert nf_res.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert nf_res.headers["cache-control"] == "no-store"
