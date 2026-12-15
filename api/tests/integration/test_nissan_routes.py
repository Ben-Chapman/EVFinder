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
"""Nissan ASGI integration tests over offline scrubbed cassettes (UPS-001, UPS-002, UPS-010, UPS-011)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from evfinder.adapters.nissan import MAX_NISSAN_PAGES, NissanAdapter
from evfinder.clock import FixedClock
from tests.support.cassettes import CassetteTransport
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app
from tests.support.nissan_cassettes import (
    NISSAN_DETAIL_VIN,
    NISSAN_HOST,
    NISSAN_UNLISTED_VIN,
    register_nissan_routes,
)

LEAF_90210 = "/api/v1/inventory/nissan/leaf?zip=90210&radius=25"
ARIYA_90210 = "/api/v1/inventory/nissan/ariya?zip=90210&radius=100"
LEAF_99701 = "/api/v1/inventory/nissan/leaf?zip=99701&radius=25"


def _transport(**kwargs: Any) -> CassetteTransport:
    transport = CassetteTransport()
    register_nissan_routes(transport, **kwargs)
    return transport


def _app(transport: CassetteTransport, **kwargs: Any) -> Any:
    return build_app(transport=transport, enable=["nissan"], **kwargs)


async def test_leaf_search_paginates_caches_one_hour_and_enforces_policy() -> None:
    transport = _transport()
    clock = FixedClock(FIXED_NOW)
    async with asgi_client(_app(transport, clock=clock)) as client:
        res = await client.get(LEAF_90210)
        assert res.status_code == 200
        body = res.json()

        reqs = transport.requests_for(host=NISSAN_HOST)
        assert len(reqs) == 2
        assert all(r.method == "POST" and r.forward_user_agent is True for r in reqs)
        assert all(not {"origin", "referer"} & {h.lower() for h in r.headers} for r in reqs)

        meta = body["meta"]
        assert meta["complete"] is True
        assert meta["totalsAllowed"] is True
        assert meta["totalReported"] == 24
        assert meta["returned"] == len(body["vehicles"]) == 24
        assert meta["disclaimers"] == list(NissanAdapter.policy.required_disclaimers)
        assert res.headers["cache-control"] == "public, max-age=3600"
        assert {v["modelSlug"] for v in body["vehicles"]} == {"leaf"}
        assert all(v["media"]["hotlinkOnly"] for v in body["vehicles"])
        for dealer in body["dealers"].values():
            assert dealer["geo"]["precision"] == "EXACT"
            assert dealer["city"] and dealer["state"]

        # Cache hit within 1 hour; expires at 3601 s.
        assert (await client.get(LEAF_90210)).status_code == 200
        assert transport.call_count(host=NISSAN_HOST) == 2
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(LEAF_90210)).status_code == 200
        assert transport.call_count(host=NISSAN_HOST) == 4


async def test_ariya_search_returns_fwd_and_awd_and_filters_smaller_radius() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        full = (await client.get(ARIYA_90210)).json()
        nearer = (await client.get(ARIYA_90210.replace("radius=100", "radius=30"))).json()
    assert len(full["vehicles"]) == 3
    assert {v["modelSlug"] for v in full["vehicles"]} == {"ariya"}
    assert {v["drivetrain"] for v in full["vehicles"]} == {"FWD", "AWD"}
    assert len(nearer["vehicles"]) == 1
    assert all(v["distanceMiles"] <= 30 for v in nearer["vehicles"])


async def test_widened_nationwide_fallback_at_fairbanks_returns_empty_with_one_call() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        res = await client.get(LEAF_99701)
    assert res.status_code == 200
    body = res.json()
    assert body["vehicles"] == []
    assert body["meta"]["returned"] == 0
    assert body["meta"]["totalReported"] == 0
    assert body["meta"]["complete"] is True
    assert transport.call_count(host=NISSAN_HOST) == 1


async def test_large_metro_result_set_caps_at_max_pages_with_page_cap_warning() -> None:
    transport = _transport(leaf_total_override=150)
    async with asgi_client(_app(transport)) as client:
        res = await client.get(LEAF_90210)
    assert res.status_code == 200
    body = res.json()
    assert transport.call_count(host=NISSAN_HOST) == MAX_NISSAN_PAGES
    assert body["meta"]["complete"] is False
    assert body["meta"]["totalReported"] == 150
    assert any(w["code"] == "PAGE_CAP" for w in body["meta"]["warnings"])


async def test_vin_detail_listed_unlisted_invalid_and_outage() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        res = await client.get(f"/api/v1/vin/nissan/{NISSAN_DETAIL_VIN}")
        assert res.status_code == 200
        body = res.json()
        assert body["listing"]["modelSlug"] == "leaf"
        assert body["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert any(i["section"] == "Options & packages" for i in body["items"])
        assert res.headers["cache-control"] == "public, max-age=3600"

        unlisted = await client.get(f"/api/v1/vin/nissan/{NISSAN_UNLISTED_VIN}")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"

        calls = transport.call_count(host=NISSAN_HOST)
        assert (await client.get("/api/v1/vin/nissan/SHORTVIN")).status_code == 422
        assert transport.call_count(host=NISSAN_HOST) == calls

    outage = _transport()
    outage.inject_fault("status", host=NISSAN_HOST, status_code=500)
    async with asgi_client(_app(outage)) as client:
        err = await client.get(f"/api/v1/vin/nissan/{NISSAN_DETAIL_VIN}")
    assert err.status_code == 502


AKAMAI_DENIED = (
    b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n \n"
    b"You don't have permission to access the requested URL on this server.\n<P>\n"
    b"Reference&#32;&#35;18&#46;1a2b3c4d&#46;1700000000&#46;abcdef\n</BODY>\n</HTML>\n"
)
AKAMAI_HEADERS = {"server": "AkamaiGHost", "content-type": "text/html"}


async def test_search_upstream_500_is_a_502_and_is_not_cached() -> None:
    transport = _transport()
    transport.inject_fault("status", host=NISSAN_HOST, status_code=500, as_response=True)
    async with asgi_client(_app(transport)) as client:
        res = await client.get(LEAF_90210)
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"
        assert res.json()["error"]["code"] == "UPSTREAM_ERROR"
        first_calls = transport.call_count(host=NISSAN_HOST)
        assert first_calls == 1
        assert (await client.get(LEAF_90210)).status_code == 502
    assert transport.call_count(host=NISSAN_HOST) == 2


async def test_a_failing_follow_up_page_is_a_partial_result() -> None:
    transport = _transport()
    transport.inject_fault("status", host=NISSAN_HOST, status_code=500, as_response=True, on_call=2)
    async with asgi_client(_app(transport)) as client:
        res = await client.get(LEAF_90210)
    assert res.status_code == 200
    body = res.json()
    assert body["vehicles"]
    assert body["meta"]["complete"] is False
    assert "PARTIAL_RESULTS" in [w["code"] for w in body["meta"]["warnings"]]


async def test_akamai_block_page_is_a_502_and_is_not_cached() -> None:
    transport = _transport()
    transport.inject_fault(
        "challenge_403", host=NISSAN_HOST, body=AKAMAI_DENIED, headers=AKAMAI_HEADERS
    )
    async with asgi_client(_app(transport)) as client:
        res = await client.get(LEAF_90210)
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"
        body = res.json()
        assert body["error"]["code"] == "UPSTREAM_ERROR"
        assert "vehicles" not in body
        assert (await client.get(LEAF_90210)).status_code == 502
    assert transport.call_count(host=NISSAN_HOST) == 2
