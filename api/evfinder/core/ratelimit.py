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

"""Per-client token-bucket rate limiter with injected Clock (NFR-003)."""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass

from evfinder.clock import Clock


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated_at: float


class RateLimiter:
    """Bounded per-key token bucket supporting sustained rate plus burst."""

    def __init__(
        self,
        *,
        rate_per_minute: int,
        burst: int,
        clock: Clock,
        max_clients: int = 10_000,
    ) -> None:
        if rate_per_minute < 1:
            raise ValueError("rate_per_minute must be >= 1")
        if burst < 1:
            raise ValueError("burst must be >= 1")
        self._rate_per_sec = rate_per_minute / 60.0
        self._burst = float(burst)
        self._clock = clock
        self._max_clients = max_clients
        self._buckets: OrderedDict[str, _Bucket] = OrderedDict()

    def allow(self, key: str) -> tuple[bool, int]:
        """Consume 1 token for ``key``. Returns ``(allowed, retry_after_seconds)``."""
        now = self._clock.now().timestamp()
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket(tokens=self._burst, updated_at=now)
            self._buckets[key] = bucket
            while len(self._buckets) > self._max_clients:
                self._buckets.popitem(last=False)
        else:
            elapsed = max(0.0, now - bucket.updated_at)
            bucket.tokens = min(self._burst, bucket.tokens + elapsed * self._rate_per_sec)
            bucket.updated_at = now
            self._buckets.move_to_end(key)

        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return True, 0

        deficit = 1.0 - bucket.tokens
        retry_after = max(1, math.ceil(deficit / self._rate_per_sec))
        return False, retry_after

    def __len__(self) -> int:
        return len(self._buckets)
