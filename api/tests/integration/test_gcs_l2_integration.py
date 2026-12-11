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

"""ASGI integration tests for GCS L2 tiered caching ([API-006], [NFR-004], [NFR-006], [UPS-004], [UPS-010])."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx2

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.core.gcs_cache import GcsCache, TieredCache
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamStatusError
from tests.conftest import (
    RecordingTransport,
    json_upstream_response,
    load_cassette_bytes,
    make_test_settings,
)
from tests.unit.test_gcs_cache import FakeGcsBucket


def _bsi_payload(vin: str = "7YAKN4DA0TY064624", dist: float = 8.4) -> dict[str, Any]:
    return {
        "data": {
            "total": 1,
            "totalPages": 1,
            "items": [
                {
                    "vin": vin,
                    "modelYear": 2026,
                    "model": "IONIQ 5",
                    "trim": "Limited",
                    "msrp": 55000.0,
                    "dealerInternetPrice": 53500.0,
                    "exteriorColor": "ATLAS WHITE",
                    "exteriorGenericColor": "white",
                    "interiorColor": "BLACK",
                    "drivetrain": "ALL WHEEL DRIVE",
                    "drivetrainName": "AWD",
                    "inventoryStatusCode": "DS",
                    "plannedDeliveryDate": None,
                    "dealerName": "Example Hyundai",
                    "dealerCode": "CA123",
                    "dealerAddress": "100 Main St",
                    "distanceFromOrigin": str(dist),
                    "dealerVDPURL": f"https://dealer.example.com/vdp/{vin}",
                    "exteriorImage": "//s7d1.scene7.com/is/image/hyundai/ioniq5",
                    "bsiSwatchImages": {"exterior": ["#ffffff"]},
                }
            ],
        }
    }


async def test_l1_cold_restart_serves_inventory_and_vin_from_l2_and_warms_l1(
    fixed_clock: FixedClock,
) -> None:
    shared_bucket = FakeGcsBucket()

    # Instance A: warms L2 via real upstream fetch.
    calls_a = 0

    async def handler_a(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal calls_a
        calls_a += 1
        if "vehicleDetails.vin.json" in req.url:
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=load_cassette_bytes("hyundai/ioniq5_vin_detail.json"),
            )
        return json_upstream_response(_bsi_payload())

    l2_a = GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket)
    app_a = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=l2_a,
        transport=RecordingTransport(handler_a),
    )

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_a), base_url="https://test.local"
    ) as client_a:
        r_a = await client_a.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_a.status_code == 200
        assert calls_a == 1
        # Synchronous L2 write must already be finished before response returned!
        assert shared_bucket.write_count == 1
        assert len(shared_bucket.objects) == 1
        assert all("90210" not in name for name in shared_bucket.objects)

        ref = encode_detail_ref(model_slug="ioniq-5", model_year=2027, dealer_code="CA393")
        r_vin_a = await client_a.get(f"/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref={ref}")
        assert r_vin_a.status_code == 200
        assert calls_a == 2
        assert shared_bucket.write_count == 2

    # Instance B: completely cold L1 sharing the same GCS bucket; upstream MUST NOT be called.
    def fail_if_called(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        raise AssertionError(f"Upstream should not be called on L2 hit: {req.url}")

    l2_b = GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket)
    app_b = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=l2_b,
        transport=RecordingTransport(fail_if_called),
    )

    reads_before_b = shared_bucket.read_count
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_b), base_url="https://test.local"
    ) as client_b:
        # 1st inventory request on cold Instance B -> L2 hit (0 upstream, 1 L2 read, 1 L1 miss — never 2x).
        r_b1 = await client_b.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r_b1.status_code == 200
        assert r_b1.json() == r_a.json()
        assert shared_bucket.read_count == reads_before_b + 1
        assert app_b.state.container.metrics.cache_events["l1_miss"] == 1
        assert app_b.state.container.metrics.cache_events["l2_hit"] == 1
        assert app_b.state.container.vin_index.get("hyundai", "7YAKN4DA0TY064624") is not None

        # 2nd inventory request (and smaller radius in same bucket 25) -> L1 hit (0 extra L2 reads!).
        r_b2 = await client_b.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=10")
        assert r_b2.status_code == 200
        assert shared_bucket.read_count == reads_before_b + 1
        assert app_b.state.container.metrics.cache_events["l1_hit"] == 1

        # 1st VIN detail request on cold Instance B -> L2 hit (0 upstream, 1 L2 read), fills L1.
        r_vin_b1 = await client_b.get(f"/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref={ref}")
        assert r_vin_b1.status_code == 200
        assert r_vin_b1.json() == r_vin_a.json()
        assert shared_bucket.read_count == reads_before_b + 2
        assert app_b.state.container.metrics.cache_events["l2_hit"] == 2

        # 2nd VIN detail request -> L1 hit (0 extra L2 reads).
        r_vin_b2 = await client_b.get(f"/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref={ref}")
        assert r_vin_b2.status_code == 200
        assert shared_bucket.read_count == reads_before_b + 2
        assert app_b.state.container.metrics.cache_events["l1_hit"] == 2


async def test_expired_l2_entry_and_short_ttl_adapter_enforced_on_read(
    fixed_clock: FixedClock,
) -> None:
    shared_bucket = FakeGcsBucket()
    upstream_calls = 0

    class _ShortTtlHyundaiAdapter(HyundaiAdapter):
        # Simulate a 15-minute maxCacheTtl policy (Ford rule, UPS-010 / API-006).
        policy = replace(HyundaiAdapter.policy, max_cache_ttl=900)

    def handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal upstream_calls
        upstream_calls += 1
        return json_upstream_response(_bsi_payload(vin=f"7YAKN4DA0TY06460{upstream_calls}"))

    # Instance A populates L2 with 15-minute absolute expiry.
    app_a = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(handler),
        registry=AdapterRegistry([_ShortTtlHyundaiAdapter()]),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_a), base_url="https://test.local"
    ) as client_a:
        r1 = await client_a.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "public, max-age=900"
        assert upstream_calls == 1

    # Advance 15m01s -> L2 object still sits in bucket (1-day cleanup), but read-expiry ignores it!
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=901))
    app_b = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(handler),
        registry=AdapterRegistry([_ShortTtlHyundaiAdapter()]),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_b), base_url="https://test.local"
    ) as client_b:
        r2 = await client_b.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r2.status_code == 200
        assert upstream_calls == 2
        assert r2.json()["vehicles"][0]["vin"] == "7YAKN4DA0TY064602"


async def test_l2_outage_returns_200_and_upstream_errors_never_stored(
    fixed_clock: FixedClock,
) -> None:
    broken_bucket = FakeGcsBucket()
    broken_bucket.read_error = RuntimeError("GCS read outage")
    broken_bucket.write_error = RuntimeError("GCS write outage")

    calls = 0

    def ok_handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal calls
        calls += 1
        return json_upstream_response(_bsi_payload())

    l2_broken = GcsCache(bucket_name="broken-cache", clock=fixed_clock, bucket=broken_bucket)
    app = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=l2_broken,
        transport=RecordingTransport(ok_handler),
    )

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="https://test.local"
    ) as client:
        res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert res.status_code == 200
        assert calls == 1
        assert app.state.container.metrics.cache_events["l1_miss"] == 1
        assert app.state.container.metrics.cache_events["l2_read_error"] == 1
        assert app.state.container.metrics.cache_events["l2_write_error"] == 1
        assert len(app.state.container.metrics.l2_read_latencies_ms) == 1
        assert len(app.state.container.metrics.l2_write_latencies_ms) == 1

    # Upstream errors must NEVER be written to L2 (API-006).
    healthy_bucket = FakeGcsBucket()

    def failing_handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        raise UpstreamStatusError(502, "Upstream unavailable")

    err_app = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="healthy-cache", clock=fixed_clock, bucket=healthy_bucket),
        transport=RecordingTransport(failing_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=err_app), base_url="https://test.local"
    ) as client:
        err_res = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert err_res.status_code == 502
        assert err_res.headers["cache-control"] == "no-store"
        assert healthy_bucket.write_count == 0
        assert len(healthy_bucket.objects) == 0


async def test_concurrent_cold_l1_requests_coalesce_l2_reads_and_settings_wires_gcs_cache(
    fixed_clock: FixedClock,
) -> None:
    shared_bucket = FakeGcsBucket()
    upstream_calls = 0

    def handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal upstream_calls
        upstream_calls += 1
        return json_upstream_response(_bsi_payload())

    # 8 concurrent identical cold requests -> exactly 1 L2 read, 1 upstream call, 1 L2 write.
    app = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="https://test.local"
    ) as client:
        responses = await asyncio.gather(
            *(client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25") for _ in range(8))
        )
        assert all(r.status_code == 200 for r in responses)
        assert upstream_calls == 1
        assert shared_bucket.read_count == 1
        assert shared_bucket.write_count == 1

    # EVF_CACHE_GCS_BUCKET setting wires TieredCache(MemoryCache, GcsCache) automatically.
    settings_with_bucket = make_test_settings(cache_gcs_bucket="evfinder-cache-env-test")
    env_app = create_app(settings=settings_with_bucket, clock=fixed_clock)
    assert isinstance(env_app.state.container.cache, TieredCache)
    assert isinstance(env_app.state.container.cache._l2, GcsCache)


async def test_partial_result_stored_in_l2_for_at_most_five_minutes(
    fixed_clock: FixedClock,
) -> None:
    shared_bucket = FakeGcsBucket()
    calls = 0

    def partial_handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal calls
        calls += 1
        page = (req.json_body or {}).get("page", 1)
        if page == 1:
            body = _bsi_payload()
            body["data"]["total"] = 48
            body["data"]["totalPages"] = 2
            return json_upstream_response(body)
        raise UpstreamStatusError(503, "Page 2 unavailable")

    app_a = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(partial_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_a), base_url="https://test.local"
    ) as client_a:
        r1 = await client_a.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r1.status_code == 200
        assert r1.json()["meta"]["complete"] is False
        assert r1.headers["cache-control"] == "public, max-age=300"
        assert shared_bucket.write_count == 1
        calls_after_first = calls

    # At +4m59s, cold Instance B still serves the partial result from L2 (0 upstream calls).
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=299))
    app_b = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(partial_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_b), base_url="https://test.local"
    ) as client_b:
        r2 = await client_b.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r2.status_code == 200
        assert calls == calls_after_first

    # At +5m00s, cold Instance C ignores the expired L2 entry and re-fetches upstream.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=1))
    app_c = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(partial_handler),
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app_c), base_url="https://test.local"
    ) as client_c:
        r3 = await client_c.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
        assert r3.status_code == 200
        assert calls > calls_after_first


async def test_schema_incompatible_l2_payload_fails_open_without_poisoning_l1(
    fixed_clock: FixedClock,
    caplog,
) -> None:
    """API-006 / NFR-002 / NFR-004: invalid inner payload in L2 never 500s or poisons L1."""
    import logging

    from evfinder.core.cache import CacheEntry

    shared_bucket = FakeGcsBucket()
    seed_l2 = GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket)
    bad_entry = CacheEntry(
        payload=b'{"schemaDrift":true,"zip":"90210"}',
        fetched_at=fixed_clock.now(),
        expires_at=fixed_clock.now() + timedelta(minutes=60),
    )
    await seed_l2.set("inv:hyundai:ioniq-5:90210:25", bad_entry)
    await seed_l2.set("vin:hyundai:7YAKR4DA8VY083865", bad_entry)

    upstream_calls = 0

    def handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        nonlocal upstream_calls
        upstream_calls += 1
        if "vehicleDetails.vin.json" in req.url:
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=load_cassette_bytes("hyundai/ioniq5_vin_detail.json"),
            )
        return json_upstream_response(_bsi_payload())

    app = create_app(
        settings=make_test_settings(),
        clock=fixed_clock,
        l2_cache=GcsCache(bucket_name="shared-cache", clock=fixed_clock, bucket=shared_bucket),
        transport=RecordingTransport(handler),
    )
    ref = encode_detail_ref(model_slug="ioniq-5", model_year=2027, dealer_code="CA393")

    with caplog.at_level(logging.WARNING, logger="evfinder"):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="https://test.local"
        ) as client:
            # Inventory: bad inner L2 payload evicted, falls through to upstream, overwrites L1+L2 cleanly.
            r1 = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert r1.status_code == 200
            assert upstream_calls == 1

            # Follow-up inventory call hits clean L1 (proving L1 was not poisoned!).
            r2 = await client.get("/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25")
            assert r2.status_code == 200
            assert upstream_calls == 1

            # VIN detail: bad inner L2 payload evicted, falls through to upstream, overwrites L1+L2 cleanly.
            rv1 = await client.get(f"/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref={ref}")
            assert rv1.status_code == 200
            assert upstream_calls == 2

            rv2 = await client.get(f"/api/v1/vin/hyundai/7YAKR4DA8VY083865?ref={ref}")
            assert rv2.status_code == 200
            assert upstream_calls == 2

    assert app.state.container.metrics.cache_events["decode_error"] == 2
    assert app.state.container.metrics.cache_events["l2_read_error"] == 2
    assert "90210" not in caplog.text
