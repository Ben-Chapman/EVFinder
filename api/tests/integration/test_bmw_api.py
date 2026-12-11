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

"""BMW ASGI integration tests: default-registry wiring over the offline cassette transport.

Covers the Wave 1 test matrix for MFR-BMW: inventory + VIN routes, request budget, cache TTL,
partial failure (UPS-004), upstream error and challenge handling, GraphQL variables-only requests
(no ZIP/VIN interpolation), CSP image hosts, the showcase-enabled i3/iX3 now searching real
inventory, a synthetic-disabled CAT-005 model, and exact upstream dealer coordinates (UPS-011).
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from evfinder.app import create_app
from evfinder.catalog.loader import load_catalog
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest
from tests.conftest import CATALOG_DIR, make_test_settings
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.catalog_overrides import with_model_disabled
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app, make_web_dir
from tests.support.euro_cassettes import (
    BMW_DETAIL_VIN,
    BMW_HOST,
    json_response,
    register_bmw_routes,
)

I5_90210 = "/api/v1/inventory/bmw/i5?zip=90210&radius=50"
PAGE_SIZE = {"bmw": 24}  # the 90210 i5 stock was recorded as three 24-row pages


def _bmw_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_bmw_routes(transport)
    return transport


def _is_search(req: UpstreamRequest) -> bool:
    return (req.json_body or {}).get("operationName") == "GetInventory"


def _page_index(req: UpstreamRequest) -> int:
    return int(((req.json_body or {})["variables"]["pagination"])["pageIndex"])


def _search_pages(transport: CassetteTransport) -> list[int]:
    return sorted(_page_index(r) for r in transport.requests_for(host=BMW_HOST) if _is_search(r))


def _bmw_app(transport: CassetteTransport, **kwargs: Any) -> Any:
    return build_app(
        transport=transport,
        enable=["bmw"],
        adapter_page_sizes=PAGE_SIZE,
        **kwargs,
    )


async def test_search_request_budget_and_per_make_cache_ttl() -> None:
    transport = _bmw_transport()
    clock = FixedClock(FIXED_NOW)
    app = _bmw_app(transport, clock=clock)

    async with asgi_client(app) as client:
        res = await client.get(I5_90210)
        assert res.status_code == 200
        body = res.json()
        # 64 rows reported at 24 per page: exactly three pages; upstream page overlap dedupes by VIN.
        assert _search_pages(transport) == [1, 2, 3]
        assert body["meta"]["totalReported"] == 64
        assert body["meta"]["returned"] == len(body["vehicles"]) == 45
        assert body["meta"]["years"] == [2025, 2026, 2027]
        assert {v["modelSlug"] for v in body["vehicles"]} == {"i5"}
        assert res.headers["cache-control"] == "public, max-age=3600"

        # Same search and a smaller radius in the same 50 mi bucket are served from cache.
        assert (await client.get(I5_90210)).status_code == 200
        assert (await client.get(I5_90210.replace("radius=50", "radius=40"))).status_code == 200
        assert transport.call_count(host=BMW_HOST) == 3

        # The adapter's 60 minute freshness ceiling: one second late re-fetches all three pages.
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(I5_90210)).status_code == 200
        assert transport.call_count(host=BMW_HOST) == 6


async def test_default_page_size_serves_all_vehicles_in_one_request() -> None:
    transport = _bmw_transport()
    app = build_app(transport=transport, enable=["bmw"])  # production default: one 2000-row page

    async with asgi_client(app) as client:
        res = await client.get(I5_90210)
        assert res.status_code == 200
        assert res.json()["meta"]["returned"] == 45
        assert _search_pages(transport) == [1]


async def test_requests_are_graphql_variables_only_and_never_interpolate_input() -> None:
    transport = _bmw_transport()
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        assert (await client.get(I5_90210)).status_code == 200
        assert (await client.get(f"/api/v1/vin/bmw/{BMW_DETAIL_VIN}")).status_code == 200

    for req in transport.requests_for(host=BMW_HOST):
        body = req.json_body or {}
        query = str(body["query"])
        assert "90210" not in query and BMW_DETAIL_VIN not in query
        assert body["operationName"] in {"GetInventory", "GetInventoryByIdentifier"}
        assert not {"origin", "referer"} & {h.lower() for h in req.headers}


async def test_page_two_failure_returns_partial_results_with_short_ttl() -> None:
    transport = _bmw_transport()
    transport.inject_fault(
        "status",
        host=BMW_HOST,
        status_code=503,
        predicate=lambda r: _is_search(r) and _page_index(r) == 2,
    )
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(I5_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 33  # pages 1 and 3 survive: 40 rows, 33 unique VINs
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"
        assert (await client.get(I5_90210)).status_code == 200
        assert transport.call_count(host=BMW_HOST) == 3


async def test_challenge_html_is_502_and_never_cached() -> None:
    transport = _bmw_transport()
    transport.inject_fault("challenge_403", host=BMW_HOST, times=1)
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        blocked = await client.get(I5_90210)
        assert blocked.status_code == 502
        assert blocked.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert "Cloudflare" not in blocked.text and "Access Denied" not in blocked.text

        # The failure left nothing in the cache: the next request goes upstream and succeeds.
        recovered = await client.get(I5_90210)
        assert recovered.status_code == 200
        assert recovered.json()["meta"]["returned"] == 45


async def test_graphql_errors_only_payload_is_a_502() -> None:
    transport = CassetteTransport()
    transport.register_handler(
        BMW_HOST,
        lambda _r: json_response(read_cassette("bmw", "upstream_error.json")),
        make="bmw",
    )
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        broken = await client.get(I5_90210)
        assert broken.status_code == 502
        assert broken.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert broken.headers["cache-control"] == "no-store"


async def test_vin_detail_budget_not_listed_and_invalid_vin() -> None:
    transport = _bmw_transport()
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(f"/api/v1/vin/bmw/{BMW_DETAIL_VIN}")
        assert res.status_code == 200
        assert res.json()["listing"]["modelSlug"] == "i5"
        assert transport.call_count(host=BMW_HOST) == 1
        assert (await client.get(f"/api/v1/vin/bmw/{BMW_DETAIL_VIN}")).status_code == 200
        assert transport.call_count(host=BMW_HOST) == 1  # cached

        unlisted = await client.get("/api/v1/vin/bmw/WBY63HG07VCY00000")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert unlisted.headers["cache-control"] == "no-store"

        calls = transport.call_count(host=BMW_HOST)
        for bad in ("WBY63HG07VCY4960", 'WBY63HG07VCY4960"', "WBY63HG07VCY4960}"):
            assert (await client.get(f"/api/v1/vin/bmw/{bad}")).status_code == 422
        assert transport.call_count(host=BMW_HOST) == calls


async def test_csp_lists_registered_image_hosts(tmp_path: Path) -> None:
    transport = _bmw_transport()
    app = build_app(transport=transport, web_dir=make_web_dir(tmp_path))

    async with asgi_client(app) as client:
        csp = (await client.get("/")).headers["content-security-policy"]
        img_src = next(p for p in csp.split("; ") if p.startswith("img-src ")).split()[1:]
        manufacturer_hosts = {
            t for t in img_src if t.startswith("https://") and "cartocdn" not in t
        }
        assert manufacturer_hosts == set(app.state.container.registry.image_hosts())
        assert "https://prod.cosy.bmw.cloud" in manufacturer_hosts


async def test_showcase_enabled_models_search_real_inventory() -> None:
    transport = _bmw_transport()
    app = build_app(transport=transport)

    async with asgi_client(app) as client:
        # radius 250 covers the whole recorded 90210 window for both series (the furthest is 131 mi).
        for slug, expected in (("i3", 12), ("ix3", 27)):
            transport.reset_counts()
            res = await client.get(f"/api/v1/inventory/bmw/{slug}?zip=90210&radius=250")
            assert res.status_code == 200, slug
            body = res.json()
            assert body["meta"]["totalReported"] == body["meta"]["returned"] == expected, slug
            assert len(body["vehicles"]) == expected, slug
            assert {v["modelSlug"] for v in body["vehicles"]} == {slug}, slug
            assert _search_pages(transport) == [1], slug


async def test_disabled_model_is_503_and_never_reaches_upstream() -> None:
    transport = _bmw_transport()
    catalog = with_model_disabled(load_catalog(CATALOG_DIR), "bmw", "i3")
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=FixedClock(FIXED_NOW),
        transport=transport,
    )

    async with asgi_client(app) as client:
        res = await client.get("/api/v1/inventory/bmw/i3?zip=90210&radius=25")

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "MODEL_DISABLED"
    assert res.headers["cache-control"] == "no-store"
    assert transport.call_count() == 0


async def test_dealers_carry_exact_upstream_coordinates() -> None:
    transport = _bmw_transport()
    app = _bmw_app(transport)

    async with asgi_client(app) as client:
        body: dict[str, Any] = (await client.get(I5_90210)).json()

    dealers = body["dealers"]
    referenced = {v["dealerCode"] for v in body["vehicles"] if v["dealerCode"]}
    assert dealers and set(dealers) == referenced
    for dealer in dealers.values():
        assert dealer["geo"]["precision"] == "EXACT", dealer
        assert dealer["city"] and dealer["state"]
