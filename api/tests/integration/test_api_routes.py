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

"""Full ASGI integration tests covering all routes, caching, resilience, validation, and security ([API-001..010], [UPS-002..004], [NFR-002], [NFR-003], [TST-007])."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx2
import pytest

from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamTimeoutError
from tests.conftest import (
    CATALOG_DIR,
    RecordingTransport,
    json_upstream_response,
    load_cassette_bytes,
    load_catalog,
    make_test_settings,
    schema_validator,
)
from tests.support.catalog_overrides import with_make_disabled


def _disabled_make_catalog() -> tuple[Any, str, str]:
    """A catalog copy with one make gated off (CAT-005), its make slug and a live model slug.

    Lane-neutral: Wave 1 ships every make enabled, so the disabled-make contract is exercised
    against a gated catalog copy instead of assuming the shipped catalog still has a disabled make.
    """
    catalog = load_catalog(CATALOG_DIR)
    make = next(m for m in catalog.makes if any(md.lifecycle != "retired" for md in m.models))
    model = next(md for md in make.models if md.lifecycle != "retired")
    return with_make_disabled(catalog, make.slug), make.slug, model.slug


TEST_AUTH_HEADER = "X-Test-Gate"
TEST_AUTH_TOKEN = "unit-test-token-value"


def _bsi_item(vin: str, dist: float, year: int = 2026) -> dict[str, Any]:
    return {
        "vin": vin,
        "modelYear": year,
        "model": "IONIQ 5",
        "trim": "Limited",
        "msrp": 50000.0,
        "dealerInternetPrice": 49000.0,
        "exteriorColor": "ATLAS WHITE",
        "exteriorGenericColor": "white",
        "interiorColor": "BLACK",
        "drivetrain": "ALL WHEEL DRIVE",
        "drivetrainName": "AWD",
        "inventoryStatusCode": "DS",
        "plannedDeliveryDate": None,
        "dealerName": "Example Hyundai",
        "dealerCode": f"CA{int(dist)}",
        "dealerAddress": "100 Main St",
        "distanceFromOrigin": str(dist),
        "dealerVDPURL": f"https://dealer.example.com/vdp/{vin}",
        "exteriorImage": "//s7d1.scene7.com/is/image/hyundai/ioniq5",
        "bsiSwatchImages": {"exterior": ["#ffffff"]},
    }


async def test_caching_singleflight_buckets_weak_etag_and_unknown_year_param(
    fixed_clock: FixedClock,
) -> None:
    gate = asyncio.Event()

    async def handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        await gate.wait()
        return json_upstream_response(
            {
                "data": {
                    "page": 1,
                    "pageSize": 24,
                    "total": 2,
                    "totalPages": 1,
                    "items": [
                        _bsi_item("7YAKR4DA8VY000010", 28.0),
                        _bsi_item("7YAKR4DA8VY000011", 38.0),
                    ],
                }
            }
        )

    transport = RecordingTransport(handler)
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 10 concurrent identical misses trigger 1 upstream call (API-006 single-flight).
        tasks = [
            asyncio.create_task(client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=30"))
            for _ in range(10)
        ]
        await asyncio.sleep(0.01)
        gate.set()
        resps = await asyncio.gather(*tasks)
        assert all(r.status_code == 200 for r in resps)
        assert len(transport.calls) == 1
        r30 = resps[0]
        assert r30.json()["meta"]["returned"] == 1
        assert "immutable" not in r30.headers["cache-control"]
        assert r30.headers["cache-control"] == "public, max-age=3600"
        etag_30 = r30.headers["etag"]

        # Weak If-None-Match returns 304 with zero additional upstream calls.
        r304 = await client.get(
            "/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=30",
            headers={"If-None-Match": f"W/{etag_30}"},
        )
        assert r304.status_code == 304
        assert len(transport.calls) == 1

        # 40 mi shares bucket 50 with 30 mi -> 0 upstream calls, distinct body & ETag.
        r40 = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=40")
        assert r40.status_code == 200
        assert len(transport.calls) == 1
        assert r40.json()["meta"]["returned"] == 2
        assert r40.headers["etag"] != etag_30

        # Unknown `year=1999` param is ignored and shares the cache entry (API-002, API-006).
        r_year = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=30&year=1999")
        assert r_year.status_code == 200
        assert len(transport.calls) == 1
        assert r_year.json() == r30.json()

        # After 60 min expiry, next request fetches fresh once.
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=3601))
        r_fresh = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=30")
        assert r_fresh.status_code == 200
        assert len(transport.calls) == 2


async def test_partial_page_failure_deadline_and_page_cap(fixed_clock: FixedClock) -> None:
    # 1. Partial failure: page 3 of 5 returns 500 -> 200, 4 pages, complete=false, max-age<=300.
    def partial_handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        page = (req.json_body or {}).get("page", 1)
        if page == 3:
            return UpstreamResponse(500, {}, b"boom")
        return json_upstream_response(
            {
                "data": {
                    "page": page,
                    "pageSize": 24,
                    "total": 5,
                    "totalPages": 5,
                    "items": [_bsi_item(f"7YAKR4DA8VY00010{page}", float(page))],
                }
            }
        )

    app_partial = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        transport=RecordingTransport(partial_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_partial), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert res.status_code == 200
        data = res.json()
        assert data["meta"]["complete"] is False
        assert data["meta"]["returned"] == 4
        assert any(w["code"] == "PARTIAL_RESULTS" for w in data["meta"]["warnings"])
        assert res.headers["cache-control"] == "public, max-age=300"

    # 2. Deadline after page 1 returns partial 200; deadline before page 1 returns 504.
    async def slow_pages_handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        page = (req.json_body or {}).get("page", 1)
        if page > 1:
            await asyncio.sleep(5.0)
        return json_upstream_response(
            {
                "data": {
                    "page": page,
                    "pageSize": 24,
                    "total": 3,
                    "totalPages": 3,
                    "items": [_bsi_item(f"7YAKR4DA8VY00020{page}", 2.0)],
                }
            }
        )

    app_deadline = create_app(
        settings=make_test_settings(search_deadline_seconds=0.15),
        clock=fixed_clock,
        transport=RecordingTransport(slow_pages_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_deadline), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert res.status_code == 200
        data = res.json()
        assert data["meta"]["complete"] is False
        assert data["meta"]["returned"] == 1
        assert any(w["code"] == "PARTIAL_RESULTS" for w in data["meta"]["warnings"])
        assert res.headers["cache-control"] == "public, max-age=300"

    async def slow_page1_handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        await asyncio.sleep(5.0)
        return json_upstream_response({})

    app_504 = create_app(
        settings=make_test_settings(search_deadline_seconds=0.1),
        clock=fixed_clock,
        transport=RecordingTransport(slow_page1_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_504), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert res.status_code == 504
        assert res.json()["error"]["code"] == "UPSTREAM_TIMEOUT"
        assert res.headers["cache-control"] == "no-store"

    # 3. Page cap & bounded concurrency: 200 reported pages -> at most 4 in-flight, 50 fetched, PAGE_CAP.
    in_flight = 0
    max_in_flight = 0

    async def cap_handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.001)
            page = (req.json_body or {}).get("page", 1)
            return json_upstream_response(
                {
                    "data": {
                        "page": page,
                        "pageSize": 24,
                        "total": 200,
                        "totalPages": 200,
                        "items": [_bsi_item(f"7YAKR4DA8VY{page:06d}", float(page))],
                    }
                }
            )
        finally:
            in_flight -= 1

    t_cap = RecordingTransport(cap_handler)
    app_cap = create_app(settings=make_test_settings(), clock=fixed_clock, transport=t_cap)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_cap), base_url="http://testserver"
    ) as client:
        res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=50")
        assert res.status_code == 200
        assert max_in_flight <= 4
        assert len(t_cap.calls) == 50
        data = res.json()
        assert data["meta"]["complete"] is False
        cap_warning = next(w for w in data["meta"]["warnings"] if w["code"] == "PAGE_CAP")
        assert cap_warning["params"]["distanceOrdered"] is True
        assert cap_warning["params"]["returned"] == 50
        assert "50" in cap_warning["message"]

        # Filtering capped 50-mile bucket down to radius=30 updates BOTH params.returned and message.
        res_narrow = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=30")
        assert res_narrow.status_code == 200
        assert len(t_cap.calls) == 50  # served from bucket-50 cache
        narrow_data = res_narrow.json()
        narrow_warn = next(w for w in narrow_data["meta"]["warnings"] if w["code"] == "PAGE_CAP")
        assert narrow_warn["params"]["returned"] == narrow_data["meta"]["returned"] == 30
        assert "30" in narrow_warn["message"]


async def test_hyundai_malformed_followup_pages_are_partial_and_cached(
    fixed_clock: FixedClock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="evfinder")
    for malformed in (b"not JSON", b'{"unexpected":true}'):

        def handler(
            req: UpstreamRequest, _timeout: float | None, malformed_body: bytes = malformed
        ) -> UpstreamResponse:
            page = (req.json_body or {}).get("page", 1)
            if page == 2:
                return UpstreamResponse(200, {"content-type": "application/json"}, malformed_body)
            if page == 3:
                return UpstreamResponse(503, {}, b"unavailable")
            return json_upstream_response(
                {
                    "data": {
                        "page": 1,
                        "pageSize": 24,
                        "total": 3,
                        "totalPages": 3,
                        "items": [_bsi_item("7YAKR4DA8VY000101", 5.0)],
                    }
                }
            )

        transport = RecordingTransport(handler)
        app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            response = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert response.status_code == 200
            body = response.json()
            assert body["meta"]["complete"] is False
            assert body["meta"]["returned"] == 1
            warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
            assert warning["params"]["failedPages"] == 2
            assert response.headers["cache-control"] == "public, max-age=300"
            cached = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert cached.status_code == 200
            assert len(transport.calls) == 3

        events = [
            json.loads(record.getMessage())
            for record in caplog.records
            if record.name == "evfinder"
        ]
        search = next(event for event in events if event["event"] == "inventory_search")
        assert search["upstreamCalls"] == 3
        caplog.clear()


async def test_validation_disabled_retired_and_fault_injection(
    fixed_clock: FixedClock,
    validation_vectors: dict[str, Any],
    api_schema: dict[str, Any],
) -> None:
    err_validator = schema_validator(api_schema, "ErrorEnvelope")
    transport = RecordingTransport(
        lambda _r, _t: json_upstream_response({"data": {"totalPages": 1, "items": []}})
    )
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Invalid ZIPs and radii -> 422, zero upstream calls.
        for case in validation_vectors["zip"]:
            if case["api"] != "invalid":
                continue
            r = await client.get(
                "/api/v1/inventory/hyundai/ioniq-5", params={"zip": case["value"], "radius": "25"}
            )
            assert r.status_code == 422
            err_validator.validate(r.json())

        for case in validation_vectors["radius"]:
            if case["api"] != "invalid":
                continue
            r = await client.get(
                "/api/v1/inventory/hyundai/ioniq-5",
                params={"zip": "90210", "radius": case["value"]},
            )
            assert r.status_code == 422
            err_validator.validate(r.json())

        # Cross-make and retired models -> 404, zero upstream calls.
        for case in validation_vectors["model"]:
            if case["api"] != 404:
                continue
            r = await client.get(
                f"/api/v1/inventory/{case['make']}/{case['model']}",
                params={"zip": "90210", "radius": "25"},
            )
            assert r.status_code == 404
            err_validator.validate(r.json())

        # Disabled make (CAT-005) -> 503, zero upstream calls (gated catalog copy, own transport).
        gated_catalog, disabled_make, disabled_model = _disabled_make_catalog()
        gated_transport = RecordingTransport(
            lambda _r, _t: json_upstream_response({"data": {"totalPages": 1, "items": []}})
        )
        gated_app = create_app(
            settings=make_test_settings(),
            catalog=gated_catalog,
            clock=fixed_clock,
            transport=gated_transport,
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=gated_app), base_url="http://testserver"
        ) as gated_client:
            r_disabled = await gated_client.get(
                f"/api/v1/inventory/{disabled_make}/{disabled_model}?zip=10001&radius=50"
            )
        assert r_disabled.status_code == 503
        assert r_disabled.json()["error"]["code"] == "MAKE_DISABLED"
        assert len(gated_transport.calls) == 0
        assert len(transport.calls) == 0

    # Fault injection matrix: upstream 404, 500, timeout, invalid JSON, schema mismatch -> 502/502/504/502/502.
    faults: list[tuple[Any, int]] = [
        (lambda _r, _t: UpstreamResponse(404, {}, b"not found"), 502),
        (lambda _r, _t: UpstreamResponse(500, {}, b"err"), 502),
        (lambda _r, _t: (_ for _ in ()).throw(UpstreamTimeoutError("timeout")), 504),
        (lambda _r, _t: UpstreamResponse(200, {}, b"<html>bad</html>"), 502),
        (lambda _r, _t: json_upstream_response({"unexpected": True}), 502),
    ]
    for handler, expected_status in faults:
        f_app = create_app(
            settings=make_test_settings(), clock=fixed_clock, transport=RecordingTransport(handler)
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=f_app), base_url="http://testserver"
        ) as client:
            r = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert r.status_code == expected_status
            body = r.json()
            err_validator.validate(body)
            assert r.headers["cache-control"] == "no-store"
            # No upstream hostnames leak into message.
            assert "hyundaiusa.com" not in body["error"]["message"]
            assert "papp-bsi-api" not in body["error"]["message"]


async def test_circuit_breaker_opens_after_five_failures(fixed_clock: FixedClock) -> None:
    transport = RecordingTransport(lambda _r, _t: UpstreamResponse(500, {}, b"down"))
    app = create_app(settings=make_test_settings(), clock=fixed_clock, transport=transport)
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        for _ in range(5):
            r = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert r.status_code == 502
        r_open = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_open.status_code == 503
        assert r_open.json()["error"]["code"] == "CIRCUIT_OPEN"
        assert r_open.json()["error"]["message"] == "Hyundai inventory is temporarily unavailable."
        assert len(transport.calls) == 5

        # Advance 60s into half_open: bare VIN_UNRESOLVABLE must NOT wedge the breaker.
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=60))
        r_unres = await client.get("/api/v1/vin/hyundai/7YAKR4DA8VY083865")
        assert r_unres.status_code == 404
        assert r_unres.json()["error"]["code"] == "VIN_UNRESOLVABLE"
        # Next inventory call still runs the half-open probe (502, not wedged 503).
        r_probe = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_probe.status_code == 502
        assert len(transport.calls) == 6


async def test_vin_detail_resolution_codes_counters_and_validation(fixed_clock: FixedClock) -> None:
    def handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        vin = (req.params or {}).get("vin", "")
        if vin == "7YAKR4DA8VY083865":
            return UpstreamResponse(
                200,
                {"content-type": "application/json"},
                load_cassette_bytes("hyundai/ioniq5_vin_detail.json"),
            )
        return UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("hyundai/ioniq5_vin_not_found.json"),
        )

    app = create_app(
        settings=make_test_settings(), clock=fixed_clock, transport=RecordingTransport(handler)
    )
    valid_ref = encode_detail_ref(model_slug="ioniq-5", model_year=2027)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Malformed VIN -> 422.
        r_bad = await client.get("/api/v1/vin/hyundai/SHORTVIN")
        assert r_bad.status_code == 422

        # Unknown make -> 404.
        r_make = await client.get("/api/v1/vin/unknownmake/7YAKR4DA8VY083865")
        assert r_make.status_code == 404

        # No ref + empty VIN index -> 404 VIN_UNRESOLVABLE.
        r_unres = await client.get("/api/v1/vin/hyundai/7YAKR4DA8VY083865")
        assert r_unres.status_code == 404
        assert r_unres.json()["error"]["code"] == "VIN_UNRESOLVABLE"
        assert r_unres.headers["cache-control"] == "no-store"

        # Invalid ref treated as absent -> still VIN_UNRESOLVABLE (not 400/422).
        r_badref = await client.get("/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref=!!!bad")
        assert r_badref.status_code == 404
        assert r_badref.json()["error"]["code"] == "VIN_UNRESOLVABLE"

        # Valid ref for unlisted VIN -> 404 VIN_NOT_LISTED.
        r_gone = await client.get(
            "/api/v1/vin/hyundai/KM8KRDDF0SU000000", params={"ref": valid_ref}
        )
        assert r_gone.status_code == 404
        assert r_gone.json()["error"]["code"] == "VIN_NOT_LISTED"

        # Valid ref for live VIN (lowercase accepted) -> 200.
        r_ok = await client.get("/api/v1/vin/hyundai/7yakr4da8vy083865", params={"ref": valid_ref})
        assert r_ok.status_code == 200
        assert r_ok.json()["vin"] == "7YAKR4DA8VY083865"

        # Repeat hits cache (200) and weak ETag returns 304.
        r_hit = await client.get("/api/v1/vin/hyundai/7YAKR4DA8VY083865", params={"ref": valid_ref})
        assert r_hit.status_code == 200
        r_304 = await client.get(
            "/api/v1/vin/hyundai/7YAKR4DA8VY083865",
            params={"ref": valid_ref},
            headers={"If-None-Match": f"W/{r_hit.headers['etag']}"},
        )
        assert r_304.status_code == 304

        # Disabled make on VIN detail -> 503 (CAT-005 gated catalog copy).
        gated_catalog, disabled_make, _ = _disabled_make_catalog()
        gated_transport = RecordingTransport(
            lambda _r, _t: json_upstream_response({"data": {"totalPages": 1, "items": []}})
        )
        gated_app = create_app(
            settings=make_test_settings(),
            catalog=gated_catalog,
            clock=fixed_clock,
            transport=gated_transport,
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=gated_app), base_url="http://testserver"
        ) as gated_client:
            r_dis = await gated_client.get(f"/api/v1/vin/{disabled_make}/3FMTK3R77TMA11633")
        assert r_dis.status_code == 503
        assert len(gated_transport.calls) == 0

    # Upstream 500 and timeout on VIN detail -> 502 and 504 with API-005 envelope.
    for fault_handler, expected in (
        (lambda _r, _t: UpstreamResponse(500, {}, b"err"), 502),
        (lambda _r, _t: (_ for _ in ()).throw(UpstreamTimeoutError("timeout")), 504),
    ):
        fault_app = create_app(
            settings=make_test_settings(),
            clock=fixed_clock,
            transport=RecordingTransport(fault_handler),
        )
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=fault_app), base_url="http://testserver"
        ) as client:
            rf = await client.get(
                "/api/v1/vin/hyundai/7YAKR4DA8VY083865", params={"ref": valid_ref}
            )
            assert rf.status_code == expected
            assert rf.headers["cache-control"] == "no-store"

    metrics = app.state.container.metrics
    assert metrics.vin_outcomes[("hyundai", "unresolvable", "index")] == 2
    assert metrics.vin_outcomes[("hyundai", "not_listed", "ref")] == 1
    assert metrics.vin_outcomes[("hyundai", "listed", "ref")] == 1


async def test_client_errors_health_version_faults_and_gzip(fixed_clock: FixedClock) -> None:
    received: list[dict[str, Any]] = []

    def flaky_sink(record: dict[str, Any]) -> None:
        received.append(record)
        if "explode" in record["errorMessage"]:
            raise RuntimeError("sink failed")

    app = create_app(
        settings=make_test_settings(version="2.0.0"),
        clock=fixed_clock,
        transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
        error_sink=flaky_sink,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Health & version.
        assert (await client.get("/api/liveness")).status_code == 200
        assert (await client.get("/api/readiness")).status_code == 200
        v_res = await client.get("/api/version")
        assert v_res.status_code == 200
        assert v_res.json() == {"apiVersion": "2.0.0"}

        # Client errors: unicode, ZIP scrubbing, sink error swallowed, missing fields 422, >8KB 413.
        ok = await client.post(
            "/api/v1/client-errors",
            json={
                "errorMessage": "Error at /search?zip=90210 — café ⚡ explode",
                "userAgent": "TestBrowser/1.0",
                "appVersion": "2.0.0",
            },
        )
        assert ok.status_code == 202
        assert ok.json() == {"status": "OK"}
        assert len(received) == 1
        assert "90210" not in received[0]["errorMessage"]
        assert "902xx" in received[0]["errorMessage"]

        missing = await client.post("/api/v1/client-errors", json={"errorMessage": "x"})
        assert missing.status_code == 422

        empty_msg = await client.post(
            "/api/v1/client-errors",
            json={"errorMessage": "", "userAgent": "ua", "appVersion": "2.0.0"},
        )
        assert empty_msg.status_code == 422

        huge = await client.post(
            "/api/v1/client-errors",
            content=b'{"errorMessage":"'
            + b"a" * 9000
            + b'","userAgent":"ua","appVersion":"2.0.0"}',
            headers={"content-type": "application/json"},
        )
        assert huge.status_code == 413

        # Streaming body without Content-Length exceeding 8 KB is rejected incrementally with 413.
        async def chunked_huge() -> AsyncIterator[bytes]:
            yield b'{"errorMessage":"'
            for _ in range(10):
                yield b"b" * 1024
            yield b'","userAgent":"ua","appVersion":"2.0.0"}'

        huge_stream = await client.post(
            "/api/v1/client-errors",
            content=chunked_huge(),
            headers={"content-type": "application/json"},
        )
        assert huge_stream.status_code == 413

        # Test fault route active in non-prod.
        fault = await client.get("/api/test/error/503")
        assert fault.status_code == 503
        assert fault.json()["error"]["code"] == "TEST_ERROR_503"

        # GZip compression on catalog response (> 1 KB).
        gz = await client.get("/api/v1/catalog", headers={"Accept-Encoding": "gzip"})
        assert gz.status_code == 200
        assert gz.headers.get("content-encoding") == "gzip"


async def test_security_edge_auth_sec_fetch_site_cf_ip_rate_limit_and_cors(
    fixed_clock: FixedClock,
) -> None:
    prod_settings = make_test_settings(
        env="production",
        relay_url="https://relay.example.com",
        relay_key="synthetic-relay-key",
        edge_auth_enabled=True,
        edge_auth_header=TEST_AUTH_HEADER,
        edge_auth_secret=TEST_AUTH_TOKEN,
        rate_limit_per_minute=60,
        rate_limit_burst=2,
    )
    app = create_app(
        settings=prod_settings,
        clock=fixed_clock,
        transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
    )

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Liveness and readiness are exempt.
        assert (await client.get("/api/liveness")).status_code == 200
        assert (await client.get("/api/readiness")).status_code == 200

        # Version and API routes require the configured header; missing/wrong -> 403 empty body.
        for path in ("/api/version", "/api/v1/catalog"):
            r_no = await client.get(path, headers={"CF-Connecting-IP": "1.2.3.4"})
            assert r_no.status_code == 403
            assert r_no.content == b""

            r_bad = await client.get(path, headers={TEST_AUTH_HEADER: "wrong"})
            assert r_bad.status_code == 403
            assert r_bad.content == b""

        # Unauthenticated spoofed CF-Connecting-IP created zero rate-limit buckets.
        assert len(app.state.container.rate_limiter) == 0

        # Valid header succeeds on /api/version and /api/v1/catalog.
        auth = {TEST_AUTH_HEADER: TEST_AUTH_TOKEN}
        assert (await client.get("/api/version", headers=auth)).status_code == 200

        # Sec-Fetch-Site: cross-site rejected on /api/*, same-origin & none allowed.
        r_cross = await client.get(
            "/api/v1/catalog", headers={**auth, "Sec-Fetch-Site": "cross-site"}
        )
        assert r_cross.status_code == 403
        assert (
            await client.get("/api/v1/catalog", headers={**auth, "Sec-Fetch-Site": "same-origin"})
        ).status_code == 200
        assert (
            await client.get("/api/v1/catalog", headers={**auth, "Sec-Fetch-Site": "none"})
        ).status_code == 200

        # Authenticated CF-Connecting-IP keys the rate limiter independently per IP.
        r_ip1_a = await client.get(
            "/api/v1/catalog", headers={**auth, "CF-Connecting-IP": "198.51.100.1"}
        )
        r_ip1_b = await client.get(
            "/api/v1/catalog", headers={**auth, "CF-Connecting-IP": "198.51.100.1"}
        )
        r_ip1_c = await client.get(
            "/api/v1/catalog", headers={**auth, "CF-Connecting-IP": "198.51.100.1"}
        )
        assert r_ip1_a.status_code == 200
        assert r_ip1_b.status_code == 200
        assert r_ip1_c.status_code == 429
        assert "retry-after" in r_ip1_c.headers

        r_ip2 = await client.get(
            "/api/v1/catalog", headers={**auth, "CF-Connecting-IP": "198.51.100.2"}
        )
        assert r_ip2.status_code == 200

        # Production omits CORS headers and disables test fault endpoint (404).
        r_cors = await client.get(
            "/api/version", headers={**auth, "Origin": "https://foreign.example.com"}
        )
        assert "access-control-allow-origin" not in r_cors.headers
        r_fault = await client.get("/api/test/error/500", headers=auth)
        assert r_fault.status_code == 404

    # Non-production with CORS allowlist permits configured origin (including Sec-Fetch-Site & OPTIONS preflight).
    local_app = create_app(
        settings=make_test_settings(env="local", cors_origins=["http://localhost:5180"]),
        clock=fixed_clock,
        transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=local_app), base_url="http://testserver"
    ) as client:
        r_preflight = await client.options(
            "/api/v1/catalog",
            headers={
                "Origin": "http://localhost:5180",
                "Access-Control-Request-Method": "GET",
                "Sec-Fetch-Site": "same-site",
            },
        )
        assert r_preflight.status_code == 200
        assert r_preflight.headers.get("access-control-allow-origin") == "http://localhost:5180"

        r_ok = await client.get(
            "/api/v1/catalog",
            headers={"Origin": "http://localhost:5180", "Sec-Fetch-Site": "same-site"},
        )
        assert r_ok.status_code == 200
        assert r_ok.headers.get("access-control-allow-origin") == "http://localhost:5180"

        r_other = await client.get(
            "/api/v1/catalog",
            headers={"Origin": "https://evil.example.com", "Sec-Fetch-Site": "cross-site"},
        )
        assert r_other.status_code == 403
        assert "access-control-allow-origin" not in r_other.headers


async def test_empty_year_window_short_circuit_and_vin_index_resolution(
    fixed_clock: FixedClock, catalog: Any
) -> None:
    from dataclasses import replace

    # Shift window to 2026-2028 so ioniq-6 (supportedYears=[2025]) misses the window.
    shifted_catalog = replace(catalog, year_first=2026, year_last=2028)
    transport = RecordingTransport(
        lambda req, _t: UpstreamResponse(
            200,
            {"content-type": "application/json"},
            load_cassette_bytes("hyundai/ioniq5_90210_p1.json")
            if req.url.endswith("/search") and (req.json_body or {}).get("page") == 1
            else load_cassette_bytes("hyundai/ioniq5_90210_p2.json")
            if req.url.endswith("/search")
            else load_cassette_bytes("hyundai/ioniq5_vin_detail.json"),
        )
    )
    app = create_app(
        settings=make_test_settings(),
        catalog=shifted_catalog,
        clock=fixed_clock,
        transport=transport,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # CAT-003 / API-002: empty window intersection makes zero upstream calls.
        r_empty = await client.get("/api/v1/inventory/hyundai/ioniq-6?zip=90210&radius=25")
        assert r_empty.status_code == 200
        assert r_empty.json()["vehicles"] == []
        assert r_empty.json()["meta"]["years"] == []
        assert len(transport.calls) == 0

        # Populate VIN index via inventory search, then fetch VIN detail WITHOUT ref -> 200 via index!
        r_inv = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_inv.status_code == 200
        vin = r_inv.json()["vehicles"][0]["vin"]

        r_vin = await client.get(f"/api/v1/vin/hyundai/{vin}")
        assert r_vin.status_code == 200
        assert r_vin.json()["vin"] == vin
        assert app.state.container.metrics.vin_outcomes[("hyundai", "listed", "index")] == 1
