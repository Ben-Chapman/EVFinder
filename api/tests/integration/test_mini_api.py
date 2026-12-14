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

import json
from datetime import timedelta
from typing import Any

import pytest

from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest
from tests.support.cassettes import CassetteTransport, FaultKind, read_cassette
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


def _page_index(req: UpstreamRequest) -> int:
    body = req.json_body or {}
    return int(((body.get("variables") or {}).get("pagination") or {}).get("pageIndex", 0))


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
    # MINI's advertised price is never above MSRP (recorded rows: equal, or none sent).
    assert all(
        v["pricing"]["advertised"] <= v["msrp"] for v in vehicles if v["pricing"]["advertised"]
    )
    photos = [v["media"]["primary"]["url"] for v in vehicles if "primary" in v["media"]]
    assert photos and all(u.startswith(_IMAGE_HOST) for u in photos)
    dealers = body["dealers"]
    assert dealers and set(dealers) == {v["dealerCode"] for v in vehicles if v["dealerCode"]}
    for dealer in dealers.values():
        assert dealer["geo"]["precision"] == "EXACT", dealer


async def test_zip_without_new_stock_is_an_empty_result() -> None:
    app = build_app(transport=_transport(), enable=["mini"])

    async with asgi_client(app) as client:
        res = await client.get("/api/v1/inventory/mini/countryman-se-all4?zip=99701&radius=250")
        assert res.status_code == 200
        assert res.json()["vehicles"] == []


async def test_follow_up_page_failure_returns_partial_results_with_short_ttl() -> None:
    transport = _transport()
    transport.inject_fault(
        "status",
        host=MINI_HOST,
        status_code=503,
        predicate=lambda r: _page_index(r) == 2,
    )
    app = build_app(transport=transport, enable=["mini"], adapter_page_sizes={"mini": 24})

    async with asgi_client(app) as client:
        res = await client.get(SEARCH)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 24  # page 1 survives
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"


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


def _detail_transport(
    item: dict[str, Any] | None = None, *, body: bytes | None = None
) -> CassetteTransport:
    """Answer every VIN detail with ``body``, or the recorded detail row overlaid with ``item``."""
    if body is None:
        doc = json.loads(read_cassette("mini", "vin_detail.json"))
        doc["data"]["getInventoryByIdentifier"]["result"][0].update(item or {})
        body = json.dumps(doc).encode("utf-8")
    transport = CassetteTransport()
    transport.register_handler(MINI_HOST, lambda _r: json_response(body), make="mini")
    return transport


_REF = encode_detail_ref(model_slug="countryman-se-all4", model_year=2025)


@pytest.mark.parametrize(
    ("vin", "item"),
    [
        ("WMZ23GA01S7R00001", {"code": "25GA", "fuelType": "O"}),  # gas Countryman S ALL4
        ("WMZ33GA02S7R00002", {"code": "25JW", "fuelType": None}),  # Countryman JCW
        ("WBY63HG07VCY49603", {"code": "275T", "fuelType": "E"}),  # a BMW i5 VIN
    ],
)
@pytest.mark.parametrize("ref", [None, _REF])
async def test_non_countryman_se_vins_are_not_listed(
    vin: str, item: dict[str, Any], ref: str | None
) -> None:
    app = build_app(transport=_detail_transport({**item, "vin": vin}), enable=["mini"])

    async with asgi_client(app) as client:
        res = await client.get(f"/api/v1/vin/mini/{vin}", params={"ref": ref} if ref else None)
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert res.headers["cache-control"] == "no-store"


async def test_vin_detail_upstream_failures_map_to_404_502_504() -> None:
    internal_error = _detail_transport(body=read_cassette("bmw", "vin_not_found.json"))
    async with asgi_client(build_app(transport=internal_error, enable=["mini"])) as client:
        res = await client.get(f"/api/v1/vin/mini/{MINI_DETAIL_VIN}")
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "VIN_NOT_LISTED"

    faults: tuple[tuple[FaultKind, int], ...] = (("status", 502), ("timeout", 504))
    for kind, status in faults:
        transport = _transport()
        transport.inject_fault(kind, host=MINI_HOST, status_code=503)
        async with asgi_client(build_app(transport=transport, enable=["mini"])) as client:
            res = await client.get(f"/api/v1/vin/mini/{MINI_DETAIL_VIN}")
            assert res.status_code == status, kind
            assert res.headers["cache-control"] == "no-store"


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
