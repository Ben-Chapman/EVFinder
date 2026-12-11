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

"""Unit tests for GcsCache and TieredCache ([API-006], [NFR-004], [NFR-006], [UPS-004], [UPS-010])."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from google.api_core.exceptions import NotFound

from evfinder.clock import FixedClock
from evfinder.core.cache import Cache, CacheEntry, MemoryCache
from evfinder.core.gcs_cache import (
    GcsCache,
    TieredCache,
    _is_not_found,
    hash_cache_key,
    normalize_prefix,
)
from evfinder.core.observability import MetricsRecorder

_UNSET = object()


class FakeGcsBlob:
    def __init__(self, bucket: FakeGcsBucket, name: str) -> None:
        self._bucket = bucket
        self._name = name

    def download_as_bytes(self, *, timeout: float | None = None, retry: Any = _UNSET) -> bytes:
        self._bucket.read_count += 1
        self._bucket.last_timeout = timeout
        self._bucket.last_retry = retry
        if self._bucket.read_error is not None:
            raise self._bucket.read_error
        if self._name not in self._bucket.objects:
            raise NotFound(f"Object not found: {self._name}")
        return self._bucket.objects[self._name]

    def upload_from_string(
        self,
        data: str | bytes,
        *,
        content_type: str | None = None,
        timeout: float | None = None,
        retry: Any = _UNSET,
    ) -> None:
        self._bucket.write_count += 1
        self._bucket.last_content_type = content_type
        self._bucket.last_timeout = timeout
        self._bucket.last_retry = retry
        if self._bucket.write_error is not None:
            raise self._bucket.write_error
        raw = data.encode("utf-8") if isinstance(data, str) else data
        self._bucket.objects[self._name] = raw

    def delete(self, *, timeout: float | None = None, retry: Any = _UNSET) -> None:
        self._bucket.delete_count += 1
        self._bucket.last_timeout = timeout
        self._bucket.last_retry = retry
        if self._bucket.delete_error is not None:
            raise self._bucket.delete_error
        if self._name not in self._bucket.objects:
            raise NotFound(f"Object not found: {self._name}")
        del self._bucket.objects[self._name]


class FakeGcsBucket:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.read_count = 0
        self.write_count = 0
        self.delete_count = 0
        self.read_error: Exception | None = None
        self.write_error: Exception | None = None
        self.delete_error: Exception | None = None
        self.last_content_type: str | None = None
        self.last_timeout: float | None = None
        self.last_retry: Any = _UNSET

    def blob(self, blob_name: str) -> FakeGcsBlob:
        return FakeGcsBlob(self, blob_name)


def test_hash_cache_key_strips_zip_and_normalizes_prefix() -> None:
    obj_name, digest = hash_cache_key("inv:hyundai:ioniq-5:90210:25", prefix="/cache/v1/")
    assert obj_name == f"cache/v1/{digest}.json"
    assert len(digest) == 64
    assert "90210" not in obj_name
    assert "hyundai" not in obj_name
    assert "ioniq-5" not in obj_name

    # Leading-zero ZIP also hashed with no plaintext leakage.
    obj_name_0, _ = hash_cache_key("inv:ford:mustang-mach-e:01010:50", prefix="")
    assert "01010" not in obj_name_0
    assert normalize_prefix("  ") == ""
    assert normalize_prefix("///nested/cache///") == "nested/cache/"


def test_gcs_cache_rejects_empty_bucket_name() -> None:
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    with pytest.raises(ValueError):
        GcsCache(bucket_name="   ", clock=clock)


async def test_gcs_cache_roundtrip_read_expiry_and_no_zip_in_objects(caplog) -> None:
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    metrics = MetricsRecorder()
    bucket = FakeGcsBucket()
    cache = GcsCache(
        bucket_name="evfinder-cache-test",
        clock=clock,
        metrics=metrics,
        version="2.0.0-test",
        bucket=bucket,
        timeout_seconds=1.5,
    )
    assert isinstance(cache, Cache)

    key = "inv:ford:mustang-mach-e:90210:25"
    with caplog.at_level(logging.INFO, logger="evfinder.cache.gcs"):
        # Miss on empty bucket is l2_miss (NOT l2_read_error) and passes retry=None.
        assert await cache.get(key) is None
        assert metrics.cache_events["l2_miss"] == 1
        assert metrics.cache_events["l2_read_error"] == 0
        assert len(metrics.l2_read_latencies_ms) == 1
        assert bucket.last_timeout == 1.5
        assert bucket.last_retry is None

        # Ford 15-minute TTL entry (UPS-010).
        entry = CacheEntry(
            payload=b'{"vehicles":[]}',
            fetched_at=clock.now(),
            expires_at=clock.now() + timedelta(minutes=15),
        )
        await cache.set(key, entry)
        assert bucket.write_count == 1
        assert bucket.last_content_type == "application/json"
        assert bucket.last_retry is None
        assert len(metrics.l2_write_latencies_ms) == 1

        # Verify stored object name and envelope never contain the ZIP or raw key.
        assert len(bucket.objects) == 1
        stored_name, stored_bytes = next(iter(bucket.objects.items()))
        assert "90210" not in stored_name
        assert "90210" not in stored_bytes.decode("utf-8")
        envelope = json.loads(stored_bytes.decode("utf-8"))
        assert set(envelope.keys()) == {"v", "fetchedAt", "expiresAt", "payloadB64"}

        # Fresh at +14m59s.
        clock.set(datetime(2026, 12, 7, 12, 14, 59, tzinfo=UTC))
        hit = await cache.get(key)
        assert hit == entry
        assert metrics.cache_events["l2_hit"] == 1

        # Expired at +15m00s -> ignored on read even though object remains in bucket.
        clock.set(datetime(2026, 12, 7, 12, 15, 0, tzinfo=UTC))
        assert await cache.get(key) is None
        assert metrics.cache_events["l2_expired"] == 1
        assert metrics.cache_events["l2_miss"] == 2
        assert len(bucket.objects) == 1

        # Writing an already-expired entry is a no-op.
        prior_writes = bucket.write_count
        await cache.set(key, entry)
        assert bucket.write_count == prior_writes

        # Delete existing + delete missing (NotFound -> silent no-op, retry=None).
        await cache.delete(key)
        assert bucket.last_retry is None
        assert len(bucket.objects) == 0
        await cache.delete(key)

    # NFR-006: non-error L2 reads and writes emit structured JSON latency telemetry with no ZIP.
    records = [json.loads(r.message) for r in caplog.records]
    assert any(
        r["event"] == "cache_l2"
        and r["op"] == "read"
        and r["outcome"] == "miss"
        and "latencyMs" in r
        for r in records
    )
    assert any(
        r["event"] == "cache_l2"
        and r["op"] == "read"
        and r["outcome"] == "hit"
        and "latencyMs" in r
        for r in records
    )
    assert any(
        r["event"] == "cache_l2"
        and r["op"] == "read"
        and r["outcome"] == "expired"
        and "latencyMs" in r
        for r in records
    )
    assert any(
        r["event"] == "cache_l2"
        and r["op"] == "write"
        and r["outcome"] == "ok"
        and "latencyMs" in r
        for r in records
    )
    assert "90210" not in caplog.text


async def test_gcs_cache_fail_open_on_read_decode_write_and_delete_errors(caplog) -> None:
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    metrics = MetricsRecorder()
    bucket = FakeGcsBucket()
    cache = GcsCache(
        bucket_name="evfinder-cache-test",
        clock=clock,
        metrics=metrics,
        version="2.0.0-test",
        bucket=bucket,
    )
    key = "inv:hyundai:ioniq-5:90210:25"
    obj_name, _ = hash_cache_key(key)
    entry = CacheEntry(
        payload=b'{"ok":true}',
        fetched_at=clock.now(),
        expires_at=clock.now() + timedelta(minutes=60),
    )

    with caplog.at_level(logging.WARNING, logger="evfinder.cache.gcs"):
        # Read error -> fail open.
        bucket.read_error = RuntimeError("network down")
        assert await cache.get(key) is None
        assert metrics.cache_events["l2_read_error"] == 1
        bucket.read_error = None

        # Corrupt JSON / bad version / missing fields / naive timestamps -> fail open.
        for bad_raw in (
            b"not-json",
            b'{"v":99}',
            b'{"v":1,"fetchedAt":"2026-12-07T12:00:00Z"}',
            b'{"v":1,"fetchedAt":"2026-12-07T12:00:00","expiresAt":"2026-12-07T13:00:00","payloadB64":"e30="}',
        ):
            bucket.objects[obj_name] = bad_raw
            assert await cache.get(key) is None
        assert metrics.cache_events["l2_read_error"] == 5

        # Write error -> fail open (does not raise).
        bucket.write_error = RuntimeError("bucket readonly")
        await cache.set(key, entry)
        assert metrics.cache_events["l2_write_error"] == 1
        bucket.write_error = None

        # Delete error -> fail open (does not raise) and increments l2_delete_error.
        bucket.delete_error = RuntimeError("permission denied")
        await cache.delete(key)
        assert metrics.cache_events["l2_delete_error"] == 1
        bucket.delete_error = None

    # No raw ZIP code in any structured warning log.
    assert "90210" not in caplog.text
    assert "cache_l2_error" in caplog.text


async def test_gcs_cache_lazy_client_factory_and_close() -> None:
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    bucket = FakeGcsBucket()
    state = {"created": 0, "closed": 0, "bucket_arg": None}

    class _FakeClient:
        def bucket(self, name: str) -> FakeGcsBucket:
            state["bucket_arg"] = name
            return bucket

        def close(self) -> None:
            state["closed"] += 1

    def factory() -> _FakeClient:
        state["created"] += 1
        return _FakeClient()

    cache = GcsCache(bucket_name="my-private-bucket", clock=clock, client_factory=factory)
    # Lazy + thread-safe: concurrent cold lookups construct exactly one client.
    assert state["created"] == 0
    results = await asyncio.gather(
        *(cache.get(f"inv:hyundai:ioniq-{i}:90210:25") for i in range(5))
    )
    assert all(r is None for r in results)
    assert state["created"] == 1
    assert state["bucket_arg"] == "my-private-bucket"

    await cache.close()
    await cache.close()  # Idempotent.
    assert state["closed"] == 1


async def test_tiered_cache_l1_l2_promotion_sync_write_and_close() -> None:
    clock = FixedClock(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    metrics = MetricsRecorder()
    l1 = MemoryCache(clock=clock)
    bucket = FakeGcsBucket()
    l2 = GcsCache(bucket_name="evfinder-cache-test", clock=clock, metrics=metrics, bucket=bucket)
    tiered = TieredCache(l1=l1, l2=l2, metrics=metrics)
    assert isinstance(tiered, Cache)

    key = "inv:hyundai:ioniq-5:90210:25"
    entry = CacheEntry(
        payload=b'{"vehicles":[1]}',
        fetched_at=clock.now(),
        expires_at=clock.now() + timedelta(minutes=60),
    )

    # Set writes L1 and completes L2 write synchronously before returning.
    await tiered.set(key, entry)
    assert bucket.write_count == 1
    assert await l1.get(key) == entry

    # Read hits L1 directly (zero L2 reads).
    reads_before = bucket.read_count
    assert await tiered.get(key) == entry
    assert bucket.read_count == reads_before
    assert metrics.cache_events["l1_hit"] == 1

    # Evict L1 (simulate cold start): TieredCache reads L2 and backfills L1!
    await l1.delete(key)
    promoted, tier = await tiered.get_with_tier(key, check_l1=True)
    assert promoted == entry
    assert tier == "L2_HIT"
    assert bucket.read_count == reads_before + 1
    assert await l1.get(key) == entry

    # Next read hits L1 again with zero extra L2 reads.
    assert await tiered.get_l1(key) == entry
    assert bucket.read_count == reads_before + 1

    # Delete removes from both L1 and L2.
    await tiered.delete(key)
    assert await l1.get(key) is None
    assert len(bucket.objects) == 0

    await tiered.close()


class _SubNotFound(NotFound):
    pass


def test_is_not_found_recognizes_api_core_not_found_and_subclasses() -> None:
    assert _is_not_found(NotFound("gone"))
    assert _is_not_found(_SubNotFound("gone"))
    assert not _is_not_found(RuntimeError("boom"))
