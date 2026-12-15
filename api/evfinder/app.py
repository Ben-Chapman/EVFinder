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

"""FastAPI application factory, middleware wiring and lifecycle management."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.registry import build_default_registry, require_relay_for_enabled_makes
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog
from evfinder.clock import Clock, SystemClock
from evfinder.core.background_refresh import BackgroundRefresher
from evfinder.core.cache import Cache, MemoryCache, SingleFlight, VinIndex
from evfinder.core.errors import register_exception_handlers
from evfinder.core.gcs_cache import GcsCache, TieredCache
from evfinder.core.observability import DriftTracker, MetricsRecorder
from evfinder.core.ratelimit import RateLimiter
from evfinder.core.security import RequestGuardMiddleware
from evfinder.core.visitor_context import VisitorUserAgentMiddleware
from evfinder.normalize.geo import GeoResolver
from evfinder.routes.catalog import build_catalog_router
from evfinder.routes.client_errors import ErrorSink, build_client_errors_router
from evfinder.routes.faults import build_faults_router
from evfinder.routes.health import build_health_router
from evfinder.routes.inventory import build_inventory_router
from evfinder.routes.pages import build_pages_router
from evfinder.routes.vin import build_vin_router
from evfinder.services.inventory import InventoryService
from evfinder.services.vin_detail import VinDetailService
from evfinder.settings import Settings, load_settings
from evfinder.upstream.circuit_breaker import CircuitBreaker
from evfinder.upstream.client import Httpx2Transport
from evfinder.upstream.token_bucket import HostBudgetRegistry
from evfinder.upstream.types import UpstreamTransport


@dataclass
class AppContainer:
    """Runtime dependencies exposed on ``app.state.container`` for tests and diagnostics."""

    settings: Settings
    catalog: Catalog
    clock: Clock
    cache: Cache
    vin_index: VinIndex
    transport: UpstreamTransport
    registry: AdapterRegistry
    geo_resolver: GeoResolver
    drift: DriftTracker
    metrics: MetricsRecorder
    rate_limiter: RateLimiter
    breakers: dict[str, CircuitBreaker]
    inventory_service: InventoryService
    vin_detail_service: VinDetailService


def create_app(
    *,
    settings: Settings | None = None,
    catalog: Catalog | None = None,
    clock: Clock | None = None,
    cache: Cache | None = None,
    l2_cache: Cache | None = None,
    transport: UpstreamTransport | None = None,
    registry: AdapterRegistry | None = None,
    geo_resolver: GeoResolver | None = None,
    error_sink: ErrorSink | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    clk = clock or SystemClock()
    cat = catalog or load_catalog(cfg.catalog_dir, validate=cfg.env != "production")
    started_at = clk.now()

    owns_transport = transport is None
    active_transport: UpstreamTransport = transport or Httpx2Transport(
        clock=clk,
        version=cfg.version,
        connect_timeout=cfg.upstream_connect_timeout,
        read_timeout=cfg.upstream_read_timeout,
        max_response_bytes=cfg.upstream_max_response_bytes,
        browser_user_agent=cfg.browser_user_agent,
        budgets=HostBudgetRegistry(
            default_rate_per_minute=cfg.upstream_requests_per_minute,
            per_host_rates=cfg.host_rates_per_instance(),
            clock=clk,
        ),
    )

    drift = DriftTracker(clock=clk, version=cfg.version)
    metrics = MetricsRecorder()

    owns_cache = cache is None
    if cache is not None:
        active_cache: Cache = cache
    else:
        l1 = MemoryCache(clock=clk, max_entries=cfg.cache_max_entries)
        resolved_l2: Cache | None = l2_cache
        if isinstance(resolved_l2, GcsCache):
            resolved_l2.bind_metrics(metrics)
        if resolved_l2 is None and cfg.cache_gcs_bucket and cfg.cache_gcs_bucket.strip():
            resolved_l2 = GcsCache(
                bucket_name=cfg.cache_gcs_bucket.strip(),
                prefix=cfg.cache_gcs_prefix,
                clock=clk,
                metrics=metrics,
                version=cfg.version,
                timeout_seconds=cfg.cache_gcs_timeout_seconds,
            )
        active_cache = (
            TieredCache(
                l1=l1,
                l2=resolved_l2,
                metrics=metrics,
                close_l2=(l2_cache is None),
            )
            if resolved_l2
            else l1
        )

    single_flight = SingleFlight()
    vin_index = VinIndex(clock=clk, max_entries=cfg.vin_index_max_entries)

    active_geo = geo_resolver or GeoResolver.from_dir(
        cfg.geo_dir,
        tolerance_miles=cfg.geo_distance_tolerance_miles,
        tolerance_ratio=cfg.geo_distance_tolerance_ratio,
        lazy=True,
    )
    active_registry = registry or build_default_registry(cfg, clock=clk)
    require_relay_for_enabled_makes(active_registry, cat, cfg)

    breakers: dict[str, CircuitBreaker] = {}
    rate_limiter = RateLimiter(
        rate_per_minute=cfg.rate_limit_per_minute,
        burst=cfg.rate_limit_burst,
        clock=clk,
    )

    inventory_service = InventoryService(
        catalog=cat,
        registry=active_registry,
        transport=active_transport,
        cache=active_cache,
        single_flight=single_flight,
        vin_index=vin_index,
        geo_resolver=active_geo,
        drift=drift,
        metrics=metrics,
        clock=clk,
        settings=cfg,
        breakers=breakers,
    )
    vin_detail_service = VinDetailService(
        catalog=cat,
        registry=active_registry,
        transport=active_transport,
        cache=active_cache,
        single_flight=single_flight,
        vin_index=vin_index,
        geo_resolver=active_geo,
        drift=drift,
        metrics=metrics,
        clock=clk,
        settings=cfg,
        breakers=breakers,
    )

    # Only adapters of enabled makes warm their caches, so a disabled make never reaches upstream.
    enabled_adapter_ids = {m.adapter for m in cat.makes if m.enabled and m.adapter}
    background_refresher = BackgroundRefresher(
        adapters=[a for a in active_registry.all() if a.id in enabled_adapter_ids],
        transport=active_transport,
        settings=cfg,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await background_refresher.start()
        try:
            yield
        finally:
            await background_refresher.stop()
            if owns_transport:
                await active_transport.close()
            if owns_cache:
                await active_cache.close()

    is_prod = cfg.env == "production"
    app = FastAPI(
        title="The EVFinder API",
        version=cfg.version,
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
        lifespan=lifespan,
    )

    app.state.container = AppContainer(
        settings=cfg,
        catalog=cat,
        clock=clk,
        cache=active_cache,
        vin_index=vin_index,
        transport=active_transport,
        registry=active_registry,
        geo_resolver=active_geo,
        drift=drift,
        metrics=metrics,
        rate_limiter=rate_limiter,
        breakers=breakers,
        inventory_service=inventory_service,
        vin_detail_service=vin_detail_service,
    )

    register_exception_handlers(app)

    # API-007: compress responses above 1 KB.
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    # API-007: non-production CORS allowlist only.
    if not is_prod and cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
            allow_credentials=False,
        )

    # UPS-002 / §9 Q42: binds the visitor's User-Agent for adapters that declare forwarding it.
    app.add_middleware(VisitorUserAgentMiddleware)

    # Outermost middleware: NFR-003 / API-008 guards run before routing and CORS.
    app.add_middleware(RequestGuardMiddleware, settings=cfg, rate_limiter=rate_limiter)

    app.include_router(build_health_router(version=cfg.version, transport=active_transport))
    app.include_router(
        build_catalog_router(
            catalog=cat,
            clock=clk,
            ttl_seconds=cfg.cache_ttl_seconds,
            started_at=started_at,
            map_style_url_light=cfg.map_style_url_light,
            map_style_url_dark=cfg.map_style_url_dark,
        )
    )
    app.include_router(
        build_inventory_router(
            service=inventory_service,
            clock=clk,
            max_radius=cat.max_radius,
        )
    )
    app.include_router(build_vin_router(service=vin_detail_service, clock=clk))
    app.include_router(build_client_errors_router(version=cfg.version, sink=error_sink))
    if not is_prod:
        app.include_router(build_faults_router())

    if cfg.web_dir is not None and cfg.web_dir.is_dir():
        app.include_router(
            build_pages_router(
                catalog=cat,
                image_hosts=active_registry.image_hosts(),
                settings=cfg,
                clock=clk,
                web_dir=cfg.web_dir,
                vin_service=vin_detail_service,
            )
        )

    return app
