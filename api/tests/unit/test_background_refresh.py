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

"""Out-of-band adapter cache warming ([MFR-FRD] /colors never on the request path, [UPS-003])."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import cast

import pytest

from evfinder.adapters.base import Adapter
from evfinder.adapters.ford import FordAdapter, FordColorsCache
from evfinder.clock import FixedClock
from evfinder.core.background_refresh import BackgroundRefresher
from evfinder.upstream.types import UpstreamError, UpstreamTransport
from tests.conftest import make_test_settings
from tests.support.cassettes import CassetteTransport
from tests.support.ford_fixture import register_ford_e2e_routes

_NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


class _FakeRefreshable:
    id = "fake"
    refresh_interval_seconds = 1800.0

    def __init__(self, *outcomes: Exception | None) -> None:
        self._outcomes = list(outcomes)
        self.read_timeouts: list[float | None] = []

    async def refresh_background(
        self, *, transport: UpstreamTransport, read_timeout: float | None = None
    ) -> None:
        self.read_timeouts.append(read_timeout)
        outcome = self._outcomes.pop(0) if self._outcomes else None
        if outcome is not None:
            raise outcome


class _HangingRefreshable(_FakeRefreshable):
    async def refresh_background(
        self, *, transport: UpstreamTransport, read_timeout: float | None = None
    ) -> None:
        await asyncio.Event().wait()


class _GatedSleep:
    """Records requested delays and blocks each sleep until the test releases it."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self._gate = asyncio.Event()

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        await self._gate.wait()

    def release(self) -> None:
        self._gate.set()
        self._gate = asyncio.Event()


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def _refresher(fake: _FakeRefreshable, sleep: _GatedSleep) -> BackgroundRefresher:
    return BackgroundRefresher(
        adapters=[cast(Adapter, fake)],
        transport=CassetteTransport(),
        settings=make_test_settings(adapter_read_timeouts={"fake": 7.5}),
        sleep=sleep,
        retry_delay_seconds=60.0,
    )


async def test_start_waits_for_first_refresh_then_reschedules_at_the_adapter_interval() -> None:
    fake, sleep = _FakeRefreshable(), _GatedSleep()
    refresher = _refresher(fake, sleep)

    await refresher.start(warmup_timeout=1.0)
    await _settle()

    assert fake.read_timeouts == [7.5]  # the per-adapter timeout, applied to the background call
    assert sleep.delays == [1800.0]

    sleep.release()
    await _settle()
    assert len(fake.read_timeouts) == 2
    await refresher.stop()


async def test_failed_refresh_is_logged_and_retried_on_the_short_delay(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake, sleep = _FakeRefreshable(UpstreamError("boom"), None), _GatedSleep()
    refresher = _refresher(fake, sleep)

    with caplog.at_level(logging.WARNING, logger="evfinder"):
        await refresher.start(warmup_timeout=1.0)
        await _settle()

    assert sleep.delays == [60.0]
    failures = [r.message for r in caplog.records if "background_refresh_failed" in r.message]
    assert len(failures) == 1 and '"adapter":"fake"' in failures[0]
    assert "UpstreamError" in failures[0]

    sleep.release()
    await _settle()
    assert len(fake.read_timeouts) == 2  # the loop survived the failure
    assert sleep.delays == [60.0, 1800.0]  # and went back to the normal interval on success
    await refresher.stop()


async def test_default_start_returns_immediately_even_when_upstream_hangs() -> None:
    refresher = _refresher(_HangingRefreshable(), _GatedSleep())

    await asyncio.wait_for(refresher.start(), timeout=0.5)  # no warm-up wait by default
    await refresher.stop()  # cancels the hung refresh without raising


async def test_start_is_bounded_by_the_warmup_timeout_when_upstream_hangs() -> None:
    refresher = _refresher(_HangingRefreshable(), _GatedSleep())

    await asyncio.wait_for(refresher.start(warmup_timeout=0.05), timeout=2)
    await refresher.stop()  # cancels the hung refresh without raising


async def test_ford_refresh_background_fills_both_palettes_from_colors_probes_only() -> None:
    transport = CassetteTransport()
    register_ford_e2e_routes(transport)
    adapter = FordAdapter(colors_cache=FordColorsCache(clock=FixedClock(_NOW)))

    await adapter.refresh_background(transport=transport)

    requests = transport.requests_for(host="www.ford.com")
    assert [r.url.rsplit("/", 1)[-1] for r in requests] == ["colors", "colors"]
    assert [r.params["nameplate"] for r in requests if r.params] == ["mach-e", "e-transit"]
    assert all(r.priority == "probe" for r in requests)
    assert adapter.colors_cache.lookup("mach-e", "PN4LH") == (
        "Glacier Gray Metallic Tri-coat",
        None,
    )
    assert adapter.colors_cache.lookup("e-transit", "YZ") == ("Oxford White", None)


async def test_one_failing_nameplate_never_skips_the_other_palette() -> None:
    transport = CassetteTransport()
    register_ford_e2e_routes(transport)
    transport.inject_fault(
        "status",
        host="www.ford.com",
        path_contains="/colors",
        status_code=503,
        predicate=lambda req: (req.params or {}).get("nameplate") == "mach-e",
    )
    adapter = FordAdapter(colors_cache=FordColorsCache(clock=FixedClock(_NOW)))

    with pytest.raises(UpstreamError):
        await adapter.refresh_background(transport=transport)

    assert adapter.colors_cache.lookup("e-transit", "YZ") == ("Oxford White", None)
    assert adapter.colors_cache.lookup("mach-e", "PN4LH")[1] == "COLORS_CACHE_MISS"


class _StubFordTransport:
    """Delegates to the cassette transport but fails the first nameplate (mach-e) its own way."""

    def __init__(self, inner: CassetteTransport, failure: BaseException) -> None:
        self._inner = inner
        self._failure = failure

    async def send(self, request, *, read_timeout=None):  # type: ignore[no-untyped-def]
        if (request.params or {}).get("nameplate") == "mach-e":
            raise self._failure
        return await self._inner.send(request, read_timeout=read_timeout)


def _stub_transport(failure: BaseException) -> UpstreamTransport:
    inner = CassetteTransport()
    register_ford_e2e_routes(inner)
    return cast(UpstreamTransport, _StubFordTransport(inner, failure))


async def test_concurrent_partial_upstream_error_still_caches_the_other_palette() -> None:
    adapter = FordAdapter(colors_cache=FordColorsCache(clock=FixedClock(_NOW)))
    failure = UpstreamError("first")

    with pytest.raises(UpstreamError) as caught:
        await adapter.refresh_colors(transport=_stub_transport(failure))

    assert caught.value is failure
    assert adapter.colors_cache.lookup("e-transit", "YZ") == ("Oxford White", None)


async def test_concurrent_unexpected_error_propagates_after_caching_the_other_palette() -> None:
    adapter = FordAdapter(colors_cache=FordColorsCache(clock=FixedClock(_NOW)))

    with pytest.raises(RuntimeError, match="bug"):
        await adapter.refresh_colors(transport=_stub_transport(RuntimeError("bug")))

    assert adapter.colors_cache.lookup("e-transit", "YZ") == ("Oxford White", None)


async def test_concurrent_cancellation_is_never_swallowed() -> None:
    adapter = FordAdapter(colors_cache=FordColorsCache(clock=FixedClock(_NOW)))

    with pytest.raises(asyncio.CancelledError):
        await adapter.refresh_colors(transport=_stub_transport(asyncio.CancelledError()))
