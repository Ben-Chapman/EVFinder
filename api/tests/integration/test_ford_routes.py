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

"""Ford inventory and VIN routes over ASGI with the offline cassette transport ([MFR-FRD], [UPS-010]).

Covers the request budget (one call per model, never more than five), Ford's 15-minute TTL on L1 and
GCS L2, ``/colors`` staying off the request path, the window-sticker PDF never being fetched
server-side, and the VIN-detail 404 fallback for in-stock E-Transit vans.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2

from evfinder.adapters.ford import FORD_PRICING_DISCLAIMER, FORD_SCOPE_LABEL
from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.gcs_cache import GcsCache
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import make_test_settings, schema_validator
from tests.integration.test_pages import _make_web_dir
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.catalog_overrides import with_model_disabled
from tests.support.ford_fixture import (
    FORD_HOST,
    enable_ford_catalog,
    register_ford_e2e_routes,
)
from tests.unit.test_gcs_cache import FakeGcsBucket

STICKER_HOST = "www.windowsticker.forddirect.com"
MACHE_90210 = "/api/v1/inventory/ford/mustang-mach-e?zip=90210&radius=50"
ETRANSIT_90210 = "/api/v1/inventory/ford/e-transit?zip=90210&radius=250"


def _ford_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_ford_e2e_routes(transport)
    return transport


def _app(
    catalog: Catalog,
    clock: FixedClock,
    transport: CassetteTransport,
    *,
    l2_cache: GcsCache | None = None,
):
    return create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=clock,
        transport=transport,
        l2_cache=l2_cache,
    )


def _client(app: Any) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver")


def _ford_paths(transport: CassetteTransport) -> list[str]:
    return [
        req.url.removeprefix("https://www.ford.com/inventory/api/agents/v1/ford/en_us")
        for req in transport.requests_for(host=FORD_HOST)
    ]


async def test_one_vehicles_call_per_model_within_budget_and_window_sticker_never_fetched(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _ford_transport()
    app = _app(enable_ford_catalog(catalog), fixed_clock, transport)
    assert app.state.container.registry.get("ford") is not None
    inventory = schema_validator(api_schema, "InventoryResponse")

    async with _client(app) as client:
        mache = await client.get(MACHE_90210)
        etransit = await client.get(ETRANSIT_90210)
        detail = await client.get(f"/api/v1/vin/ford/{mache.json()['vehicles'][0]['vin']}")

        assert mache.status_code == etransit.status_code == detail.status_code == 200
        for body in (mache.json(), etransit.json()):
            inventory.validate(body)
            assert body["meta"]["disclaimers"] == [FORD_PRICING_DISCLAIMER]
            assert body["meta"]["scopeLabel"] == FORD_SCOPE_LABEL
            assert body["meta"]["totalsAllowed"] is False
            assert all(
                v["links"]["windowSticker"].startswith(f"https://{STICKER_HOST}/")
                for v in body["vehicles"]
            )

        search_calls = [
            r for r in transport.requests_for(host=FORD_HOST) if r.url.endswith("/vehicles")
        ]
        assert [r.params["nameplate"] for r in search_calls if r.params] == ["mach-e", "e-transit"]
        for call in search_calls:
            assert call.params is not None
            assert call.params["pageSize"] == "50"
            assert "year" not in call.params and "color" not in call.params
        assert (
            len(search_calls)
            == 2
            <= app.state.container.registry.get("ford").policy.max_requests_per_search
        )

        # Repeating both searches is served from cache: still exactly one call per model.
        await client.get(MACHE_90210)
        await client.get(ETRANSIT_90210)
        assert (
            len([r for r in transport.requests_for(host=FORD_HOST) if r.url.endswith("/vehicles")])
            == 2
        )

    # The window sticker is a link for the browser only (MFR-FRD): the server never requests it.
    assert transport.call_count(host=STICKER_HOST) == 0


async def test_colors_are_warmed_at_startup_and_never_requested_on_the_user_path(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    transport = _ford_transport()
    app = _app(enable_ford_catalog(catalog), fixed_clock, transport)

    async with app.router.lifespan_context(app), _client(app) as client:
        # Start-up no longer blocks on the warm-up; let the background refresh finish.
        for _ in range(100):
            if len(_ford_paths(transport)) >= 2:
                break
            await asyncio.sleep(0.01)
        assert _ford_paths(transport) == ["/colors", "/colors"]
        transport.reset_counts()

        mache = await client.get(MACHE_90210)
        etransit = await client.get(ETRANSIT_90210)
        vin = mache.json()["vehicles"][0]["vin"]
        await client.get(f"/api/v1/vin/ford/{vin}")

        assert "/colors" not in _ford_paths(transport)
        # Paint names come from the warm background cache, so nothing is missing at request time.
        assert all(v["exteriorColor"] for v in mache.json()["vehicles"])
        assert all(v["exteriorColor"] for v in etransit.json()["vehicles"])


async def test_disabled_ford_never_reaches_upstream_at_startup_or_on_requests(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    transport = _ford_transport()
    disabled = replace(
        catalog,
        makes=tuple(replace(m, enabled=False) if m.slug == "ford" else m for m in catalog.makes),
    )
    app = _app(disabled, fixed_clock, transport)

    async with app.router.lifespan_context(app), _client(app) as client:
        response = await client.get(MACHE_90210)

    assert response.status_code == 503
    assert transport.call_count(host=FORD_HOST) == 0


async def test_etransit_searches_recorded_inventory_with_one_vehicles_call(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _ford_transport()
    app = _app(catalog, fixed_clock, transport)
    inventory = schema_validator(api_schema, "InventoryResponse")

    async with _client(app) as client:
        response = await client.get(ETRANSIT_90210)

    assert response.status_code == 200
    body = response.json()
    inventory.validate(body)
    assert body["meta"]["returned"] == len(body["vehicles"]) == 46
    assert {v["modelSlug"] for v in body["vehicles"]} == {"e-transit"}
    assert _ford_paths(transport) == ["/vehicles"]


async def test_disabled_model_is_503_and_never_reaches_upstream(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    transport = _ford_transport()
    app = _app(with_model_disabled(catalog, "ford", "e-transit"), fixed_clock, transport)

    async with _client(app) as client:
        response = await client.get(ETRANSIT_90210)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "MODEL_DISABLED"
    assert response.headers["cache-control"] == "no-store"
    assert transport.call_count(host=FORD_HOST) == 0


async def test_ford_responses_expire_after_fifteen_minutes_on_l1_and_gcs_l2(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    transport = _ford_transport()
    ford_catalog = enable_ford_catalog(catalog)
    bucket = FakeGcsBucket()
    warm = _app(
        ford_catalog,
        fixed_clock,
        transport,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=bucket),
    )

    async with _client(warm) as client:
        first = await client.get(MACHE_90210)
        assert first.headers["cache-control"] == "public, max-age=900"
        assert len(bucket.objects) == 1

        # L1: still fresh at +899 s, expired at +901 s.
        transport.reset_counts()
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=899))
        assert (await client.get(MACHE_90210)).headers["cache-control"] == "public, max-age=1"
        assert transport.call_count(host=FORD_HOST) == 0
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=2))
        refreshed = await client.get(MACHE_90210)
        assert refreshed.headers["cache-control"] == "public, max-age=900"
        assert transport.call_count(host=FORD_HOST) == 1

    # GCS L2 shared by a cold instance: a hit at +600 s, ignored once the entry is 15 minutes old.
    cold_bucket = FakeGcsBucket()
    writer = _app(
        ford_catalog,
        fixed_clock,
        transport,
        l2_cache=GcsCache(bucket_name="l2", clock=fixed_clock, bucket=cold_bucket),
    )
    async with _client(writer) as client:
        await client.get(MACHE_90210)
    transport.reset_counts()
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=600))
    cold = _app(
        ford_catalog,
        fixed_clock,
        transport,
        l2_cache=GcsCache(bucket_name="l2", clock=fixed_clock, bucket=cold_bucket),
    )
    async with _client(cold) as client:
        l2_hit = await client.get(MACHE_90210)
        assert l2_hit.headers["cache-control"] == "public, max-age=300"
        assert transport.call_count(host=FORD_HOST) == 0

        fixed_clock.set(fixed_clock.now() + timedelta(seconds=301))
        expired = await client.get(MACHE_90210)
        assert expired.headers["cache-control"] == "public, max-age=900"
        assert transport.call_count(host=FORD_HOST) == 1


async def test_in_stock_etransit_vin_404_serves_search_snapshot_then_honest_not_listed(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = _ford_transport()
    app = _app(enable_ford_catalog(catalog), fixed_clock, transport)
    detail_schema = schema_validator(api_schema, "VinDetailResponse")

    async with _client(app) as client:
        vehicles = (await client.get(ETRANSIT_90210)).json()["vehicles"]
        with_ref, bare = vehicles[0], vehicles[1]
        transport.reset_counts()

        by_ref = await client.get(
            f"/api/v1/vin/ford/{with_ref['vin']}", params={"ref": with_ref["detailRef"]}
        )
        by_vin = await client.get(f"/api/v1/vin/ford/{bare['vin']}")

        for response, row in ((by_ref, with_ref), (by_vin, bare)):
            assert response.status_code == 200
            detail_schema.validate(response.json())
            assert response.json()["listing"]["vin"] == row["vin"]
            assert response.json()["listing"]["modelSlug"] == "e-transit"
            assert response.json()["links"]["windowSticker"] == row["links"]["windowSticker"]
            assert response.headers["cache-control"] == "public, max-age=900"
        # Ford's detail endpoint is asked first; its 404 is hidden from the user.
        assert len(transport.requests_for(host=FORD_HOST)) == 2

        # A VIN that no cached search ever listed stays an honest "no longer listed".
        unknown = await client.get("/api/v1/vin/ford/1FTBW3XM5VKA00000")
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert unknown.headers["cache-control"] == "no-store"

        # Past Ford's 15-minute TTL the snapshot is gone, so the same VIN is not listed either.
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=901))
        expired = await client.get(
            f"/api/v1/vin/ford/{with_ref['vin']}", params={"ref": with_ref["detailRef"]}
        )
        assert expired.status_code == 404
        assert expired.json()["error"]["code"] == "VIN_NOT_LISTED"


async def test_failed_follow_up_page_returns_partial_results_with_notice(
    catalog: Catalog, fixed_clock: FixedClock, api_schema: dict[str, Any]
) -> None:
    transport = CassetteTransport()
    # Page 1 (the recorded pageSize=10 cassette with a cursor) succeeds; the cursor page answers 503.
    page_one = read_cassette("ford", "etransit_90210_ps10_p1.json")

    def _vehicles(request: UpstreamRequest) -> UpstreamResponse:
        if "cursor" in (request.params or {}):
            return UpstreamResponse(
                503, {"content-type": "application/json"}, b'{"error":"upstream unavailable"}'
            )
        return UpstreamResponse(200, {"content-type": "application/json"}, page_one)

    transport.register_handler(
        lambda req: urlsplit(req.url).path.endswith("/vehicles"), _vehicles, make="ford"
    )
    register_ford_e2e_routes(transport)
    app = create_app(
        settings=make_test_settings(adapter_page_sizes={"ford": 10}),
        catalog=enable_ford_catalog(catalog),
        clock=fixed_clock,
        transport=transport,
    )

    async with _client(app) as client:
        res = await client.get(ETRANSIT_90210)
        assert res.status_code == 200
        body = res.json()
        schema_validator(api_schema, "InventoryResponse").validate(body)
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == len(body["vehicles"]) > 0
        partial = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert partial["message"] == "Some results could not be loaded."
        assert partial["params"]["failedPages"] == 1
        # A partial page set is re-tried sooner (UPS-004: 5 min), never kept for Ford's full 15-min TTL.
        assert res.headers["cache-control"] == "public, max-age=300"
        assert len([p for p in _ford_paths(transport) if p == "/vehicles"]) == 2


async def test_upstream_timeout_is_a_retryable_504_never_a_cached_or_empty_result(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    transport = _ford_transport()
    transport.inject_fault(
        "timeout", host=FORD_HOST, path_contains="/vehicles", detail="Simulated Ford hang"
    )
    app = _app(enable_ford_catalog(catalog), fixed_clock, transport)

    async with _client(app) as client:
        res = await client.get(MACHE_90210)
        assert res.status_code == 504
        assert res.json()["error"]["code"] != "VIN_NOT_LISTED"
        assert res.headers["cache-control"] == "no-store"


async def test_csp_img_src_allows_the_ford_render_host_only(
    catalog: Catalog, fixed_clock: FixedClock, tmp_path: Path
) -> None:
    transport = _ford_transport()
    app = create_app(
        settings=make_test_settings(web_dir=_make_web_dir(tmp_path)),
        catalog=enable_ford_catalog(catalog),
        clock=fixed_clock,
        transport=transport,
    )

    async with _client(app) as client:
        res = await client.get("/inventory/ford/mustang-mach-e?zip=90210&radius=50")
    assert res.status_code == 200
    img_directive = next(
        p for p in res.headers["content-security-policy"].split("; ") if p.startswith("img-src ")
    )
    assert "https://build.ford.com" in img_directive.split()
    assert "windowsticker.forddirect.com" not in img_directive
