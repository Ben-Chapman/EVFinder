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

"""VIN detail orchestration, resolution order, and caching."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError

from evfinder.adapters.base import Adapter, AdapterRegistry, ParsedDetail
from evfinder.adapters.detail_ref import decode_detail_ref
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import Clock
from evfinder.core.cache import Cache, CacheEntry, SingleFlight, VinIndex, VinIndexEntry
from evfinder.core.errors import ApiError
from evfinder.core.gcs_cache import CacheTierStatus, TieredCache
from evfinder.core.observability import DriftTracker, MetricsRecorder, emit_event
from evfinder.core.validation import validate_listing_id
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_dealer, normalize_vehicle_core
from evfinder.schemas.models import Dealer, Links, Listing, VinDetailResponse
from evfinder.settings import Settings
from evfinder.upstream.circuit_breaker import CircuitBreaker
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamPayloadError,
    UpstreamStatusError,
    UpstreamTimeoutError,
    UpstreamTransport,
)


def _merge_links(primary: Links, fallback: Links) -> Links:
    """Return ``primary`` links with any missing URLs backfilled from ``fallback``."""
    return Links(
        dealer_vehicle_page=primary.dealer_vehicle_page or fallback.dealer_vehicle_page,
        window_sticker=primary.window_sticker or fallback.window_sticker,
        online_sales=primary.online_sales or fallback.online_sales,
    )


@dataclass(frozen=True, slots=True)
class VinDetailResult:
    response: VinDetailResponse
    fetched_at: datetime
    expires_at: datetime
    cache_status: str


class VinDetailService:
    """Resolves VIN details in order: ref -> adapter VIN-only -> VIN index."""

    def __init__(
        self,
        *,
        catalog: Catalog,
        registry: AdapterRegistry,
        transport: UpstreamTransport,
        cache: Cache,
        single_flight: SingleFlight,
        vin_index: VinIndex,
        geo_resolver: GeoResolver,
        drift: DriftTracker,
        metrics: MetricsRecorder,
        clock: Clock,
        settings: Settings,
        breakers: dict[str, CircuitBreaker] | None = None,
    ) -> None:
        self._catalog = catalog
        self._registry = registry
        self._transport = transport
        self._cache = cache
        self._single_flight = single_flight
        self._vin_index = vin_index
        self._geo_resolver = geo_resolver
        self._drift = drift
        self._metrics = metrics
        self._clock = clock
        self._settings = settings
        self._breakers: dict[str, CircuitBreaker] = breakers if breakers is not None else {}

    def _breaker_for(self, make_slug: str) -> CircuitBreaker:
        breaker = self._breakers.get(make_slug)
        if breaker is None:
            breaker = CircuitBreaker(clock=self._clock)
            self._breakers[make_slug] = breaker
        return breaker

    def lookup_make(self, make_slug: str) -> CatalogMake:
        make = self._catalog.make(make_slug.lower())
        if make is None:
            raise ApiError(404, "UNKNOWN_MAKE", f"Make '{make_slug}' is not supported.")
        return make

    def validate_listing_id(self, make_slug: str, raw_id: str | None) -> str:
        """Validate ``raw_id`` according to the make adapter's declared ``listing_id_format``."""
        make = self.lookup_make(make_slug)
        adapter = self._registry.get(make.adapter)
        fmt = adapter.capabilities.listing_id_format if adapter is not None else "vin"
        return validate_listing_id(raw_id, fmt=fmt)

    async def get_detail(
        self,
        *,
        make_slug: str,
        vin: str,
        raw_ref: str | None,
        request_id: str,
    ) -> VinDetailResult:
        make = self.lookup_make(make_slug)
        if not make.enabled:
            msg = (
                make.notice.body
                if make.notice
                else f"{make.name} inventory is not available at this time."
            )
            raise ApiError(503, "MAKE_DISABLED", msg)

        adapter = self._registry.get(make.adapter)
        if adapter is None:
            raise ApiError(
                503, "ADAPTER_UNAVAILABLE", f"{make.name} inventory is temporarily unavailable."
            )

        cache_key = f"vin:{make.slug}:{vin}"
        if isinstance(self._cache, TieredCache):
            cached = await self._cache.get_l1(cache_key)
        else:
            cached = await self._cache.get(cache_key)
            self._metrics.record_cache("l1_hit" if cached is not None else "l1_miss")

        if cached is not None:
            detail_obj = await self._decode_cached_detail(
                cached, cache_key=cache_key, make_slug=make.slug, tier="L1_HIT"
            )
            if detail_obj is not None:
                self._metrics.record_cache("hit")
                emit_event(
                    "vin_detail",
                    version=self._settings.version,
                    requestId=request_id,
                    make=make.slug,
                    cacheStatus="L1_HIT",
                    outcome="listed",
                )
                return VinDetailResult(
                    response=detail_obj,
                    fetched_at=cached.fetched_at,
                    expires_at=cached.expires_at,
                    cache_status="L1_HIT",
                )

        flight_key = f"{cache_key}:{'ref:' + raw_ref if raw_ref else 'bare'}"
        entry, cache_status = await self._single_flight.run(
            flight_key,
            lambda: self._resolve_and_cache(
                cache_key=cache_key,
                make=make,
                adapter=adapter,
                vin=vin,
                raw_ref=raw_ref,
                request_id=request_id,
            ),
        )
        self._metrics.record_cache("miss" if cache_status == "MISS" else "hit")
        if cache_status != "MISS":
            emit_event(
                "vin_detail",
                version=self._settings.version,
                requestId=request_id,
                make=make.slug,
                cacheStatus=cache_status,
                outcome="listed",
            )
        return VinDetailResult(
            response=VinDetailResponse.model_validate_json(entry.payload),
            fetched_at=entry.fetched_at,
            expires_at=entry.expires_at,
            cache_status=cache_status,
        )

    async def _decode_cached_detail(
        self,
        entry: CacheEntry,
        *,
        cache_key: str,
        make_slug: str,
        tier: CacheTierStatus,
    ) -> VinDetailResponse | None:
        """Fail-open deserialization of cached VIN-detail payloads."""
        try:
            return VinDetailResponse.model_validate_json(entry.payload)
        except (ValidationError, ValueError) as exc:
            await self._cache.delete(cache_key)
            self._metrics.record_cache("decode_error")
            if tier == "L2_HIT":
                self._metrics.record_cache("l2_read_error")
            emit_event(
                "cache_payload_invalid",
                version=self._settings.version,
                severity="WARNING",
                make=make_slug,
                tier=tier,
                error=type(exc).__name__,
            )
            return None

    async def _resolve_and_cache(
        self,
        *,
        cache_key: str,
        make: CatalogMake,
        adapter: Adapter,
        vin: str,
        raw_ref: str | None,
        request_id: str,
    ) -> tuple[CacheEntry, CacheTierStatus]:
        if isinstance(self._cache, TieredCache):
            recheck, tier = await self._cache.get_with_tier(
                cache_key, check_l1=True, record_l1_miss=False
            )
            if recheck is not None:
                valid = await self._decode_cached_detail(
                    recheck, cache_key=cache_key, make_slug=make.slug, tier=tier
                )
                if valid is not None:
                    return recheck, tier
        else:
            recheck = await self._cache.get(cache_key)
            if recheck is not None:
                valid = await self._decode_cached_detail(
                    recheck, cache_key=cache_key, make_slug=make.slug, tier="L1_HIT"
                )
                if valid is not None:
                    return recheck, "L1_HIT"

        breaker = self._breaker_for(make.slug)

        # Invalid ref is treated as absent.
        decoded_ref = decode_detail_ref(raw_ref, make=make)
        index_entry = self._vin_index.get(make.slug, vin)

        step: str
        parsed: ParsedDetail | None = None
        effective_ref: dict[str, Any] | None = None
        model: CatalogModel | None = None

        # Resolution order: (1) ref, (2) adapter VIN-only, (3) fresh VIN index.
        if decoded_ref is not None:
            step = "ref"
            effective_ref = decoded_ref
            model = make.model(decoded_ref["model_slug"])
            parsed = await self._call_adapter_detail(
                make=make, adapter=adapter, vin=vin, ref=effective_ref, model=model, breaker=breaker
            )
        elif adapter.capabilities.supports_vin_only_detail:
            step = "adapter"
            parsed = await self._call_adapter_detail(
                make=make, adapter=adapter, vin=vin, ref=None, model=None, breaker=breaker
            )
        elif index_entry is not None:
            step = "index"
            model = make.model(index_entry.vehicle.model_slug)
            idx_ref = decode_detail_ref(index_entry.detail_ref, make=make)
            if idx_ref is not None and adapter.capabilities.has_detail:
                effective_ref = idx_ref
                parsed = await self._call_adapter_detail(
                    make=make,
                    adapter=adapter,
                    vin=vin,
                    ref=effective_ref,
                    model=model,
                    breaker=breaker,
                )
            else:
                snapshot = await self._cache_index_only_snapshot(
                    cache_key=cache_key,
                    make=make,
                    adapter=adapter,
                    index_entry=index_entry,
                    request_id=request_id,
                )
                return snapshot, "MISS"
        else:
            # Adapter cannot answer VIN-only, no valid ref, and VIN index missed/expired.
            self._metrics.record_vin_outcome(make=make.slug, outcome="unresolvable", step="index")
            emit_event(
                "vin_detail",
                version=self._settings.version,
                requestId=request_id,
                make=make.slug,
                outcome="unresolvable",
                step="index",
            )
            raise ApiError(
                404,
                "VIN_UNRESOLVABLE",
                "This vehicle is no longer listed.",
            )

        if parsed is None:
            self._metrics.record_vin_outcome(make=make.slug, outcome="unresolvable", step=step)
            raise ApiError(
                404,
                "VIN_UNRESOLVABLE",
                "This vehicle is no longer listed.",
            )

        for obs in parsed.drift:
            self._drift.record(make=make.slug, kind=obs.kind, value=obs.value, detail=obs.detail)

        # Ford's /vehicles/{vin} 404s for in-stock E-Transit vans. For models the adapter declares, a
        # fresh search-row snapshot (within the adapter's cache TTL) proves the VIN is listed; every
        # other model keeps the upstream's "not listed" answer.
        if parsed.not_listed or parsed.vehicle is None:
            snapshot = self._vin_index.get(make.slug, vin)
            if (
                snapshot is not None
                and snapshot.vehicle.model_slug in adapter.capabilities.detail_404_snapshot_models
            ):
                entry = await self._cache_index_only_snapshot(
                    cache_key=cache_key,
                    make=make,
                    adapter=adapter,
                    index_entry=snapshot,
                    request_id=request_id,
                    step="snapshot",
                )
                return entry, "MISS"

        if parsed.not_listed or parsed.vehicle is None:
            self._metrics.record_vin_outcome(make=make.slug, outcome="not_listed", step=step)
            emit_event(
                "vin_detail",
                version=self._settings.version,
                requestId=request_id,
                make=make.slug,
                outcome="not_listed",
                step=step,
            )
            raise ApiError(
                404,
                "VIN_NOT_LISTED",
                "This vehicle is no longer listed.",
            )

        resolved_model = (make.model(parsed.model_slug) if parsed.model_slug else None) or model
        if resolved_model is None:
            self._metrics.record_vin_outcome(make=make.slug, outcome="not_listed", step=step)
            raise ApiError(404, "VIN_NOT_LISTED", "This vehicle is no longer listed.")

        fetched_at = self._clock.now()
        dealer_code: str | None = None
        dealer_obj: Dealer | None = None
        raw_dealer = parsed.vehicle.dealer
        # A detail payload that names the retailer without an address or coordinates must not
        # shadow the richer dealer captured at search time.
        if (
            raw_dealer is not None
            and raw_dealer.address is None
            and raw_dealer.lat is None
            and index_entry is not None
            and index_entry.dealer is not None
        ):
            raw_dealer = None
        if raw_dealer is not None:
            dealer_code, dealer_obj = normalize_dealer(
                make_slug=make.slug,
                raw=raw_dealer,
                geo_resolver=self._geo_resolver,
                geo_registry_allowed=adapter.policy.geo_registry_allowed,
                drift=self._drift,
            )
        elif index_entry is not None and index_entry.dealer is not None:
            dealer_code = index_entry.vehicle.dealer_code
            dealer_obj = index_entry.dealer

        core = normalize_vehicle_core(
            raw=parsed.vehicle,
            make=make,
            model=resolved_model,
            dealer_code=dealer_code,
            policy=adapter.policy,
            listing_id=parsed.listing_id or vin,
        )
        # Preserve inventory media/swatch/links when the VIN detail endpoint omits them.
        if index_entry is not None:
            updates: dict[str, Any] = {}
            if core.media.primary is None and index_entry.vehicle.media.primary is not None:
                updates["media"] = index_entry.vehicle.media
            if (
                core.exterior_swatch_hex is None
                and index_entry.vehicle.exterior_swatch_hex is not None
            ):
                updates["exterior_swatch_hex"] = index_entry.vehicle.exterior_swatch_hex
            if (
                core.interior_swatch_hex is None
                and index_entry.vehicle.interior_swatch_hex is not None
            ):
                updates["interior_swatch_hex"] = index_entry.vehicle.interior_swatch_hex
            merged_core_links = _merge_links(core.links, index_entry.vehicle.links)
            if merged_core_links != core.links:
                updates["links"] = merged_core_links
            if updates:
                core = core.model_copy(update=updates)

        listing = Listing(
            **core.model_dump(),
            dealer=dealer_obj,
            retrieved_at=fetched_at,
        )
        merged_detail_links = _merge_links(parsed.links, core.links)
        detail_resp = VinDetailResponse(
            id=core.id,
            vin=core.vin,
            listing=listing,
            items=list(parsed.items),
            links=merged_detail_links,
            media=parsed.media,
        )

        ttl = min(self._settings.cache_ttl_seconds, adapter.policy.max_cache_ttl)
        expires_at = fetched_at + timedelta(seconds=ttl)
        payload = detail_resp.model_dump_json(by_alias=True).encode("utf-8")
        entry = CacheEntry(payload=payload, fetched_at=fetched_at, expires_at=expires_at)
        await self._cache.set(cache_key, entry)

        self._metrics.record_vin_outcome(make=make.slug, outcome="listed", step=step)
        emit_event(
            "vin_detail",
            version=self._settings.version,
            requestId=request_id,
            make=make.slug,
            outcome="listed",
            step=step,
        )
        return entry, "MISS"

    async def _call_adapter_detail(
        self,
        *,
        make: CatalogMake,
        adapter: Adapter,
        vin: str,
        ref: dict[str, Any] | None,
        model: CatalogModel | None,
        breaker: CircuitBreaker,
    ) -> ParsedDetail | None:
        if adapter.build_detail_request(vin, ref, model=model) is None:
            return None
        if not breaker.allow_request():
            raise ApiError(
                503,
                "CIRCUIT_OPEN",
                f"{make.name} inventory is temporarily unavailable.",
            )
        try:
            parsed = await adapter.detail(
                vin,
                ref,
                transport=self._transport,
                clock=self._clock,
                model=model,
                read_timeout=self._settings.read_timeout_for(adapter.id),
            )
        except asyncio.CancelledError:
            breaker.release_half_open()
            raise
        except UpstreamTimeoutError as exc:
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, "detail_timeout")] += 1
            raise ApiError(
                504,
                "UPSTREAM_TIMEOUT",
                f"{make.name} vehicle detail service timed out.",
            ) from exc
        except (UpstreamPayloadError, UpstreamStatusError, UpstreamError) as exc:
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, "detail_upstream")] += 1
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                f"{make.name} vehicle detail service returned an error.",
            ) from exc
        breaker.record_success()
        return parsed

    async def _cache_index_only_snapshot(
        self,
        *,
        cache_key: str,
        make: CatalogMake,
        adapter: Adapter,
        index_entry: VinIndexEntry,
        request_id: str,
        step: str = "index",
    ) -> CacheEntry:
        del adapter
        listing = Listing(
            **index_entry.vehicle.model_dump(),
            dealer=index_entry.dealer,
            retrieved_at=index_entry.fetched_at,
        )
        detail_resp = VinDetailResponse(
            id=index_entry.vehicle.id,
            vin=index_entry.vehicle.vin,
            listing=listing,
            items=[],
            links=index_entry.vehicle.links,
            media=None,
        )
        payload = detail_resp.model_dump_json(by_alias=True).encode("utf-8")
        entry = CacheEntry(
            payload=payload,
            fetched_at=index_entry.fetched_at,
            expires_at=index_entry.expires_at,
        )
        await self._cache.set(cache_key, entry)
        self._metrics.record_vin_outcome(make=make.slug, outcome="listed", step=step)
        emit_event(
            "vin_detail",
            version=self._settings.version,
            requestId=request_id,
            make=make.slug,
            outcome="listed",
            step=step,
        )
        return entry
