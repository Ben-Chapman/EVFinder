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

"""Unit tests for upstream token bucket, circuit breaker, and Httpx2Transport ([UPS-002], [UPS-009], [NFR-002])."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx2
import pytest

from evfinder.clock import FixedClock
from evfinder.upstream.circuit_breaker import CircuitBreaker
from evfinder.upstream.client import Httpx2Transport
from evfinder.upstream.token_bucket import HostBudgetRegistry, HostTokenBucket, parse_retry_after
from evfinder.upstream.types import (
    UpstreamRequest,
    UpstreamResponseTooLargeError,
    UpstreamTimeoutError,
)


async def test_token_bucket_prioritizes_user_over_panel_and_honors_429_pause(
    fixed_clock: FixedClock,
) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=seconds))
        await asyncio.sleep(0)

    bucket = HostTokenBucket(rate_per_minute=60, burst=1, clock=fixed_clock, sleep=fake_sleep)
    # Consume initial burst token.
    await bucket.acquire("user")

    order: list[str] = []

    async def runner(label: str, priority: str) -> None:
        await bucket.acquire(priority)  # type: ignore[arg-type]
        order.append(label)

    t_panel = asyncio.create_task(runner("panel", "panel"))
    t_probe = asyncio.create_task(runner("probe", "probe"))
    t_user = asyncio.create_task(runner("user", "user"))
    await asyncio.gather(t_panel, t_probe, t_user)

    # First waiter entered immediately; remaining waiters wake in strict priority order: user before probe.
    assert order[1:] == ["user", "probe"] or order == ["user", "probe", "panel"]

    # Pause from 429 Retry-After.
    bucket.pause_for(12.0)
    assert bucket.pause_remaining() == pytest.approx(12.0)
    await bucket.acquire("user")
    assert any(s >= 12.0 for s in sleeps)

    assert parse_retry_after("30", now=fixed_clock.now()) == 30.0
    assert parse_retry_after(None, now=fixed_clock.now()) is None


def test_circuit_breaker_opens_half_opens_and_closes(fixed_clock: FixedClock) -> None:
    cb = CircuitBreaker(
        clock=fixed_clock, failure_threshold=5, window_seconds=60, recovery_seconds=60
    )
    assert cb.state == "closed"
    for _ in range(4):
        assert cb.allow_request() is True
        cb.record_failure()
    assert cb.state == "closed"

    cb.record_failure()
    assert cb.state == "open"
    assert cb.allow_request() is False

    # Half-open slot released on cancellation allows another probe.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=60))
    assert cb.state == "half_open"
    assert cb.allow_request() is True
    assert cb.allow_request() is False  # second concurrent probe blocked
    cb.release_half_open()
    assert cb.allow_request() is True

    # Probe fails -> re-opens.
    cb.record_failure()
    assert cb.state == "open"

    # Wait again -> half_open -> probe succeeds -> closed.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=60))
    assert cb.allow_request() is True
    cb.record_success()
    assert cb.state == "closed"
    assert cb.allow_request() is True


async def test_httpx2_transport_retries_503_and_handles_timeout_and_size_cap(
    fixed_clock: FixedClock,
) -> None:
    attempts = 0

    def handler(req: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        assert "user-agent" in req.headers
        assert req.headers["user-agent"].startswith("python-httpx2/")
        if attempts == 1:
            return httpx2.Response(503, content=b"busy")
        return httpx2.Response(200, content=b'{"ok":true}')

    async def no_sleep(_s: float) -> None:
        return None

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    transport = Httpx2Transport(
        clock=fixed_clock,
        version="2.0.0",
        client=client,
        sleep=no_sleep,
        jitter=lambda: 0.0,
        max_response_bytes=1024,
    )
    resp = await transport.send(
        UpstreamRequest(method="GET", url="https://example.invalid/test", max_retries=1)
    )
    assert resp.status_code == 200
    assert attempts == 2

    # ReadTimeout does NOT retry (UPS-002: connect errors only); fails after 1 attempt.
    read_attempts = 0

    def read_timeout_handler(_req: httpx2.Request) -> httpx2.Response:
        nonlocal read_attempts
        read_attempts += 1
        raise httpx2.ReadTimeout("timed out")

    t_client = httpx2.AsyncClient(transport=httpx2.MockTransport(read_timeout_handler))
    t_transport = Httpx2Transport(
        clock=fixed_clock, version="2.0.0", client=t_client, sleep=no_sleep, jitter=lambda: 0.0
    )
    with pytest.raises(UpstreamTimeoutError):
        await t_transport.send(
            UpstreamRequest(method="GET", url="https://example.invalid/slow", max_retries=1)
        )
    assert read_attempts == 1

    # ConnectError retries once on idempotent request and succeeds on attempt 2.
    conn_attempts = 0

    def connect_err_handler(_req: httpx2.Request) -> httpx2.Response:
        nonlocal conn_attempts
        conn_attempts += 1
        if conn_attempts == 1:
            raise httpx2.ConnectError("refused")
        return httpx2.Response(200, content=b'{"ok":true}')

    c_client = httpx2.AsyncClient(transport=httpx2.MockTransport(connect_err_handler))
    c_transport = Httpx2Transport(
        clock=fixed_clock, version="2.0.0", client=c_client, sleep=no_sleep, jitter=lambda: 0.0
    )
    c_resp = await c_transport.send(
        UpstreamRequest(method="GET", url="https://example.invalid/conn", max_retries=1)
    )
    assert c_resp.status_code == 200
    assert conn_attempts == 2
    await c_client.aclose()

    # Oversized body rejected cleanly.
    big_client = httpx2.AsyncClient(
        transport=httpx2.MockTransport(lambda _r: httpx2.Response(200, content=b"x" * 2048))
    )
    big_transport = Httpx2Transport(
        clock=fixed_clock, version="2.0.0", client=big_client, max_response_bytes=1024
    )
    with pytest.raises(UpstreamResponseTooLargeError):
        await big_transport.send(UpstreamRequest(method="GET", url="https://example.invalid/big"))

    await client.aclose()
    await t_client.aclose()
    await big_client.aclose()


async def test_httpx2_transport_403_sticky_ua_fallback_and_429_bucket_pause(
    fixed_clock: FixedClock,
) -> None:
    seen_uas: list[str] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        ua = req.headers.get("user-agent", "")
        seen_uas.append(ua)
        if ua.startswith("python-httpx2/"):
            return httpx2.Response(403, content=b"blocked")
        if req.url.path == "/rate":
            return httpx2.Response(429, headers={"Retry-After": "15"}, content=b"slow down")
        return httpx2.Response(200, content=b'{"ok":true}')

    async def fake_sleep(seconds: float) -> None:
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=seconds))

    budgets = HostBudgetRegistry(default_rate_per_minute=120, clock=fixed_clock, sleep=fake_sleep)
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    transport = Httpx2Transport(
        clock=fixed_clock,
        version="2.0.0",
        client=client,
        budgets=budgets,
        sleep=fake_sleep,
        jitter=lambda: 0.0,
    )

    fallback = "EVFinder/2.0.0 (+https://theevfinder.com)"
    req = UpstreamRequest(
        method="GET",
        url="https://api.vendor.invalid/vehicles",
        fallback_user_agent=fallback,
        max_retries=1,
    )
    r1 = await transport.send(req)
    assert r1.status_code == 200
    assert seen_uas == [seen_uas[0], fallback]
    assert seen_uas[0].startswith("python-httpx2/")

    # Within 1 hour, sticky fallback UA is used directly without hitting 403.
    r2 = await transport.send(req)
    assert r2.status_code == 200
    assert seen_uas[-1] == fallback

    # 429 pauses that host's bucket.
    r3 = await transport.send(
        UpstreamRequest(method="GET", url="https://api.vendor.invalid/rate", max_retries=0)
    )
    assert r3.status_code == 429
    assert budgets.for_host("api.vendor.invalid").pause_remaining() == pytest.approx(15.0)

    # After 1 hour, fallback expires and default UA is attempted again.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=3601))
    r4 = await transport.send(req)
    assert r4.status_code == 200
    assert seen_uas[-2].startswith("python-httpx2/")
    assert seen_uas[-1] == fallback
    await client.aclose()
