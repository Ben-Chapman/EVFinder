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

"""Async cache protocol, bounded in-process L1 cache, single-flight and VIN index."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, TypeVar, runtime_checkable

from evfinder.clock import Clock
from evfinder.core.validation import normalize_vin
from evfinder.schemas.models import Dealer, VehicleCore

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """Serialized cache record with explicit fetch time and absolute UTC expiry.

    ``fetched_at`` anchors HTTP freshness headers (``Last-Modified``, ``ETag`` and remaining
    ``Cache-Control: max-age``). ``expires_at`` is an absolute UTC timestamp checked on every read
    so per-adapter TTLs and short partial-result TTLs hold uniformly across L1 and L2 tiers.
    """

    payload: bytes
    fetched_at: datetime
    expires_at: datetime

    def is_fresh(self, now: datetime) -> bool:
        return self.expires_at > now


@runtime_checkable
class Cache(Protocol):
    """Async key-value cache contract shared across L1 (in-process) and L2 (shared) tiers.

    Contract:
    - Keys are opaque UTF-8 strings structured by caller namespace (e.g.
      ``inv:{make}:{model}:{zip}:{bucket}`` or ``vin:{make}:{vin}``). Implementations that persist
      keys to external storage MUST hash keys before forming object names so user inputs (such as
      ZIP codes) never appear in storage paths or metadata.
    - ``get(key)`` returns a fresh ``CacheEntry`` if present and ``entry.expires_at > clock.now()``;
      otherwise it returns ``None``. Expired entries are never returned.
    - ``set(key, entry)`` stores ``entry`` with its absolute ``expires_at``. Persistence MUST complete
      before ``set`` returns (do not defer writes past the caller's response). Callers MUST NOT store
      error responses.
    - ``delete(key)`` removes ``key`` if present and is a no-op on a miss.
    - ``close()`` releases any underlying client resources and is idempotent.
    - Fault tolerance: remote/L2 implementations MUST catch storage failures, log and count them,
      and degrade to a miss / no-op rather than failing the request.
    """

    async def get(self, key: str) -> CacheEntry | None: ...

    async def set(self, key: str, entry: CacheEntry) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def close(self) -> None: ...


class MemoryCache:
    """Bounded LRU in-process L1 cache backed by an OrderedDict and injected Clock."""

    def __init__(self, *, clock: Clock, max_entries: int = 512) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self._clock = clock
        self._max_entries = max_entries
        self._store: OrderedDict[str, CacheEntry] = OrderedDict()

    async def get(self, key: str) -> CacheEntry | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        if not entry.is_fresh(self._clock.now()):
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return entry

    async def set(self, key: str, entry: CacheEntry) -> None:
        if not entry.is_fresh(self._clock.now()):
            self._store.pop(key, None)
            return
        self._store[key] = entry
        self._store.move_to_end(key)
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)

    async def delete(self, key: str) -> None:
        self._store.pop(key, None)

    async def close(self) -> None:
        return None

    def __len__(self) -> int:
        return len(self._store)


class _Flight[T]:
    __slots__ = ("task", "waiters")

    def __init__(self, task: asyncio.Task[T]) -> None:
        self.task = task
        self.waiters = 0


class SingleFlight:
    """Coalesces concurrent identical cache misses into a single upstream execution."""

    def __init__(self) -> None:
        self._inflight: dict[str, _Flight[object]] = {}

    async def run(self, key: str, factory: Callable[[], Awaitable[T]]) -> T:
        flight = self._inflight.get(key)
        if flight is None:
            task: asyncio.Task[object] = asyncio.create_task(self._execute(key, factory))
            flight = _Flight(task)
            self._inflight[key] = flight

        flight.waiters += 1
        try:
            result = await asyncio.shield(flight.task)
            return result  # type: ignore[return-value]
        except asyncio.CancelledError:
            if flight.waiters <= 1 and not flight.task.done():
                if self._inflight.get(key) is flight:
                    self._inflight.pop(key, None)
                flight.task.cancel()
            raise
        finally:
            flight.waiters -= 1

    async def _execute(self, key: str, factory: Callable[[], Awaitable[object]]) -> object:
        try:
            return await factory()
        finally:
            self._inflight.pop(key, None)


@dataclass(frozen=True, slots=True)
class VinIndexEntry:
    """Recent inventory snapshot kept as a fallback for VIN detail lookups."""

    vehicle: VehicleCore
    dealer: Dealer | None
    detail_ref: str | None
    fetched_at: datetime
    expires_at: datetime

    def is_fresh(self, now: datetime) -> bool:
        return self.expires_at > now


class VinIndex:
    """Bounded in-process index of recent inventory records, enforcing per-adapter freshness."""

    def __init__(self, *, clock: Clock, max_entries: int = 20_000) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self._clock = clock
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[str, str], VinIndexEntry] = OrderedDict()

    def put(self, make_slug: str, vin: str, entry: VinIndexEntry) -> None:
        if not entry.is_fresh(self._clock.now()):
            return
        norm_key = normalize_vin(vin) or vin
        key = (make_slug, norm_key)
        self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def get(self, make_slug: str, vin: str) -> VinIndexEntry | None:
        norm_key = normalize_vin(vin) or vin
        key = (make_slug, norm_key)
        entry = self._entries.get(key)
        if entry is None:
            return None
        if not entry.is_fresh(self._clock.now()):
            self._entries.pop(key, None)
            return None
        self._entries.move_to_end(key)
        return entry

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
