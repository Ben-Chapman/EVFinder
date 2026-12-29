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

"""Volvo ASGI integration tests over the offline scrubbed cassette transport."""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest

from evfinder.adapters.volvo import VOLVO_IMAGE_ORIGIN
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.conftest import make_test_settings
from tests.support.cassettes import CassetteTransport
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app, make_web_dir
from tests.support.volvo_cassettes import VOLVO_DETAIL_VIN, VOLVO_HOST, register_volvo_routes

EX30_90210 = "/api/v1/inventory/volvo/ex30?zip=90210&radius=25"
EX90_90210 = "/api/v1/inventory/volvo/ex90?zip=90210&radius=25"
EX60_90210 = "/api/v1/inventory/volvo/ex60?zip=90210&radius=50"
EX90_99701 = "/api/v1/inventory/volvo/ex90?zip=99701&radius=25"


def _skip(req: UpstreamRequest) -> int:
    return int(((req.json_body or {}).get("variables") or {}).get("filter", {}).get("skip", 0))


def _is_search(req: UpstreamRequest) -> bool:
    return (req.json_body or {}).get("operationName") == "VolvoStockCarsSearch"


def _volvo_transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_volvo_routes(transport)
    return transport


async def test_ex30_multipage_search_and_cache_ttl() -> None:
    transport = _volvo_transport()
    clock = FixedClock(FIXED_NOW)
    app = build_app(transport=transport, clock=clock, enable=["volvo"])

    async with asgi_client(app) as client:
        res = await client.get(EX30_90210)
        assert res.status_code == 200
        body = res.json()
        skips = sorted(_skip(r) for r in transport.requests_for(host=VOLVO_HOST) if _is_search(r))
        assert skips == [0, 48]
        assert body["meta"]["totalReported"] == body["meta"]["returned"] == 96
        assert body["meta"]["complete"] is True
        assert body["meta"]["years"] == [2025, 2026]
        assert {v["modelYear"] for v in body["vehicles"]} <= {2025, 2026}
        assert {v["modelSlug"] for v in body["vehicles"]} == {"ex30"}
        assert res.headers["cache-control"] == "public, max-age=3600"

        # Repeated search and smaller radius in the same 25 mi bucket hit cache.
        assert (await client.get(EX30_90210)).status_code == 200
        assert (await client.get(EX30_90210.replace("radius=25", "radius=15"))).status_code == 200
        assert transport.call_count(host=VOLVO_HOST) == 2

        # Expiring the 1-hour TTL re-fetches both pages.
        clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await client.get(EX30_90210)).status_code == 200
        assert transport.call_count(host=VOLVO_HOST) == 4


async def test_page_two_failure_returns_partial_results_with_short_ttl() -> None:
    transport = _volvo_transport()
    transport.inject_fault(
        "status",
        host=VOLVO_HOST,
        status_code=503,
        predicate=lambda r: _is_search(r) and _skip(r) == 48,
    )
    app = build_app(transport=transport, enable=["volvo"])

    async with asgi_client(app) as client:
        res = await client.get(EX30_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 48
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"


async def test_first_page_challenge_html_is_502_and_never_cached(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = _volvo_transport()
    transport.inject_fault("challenge_403", host=VOLVO_HOST, times=1)
    app = build_app(transport=transport, enable=["volvo"])

    with caplog.at_level(logging.ERROR, logger="evfinder"):
        async with asgi_client(app) as client:
            blocked = await client.get(EX90_90210)
            assert blocked.status_code == 502
            ok = await client.get(EX90_90210)
            assert ok.status_code == 200
            assert ok.json()["meta"]["returned"] == 41

    err_events = [
        json.loads(record.getMessage()) for record in caplog.records if record.name == "evfinder"
    ]
    assert any(
        e["event"] == "inventory_search"
        and e["make"] == "volvo"
        and e["outcome"] == "upstream_status"
        and e["upstreamStatus"] == 403
        for e in err_events
    )


async def test_relay_error_status_emits_structured_relay_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    transport = CassetteTransport()
    transport.register_handler(
        VOLVO_HOST,
        lambda _req: UpstreamResponse(
            status_code=404,
            headers={"content-type": "application/json", "x-evf-relay": "upstream"},
            body=b'{"error":{"code":"NOT_RELAYED"}}',
        ),
        make="volvo",
    )
    app = build_app(transport=transport, enable=["volvo"])

    with caplog.at_level(logging.ERROR, logger="evfinder"):
        async with asgi_client(app) as client:
            res = await client.get(EX90_90210)
            assert res.status_code == 502

    err_events = [
        json.loads(record.getMessage()) for record in caplog.records if record.name == "evfinder"
    ]
    assert any(
        e["event"] == "inventory_search"
        and e["outcome"] == "upstream_status"
        and e["upstreamStatus"] == 404
        and e["upstreamRelay"] == "upstream"
        and e["relayErrorCode"] == "NOT_RELAYED"
        for e in err_events
    )


async def test_ex60_and_empty_99701_and_vin_detail_routes() -> None:
    transport = _volvo_transport()
    app = build_app(transport=transport, enable=["volvo"])

    async with asgi_client(app) as client:
        ex40 = await client.get("/api/v1/inventory/volvo/ex40?zip=77072&radius=25")
        assert ex40.status_code == 200
        ex40_body = ex40.json()
        assert ex40_body["meta"]["returned"] == 1
        ex40_dealer_code = ex40_body["vehicles"][0]["dealerCode"]
        assert ex40_body["dealers"][ex40_dealer_code]["state"] == "TX"

        ex60 = await client.get(EX60_90210)
        assert ex60.status_code == 200
        assert ex60.json()["meta"]["totalReported"] == 22
        assert ex60.json()["meta"]["returned"] == 10

        empty = await client.get(EX90_99701)
        assert empty.status_code == 200
        assert empty.json()["vehicles"] == []

        detail = await client.get(f"/api/v1/vin/volvo/{VOLVO_DETAIL_VIN}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["vin"] == VOLVO_DETAIL_VIN
        assert body["listing"]["makeSlug"] == "volvo"
        assert body["listing"]["modelSlug"] == "ex90"
        assert body["listing"]["msrp"] == 81880
        assert body["listing"]["dealer"]["state"] == "CA"
        assert body["listing"]["dealer"]["geo"]["precision"] == "EXACT"
        assert body["items"]

        not_found = await client.get("/api/v1/vin/volvo/7JDDD3VK0TG999999")
        assert not_found.status_code == 404


async def test_csp_includes_volvo_image_host(tmp_path: Path) -> None:
    web_dir = make_web_dir(tmp_path)
    app = create_app(
        settings=make_test_settings(web_dir=web_dir),
        clock=FixedClock(FIXED_NOW),
        transport=_volvo_transport(),
    )
    async with asgi_client(app) as client:
        res = await client.get("/")
        assert res.status_code == 200
        assert VOLVO_IMAGE_ORIGIN in res.headers["content-security-policy"]
