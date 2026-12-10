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

"""Chevrolet-specific ASGI integration over offline GM AEC cassettes ([MFR-CHE], [UPS-003], [RES-009], [CAT-005])."""

from __future__ import annotations

import asyncio
import copy
import json
from typing import Any

import httpx2

from evfinder.adapters.gm_aec import CHEVROLET_CONFIG
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.normalize.geo import GeoResolver
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import (
    REPO_ROOT,
    RecordingTransport,
    json_upstream_response,
    make_test_settings,
    schema_validator,
)
from tests.support.cassettes import read_cassette
from tests.support.gm_cassettes import CHEVROLET_CASSETTES, page_index
from tests.support.gm_harness import FIXED_NOW, assert_inventory_wire, body_of, gm_harness

MAKE = "chevrolet"
GEO = GeoResolver.from_dir(REPO_ROOT / "data" / "geo")
EQUINOX_VIN = "3GN7DMRP0TS193541"


async def test_equinox_facets_resolve_marketing_colors_across_two_multi_year_pages(
    api_schema: dict[str, Any],
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(CHEVROLET_CASSETTES) as h:
        res = await h.client.get("/api/v1/inventory/chevrolet/equinox-ev?zip=90210&radius=100")
        assert res.status_code == 200
        data = res.json()
        assert_inventory_wire(data, validator, image_hosts=CHEVROLET_CONFIG.image_hosts, geo=GEO)
        assert data["meta"]["returned"] == data["meta"]["totalReported"] == 40
        assert {v["modelYear"] for v in data["vehicles"]} == {2026, 2027}
        assert all(v["exteriorColor"] and v["interiorColor"] for v in data["vehicles"])
        assert "Sterling Gray Metallic" in {v["exteriorColor"] for v in data["vehicles"]}
        assert h.transport.call_count(make=MAKE) == 3


async def test_central_stock_without_a_dealer_is_in_transit_and_dealerless(
    api_schema: dict[str, Any],
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(CHEVROLET_CASSETTES) as h:
        res = await h.client.get("/api/v1/inventory/chevrolet/equinox-ev?zip=59001&radius=100")
        data = res.json()
        assert_inventory_wire(data, validator, image_hosts=CHEVROLET_CONFIG.image_hosts, geo=GEO)
        unassigned = [v for v in data["vehicles"] if v["dealerCode"] is None]
        assert [v["availability"]["status"] for v in unassigned] == ["IN_TRANSIT"]
        assert unassigned[0]["availability"]["date"] == "2026-12-15"
        assert set(data["dealers"]) == {
            v["dealerCode"] for v in data["vehicles"] if v["dealerCode"]
        }


async def test_equinox_detail_reports_range_in_miles_and_drops_placeholder_mpge() -> None:
    async with gm_harness(CHEVROLET_CASSETTES) as h:
        res = await h.client.get(f"/api/v1/vin/chevrolet/{EQUINOX_VIN}")
        assert res.status_code == 200
        items = {(i["section"], i["label"]): i["value"] for i in res.json()["items"]}
        assert items[("Drivetrain & range", "EPA Est. Range")] == "319 miles"
        assert ("Drivetrain & range", "MPG") not in items  # range is miles, never an MPG label
        # Upstream reports a bogus 10 MPG economy for the Equinox EV; it must not surface.
        assert not any(value.startswith("10 MPGe") for value in items.values())


async def test_page_cap_stops_at_fifty_pages_with_bounded_concurrency_and_nearest_first() -> None:
    template = json.loads(read_cassette(MAKE, "silverado_ev_90210_p1.json"))["data"]["hits"][0]
    facets = read_cassette(MAKE, "silverado_ev_90210_facets.json")
    total = 2_400  # 120 pages of 20; the hard cap is 50 (UPS-003)
    in_flight = 0
    peak = 0

    async def handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        try:
            await asyncio.sleep(0.001)
            if req.url.endswith("/vehicles/facets"):
                return UpstreamResponse(200, {"content-type": "application/json"}, facets)
            idx = page_index(body_of(req)["pagination"])
            hits = []
            for i in range(20):
                hit = copy.deepcopy(template)
                hit["id"] = f"1GC403ED5VU{idx * 20 + i:06d}"
                hits.append(hit)
            return json_upstream_response(
                {
                    "data": {
                        "count": total,
                        "hits": hits,
                        "pagination": {"size": 20, "nextPageToken": f"cursor-{idx}"},
                    },
                    "status": "SUCCESS",
                }
            )
        finally:
            in_flight -= 1

    transport = RecordingTransport(handler)
    app = create_app(
        settings=make_test_settings(), clock=FixedClock(FIXED_NOW), transport=transport
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/chevrolet/silverado-ev?zip=90210&radius=100")
    assert res.status_code == 200
    data = res.json()
    assert peak <= 4
    searches = [r for r in transport.calls if r.url.endswith("/vehicles/search")]
    assert len(searches) == 50 and len(transport.calls) == 51  # 50 pages + facets
    assert data["meta"]["complete"] is False
    assert data["meta"]["returned"] == len(data["vehicles"]) == 1_000
    cap = next(w for w in data["meta"]["warnings"] if w["code"] == "PAGE_CAP")
    assert cap["params"] == {"returned": 1_000, "distanceOrdered": True}
    # Distance order is requested (so the cap keeps the nearest vehicles), never silently dropped.
    assert all(body_of(r)["sort"] == {"name": "distance", "order": "ASC"} for r in searches)
    # Pages 3..50 use the Elasticsearch offset so they can fan out concurrently.
    offsets = sorted(
        body_of(r)["pagination"]["from"] for r in searches if "from" in body_of(r)["pagination"]
    )
    assert offsets == [(p - 1) * 20 for p in range(3, 51)]
