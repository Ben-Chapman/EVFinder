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
"""Subaru ASGI integration tests over offline scrubbed cassettes (UPS-001/010, radius-driven dealers)."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from evfinder.adapters.subaru import SubaruAdapter
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamTimeoutError
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app
from tests.support.euro_cassettes import (
    SUBARU_DETAIL_VIN,
    SUBARU_HOST,
    register_subaru_routes,
)

SOLTERRA_90210 = "/api/v1/inventory/subaru/solterra?zip=90210&radius=50"
SOLTERRA_90210_R25 = "/api/v1/inventory/subaru/solterra?zip=90210&radius=25"
SOLTERRA_99950 = "/api/v1/inventory/subaru/solterra?zip=99950&radius=25"


def _transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_subaru_routes(transport)
    return transport


def _app(transport: CassetteTransport, **kwargs: Any) -> Any:
    return build_app(transport=transport, enable=["subaru"], **kwargs)


def _inventory_posts(transport: CassetteTransport) -> list[Any]:
    return [r for r in transport.requests_for(host=SUBARU_HOST) if r.method == "POST"]


async def test_search_uses_two_requests_one_hour_cache_and_policy_flags() -> None:
    transport = _transport()
    clock = FixedClock(FIXED_NOW)
    async with asgi_client(_app(transport, clock=clock)) as client:
        res = await client.get(SOLTERRA_90210)
        assert res.status_code == 200
        body = res.json()

        reqs = transport.requests_for(host=SUBARU_HOST)
        assert [r.method for r in reqs] == ["GET", "POST"]
        assert all(not {"origin", "referer"} & {h.lower() for h in r.headers} for r in reqs)
        assert all("/rawdata/" not in r.url for r in reqs)

        meta = body["meta"]
        assert meta["returned"] == len(body["vehicles"]) > 0
        assert meta["disclaimers"] == list(SubaruAdapter.policy.required_disclaimers)
        assert res.headers["cache-control"] == "public, max-age=3600"
        assert {v["modelSlug"] for v in body["vehicles"]} == {"solterra"}
        assert all(v["media"]["hotlinkOnly"] for v in body["vehicles"])
        for dealer in body["dealers"].values():
            assert dealer["geo"] is not None
            assert dealer["city"] and dealer["state"]

        # Same search is served from cache; 3601 s later both calls repeat.
        assert (await client.get(SOLTERRA_90210)).status_code == 200
        assert transport.call_count(host=SUBARU_HOST) == 2
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(SOLTERRA_90210)).status_code == 200
        assert transport.call_count(host=SUBARU_HOST) == 4


async def test_radius_selects_the_dealer_set_sent_upstream_and_returned() -> None:
    dealer_doc = json.loads(read_cassette("subaru", "dealers_90210_r50.json"))
    within_25 = {e["dealer"]["id"] for e in dealer_doc if e["distance"] <= 25}
    within_50 = {e["dealer"]["id"] for e in dealer_doc if e["distance"] <= 50}
    assert within_25 < within_50

    narrow, wide = _transport(), _transport()
    async with asgi_client(_app(narrow)) as client:
        body = (await client.get(SOLTERRA_90210_R25)).json()
    async with asgi_client(_app(wide)) as client:
        assert (await client.get(SOLTERRA_90210)).status_code == 200

    (narrow_post,) = _inventory_posts(narrow)
    (wide_post,) = _inventory_posts(wide)
    assert narrow_post.json_body is not None and wide_post.json_body is not None
    assert set(narrow_post.json_body["dealerCode"].split(",")) == within_25
    assert set(wide_post.json_body["dealerCode"].split(",")) == within_50

    assert body["vehicles"]
    assert all(v["distanceMiles"] <= 25 for v in body["vehicles"])


async def test_smaller_radius_in_same_bucket_filters_cached_vehicles() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        full = (await client.get(SOLTERRA_90210)).json()
        nearer = (await client.get(SOLTERRA_90210.replace("radius=50", "radius=40"))).json()
    assert transport.call_count(host=SUBARU_HOST) == 2
    assert all(v["distanceMiles"] <= 40 for v in nearer["vehicles"])
    assert len(nearer["vehicles"]) <= len(full["vehicles"])


async def test_zero_dealers_in_radius_is_empty_and_never_posts_inventory() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        res = await client.get(SOLTERRA_99950)
    assert res.status_code == 200
    body = res.json()
    assert body["vehicles"] == []
    assert body["meta"]["returned"] == 0
    assert [r.method for r in transport.requests_for(host=SUBARU_HOST)] == ["GET"]


async def test_other_models_return_only_their_own_vehicles() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        for slug in ("trailseeker", "uncharted"):
            body = (await client.get(f"/api/v1/inventory/subaru/{slug}?zip=90210&radius=50")).json()
            assert body["vehicles"], slug
            assert {v["modelSlug"] for v in body["vehicles"]} == {slug}


async def test_vin_detail_unlisted_and_invalid() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        res = await client.get(f"/api/v1/vin/subaru/{SUBARU_DETAIL_VIN}")
        assert res.status_code == 200
        body = res.json()
        assert body["listing"]["modelSlug"] == "solterra"
        assert res.headers["cache-control"] == "public, max-age=3600"
        assert (
            "/services/graphql/vehiclebyvin/details/"
            in transport.requests_for(host=SUBARU_HOST)[0].url
        )

        unlisted = await client.get("/api/v1/vin/subaru/JTMBEAGC0VA000000")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"

        calls = transport.call_count(host=SUBARU_HOST)
        assert (await client.get("/api/v1/vin/subaru/SHORTVIN")).status_code == 422
        assert transport.call_count(host=SUBARU_HOST) == calls


async def test_inventory_post_failure_is_an_error_and_is_never_cached() -> None:
    # 500 on the inventory POST (dealer lookup succeeded) -> 502, not an empty cached 200.
    failing = _transport()
    failing.inject_fault(
        "status",
        host=SUBARU_HOST,
        status_code=500,
        predicate=lambda r: r.method == "POST",
    )
    async with asgi_client(_app(failing)) as client:
        res = await client.get(SOLTERRA_90210)
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"
        # A retry hits upstream again: the failure was not stored.
        await client.get(SOLTERRA_90210)
    assert len(_inventory_posts(failing)) >= 2

    # Timeout on the inventory POST -> 5xx error, no-store.
    slow = _transport()
    orig_send = slow.send

    async def _timeout_post(
        req: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        if req.method == "POST":
            raise UpstreamTimeoutError("Simulated inventory timeout")
        return await orig_send(req, read_timeout=read_timeout)

    slow.send = _timeout_post  # type: ignore[method-assign]
    async with asgi_client(_app(slow)) as client:
        res = await client.get(SOLTERRA_90210)
        # Extra requests swallow timeouts into a failed-page count, so the adapter sees a missing
        # response and raises a payload error (502); only the first request maps to 504.
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"


async def test_standalone_vin_detail_carries_the_dealer() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        body = (await client.get(f"/api/v1/vin/subaru/{SUBARU_DETAIL_VIN}")).json()
    dealer = body["listing"]["dealer"]
    assert dealer is not None
    assert dealer["name"] == "Santa Monica Subaru"


async def test_vin_detail_upstream_outage_is_502_not_unlisted() -> None:
    transport = _transport()
    transport.inject_fault("status", host=SUBARU_HOST, status_code=500)
    async with asgi_client(_app(transport)) as client:
        res = await client.get(f"/api/v1/vin/subaru/{SUBARU_DETAIL_VIN}")
    assert res.status_code == 502
