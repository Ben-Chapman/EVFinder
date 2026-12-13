# Copyright (C) 2023 - 2026 Ben Chapman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""MINI USA inventory and VIN routes over the scrubbed cassettes (MFR-MINI).

Covers pagination and request budget, cache TTL, BEV-only results, advertised price, hotlinked
dealer photos, exact dealer coordinates, VIN detail / not-listed / invalid VIN, and the
challenge guard.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from evfinder.clock import FixedClock
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app
from tests.support.euro_cassettes import json_response
from tests.support.mini_cassettes import (
    MINI_DETAIL_VIN,
    MINI_HOST,
    MINI_PAGE_SIZE,
    MINI_UNLISTED_VIN,
    register_mini_routes,
)

SEARCH = "/api/v1/inventory/mini/countryman-se-all4?zip=90210&radius=25"
_IMAGE_HOST = "https://mini.assets.shiftdigitalinventory.com/"


def _transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_mini_routes(transport)
    return transport


def _search_pages(transport: CassetteTransport) -> list[int]:
    return sorted(
        int(body["variables"]["pagination"]["pageIndex"])
        for r in transport.requests_for(host=MINI_HOST)
        if (body := r.json_body or {}).get("operationName") == "GetInventory"
    )


async def test_paged_search_budget_bev_only_rows_and_cache_ttl() -> None:
    transport = _transport()
    clock = FixedClock(FIXED_NOW)
    app = build_app(
        transport=transport,
        enable=["mini"],
        adapter_page_sizes={"mini": MINI_PAGE_SIZE},
        clock=clock,
    )

    async with asgi_client(app) as client:
        res = await client.get(SEARCH)
        assert res.status_code == 200
        body: dict[str, Any] = res.json()
        reported = body["meta"]["totalReported"]
        assert _search_pages(transport) == list(range(1, -(-reported // MINI_PAGE_SIZE) + 1))
        vehicles = body["vehicles"]
        assert vehicles and len({v["vin"] for v in vehicles}) == len(vehicles)
        assert {v["modelSlug"] for v in vehicles} == {"countryman-se-all4"}
        assert all(v["vin"].startswith("WMZ") for v in vehicles)
        assert res.headers["cache-control"] == "public, max-age=3600"

        calls = transport.call_count(host=MINI_HOST)
        assert (await client.get(SEARCH)).status_code == 200
        assert transport.call_count(host=MINI_HOST) == calls

        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(SEARCH)).status_code == 200
        assert transport.call_count(host=MINI_HOST) == 2 * calls


async def test_rows_carry_advertised_price_dealer_photos_and_exact_dealer_geo() -> None:
    app = build_app(transport=_transport(), enable=["mini"])  # production default: one big page

    async with asgi_client(app) as client:
        body: dict[str, Any] = (await client.get(SEARCH)).json()

    vehicles = body["vehicles"]
    assert any(v["pricing"]["advertised"] for v in vehicles)
    assert all(v["msrp"] for v in vehicles)
    photos = [v["media"]["primary"]["url"] for v in vehicles if "primary" in v["media"]]
    assert photos and all(u.startswith(_IMAGE_HOST) for u in photos)
    dealers = body["dealers"]
    assert dealers and set(dealers) == {v["dealerCode"] for v in vehicles if v["dealerCode"]}
    for dealer in dealers.values():
        assert dealer["geo"]["precision"] == "EXACT", dealer


async def test_nearest_dealer_fallback_beyond_radius_is_an_empty_result() -> None:
    # MINI answers a dealer-less radius with the nearest dealer's stock (259 mi from 99701).
    app = build_app(transport=_transport(), enable=["mini"])

    async with asgi_client(app) as client:
        res = await client.get("/api/v1/inventory/mini/countryman-se-all4?zip=99701&radius=250")
        assert res.status_code == 200
        assert res.json()["vehicles"] == []


async def test_vin_detail_not_listed_and_invalid_vin() -> None:
    transport = _transport()
    app = build_app(transport=transport, enable=["mini"])

    async with asgi_client(app) as client:
        res = await client.get(f"/api/v1/vin/mini/{MINI_DETAIL_VIN}")
        assert res.status_code == 200
        body = res.json()
        assert body["vin"] == MINI_DETAIL_VIN
        assert body["media"]["primary"]["url"].startswith(_IMAGE_HOST)

        unlisted = await client.get(f"/api/v1/vin/mini/{MINI_UNLISTED_VIN}")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"

        calls = transport.call_count(host=MINI_HOST)
        assert (await client.get('/api/v1/vin/mini/WMZ53GA0"S7R64823')).status_code == 422
        assert transport.call_count(host=MINI_HOST) == calls


async def test_challenge_html_is_502_and_never_cached() -> None:
    transport = _transport()
    transport.inject_fault("challenge_403", host=MINI_HOST, times=1)
    app = build_app(transport=transport, enable=["mini"])

    async with asgi_client(app) as client:
        blocked = await client.get(SEARCH)
        assert blocked.status_code == 502
        assert blocked.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert "Access Denied" not in blocked.text

        # The failure left nothing in the cache: the next request goes upstream and succeeds.
        assert (await client.get(SEARCH)).status_code == 200


async def test_graphql_errors_only_payload_is_a_502() -> None:
    transport = CassetteTransport()
    transport.register_handler(
        MINI_HOST,
        lambda _r: json_response(read_cassette("mini", "upstream_error.json")),
        make="mini",
    )
    app = build_app(transport=transport, enable=["mini"])

    async with asgi_client(app) as client:
        broken = await client.get(SEARCH)
        assert broken.status_code == 502
        assert broken.headers["cache-control"] == "no-store"
