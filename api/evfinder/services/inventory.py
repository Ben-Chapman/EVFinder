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

"""Inventory search orchestration: cache, single-flight, pagination, partial failure."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import ValidationError

from evfinder.adapters.base import (
    MALFORMED_PAGE,
    Adapter,
    AdapterQuery,
    AdapterRegistry,
    CursorPaginated,
    RequestPreparer,
)
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import Clock
from evfinder.core.cache import Cache, CacheEntry, SingleFlight, VinIndex, VinIndexEntry
from evfinder.core.errors import ApiError
from evfinder.core.gcs_cache import CacheTierStatus, TieredCache
from evfinder.core.observability import DriftTracker, MetricsRecorder, emit_event, zip3
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import (
    filter_response_by_radius,
    meta_radius_applied,
    normalize_inventory,
    resolve_search_origin,
)
from evfinder.schemas.models import (
    InventoryMeta,
    InventoryQuery,
    InventoryResponse,
    VehicleCore,
    Warning,
)
from evfinder.settings import Settings
from evfinder.upstream.circuit_breaker import CircuitBreaker
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTimeoutError,
    UpstreamTransport,
)


@dataclass(frozen=True, slots=True)
class InventoryResult:
    response: InventoryResponse
    fetched_at: datetime
    expires_at: datetime
    cache_status: str


def _header_value(headers: dict[str, str], name: str) -> str | None:
    target = name.lower()
    for key, val in headers.items():
        if key.lower() == target:
            return val
    return None


def _relay_error_code(resp: UpstreamResponse) -> str | None:
    """Extract a short relay-generated error code (never upstream bodies) for failure logs."""
    if _header_value(resp.headers, "x-evf-relay") != "upstream" or len(resp.body) > 512:
        return None
    try:
        payload = json.loads(resp.body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    err = payload.get("error")
    code = err.get("code") if isinstance(err, dict) else None
    return code if isinstance(code, str) and len(code) <= 64 else None


class InventoryService:
    """Orchestrates inventory queries without importing any concrete adapter."""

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

    def breaker_for(self, make_slug: str) -> CircuitBreaker:
        breaker = self._breakers.get(make_slug)
        if breaker is None:
            breaker = CircuitBreaker(clock=self._clock)
            self._breakers[make_slug] = breaker
        return breaker

    def lookup_make_model(
        self, make_slug: str, model_slug: str
    ) -> tuple[CatalogMake, CatalogModel]:
        make = self._catalog.make(make_slug.lower())
        if make is None:
            raise ApiError(404, "UNKNOWN_MAKE", f"Make '{make_slug}' is not supported.")
        model = make.model(model_slug.lower())
        if model is None or model.lifecycle == "retired":
            raise ApiError(
                404,
                "UNKNOWN_MODEL",
                f"Model '{model_slug}' is not available for {make.name}.",
            )
        return make, model

    def _resolve_model(self, make_slug: str, model_slug: str) -> tuple[CatalogMake, CatalogModel]:
        make, model = self.lookup_make_model(make_slug, model_slug)
        # Disabled make or model -> 503 with zero upstream calls.
        if not make.enabled:
            msg = (
                make.notice.body
                if make.notice
                else f"{make.name} inventory is not available at this time."
            )
            raise ApiError(503, "MAKE_DISABLED", msg)
        if not model.enabled:
            msg = (
                model.notice.body
                if model.notice
                else f"{make.name} {model.display_name} inventory is not available at this time."
            )
            raise ApiError(503, "MODEL_DISABLED", msg)
        return make, model

    async def search(
        self,
        *,
        make_slug: str,
        model_slug: str,
        zip_code: str,
        radius: int,
        request_id: str,
    ) -> InventoryResult:
        make, model = self._resolve_model(make_slug, model_slug)
        adapter = self._registry.get(make.adapter)
        if adapter is None:
            raise ApiError(
                503, "ADAPTER_UNAVAILABLE", f"{make.name} inventory is temporarily unavailable."
            )

        years = self._catalog.years_in_window(model)
        now = self._clock.now()
        if not years:
            # Empty year intersection yields 200 empty with zero upstream calls.
            ttl = min(self._settings.cache_ttl_seconds, adapter.policy.max_cache_ttl)
            empty = InventoryResponse(
                query=InventoryQuery(make=make.slug, model=model.slug, zip=zip_code, radius=radius),
                vehicles=[],
                dealers={},
                meta=InventoryMeta(
                    years=[],
                    total_reported=0 if adapter.policy.totals_allowed else None,
                    returned=0,
                    complete=True,
                    warnings=[],
                    unreported_fields=list(adapter.capabilities.unreported_fields),
                    totals_allowed=adapter.policy.totals_allowed,
                    disclaimers=list(adapter.policy.required_disclaimers),
                    scope_label=adapter.policy.scope_label,
                    fetched_at=now,
                    source=make.slug,
                    origin=resolve_search_origin(self._geo_resolver, zip_code),
                    radius_applied=meta_radius_applied(adapter.capabilities),
                ),
            )
            return InventoryResult(
                response=empty,
                fetched_at=now,
                expires_at=now + timedelta(seconds=ttl),
                cache_status="BYPASS",
            )

        bucket = (
            self._catalog.max_radius
            if adapter.capabilities.radius_independent
            else self._catalog.radius_bucket(radius, adapter.capabilities.max_radius)
        )
        cache_key = f"inv:{make.slug}:{model.slug}:{zip_code}:{bucket}"

        # Fast L1-only check before entering SingleFlight so concurrent cold-L1 callers coalesce L2 reads.
        if isinstance(self._cache, TieredCache):
            cached = await self._cache.get_l1(cache_key)
        else:
            cached = await self._cache.get(cache_key)
            self._metrics.record_cache("l1_hit" if cached is not None else "l1_miss")

        if cached is not None:
            bucketed = await self._decode_cached_response(
                cached, cache_key=cache_key, make_slug=make.slug, tier="L1_HIT"
            )
            if bucketed is not None:
                self._metrics.record_cache("hit")
                filtered = filter_response_by_radius(bucketed, radius=radius, make_name=make.name)
                emit_event(
                    "inventory_search",
                    version=self._settings.version,
                    requestId=request_id,
                    make=make.slug,
                    model=model.slug,
                    zip3=zip3(zip_code),
                    radius=radius,
                    bucket=bucket,
                    cacheStatus="L1_HIT",
                    returned=len(filtered.vehicles),
                    outcome="ok",
                )
                return InventoryResult(
                    response=filtered,
                    fetched_at=cached.fetched_at,
                    expires_at=cached.expires_at,
                    cache_status="L1_HIT",
                )

        entry, cache_status, origin_request_id = await self._single_flight.run(
            cache_key,
            lambda: self._fetch_and_cache(
                cache_key=cache_key,
                make=make,
                model=model,
                adapter=adapter,
                years=years,
                zip_code=zip_code,
                bucket=bucket,
                request_id=request_id,
            ),
        )
        bucketed = InventoryResponse.model_validate_json(entry.payload)
        filtered = filter_response_by_radius(bucketed, radius=radius, make_name=make.name)
        if cache_status != "MISS":
            self._metrics.record_cache("hit")
            emit_event(
                "inventory_search",
                version=self._settings.version,
                requestId=request_id,
                make=make.slug,
                model=model.slug,
                zip3=zip3(zip_code),
                radius=radius,
                bucket=bucket,
                cacheStatus=cache_status,
                returned=len(filtered.vehicles),
                outcome="ok",
            )
        else:
            self._metrics.record_cache("miss")
            if origin_request_id != request_id:
                emit_event(
                    "inventory_search",
                    version=self._settings.version,
                    requestId=request_id,
                    make=make.slug,
                    model=model.slug,
                    zip3=zip3(zip_code),
                    radius=radius,
                    bucket=bucket,
                    cacheStatus="MISS",
                    coalesced=True,
                    returned=len(filtered.vehicles),
                    outcome="ok",
                )
        return InventoryResult(
            response=filtered,
            fetched_at=entry.fetched_at,
            expires_at=entry.expires_at,
            cache_status=cache_status,
        )

    async def _decode_cached_response(
        self,
        entry: CacheEntry,
        *,
        cache_key: str,
        make_slug: str,
        tier: CacheTierStatus,
    ) -> InventoryResponse | None:
        """Fail-open deserialization of cached inventory payloads."""
        try:
            return InventoryResponse.model_validate_json(entry.payload)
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

    def _index_inventory_vehicles(
        self,
        *,
        make_slug: str,
        normalized: InventoryResponse,
        fetched_at: datetime,
        max_cache_ttl: int,
    ) -> None:
        index_expires_at = fetched_at + timedelta(seconds=max_cache_ttl)
        for v in normalized.vehicles:
            core_data = v.model_dump(exclude={"distance_miles", "detail_ref"})
            self._vin_index.put(
                make_slug,
                v.id,
                VinIndexEntry(
                    vehicle=VehicleCore(**core_data),
                    dealer=normalized.dealers.get(v.dealer_code) if v.dealer_code else None,
                    detail_ref=v.detail_ref,
                    fetched_at=fetched_at,
                    expires_at=index_expires_at,
                ),
            )

    async def _fetch_and_cache(
        self,
        *,
        cache_key: str,
        make: CatalogMake,
        model: CatalogModel,
        adapter: Adapter,
        years: tuple[int, ...],
        zip_code: str,
        bucket: int,
        request_id: str,
    ) -> tuple[CacheEntry, CacheTierStatus, str]:
        # Re-check L1 (without double-counting l1_miss) and check shared L2 once per flight.
        if isinstance(self._cache, TieredCache):
            recheck, tier = await self._cache.get_with_tier(
                cache_key, check_l1=True, record_l1_miss=False
            )
            if recheck is not None:
                hydrated = await self._decode_cached_response(
                    recheck, cache_key=cache_key, make_slug=make.slug, tier=tier
                )
                if hydrated is not None:
                    if tier == "L2_HIT":
                        self._index_inventory_vehicles(
                            make_slug=make.slug,
                            normalized=hydrated,
                            fetched_at=recheck.fetched_at,
                            max_cache_ttl=adapter.policy.max_cache_ttl,
                        )
                    return recheck, tier, request_id
        else:
            recheck = await self._cache.get(cache_key)
            if recheck is not None:
                hydrated = await self._decode_cached_response(
                    recheck, cache_key=cache_key, make_slug=make.slug, tier="L1_HIT"
                )
                if hydrated is not None:
                    return recheck, "L1_HIT", request_id

        breaker = self.breaker_for(make.slug)
        if not breaker.allow_request():
            self._metrics.adapter_errors[(make.slug, "circuit_open")] += 1
            raise ApiError(
                503,
                "CIRCUIT_OPEN",
                f"{make.name} inventory is temporarily unavailable.",
            )

        self._metrics.adapter_requests[make.slug] += 1
        search_geo = (
            self._geo_resolver.lookup_zip(zip_code) if adapter.capabilities.needs_geo else None
        )
        query = AdapterQuery(
            model=model,
            years=years,
            zip=zip_code,
            radius_mi=bucket,
            geo=search_geo,
        )

        loop = asyncio.get_running_loop()
        deadline_mono = loop.time() + self._settings.search_deadline_seconds
        start_mono = loop.time()
        max_pages = min(self._settings.max_pages_per_search, adapter.policy.max_requests_per_search)

        if isinstance(adapter, RequestPreparer):
            # Refresh runtime upstream config (cached, absorbs its own failures) before building.
            prepare_timeout = min(
                max(0.05, deadline_mono - loop.time()), self._settings.read_timeout_for(adapter.id)
            )
            try:
                await asyncio.wait_for(
                    adapter.prepare(
                        transport=self._transport,
                        clock=self._clock,
                        drift=self._drift,
                        read_timeout=prepare_timeout,
                    ),
                    timeout=prepare_timeout,
                )
            except asyncio.CancelledError:
                breaker.release_half_open()
                raise
            except TimeoutError:
                pass  # The preparer records the failure and retains its fallback configuration.

        initial_requests = adapter.build_requests(query)
        if not initial_requests:
            breaker.release_half_open()
            raise ApiError(
                502, "UPSTREAM_ERROR", f"Unable to build inventory request for {make.name}."
            )

        first_req = initial_requests[0]
        per_req_timeout = self._settings.read_timeout_for(adapter.id)
        remaining_budget = max(0.05, deadline_mono - loop.time())
        first_timeout = min(remaining_budget, per_req_timeout)

        try:
            first_resp = await asyncio.wait_for(
                self._transport.send(first_req, read_timeout=first_timeout),
                timeout=first_timeout,
            )
        except asyncio.CancelledError:
            breaker.release_half_open()
            raise
        except (TimeoutError, UpstreamTimeoutError) as exc:
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, "timeout")] += 1
            emit_event(
                "inventory_search",
                version=self._settings.version,
                severity="ERROR",
                requestId=request_id,
                make=make.slug,
                model=model.slug,
                zip3=zip3(zip_code),
                radius=bucket,
                outcome="timeout",
            )
            raise ApiError(
                504,
                "UPSTREAM_TIMEOUT",
                f"{make.name} inventory service timed out. Please try again.",
            ) from exc
        except UpstreamError as exc:
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, "upstream")] += 1
            emit_event(
                "inventory_search",
                version=self._settings.version,
                severity="ERROR",
                requestId=request_id,
                make=make.slug,
                model=model.slug,
                zip3=zip3(zip_code),
                radius=bucket,
                outcome="upstream_error",
                error=type(exc).__name__,
            )
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                f"{make.name} inventory service returned an error.",
            ) from exc

        if (
            first_resp.status_code != 200
            and first_resp.status_code not in adapter.capabilities.accepted_non_200_statuses
        ):
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, f"http_{first_resp.status_code}")] += 1
            emit_event(
                "inventory_search",
                version=self._settings.version,
                severity="ERROR",
                requestId=request_id,
                make=make.slug,
                model=model.slug,
                zip3=zip3(zip_code),
                radius=bucket,
                outcome="upstream_status",
                upstreamStatus=first_resp.status_code,
                upstreamRelay=_header_value(first_resp.headers, "x-evf-relay"),
                relayErrorCode=_relay_error_code(first_resp),
                contentType=_header_value(first_resp.headers, "content-type"),
            )
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                f"{make.name} inventory service returned an error.",
            )

        # Fetch initial + follow-up pages. Cursor-paginated adapters walk opaque tokens sequentially;
        # page-number/offset adapters return all follow-up requests upfront for bounded fan-out.
        responses: list[UpstreamResponse] = [first_resp]
        failed_pages = 0
        unfetched_pages = 0

        if isinstance(adapter, CursorPaginated) and len(initial_requests) == 1:
            try:
                cursor_ok, failed_pages, unfetched_pages = await self._fetch_cursor_pages(
                    adapter=adapter,
                    first_resp=first_resp,
                    query=query,
                    max_pages=max_pages,
                    deadline_mono=deadline_mono,
                    per_request_timeout=per_req_timeout,
                    make_slug=make.slug,
                    request_id=request_id,
                )
            except asyncio.CancelledError:
                breaker.release_half_open()
                raise
            except (UpstreamPayloadError, UpstreamStatusError) as exc:
                breaker.record_failure()
                self._metrics.adapter_errors[(make.slug, "payload")] += 1
                emit_event(
                    "inventory_search",
                    version=self._settings.version,
                    severity="ERROR",
                    requestId=request_id,
                    make=make.slug,
                    model=model.slug,
                    zip3=zip3(zip_code),
                    radius=bucket,
                    outcome="upstream_payload",
                    upstreamStatus=first_resp.status_code,
                    upstreamRelay=_header_value(first_resp.headers, "x-evf-relay"),
                    contentType=_header_value(first_resp.headers, "content-type"),
                    error=type(exc).__name__,
                )
                raise ApiError(
                    502,
                    "UPSTREAM_ERROR",
                    f"{make.name} inventory service returned unreadable data.",
                ) from exc
            responses.extend(cursor_ok)
        else:
            try:
                follow_ups = adapter.next_requests(first_resp, query, max_pages=max_pages)
            except (UpstreamPayloadError, UpstreamStatusError) as exc:
                breaker.record_failure()
                self._metrics.adapter_errors[(make.slug, "payload")] += 1
                emit_event(
                    "inventory_search",
                    version=self._settings.version,
                    severity="ERROR",
                    requestId=request_id,
                    make=make.slug,
                    model=model.slug,
                    zip3=zip3(zip_code),
                    radius=bucket,
                    outcome="upstream_payload",
                    upstreamStatus=first_resp.status_code,
                    upstreamRelay=_header_value(first_resp.headers, "x-evf-relay"),
                    contentType=_header_value(first_resp.headers, "content-type"),
                    error=type(exc).__name__,
                )
                raise ApiError(
                    502,
                    "UPSTREAM_ERROR",
                    f"{make.name} inventory service returned unreadable data.",
                ) from exc

            if len(initial_requests) > 1:
                try:
                    initial_ok, failed_pages, unfetched_pages = await self._fetch_extra_pages(
                        initial_requests[1:],
                        deadline_mono=deadline_mono,
                        per_request_timeout=per_req_timeout,
                        make_slug=make.slug,
                        request_id=request_id,
                    )
                except asyncio.CancelledError:
                    breaker.release_half_open()
                    raise
                responses.extend(initial_ok)

            # The shared budget counts requests, not pages: adapters may emit non-page follow-ups
            # (e.g. GM AEC's facets request) alongside at most `max_pages` search pages.
            extra_budget = max(0, adapter.policy.max_requests_per_search - len(initial_requests))
            follow_ups = list(follow_ups[:extra_budget])
            for initial_resp in responses[1:]:
                remaining = extra_budget - len(follow_ups)
                # Inspect later initial responses even when the page budget is exhausted:
                # an anti-bot response must stop the search before more requests are sent.
                try:
                    additional = adapter.next_requests(
                        initial_resp, query, max_pages=max_pages - len(follow_ups)
                    )
                except UpstreamPayloadError, UpstreamStatusError:
                    # Preserve the adapter's treatment of malformed later pages, but propagate
                    # blocked responses before making any more upstream requests.
                    try:
                        adapter.parse([first_resp, initial_resp], query)
                    except UpstreamPayloadError as exc:
                        breaker.record_failure()
                        self._metrics.adapter_errors[(make.slug, "payload")] += 1
                        raise ApiError(
                            502,
                            "UPSTREAM_ERROR",
                            f"{make.name} inventory service returned unreadable data.",
                        ) from exc
                    continue
                follow_ups.extend(additional[:remaining])

            if follow_ups:
                try:
                    extra_ok, extra_failed, extra_unfetched = await self._fetch_extra_pages(
                        follow_ups,
                        deadline_mono=deadline_mono,
                        per_request_timeout=per_req_timeout,
                        make_slug=make.slug,
                        request_id=request_id,
                    )
                except asyncio.CancelledError:
                    breaker.release_half_open()
                    raise
                responses.extend(extra_ok)
                failed_pages += extra_failed
                unfetched_pages += extra_unfetched

        try:
            parsed = adapter.parse(responses, query)
        except (UpstreamPayloadError, UpstreamStatusError) as exc:
            breaker.record_failure()
            self._metrics.adapter_errors[(make.slug, "payload")] += 1
            emit_event(
                "inventory_search",
                version=self._settings.version,
                severity="ERROR",
                requestId=request_id,
                make=make.slug,
                model=model.slug,
                zip3=zip3(zip_code),
                radius=bucket,
                outcome="upstream_payload",
                upstreamStatus=first_resp.status_code,
                upstreamRelay=_header_value(first_resp.headers, "x-evf-relay"),
                contentType=_header_value(first_resp.headers, "content-type"),
                error=type(exc).__name__,
            )
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                f"{make.name} inventory service returned unreadable data.",
            ) from exc

        # An unreadable HTTP-200 page is still a partial failure, not a complete result.
        upstream_calls = len(responses) + failed_pages
        failed_pages += sum(obs.kind == MALFORMED_PAGE for obs in parsed.drift)

        breaker.record_success()
        fetched_at = self._clock.now()
        warnings: list[Warning] = []
        complete = True

        # Page cap warning when upstream has more pages than cap.
        if parsed.total_pages > max_pages:
            complete = False
            self._metrics.adapter_window_caps[make.slug] += 1
            cap_msg = (
                f"Showing the nearest {len(parsed.vehicles)} vehicles."
                if adapter.capabilities.distance_ordered
                else f"Showing the first {len(parsed.vehicles)} vehicles reported by {make.name}."
            )
            warnings.append(
                Warning(
                    code="PAGE_CAP",
                    message=cap_msg,
                    params={
                        "returned": len(parsed.vehicles),
                        "distanceOrdered": adapter.capabilities.distance_ordered,
                    },
                )
            )

        if parsed.window_capped:
            complete = False
            self._metrics.adapter_window_caps[make.slug] += 1
            window_params: dict[str, int | bool] = {"returned": len(parsed.vehicles)}
            if adapter.capabilities.result_window_cap is not None:
                window_params["cap"] = adapter.capabilities.result_window_cap
            if not adapter.capabilities.distance_ordered:
                window_params["distanceOrdered"] = False
            window_msg = (
                f"Showing the nearest {len(parsed.vehicles)} vehicles."
                if adapter.capabilities.distance_ordered
                else f"Showing the first {len(parsed.vehicles)} vehicles reported by {make.name}."
            )
            warnings.append(
                Warning(
                    code="UPSTREAM_WINDOW_CAP",
                    message=window_msg,
                    params=window_params,
                )
            )

        # Partial failure warning when follow-up pages failed or timed out.
        if failed_pages > 0 or unfetched_pages > 0:
            complete = False
            params: dict[str, int] = {"failedPages": failed_pages}
            if unfetched_pages > 0:
                params["unfetchedPages"] = unfetched_pages
            warnings.append(
                Warning(
                    code="PARTIAL_RESULTS",
                    message="Some results could not be loaded.",
                    params=params,
                )
            )

        normalized = normalize_inventory(
            parsed=parsed,
            catalog=self._catalog,
            make=make,
            model=model,
            adapter=adapter,
            query=query,
            geo_resolver=self._geo_resolver,
            drift=self._drift,
            fetched_at=fetched_at,
            complete=complete,
            warnings=warnings,
        )

        base_ttl = min(self._settings.cache_ttl_seconds, adapter.policy.max_cache_ttl)
        ttl_seconds = (
            min(base_ttl, self._settings.partial_ttl_seconds)
            if (failed_pages > 0 or unfetched_pages > 0)
            else base_ttl
        )
        expires_at = fetched_at + timedelta(seconds=ttl_seconds)

        # Populate in-process VIN index with adapter's freshness window.
        self._index_inventory_vehicles(
            make_slug=make.slug,
            normalized=normalized,
            fetched_at=fetched_at,
            max_cache_ttl=adapter.policy.max_cache_ttl,
        )

        payload_bytes = normalized.model_dump_json(by_alias=True).encode("utf-8")
        entry = CacheEntry(payload=payload_bytes, fetched_at=fetched_at, expires_at=expires_at)
        await self._cache.set(cache_key, entry)

        self._metrics.adapter_pages[make.slug] += len(responses)
        self._metrics.adapter_vehicles[make.slug] += len(normalized.vehicles)
        elapsed_ms = round((loop.time() - start_mono) * 1000.0, 1)
        emit_event(
            "inventory_search",
            version=self._settings.version,
            requestId=request_id,
            make=make.slug,
            model=model.slug,
            zip3=zip3(zip_code),
            radius=bucket,
            upstreamCalls=upstream_calls,
            upstreamDurationMs=elapsed_ms,
            cacheStatus="MISS",
            returned=len(normalized.vehicles),
            complete=complete,
            outcome="partial" if (failed_pages or unfetched_pages) else "ok",
        )
        return entry, "MISS", request_id

    async def _fetch_cursor_pages(
        self,
        *,
        adapter: CursorPaginated,
        first_resp: UpstreamResponse,
        query: AdapterQuery,
        max_pages: int,
        deadline_mono: float,
        per_request_timeout: float | None = None,
        make_slug: str,
        request_id: str,
    ) -> tuple[list[UpstreamResponse], int, int]:
        """Walk sequential cursor pages up to ``max_pages`` within the shared deadline."""
        if max_pages <= 1:
            return [], 0, 0

        loop = asyncio.get_running_loop()
        collected: list[UpstreamResponse] = []
        seen_keys: set[tuple[str, str, tuple[tuple[str, str], ...]]] = set()
        prev_resp = first_resp
        failed = 0
        unfetched = 0

        for page_index in range(2, max_pages + 1):
            try:
                next_req = adapter.next_page_request(prev_resp, query, page_index=page_index)
            except (UpstreamPayloadError, UpstreamStatusError) as exc:
                if page_index == 2:
                    raise
                failed += 1
                emit_event(
                    "upstream_page_failed",
                    version=self._settings.version,
                    severity="WARNING",
                    requestId=request_id,
                    make=make_slug,
                    pageIndex=page_index,
                    error=type(exc).__name__,
                )
                break
            if next_req is None:
                break

            req_key = (
                next_req.method.upper(),
                next_req.url,
                tuple(sorted((next_req.params or {}).items())),
            )
            if req_key in seen_keys:
                break
            seen_keys.add(req_key)

            remaining = deadline_mono - loop.time()
            if remaining <= 0:
                unfetched += 1
                break
            req_timeout = (
                min(remaining, per_request_timeout)
                if per_request_timeout is not None
                else remaining
            )
            try:
                resp = await asyncio.wait_for(
                    self._transport.send(next_req, read_timeout=req_timeout),
                    timeout=req_timeout,
                )
            except (TimeoutError, UpstreamTimeoutError, UpstreamError) as exc:
                failed += 1
                emit_event(
                    "upstream_page_failed",
                    version=self._settings.version,
                    severity="WARNING",
                    requestId=request_id,
                    make=make_slug,
                    pageIndex=page_index,
                    error=type(exc).__name__,
                )
                break

            if resp.status_code != 200:
                failed += 1
                emit_event(
                    "upstream_page_failed",
                    version=self._settings.version,
                    severity="WARNING",
                    requestId=request_id,
                    make=make_slug,
                    pageIndex=page_index,
                    upstreamStatus=resp.status_code,
                )
                break

            collected.append(resp)
            prev_resp = resp

        return collected, failed, unfetched

    async def _fetch_extra_pages(
        self,
        requests: list[UpstreamRequest],
        *,
        deadline_mono: float,
        per_request_timeout: float | None = None,
        make_slug: str,
        request_id: str,
    ) -> tuple[list[UpstreamResponse], int, int]:
        """Fetch follow-up pages with bounded concurrency and an overall deadline."""
        loop = asyncio.get_running_loop()
        sem = asyncio.Semaphore(self._settings.upstream_concurrency)
        results: list[UpstreamResponse | None] = [None] * len(requests)
        failed = 0

        async def _worker(index: int, req: UpstreamRequest) -> None:
            nonlocal failed
            async with sem:
                remaining = deadline_mono - loop.time()
                if remaining <= 0:
                    raise TimeoutError()
                req_timeout = (
                    min(remaining, per_request_timeout)
                    if per_request_timeout is not None
                    else remaining
                )
                try:
                    resp = await self._transport.send(req, read_timeout=req_timeout)
                except (UpstreamError, TimeoutError) as exc:
                    failed += 1
                    emit_event(
                        "upstream_page_failed",
                        version=self._settings.version,
                        severity="WARNING",
                        requestId=request_id,
                        make=make_slug,
                        pageIndex=index + 2,
                        error=type(exc).__name__,
                    )
                    return
                if resp.status_code != 200:
                    failed += 1
                    emit_event(
                        "upstream_page_failed",
                        version=self._settings.version,
                        severity="WARNING",
                        requestId=request_id,
                        make=make_slug,
                        pageIndex=index + 2,
                        upstreamStatus=resp.status_code,
                    )
                    return
                results[index] = resp

        tasks = [asyncio.create_task(_worker(i, r)) for i, r in enumerate(requests)]
        remaining = max(0.0, deadline_mono - loop.time())
        done, pending = await asyncio.wait(tasks, timeout=remaining)

        unfetched = 0
        if pending:
            unfetched = len(pending)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

        for t in done:
            exc = t.exception() if not t.cancelled() else None
            if isinstance(exc, TimeoutError):
                unfetched += 1

        ok = [r for r in results if r is not None]
        return ok, failed, unfetched
