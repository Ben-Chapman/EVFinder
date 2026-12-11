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

"""Per-host priority token bucket with 429 Retry-After pausing (UPS-009)."""

from __future__ import annotations

import asyncio
import heapq
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from evfinder.clock import Clock
from evfinder.upstream.types import TrafficPriority

_PRIORITY_RANK: dict[TrafficPriority, int] = {"user": 0, "probe": 1, "panel": 2}


def parse_retry_after(header_value: str | None, *, now: datetime) -> float | None:
    """Parse an HTTP Retry-After header (delta-seconds or HTTP-date) into delay seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return max(0.0, (dt.astimezone(UTC) - now.astimezone(UTC)).total_seconds())
    except TypeError, ValueError:
        return None


class HostTokenBucket:
    """Async token bucket where user requests jump ahead of probe and panel traffic."""

    def __init__(
        self,
        *,
        rate_per_minute: int,
        burst: int | None = None,
        clock: Clock,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        if rate_per_minute < 1:
            raise ValueError("rate_per_minute must be >= 1")
        self.rate_per_minute = rate_per_minute
        self._rate_per_sec = rate_per_minute / 60.0
        self._capacity = float(burst if burst is not None else max(1, min(rate_per_minute, 10)))
        self._tokens = self._capacity
        self._clock = clock
        self._sleep = sleep
        self._updated_at = clock.now().timestamp()
        self._paused_until = 0.0
        self._seq = 0
        self._waiters: list[tuple[int, int, asyncio.Event]] = []
        self._active = False

    def pause_for(self, seconds: float) -> None:
        """Pause outbound traffic for this host after a 429 Retry-After response."""
        if seconds <= 0:
            return
        until = self._clock.now().timestamp() + seconds
        self._paused_until = max(self._paused_until, until)

    def pause_remaining(self) -> float:
        return max(0.0, self._paused_until - self._clock.now().timestamp())

    def _refill(self) -> float:
        now = self._clock.now().timestamp()
        elapsed = max(0.0, now - self._updated_at)
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rate_per_sec)
        self._updated_at = now
        return now

    async def acquire(self, priority: TrafficPriority = "user") -> None:
        """Acquire one token, honoring priority order and any active 429 pause."""
        rank = _PRIORITY_RANK[priority]
        if self._active or self._waiters:
            event = asyncio.Event()
            self._seq += 1
            entry = (rank, self._seq, event)
            heapq.heappush(self._waiters, entry)
            try:
                await event.wait()
            except asyncio.CancelledError:
                if entry in self._waiters:
                    self._waiters.remove(entry)
                    heapq.heapify(self._waiters)
                raise
        self._active = True
        try:
            while True:
                now = self._refill()
                if now < self._paused_until:
                    await self._sleep(self._paused_until - now)
                    continue
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return
                wait_seconds = (1.0 - self._tokens) / self._rate_per_sec
                await self._sleep(wait_seconds)
        finally:
            self._active = False
            if self._waiters:
                _, _, next_event = heapq.heappop(self._waiters)
                next_event.set()


class HostBudgetRegistry:
    """Holds one ``HostTokenBucket`` per upstream hostname (UPS-009)."""

    def __init__(
        self,
        *,
        default_rate_per_minute: int,
        clock: Clock,
        per_host_rates: dict[str, int] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._default_rate = default_rate_per_minute
        self._clock = clock
        self._per_host_rates = dict(per_host_rates or {})
        self._sleep = sleep
        self._buckets: dict[str, HostTokenBucket] = {}

    def for_host(self, host: str) -> HostTokenBucket:
        key = host.lower()
        bucket = self._buckets.get(key)
        if bucket is None:
            rate = self._per_host_rates.get(key, self._default_rate)
            bucket = HostTokenBucket(
                rate_per_minute=rate,
                # Published per-host budgets are rolling limits, not permission for an initial
                # burst in addition to a full minute of refill.
                burst=1 if key in self._per_host_rates else None,
                clock=self._clock,
                sleep=self._sleep,
            )
            self._buckets[key] = bucket
        return bucket
