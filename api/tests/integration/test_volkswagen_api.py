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

"""Volkswagen ASGI integration tests: default-registry wiring over the offline cassette transport.

Covers the Wave 1 test matrix for MFR-VW: inventory and VIN routes, request budget, UPS-005 GSL
discovery (alert + backoff, fallback on a hung discovery), UPS-004 partial failure, challenge
handling, per-make cache TTL, CSP image hosts, and exact upstream dealer coordinates (UPS-011).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app, make_web_dir
from tests.support.euro_cassettes import (
    VW_BFF_HOST,
    VW_DISCOVERY_HOST,
    register_volkswagen_routes,
)

ID4_90210 = "/api/v1/inventory/volkswagen/id.4?zip=90210&radius=25"
ID4_99701 = "/api/v1/inventory/volkswagen/id.4?zip=99701&radius=50"
BUZZ_85711 = "/api/v1/inventory/volkswagen/id.buzz?zip=85711&radius=100"
PAGE_SIZE = {"volkswagen": 12}
# 90210 ID.4 cassettes: 12+12+12+12+2 = 50 rows; one falls outside 25 mi, so 49 survive.
EXPECTED_RETURNED = 49


def _vw_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_volkswagen_routes(transport)
    return transport


def _is_search(req: UpstreamRequest) -> bool:
    return urlsplit(req.url).path == "/bff/car/search"


def _page(req: UpstreamRequest) -> int:
    return int(parse_qs(urlsplit(req.url).query).get("page", ["1"])[0])


def _search_pages(transport: CassetteTransport) -> list[int]:
    return sorted(_page(r) for r in transport.requests_for(host=VW_BFF_HOST) if _is_search(r))


def _vw_app(transport: CassetteTransport, **kwargs: Any) -> Any:
    return build_app(
        transport=transport,
        enable=["volkswagen"],
        adapter_page_sizes=PAGE_SIZE,
        **kwargs,
    )


async def test_search_request_budget_discovery_and_per_make_cache_ttl() -> None:
    transport = _vw_transport()
    clock = FixedClock(FIXED_NOW)
    app = _vw_app(transport, clock=clock)

    async with asgi_client(app) as client:
        res = await client.get(ID4_90210)
        assert res.status_code == 200
        body = res.json()
        # Five pages of 12 rows: pageMax 5, deduplicated and trimmed to the 25 mi circle.
        assert _search_pages(transport) == [1, 2, 3, 4, 5]
        assert body["meta"]["totalReported"] == 50
        assert body["meta"]["returned"] == len(body["vehicles"]) == EXPECTED_RETURNED
        assert body["meta"]["complete"] is True
        assert all(v["modelYear"] == 2026 for v in body["vehicles"])
        assert all(v["distanceMiles"] <= 25.0 for v in body["vehicles"])
        assert res.headers["cache-control"] == "public, max-age=3600"
        # UPS-005: one discovery fetch on the cold start; the scrubbed key never reaches the client.
        assert transport.call_count(host=VW_DISCOVERY_HOST) == 1
        assert "TEST_SCRUBBED_VW_FEATURE_APP_KEY" not in res.text

        # Same search and a smaller radius in the same 25 mi bucket are served from cache.
        assert (await client.get(ID4_90210)).status_code == 200
        assert (await client.get(ID4_90210.replace("radius=25", "radius=20"))).status_code == 200
        assert transport.call_count(host=VW_BFF_HOST) == 5
        assert transport.call_count(host=VW_DISCOVERY_HOST) == 1

        # The adapter's 60 minute freshness ceiling: one second late re-fetches all five pages.
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        refreshed = await client.get(ID4_90210)
        assert refreshed.status_code == 200
        assert transport.call_count(host=VW_BFF_HOST) == 10


async def test_page_two_failure_returns_partial_results_with_short_ttl() -> None:
    transport = _vw_transport()
    transport.inject_fault(
        "status",
        host=VW_BFF_HOST,
        status_code=503,
        predicate=lambda r: _is_search(r) and _page(r) == 2,
    )
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(ID4_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 37  # pages 1, 3, 4, 5 survive: 38 rows, 37 unique VINs
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"
        assert (await client.get(ID4_90210)).status_code == 200
        assert transport.call_count(host=VW_BFF_HOST) == 5


async def test_malformed_200_page_is_counted_as_partial_results_with_short_ttl() -> None:
    # A page that answers HTTP 200 with non-JSON is a failed page (UPS-004): the adapter reports
    # MALFORMED_PAGE drift and the service must fold it into the partial-results warning + 5 min TTL.
    transport = _vw_transport()
    transport.inject_fault(
        "non_json",
        host=VW_BFF_HOST,
        predicate=lambda r: _is_search(r) and _page(r) == 2,
    )
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(ID4_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 37
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"
        assert (await client.get(ID4_90210)).status_code == 200
        assert transport.call_count(host=VW_BFF_HOST) == 5


async def test_challenge_html_is_502_and_never_cached() -> None:
    transport = _vw_transport()
    transport.inject_fault("challenge_403", host=VW_BFF_HOST, times=1)
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        blocked = await client.get(ID4_90210)
        assert blocked.status_code == 502
        assert blocked.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert blocked.headers["cache-control"] == "no-store"
        assert "Cloudflare" not in blocked.text and "Access Denied" not in blocked.text

        # The failure left nothing in the cache: the next request goes upstream and succeeds.
        recovered = await client.get(ID4_90210)
        assert recovered.status_code == 200
        assert recovered.json()["meta"]["returned"] == EXPECTED_RETURNED
        assert transport.call_count(host=VW_BFF_HOST) == 6


class _HangingDiscovery(CassetteTransport):
    """Cassette replay whose www.vw.com discovery fetch never returns."""

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        if request.url.startswith(f"https://{VW_DISCOVERY_HOST}/"):
            await asyncio.sleep(30)
        return await super().send(request, read_timeout=read_timeout)


async def test_hung_discovery_alerts_and_falls_back_to_the_configured_bff() -> None:
    transport = _HangingDiscovery()
    register_volkswagen_routes(transport)
    app = _vw_app(transport, adapter_read_timeouts={"volkswagen": 0.2})

    async with asgi_client(app) as client:
        loop = asyncio.get_running_loop()
        started = loop.time()
        res = await client.get(ID4_90210)
        assert loop.time() - started < 3
        assert res.status_code == 200
        assert res.json()["meta"]["returned"] == EXPECTED_RETURNED
        # Search still ran against the configured fallback host, not a cancelled/wedged upstream.
        assert _search_pages(transport) == [1, 2, 3, 4, 5]

    kinds = [event["driftKind"] for event in app.state.container.drift.events]
    assert "BFF_DISCOVERY_FAILED" in kinds

    # The 60 s backoff means a second search does not re-enter the hung discovery.
    async with asgi_client(app) as client:
        second = await client.get(BUZZ_85711)
    assert second.status_code == 200
    assert second.json()["meta"]["returned"] == 1


async def test_vin_detail_budget_not_listed_and_invalid_vin() -> None:
    transport = _vw_transport()
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        search = await client.get(ID4_90210)
        assert search.status_code == 200
        first = search.json()["vehicles"][0]
        vin, ref = first["vin"], first["detailRef"]
        assert vin == "1V2CRPE80TC001130"

        # Standalone URL-008 detail via detailRef works on a cold VIN index (no searcher data).
        app.state.container.vin_index.clear()
        calls_before = transport.call_count(host=VW_BFF_HOST)
        res = await client.get(f"/api/v1/vin/volkswagen/{vin}?ref={ref}")
        assert res.status_code == 200
        assert "TEST_SCRUBBED_VW_FEATURE_APP_KEY" not in res.text
        detail = res.json()
        assert detail["vin"] == vin
        assert detail["listing"]["modelSlug"] == "id.4"
        assert detail["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert detail["listing"]["links"]["onlineSales"].startswith(
            "https://www.galpinvolkswagenofthesanfernandovalley.com/inventory/"
        )
        assert len(detail["items"]) >= 12
        assert len(detail["media"]["angles"]) >= 5
        assert transport.call_count(host=VW_BFF_HOST) == calls_before + 1

        assert (await client.get(f"/api/v1/vin/volkswagen/{vin}?ref={ref}")).status_code == 200
        assert transport.call_count(host=VW_BFF_HOST) == calls_before + 1  # cached

        # Unlisted /bff/car/get (HTTP 500 "No car was found...") -> 404 VIN_NOT_LISTED, never cached.
        unlisted_ref = encode_detail_ref(
            model_slug="id.4",
            model_year=2026,
            dealer_code="USA00000VW000000",
            dealer_zip="90210",
        )
        unlisted = await client.get(f"/api/v1/vin/volkswagen/1V2DNPE80PC000000?ref={unlisted_ref}")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert unlisted.headers["cache-control"] == "no-store"

        calls = transport.call_count(host=VW_BFF_HOST)
        for bad in ("1V2CRPE80TC00113", '1V2CRPE80TC001130"', "1V2CRPE80TC001130}"):
            assert (await client.get(f"/api/v1/vin/volkswagen/{bad}")).status_code == 422
        assert transport.call_count(host=VW_BFF_HOST) == calls


async def test_csp_lists_registered_image_hosts(tmp_path: Path) -> None:
    transport = _vw_transport()
    app = _vw_app(transport, web_dir=make_web_dir(tmp_path))

    async with asgi_client(app) as client:
        csp = (await client.get("/")).headers["content-security-policy"]
        img_src = next(p for p in csp.split("; ") if p.startswith("img-src ")).split()[1:]
        manufacturer_hosts = {
            t for t in img_src if t.startswith("https://") and "cartocdn" not in t
        }
        assert manufacturer_hosts == set(app.state.container.registry.image_hosts())
        assert "https://media.volkswagen.com" in manufacturer_hosts


async def test_dealers_carry_exact_upstream_coordinates() -> None:
    transport = _vw_transport()
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        body: dict[str, Any] = (await client.get(ID4_90210)).json()

    dealers = body["dealers"]
    referenced = {v["dealerCode"] for v in body["vehicles"] if v["dealerCode"]}
    assert dealers and set(dealers) == referenced
    for dealer in dealers.values():
        assert dealer["city"] and dealer["state"] and dealer["zip"] and dealer["phone"]
        assert dealer["geo"]["precision"] == "EXACT", dealer


async def test_fairbanks_has_no_inventory() -> None:
    transport = _vw_transport()
    app = _vw_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(ID4_99701)
        assert res.status_code == 200
        body = res.json()
        assert body["vehicles"] == []
        assert body["dealers"] == {}
        assert body["meta"]["complete"] is True
