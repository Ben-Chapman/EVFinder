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

"""Unit tests for MemoryCache, SingleFlight, and VinIndex."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from evfinder.clock import FixedClock
from evfinder.core.cache import (
    Cache,
    CacheEntry,
    MemoryCache,
    SingleFlight,
    VinIndex,
    VinIndexEntry,
)
from evfinder.schemas.models import (
    Availability,
    Links,
    Media,
    Pricing,
    Seller,
    VehicleCore,
)


async def test_memory_cache_lru_and_expiry(fixed_clock: FixedClock) -> None:
    cache = MemoryCache(clock=fixed_clock, max_entries=2)
    assert isinstance(cache, Cache)
    now = fixed_clock.now()
    e1 = CacheEntry(payload=b"1", fetched_at=now, expires_at=now + timedelta(seconds=60))
    e2 = CacheEntry(payload=b"2", fetched_at=now, expires_at=now + timedelta(seconds=60))
    e3 = CacheEntry(payload=b"3", fetched_at=now, expires_at=now + timedelta(seconds=120))

    await cache.set("k1", e1)
    await cache.set("k2", e2)
    # Touch k1 so k2 is evicted when k3 is inserted.
    assert await cache.get("k1") == e1
    await cache.set("k3", e3)
    assert await cache.get("k2") is None
    assert await cache.get("k1") == e1
    assert await cache.get("k3") == e3

    # Advance past k1 expiry, before k3 expiry.
    fixed_clock.set(now + timedelta(seconds=61))
    assert await cache.get("k1") is None
    assert await cache.get("k3") == e3

    await cache.delete("k3")
    assert await cache.get("k3") is None
    await cache.close()


async def test_single_flight_deduplicates_concurrent_callers() -> None:
    sf = SingleFlight()
    gate = asyncio.Event()
    calls = 0

    async def factory() -> str:
        nonlocal calls
        calls += 1
        await gate.wait()
        return "value"

    tasks = [asyncio.create_task(sf.run("key", factory)) for _ in range(10)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*tasks)
    assert results == ["value"] * 10
    assert calls == 1


async def test_single_flight_propagates_errors_and_recovers() -> None:
    sf = SingleFlight()
    attempt = 0

    async def flaky() -> str:
        nonlocal attempt
        attempt += 1
        await asyncio.sleep(0)
        if attempt == 1:
            raise RuntimeError("boom")
        return "ok"

    results = await asyncio.gather(sf.run("k", flaky), sf.run("k", flaky), return_exceptions=True)
    assert all(isinstance(r, RuntimeError) for r in results)
    assert attempt == 1

    # Subsequent attempt runs fresh and succeeds.
    assert await sf.run("k", flaky) == "ok"
    assert attempt == 2


async def test_single_flight_cancellation_of_one_waiter_keeps_other_alive() -> None:
    sf = SingleFlight()
    gate = asyncio.Event()

    async def slow() -> str:
        await gate.wait()
        return "done"

    t1 = asyncio.create_task(sf.run("k", slow))
    t2 = asyncio.create_task(sf.run("k", slow))
    await asyncio.sleep(0)
    t1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t1
    gate.set()
    assert await t2 == "done"


def test_vin_index_enforces_freshness_and_capacity(fixed_clock: FixedClock) -> None:
    idx = VinIndex(clock=fixed_clock, max_entries=1)
    now = fixed_clock.now()
    core = VehicleCore(
        id="7YAKR4DA8VY083865",
        vin="7YAKR4DA8VY083865",
        make="Hyundai",
        make_slug="hyundai",
        model="IONIQ 5",
        model_slug="ioniq-5",
        model_variant=None,
        model_year=2027,
        trim="Limited",
        exterior_color="Digital Teal",
        exterior_color_family="BLUE",
        exterior_swatch_hex="#203c40",
        interior_color="Dark Green",
        drivetrain="RWD",
        drivetrain_label="Rear Wheel Drive",
        msrp=47700.0,
        pricing=Pricing(advertised=47822.0),
        availability=Availability(status="IN_STOCK", label="Available Now", date=None),
        seller=Seller(type="DEALER"),
        dealer_code="hyundai:CA393",
        upstream_days_on_lot=None,
        media=Media(hotlink_only=True),
        links=Links(),
        attribution=None,
    )
    entry = VinIndexEntry(
        vehicle=core,
        dealer=None,
        detail_ref="ref1",
        fetched_at=now,
        expires_at=now + timedelta(seconds=900),
    )
    idx.put("hyundai", core.id, entry)
    assert idx.get("hyundai", core.id.lower()) == entry

    fixed_clock.set(now + timedelta(seconds=901))
    assert idx.get("hyundai", core.id) is None
