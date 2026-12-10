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

"""Audi ASGI integration tests: default-registry wiring over the offline cassette transport.

Covers the Wave 1 test matrix for MFR-AUD: inventory + VIN routes, request budget, cache TTL,
partial failure (UPS-004), challenge HTML handling, CSP image hosts, the showcase-enabled Sportback
models now reaching upstream, a synthetic-disabled CAT-005 model, the search deadline (UPS-003), and
dealer geo precision (UPS-011).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

from evfinder.app import create_app
from evfinder.catalog.loader import load_catalog
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import CATALOG_DIR, make_test_settings
from tests.support.cassettes import CassetteTransport
from tests.support.catalog_overrides import with_model_disabled
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app, make_web_dir
from tests.support.euro_cassettes import AUDI_DETAIL_VIN, AUDI_HOST, register_audi_routes

Q6_90210 = "/api/v1/inventory/audi/q6-etron?zip=90210&radius=25"


def _offset(req: UpstreamRequest) -> int:
    sp = (req.json_body or {})["variables"]["searchParameter"]
    return int(sp["paging"]["offset"])


def _is_search(req: UpstreamRequest) -> bool:
    return "paging" in (req.json_body or {}).get("variables", {}).get("searchParameter", {})


def _audi_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_audi_routes(transport)
    return transport


def _search_offsets(transport: CassetteTransport) -> list[int]:
    return sorted(_offset(r) for r in transport.requests_for(host=AUDI_HOST) if _is_search(r))


async def test_search_request_budget_and_per_make_cache_ttl() -> None:
    transport = _audi_transport()
    clock = FixedClock(FIXED_NOW)
    app = build_app(transport=transport, clock=clock, enable=["audi"])

    async with asgi_client(app) as client:
        res = await client.get(Q6_90210)
        assert res.status_code == 200
        body = res.json()
        # 107 reported vehicles at 48 per page: exactly three pages, offsets 0/48/96.
        assert _search_offsets(transport) == [0, 48, 96]
        assert body["meta"]["totalReported"] == body["meta"]["returned"] == 107
        assert body["meta"]["years"] == [2025, 2026, 2027]
        assert {v["modelSlug"] for v in body["vehicles"]} == {"q6-etron"}
        assert res.headers["cache-control"] == "public, max-age=3600"

        # Same search and a smaller radius in the same 25 mi bucket are served from cache.
        assert (await client.get(Q6_90210)).status_code == 200
        assert (await client.get(Q6_90210.replace("radius=25", "radius=20"))).status_code == 200
        assert transport.call_count(host=AUDI_HOST) == 3

        # The adapter's 60 minute freshness ceiling: one second late re-fetches all three pages.
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(Q6_90210)).status_code == 200
        assert transport.call_count(host=AUDI_HOST) == 6


async def test_page_two_failure_returns_partial_results_with_short_ttl() -> None:
    transport = _audi_transport()
    transport.inject_fault(
        "status",
        host=AUDI_HOST,
        status_code=503,
        predicate=lambda r: _is_search(r) and _offset(r) == 48,
    )
    app = build_app(transport=transport, enable=["audi"])

    async with asgi_client(app) as client:
        res = await client.get(Q6_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 48 + 11  # pages 1 and 3 survive
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        # Partial results are cached for 5 minutes, not the full hour (UPS-004).
        assert res.headers["cache-control"] == "public, max-age=300"
        assert (await client.get(Q6_90210)).status_code == 200
        assert transport.call_count(host=AUDI_HOST) == 3


async def test_first_page_failure_and_challenge_html_are_502_and_never_cached() -> None:
    transport = _audi_transport()
    transport.inject_fault("challenge_403", host=AUDI_HOST, times=1)
    app = build_app(transport=transport, enable=["audi"])

    async with asgi_client(app) as client:
        blocked = await client.get(Q6_90210)
        assert blocked.status_code == 502
        assert blocked.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert "Cloudflare" not in blocked.text and "Access Denied" not in blocked.text

        # The failure left nothing in the cache: the next request goes upstream and succeeds.
        recovered = await client.get(Q6_90210)
        assert recovered.status_code == 200
        assert recovered.json()["meta"]["returned"] == 107


async def test_vin_detail_budget_not_listed_and_invalid_vin() -> None:
    transport = _audi_transport()
    app = build_app(transport=transport, enable=["audi"])

    async with asgi_client(app) as client:
        res = await client.get(f"/api/v1/vin/audi/{AUDI_DETAIL_VIN}")
        assert res.status_code == 200
        assert res.json()["listing"]["modelSlug"] == "q6-sportback-etron"
        assert transport.call_count(host=AUDI_HOST) == 1
        assert (await client.get(f"/api/v1/vin/audi/{AUDI_DETAIL_VIN}")).status_code == 200
        assert transport.call_count(host=AUDI_HOST) == 1  # cached

        unlisted = await client.get("/api/v1/vin/audi/WA114BGF0VA999999")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert unlisted.headers["cache-control"] == "no-store"

        calls = transport.call_count(host=AUDI_HOST)
        for bad in ("WA1D4BGF1VA00232", 'WA1D4BGF1VA00232"', "WA1D4BGF1VA00232}"):
            invalid = await client.get(f"/api/v1/vin/audi/{bad}")
            assert invalid.status_code == 422
        assert transport.call_count(host=AUDI_HOST) == calls


async def test_csp_lists_registered_image_hosts(tmp_path: Path) -> None:
    transport = _audi_transport()
    app = build_app(transport=transport, web_dir=make_web_dir(tmp_path))

    async with asgi_client(app) as client:
        csp = (await client.get("/")).headers["content-security-policy"]
        img_src = next(p for p in csp.split("; ") if p.startswith("img-src ")).split()[1:]
        manufacturer_hosts = {
            t for t in img_src if t.startswith("https://") and "cartocdn" not in t
        }
        assert manufacturer_hosts == set(app.state.container.registry.image_hosts())
        assert "https://mediaservice.audi.com" in manufacturer_hosts


async def test_showcase_enabled_sportback_model_searches_upstream() -> None:
    transport = _audi_transport()
    app = build_app(transport=transport)

    async with asgi_client(app) as client:
        res = await client.get("/api/v1/inventory/audi/sq6-sportback-etron?zip=90210&radius=25")

    assert res.status_code == 200
    body = res.json()
    # No Sportback stock was recorded, so the enabled model makes a real, complete, empty search.
    assert body["vehicles"] == [] and body["meta"]["complete"] is True
    [request] = transport.requests_for(host=AUDI_HOST)
    variables = (request.json_body or {})["variables"]
    criteria = {c["id"]: c["items"] for c in variables["searchParameter"]["criteria"]}
    assert criteria["carline"] == ["sq6sbetron"]


async def test_disabled_model_is_503_and_never_reaches_upstream() -> None:
    transport = _audi_transport()
    catalog = with_model_disabled(load_catalog(CATALOG_DIR), "audi", "sq6-sportback-etron")
    app = create_app(
        settings=make_test_settings(),
        catalog=catalog,
        clock=FixedClock(FIXED_NOW),
        transport=transport,
    )

    async with asgi_client(app) as client:
        res = await client.get("/api/v1/inventory/audi/sq6-sportback-etron?zip=90210&radius=25")

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "MODEL_DISABLED"
    assert res.headers["cache-control"] == "no-store"
    assert transport.call_count() == 0


class _HangingAudi(CassetteTransport):
    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        await asyncio.sleep(30)
        return await super().send(request, read_timeout=read_timeout)


async def test_hung_upstream_is_cut_off_by_the_search_deadline() -> None:
    transport = _HangingAudi()
    register_audi_routes(transport)
    app = build_app(transport=transport, enable=["audi"], search_deadline_seconds=0.2)

    async with asgi_client(app) as client:
        loop = asyncio.get_running_loop()
        started = loop.time()
        res = await client.get(Q6_90210)
        assert loop.time() - started < 3
        assert res.status_code == 504
        assert res.json()["error"]["code"] == "UPSTREAM_TIMEOUT"


async def test_dealers_resolve_to_registry_coordinates_not_ungeocoded() -> None:
    transport = _audi_transport()
    app = build_app(transport=transport, enable=["audi"])

    async with asgi_client(app) as client:
        body: dict[str, Any] = (await client.get(Q6_90210)).json()

    dealers = body["dealers"]
    assert dealers, "fixture search must reference dealers"
    # Audi's upstream reports no coordinates, so pins come from the offline registry (UPS-011).
    precisions = {code: d["geo"]["precision"] for code, d in dealers.items()}
    resolved = [code for code, p in precisions.items() if p == "ADDRESS"]
    assert len(resolved) / len(precisions) >= 0.7, precisions
    assert precisions["audi:USA22A50"] == "ADDRESS"  # Audi Beverly Hills
