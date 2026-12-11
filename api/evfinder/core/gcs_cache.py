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

"""Google Cloud Storage L2 cache and tiered L1+L2 cache behind the async Cache protocol.

Implements API-006, NFR-002, NFR-004, NFR-006, NFR-007, UPS-004, UPS-010.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from evfinder.clock import Clock
from evfinder.core.cache import Cache, CacheEntry
from evfinder.core.observability import MetricsRecorder, emit_event

_log = logging.getLogger("evfinder.cache.gcs")
_ENVELOPE_VERSION = 1

CacheTierStatus = Literal["L1_HIT", "L2_HIT", "MISS"]


class GcsBlobLike(Protocol):
    """Minimal subset of google.cloud.storage.Blob used by GcsCache."""

    def download_as_bytes(self, *, timeout: float | None = None, retry: Any = None) -> bytes: ...

    def upload_from_string(
        self,
        data: str | bytes,
        *,
        content_type: str | None = None,
        timeout: float | None = None,
        retry: Any = None,
    ) -> None: ...

    def delete(self, *, timeout: float | None = None, retry: Any = None) -> None: ...


class GcsBucketLike(Protocol):
    """Minimal subset of google.cloud.storage.Bucket used by GcsCache."""

    def blob(self, blob_name: str) -> Any: ...


def normalize_prefix(prefix: str) -> str:
    cleaned = prefix.strip().strip("/")
    return f"{cleaned}/" if cleaned else ""


def hash_cache_key(key: str, *, prefix: str = "cache/v1/") -> tuple[str, str]:
    """Return ``(object_name, sha256_hex)`` with zero raw key/ZIP data in the path (NFR-004)."""
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"{normalize_prefix(prefix)}{digest}.json", digest


def _is_not_found(exc: Exception) -> bool:
    return isinstance(exc, (FileNotFoundError, KeyError)) or getattr(exc, "code", None) == 404


def _encode_envelope(entry: CacheEntry) -> str:
    body = {
        "v": _ENVELOPE_VERSION,
        "fetchedAt": entry.fetched_at.astimezone(UTC).isoformat(),
        "expiresAt": entry.expires_at.astimezone(UTC).isoformat(),
        "payloadB64": base64.b64encode(entry.payload).decode("ascii"),
    }
    return json.dumps(body, separators=(",", ":"))


def _decode_envelope(raw: bytes) -> CacheEntry:
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict) or obj.get("v") != _ENVELOPE_VERSION:
        raise ValueError("Unsupported L2 cache envelope version.")
    fetched_raw = obj.get("fetchedAt")
    expires_raw = obj.get("expiresAt")
    payload_b64 = obj.get("payloadB64")
    if (
        not isinstance(fetched_raw, str)
        or not isinstance(expires_raw, str)
        or not isinstance(payload_b64, str)
    ):
        raise TypeError("Missing required L2 cache envelope fields.")
    fetched_at = datetime.fromisoformat(fetched_raw)
    expires_at = datetime.fromisoformat(expires_raw)
    if fetched_at.tzinfo is None or expires_at.tzinfo is None:
        raise ValueError("L2 cache timestamps must be timezone-aware.")
    payload = base64.b64decode(payload_b64.encode("ascii"), validate=True)
    return CacheEntry(
        payload=payload,
        fetched_at=fetched_at.astimezone(UTC),
        expires_at=expires_at.astimezone(UTC),
    )


class GcsCache:
    """Private GCS-backed L2 cache implementing the async Cache protocol (API-006).

    - Object names are SHA-256 hashes of the logical key (no ZIP codes in paths or metadata).
    - Stored absolute ``expiresAt`` is enforced on every read (including Ford 15 min & partial <= 5 min);
      the bucket's 1-day lifecycle rule is storage cleanup only.
    - Writes complete synchronously before ``set()`` returns so Cloud Run request-based CPU
      throttling after response transmission cannot drop writes.
    - GCS retries are disabled (``retry=None``) with a tight per-call timeout so storage outages
      degrade fail-open within the request budget instead of stalling for the 120s SDK default.
    - All storage failures are caught, logged as structured JSON, counted in MetricsRecorder,
      and degraded fail-open without failing user requests.
    """

    def __init__(
        self,
        *,
        bucket_name: str,
        clock: Clock,
        metrics: MetricsRecorder | None = None,
        version: str = "0.0.0-dev",
        prefix: str = "cache/v1/",
        timeout_seconds: float = 2.0,
        bucket: GcsBucketLike | None = None,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        cleaned_bucket = bucket_name.strip()
        if not cleaned_bucket:
            raise ValueError("bucket_name must be non-empty.")
        self._bucket_name = cleaned_bucket
        self._clock = clock
        self._metrics = metrics
        self._version = version
        self._prefix = normalize_prefix(prefix)
        self._timeout = timeout_seconds
        self._injected_bucket = bucket
        self._client_factory = client_factory
        self._client: Any | None = None
        self._bucket: GcsBucketLike | None = bucket
        self._init_lock = threading.Lock()

    def bind_metrics(self, metrics: MetricsRecorder) -> None:
        """Bind a MetricsRecorder when constructed before the app container exists."""
        if self._metrics is None:
            self._metrics = metrics

    def _ensure_bucket(self) -> GcsBucketLike:
        if self._bucket is not None:
            return self._bucket
        with self._init_lock:
            if self._bucket is not None:
                return self._bucket
            if self._client_factory is None:
                from google.cloud import storage  # type: ignore[import-untyped]

                client = storage.Client(project=None)
            else:
                client = self._client_factory()
            # Prime lazy HTTP session under the lock so parallel worker threads share one session.
            _ = getattr(client, "_http", None)
            bucket: GcsBucketLike = client.bucket(self._bucket_name)
            self._client = client
            self._bucket = bucket
            return bucket

    def _download_bytes(self, object_name: str) -> bytes:
        blob = self._ensure_bucket().blob(object_name)
        return blob.download_as_bytes(timeout=self._timeout, retry=None)

    def _upload_string(self, object_name: str, data: str) -> None:
        blob = self._ensure_bucket().blob(object_name)
        blob.upload_from_string(
            data, content_type="application/json", timeout=self._timeout, retry=None
        )

    def _delete_blob(self, object_name: str) -> None:
        blob = self._ensure_bucket().blob(object_name)
        blob.delete(timeout=self._timeout, retry=None)

    def _record_cache(self, kind: str) -> None:
        if self._metrics is not None:
            self._metrics.record_cache(kind)

    def _record_latency(self, op: Literal["read", "write"], elapsed_ms: float) -> None:
        if self._metrics is not None:
            self._metrics.record_l2_latency(op, elapsed_ms)

    async def get(self, key: str) -> CacheEntry | None:
        object_name, digest = hash_cache_key(key, prefix=self._prefix)
        started = time.perf_counter()
        try:
            raw = await asyncio.to_thread(self._download_bytes, object_name)
        except Exception as exc:  # noqa: BLE001 - API-006: L2 must fail open on any storage error
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._record_latency("read", elapsed_ms)
            if _is_not_found(exc):
                self._record_cache("l2_miss")
                emit_event(
                    "cache_l2",
                    version=self._version,
                    logger=_log,
                    op="read",
                    outcome="miss",
                    bucket=self._bucket_name,
                    objectHash=digest[:12],
                    latencyMs=elapsed_ms,
                )
                return None
            self._record_cache("l2_read_error")
            self._record_cache("l2_miss")
            emit_event(
                "cache_l2_error",
                version=self._version,
                severity="WARNING",
                logger=_log,
                op="read",
                bucket=self._bucket_name,
                objectHash=digest[:12],
                error=type(exc).__name__,
                latencyMs=elapsed_ms,
            )
            return None

        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        self._record_latency("read", elapsed_ms)

        try:
            entry = _decode_envelope(raw)
        except Exception as exc:  # noqa: BLE001 - fail open on corrupt L2 object
            self._record_cache("l2_read_error")
            self._record_cache("l2_miss")
            emit_event(
                "cache_l2_error",
                version=self._version,
                severity="WARNING",
                logger=_log,
                op="decode",
                bucket=self._bucket_name,
                objectHash=digest[:12],
                error=type(exc).__name__,
                latencyMs=elapsed_ms,
            )
            return None

        if not entry.is_fresh(self._clock.now()):
            self._record_cache("l2_expired")
            self._record_cache("l2_miss")
            emit_event(
                "cache_l2",
                version=self._version,
                logger=_log,
                op="read",
                outcome="expired",
                bucket=self._bucket_name,
                objectHash=digest[:12],
                latencyMs=elapsed_ms,
            )
            return None

        self._record_cache("l2_hit")
        emit_event(
            "cache_l2",
            version=self._version,
            logger=_log,
            op="read",
            outcome="hit",
            bucket=self._bucket_name,
            objectHash=digest[:12],
            latencyMs=elapsed_ms,
        )
        return entry

    async def set(self, key: str, entry: CacheEntry) -> None:
        if not entry.is_fresh(self._clock.now()):
            return
        object_name, digest = hash_cache_key(key, prefix=self._prefix)
        encoded = _encode_envelope(entry)
        started = time.perf_counter()
        try:
            await asyncio.to_thread(self._upload_string, object_name, encoded)
        except Exception as exc:  # noqa: BLE001 - API-006: L2 write failure never fails request
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._record_latency("write", elapsed_ms)
            self._record_cache("l2_write_error")
            emit_event(
                "cache_l2_error",
                version=self._version,
                severity="WARNING",
                logger=_log,
                op="write",
                bucket=self._bucket_name,
                objectHash=digest[:12],
                error=type(exc).__name__,
                latencyMs=elapsed_ms,
            )
            return
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        self._record_latency("write", elapsed_ms)
        emit_event(
            "cache_l2",
            version=self._version,
            logger=_log,
            op="write",
            outcome="ok",
            bucket=self._bucket_name,
            objectHash=digest[:12],
            latencyMs=elapsed_ms,
        )

    async def delete(self, key: str) -> None:
        object_name, digest = hash_cache_key(key, prefix=self._prefix)
        try:
            await asyncio.to_thread(self._delete_blob, object_name)
        except Exception as exc:  # noqa: BLE001 - fail open on delete
            if _is_not_found(exc):
                return
            self._record_cache("l2_delete_error")
            emit_event(
                "cache_l2_error",
                version=self._version,
                severity="WARNING",
                logger=_log,
                op="delete",
                bucket=self._bucket_name,
                objectHash=digest[:12],
                error=type(exc).__name__,
            )

    async def close(self) -> None:
        with self._init_lock:
            client = self._client
            self._client = None
            if self._injected_bucket is None:
                self._bucket = None
        if client is not None:
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                await asyncio.to_thread(close_fn)


class TieredCache:
    """Composes an in-process L1 Cache over a shared L2 Cache behind the async Cache protocol.

    Read order: L1 -> L2 -> miss. An L2 hit populates L1 before returning.
    Write order: L1 + synchronous L2 write before ``set()`` returns.
    """

    def __init__(
        self,
        *,
        l1: Cache,
        l2: Cache,
        metrics: MetricsRecorder | None = None,
        close_l2: bool = True,
    ) -> None:
        self._l1 = l1
        self._l2 = l2
        self._metrics = metrics
        self._close_l2 = close_l2

    def _record_cache(self, kind: str) -> None:
        if self._metrics is not None:
            self._metrics.record_cache(kind)

    async def get_l1(self, key: str) -> CacheEntry | None:
        """Fast in-process L1-only lookup (zero L2 network I/O)."""
        hit = await self._l1.get(key)
        if hit is not None:
            self._record_cache("l1_hit")
            return hit
        self._record_cache("l1_miss")
        return None

    async def get_with_tier(
        self, key: str, *, check_l1: bool = True, record_l1_miss: bool = True
    ) -> tuple[CacheEntry | None, CacheTierStatus]:
        """Lookup L1 (optional) then L2, backfilling L1 on an L2 hit."""
        if check_l1:
            l1_hit = await self._l1.get(key)
            if l1_hit is not None:
                self._record_cache("l1_hit")
                return l1_hit, "L1_HIT"
            if record_l1_miss:
                self._record_cache("l1_miss")

        l2_hit = await self._l2.get(key)
        if l2_hit is not None:
            await self._l1.set(key, l2_hit)
            return l2_hit, "L2_HIT"
        return None, "MISS"

    async def get(self, key: str) -> CacheEntry | None:
        entry, _ = await self.get_with_tier(key, check_l1=True, record_l1_miss=True)
        return entry

    async def set(self, key: str, entry: CacheEntry) -> None:
        await self._l1.set(key, entry)
        # API-006: L2 write finishes synchronously before HTTP response returns.
        await self._l2.set(key, entry)

    async def delete(self, key: str) -> None:
        await self._l1.delete(key)
        await self._l2.delete(key)

    async def close(self) -> None:
        await self._l1.close()
        if self._close_l2:
            await self._l2.close()
