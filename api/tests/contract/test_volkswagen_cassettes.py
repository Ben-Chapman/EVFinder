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

"""Offline Volkswagen cassette contract tests validated against api.schema.json ([TST-003], [MFR-VW], [UPS-005], [RES-001], [API-003], [API-004])."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.adapters.volkswagen import VolkswagenAdapter, carid_to_bff_key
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


def _vw_cassette_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
    lower_hdrs = {k.lower() for k in req.headers}
    assert "referer" not in lower_hdrs
    assert "origin" not in lower_hdrs
    assert "user-agent" not in lower_hdrs

    # 1. UPS-005 BFF host + featureAppApiKey discovery page.
    if req.url == "https://www.vw.com/en/inventory.html":
        return UpstreamResponse(
            200,
            {"content-type": "text/html;charset=utf-8"},
            load_cassette_bytes("volkswagen/discovery_inventory.html"),
        )

    parsed = urlsplit(req.url)
    assert parsed.netloc == "v3-128-1.gsl.feature-app.io"
    qs = parse_qs(parsed.query)
    assert qs.get("oneapiKey") == ["TEST_SCRUBBED_VW_FEATURE_APP_KEY"]

    # 2. Live onehub BFF vehicle detail (/bff/car/get?key=...).
    if parsed.path == "/bff/car/get":
        key = qs["key"][0]
        if key == carid_to_bff_key("USA22507VW260090"):
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("volkswagen/vin_detail.json"),
            )
        return UpstreamResponse(
            500,
            {"content-type": "application/json"},
            load_cassette_bytes("volkswagen/vin_not_found.json"),
        )

    assert parsed.path == "/bff/car/search"
    model_code = qs["t_model"][0]
    page = int(qs["page"][0])
    lat_str, lon_str, km_str = qs["t_geo"][0].split(",")
    lat = float(lat_str)
    _ = float(lon_str)
    radius_km = int(km_str)

    # 3. ID. Buzz (BQII): Tucson AZ 85711 -> live MY2025 cassette; 90210 -> fault trigger for 502 test.
    if model_code == "BQII":
        if 32.1 <= lat <= 32.3:  # 85711 (Tucson, AZ)
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("volkswagen/idbuzz_85711_p1.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("volkswagen/upstream_error.json"),
        )

    assert model_code == "BQIE"
    assert radius_km >= 41

    # Route by offline ZCTA centroid latitude from data/geo/zip5.csv.gz.
    if 34.0 <= lat <= 34.2:  # 90210 (Beverly Hills, CA) - 5 pages
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"volkswagen/id4_90210_p{page}.json"),
        )
    if 40.7 <= lat <= 40.8:  # 10001 (New York, NY) - multi-year MY2025 + MY2026
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("volkswagen/id4_10001_p1.json"),
        )
    if 41.8 <= lat <= 42.0:  # 60601 (Chicago, IL)
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("volkswagen/id4_60601_p1.json"),
        )
    if 25.7 <= lat <= 25.9:  # 33101 (Miami, FL) - 3 pages
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"volkswagen/id4_33101_p{page}.json"),
        )
    if 47.5 <= lat <= 47.7:  # 98101 (Seattle, WA) - 2 pages
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes(f"volkswagen/id4_98101_p{page}.json"),
        )
    return UpstreamResponse(
        200,
        {"content-type": "application/json"},
        load_cassette_bytes("volkswagen/id4_99701_empty.json"),
    )


async def test_vw_discovery_multipage_multiyear_metros_idbuzz_empty_error_and_detail_cassettes(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = RecordingTransport(_vw_cassette_handler)
    adapter = VolkswagenAdapter()
    # Run UPS-005 HTML discovery against the recorded scrubbed inventory.html fixture.
    disc_host, disc_key = await adapter.discover_bff_config(transport=transport, clock=fixed_clock)
    assert disc_host == "v3-128-1.gsl.feature-app.io"
    assert disc_key == "TEST_SCRUBBED_VW_FEATURE_APP_KEY"

    app = create_app(
        settings=make_test_settings(),
        catalog=_enable_make(catalog, "volkswagen"),
        clock=fixed_clock,
        transport=transport,
        registry=AdapterRegistry([adapter]),
    )

    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    err_validator = schema_validator(api_schema, "ErrorEnvelope")

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. 5-page 90210 ID.4 search replays all 5 pages, filters out MY2023 leftover on p3,
        #    trims km->mile boundary to <= 25.0 mi, and never leaks the API key to the response.
        calls_before = len(transport.calls)
        inv_res = await client.get("/api/v1/inventory/volkswagen/id.4?zip=90210&radius=25")
        assert inv_res.status_code == 200
        assert "TEST_SCRUBBED_VW_FEATURE_APP_KEY" not in inv_res.text
        inv_data = inv_res.json()
        inv_validator.validate(inv_data)
        assert len(transport.calls) - calls_before == 5
        assert inv_data["meta"]["complete"] is True
        assert inv_data["meta"]["totalReported"] == 50
        assert inv_data["meta"]["returned"] == len(inv_data["vehicles"]) >= 40
        assert all(v["modelYear"] >= 2025 for v in inv_data["vehicles"])
        assert all(v["distanceMiles"] <= 25.0 for v in inv_data["vehicles"])

        # Distance sort verified in request query; dealer city/state/zip/phone/EXACT geo verified.
        first_qs = parse_qs(urlsplit(transport.calls[calls_before].url).query)
        assert first_qs["sort"] == ["DISTANCE"]
        assert first_qs["sortdirection"] == ["ASC"]
        referenced = {v["dealerCode"] for v in inv_data["vehicles"] if v["dealerCode"]}
        assert set(inv_data["dealers"].keys()) == referenced
        for dlr in inv_data["dealers"].values():
            assert dlr["city"] and dlr["state"] and dlr["zip"] and dlr["phone"]
            assert dlr["geo"]["precision"] == "EXACT"

        first_v = inv_data["vehicles"][0]
        assert first_v["links"]["onlineSales"].startswith("https://")
        assert first_v["media"]["primary"]["kind"] == "RENDER"
        assert "media.volkswagen.com" in first_v["media"]["primary"]["url"]

        # 2. NYC 10001 multi-year cassette returns both MY2025 and MY2026 ID.4s in one call.
        ny_res = await client.get("/api/v1/inventory/volkswagen/id.4?zip=10001&radius=50")
        assert ny_res.status_code == 200
        ny_data = ny_res.json()
        inv_validator.validate(ny_data)
        assert {v["modelYear"] for v in ny_data["vehicles"]} == {2025, 2026}

        # 3. Additional US metros (60601 Chicago, 33101 Miami, 98101 Seattle) validate against schema.
        for zip_code, min_expected in (("60601", 5), ("33101", 20), ("98101", 15)):
            m_res = await client.get(f"/api/v1/inventory/volkswagen/id.4?zip={zip_code}&radius=25")
            assert m_res.status_code == 200
            m_data = m_res.json()
            inv_validator.validate(m_data)
            assert m_data["meta"]["returned"] >= min_expected

        # 4. ID. Buzz (BQII) live MY2025 cassette near Tucson AZ 85711.
        buzz_res = await client.get("/api/v1/inventory/volkswagen/id.buzz?zip=85711&radius=100")
        assert buzz_res.status_code == 200
        buzz_data = buzz_res.json()
        inv_validator.validate(buzz_data)
        assert buzz_data["meta"]["returned"] == 1
        assert buzz_data["vehicles"][0]["modelYear"] == 2025
        assert buzz_data["vehicles"][0]["modelSlug"] == "id.buzz"

        # 5. Fairbanks AK 99701 empty cassette -> 200 with vehicles: [] and dealers: {}.
        emp_res = await client.get("/api/v1/inventory/volkswagen/id.4?zip=99701&radius=50")
        assert emp_res.status_code == 200
        emp_data = emp_res.json()
        inv_validator.validate(emp_data)
        assert emp_data["vehicles"] == []
        assert emp_data["dealers"] == {}

        # 6. Upstream BFF error cassette -> 502 UPSTREAM_ERROR.
        err_res = await client.get("/api/v1/inventory/volkswagen/id.buzz?zip=90210&radius=50")
        assert err_res.status_code == 502
        err_data = err_res.json()
        err_validator.validate(err_data)
        assert err_data["error"]["code"] == "UPSTREAM_ERROR"

        # 7. Standalone URL-008 detail via detailRef (with cleared VIN index!) succeeds against /bff/car/get!
        detail_ref = first_v["detailRef"]
        assert first_v["vin"] == "1V2CRPE80TC001130"
        app.state.container.vin_index.clear()
        vin_res = await client.get(f"/api/v1/vin/volkswagen/1V2CRPE80TC001130?ref={detail_ref}")
        assert vin_res.status_code == 200
        assert "TEST_SCRUBBED_VW_FEATURE_APP_KEY" not in vin_res.text
        vin_data = vin_res.json()
        vin_validator.validate(vin_data)
        assert vin_data["vin"] == "1V2CRPE80TC001130"
        assert vin_data["listing"]["modelSlug"] == "id.4"
        assert vin_data["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert vin_data["listing"]["links"]["onlineSales"].startswith(
            "https://www.galpinvolkswagenofthesanfernandovalley.com/inventory/"
        )
        assert len(vin_data["items"]) >= 12
        assert len(vin_data["media"]["angles"]) >= 5

        # 8. Unlisted vehicle (/bff/car/get HTTP 500 "No car was found for this car ID.") -> 404 VIN_NOT_LISTED.
        unlisted_ref = encode_detail_ref(
            model_slug="id.4",
            model_year=2026,
            dealer_code="USA00000VW000000",
            dealer_zip="90210",
        )
        nf_res = await client.get(f"/api/v1/vin/volkswagen/1V2DNPE80PC000000?ref={unlisted_ref}")
        assert nf_res.status_code == 404
        nf_data = nf_res.json()
        err_validator.validate(nf_data)
        assert nf_data["error"]["code"] == "VIN_NOT_LISTED"
        assert nf_res.headers["cache-control"] == "no-store"
