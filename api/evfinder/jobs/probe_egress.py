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

"""Cloud Run Job egress probe for Gates 1 and 2 (UPS-002, UPS-006, MFR-FRD).

Usage:
    python -m evfinder.jobs.probe_egress
    python -m evfinder.jobs.probe_egress --ford-rounds 5 --delay 1.0 --strict
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.metadata
import json
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from evfinder.adapters.base import AdapterQuery, AdapterRegistry
from evfinder.adapters.registry import build_default_registry
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import Clock, SystemClock
from evfinder.normalize.geo import GeoResolver
from evfinder.schemas.models import Geo
from evfinder.settings import Settings, SettingsError
from evfinder.upstream.client import Httpx2Transport
from evfinder.upstream.token_bucket import HostBudgetRegistry
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamRequest,
    UpstreamStatusError,
    UpstreamTransport,
)

FORD_BASE = "https://www.ford.com/inventory/api/agents/v1/ford/en_us"
FORD_NAMEPLATES_URL = f"{FORD_BASE}/nameplates"
FORD_VEHICLES_URL = f"{FORD_BASE}/vehicles"
FORD_VEHICLES_PARAMS: dict[str, str] = {
    "nameplate": "mach-e",
    "postalCode": "90210",
    "radius": "50",
    "pageSize": "1",
}

SleepFn = Callable[[float], Awaitable[None]]


def _httpx2_version() -> str:
    try:
        return importlib.metadata.version("httpx2")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"


def build_ford_ua_matrix(version: str) -> tuple[tuple[str, str], ...]:
    """Gate 1 User-Agent matrix: httpx2 default, python-httpx control, and EVFinder fallback."""
    return (
        ("httpx2_default", f"python-httpx2/{_httpx2_version()}"),
        ("httpx_control", "python-httpx/0.28.1"),
        ("evfinder_fallback", f"EVFinder/{version} (+https://theevfinder.com)"),
    )


DEFAULT_PROBE_ZIP = "90210"
DEFAULT_PROBE_RADIUS = 25
_FALLBACK_PROBE_GEO = Geo(lat=34.0901, lon=-118.4065, precision="ZIP")


def _select_probe_model(
    catalog: Catalog, make: CatalogMake
) -> tuple[CatalogModel, tuple[int, ...]] | None:
    """Pick the first eligible model (preferring enabled models) with years in the active window."""
    fallback: tuple[CatalogModel, tuple[int, ...]] | None = None
    for model in make.models:
        if model.lifecycle == "retired":
            continue
        years = catalog.years_in_window(model)
        if not years:
            continue
        if model.enabled:
            return model, years
        if fallback is None:
            fallback = (model, years)
    return fallback


def build_registered_make_probes(
    catalog: Catalog,
    registry: AdapterRegistry,
    *,
    geo_resolver: GeoResolver | None = None,
    probe_zip: str = DEFAULT_PROBE_ZIP,
    probe_radius: int = DEFAULT_PROBE_RADIUS,
) -> dict[str, UpstreamRequest]:
    """Build Gate 2 probes directly from every registered adapter's ``build_requests`` (UPS-006)."""
    probes: dict[str, UpstreamRequest] = {}
    for make in catalog.makes:
        adapter = registry.get(make.adapter)
        if adapter is None:
            continue
        picked = _select_probe_model(catalog, make)
        if picked is None:
            continue
        model, years = picked
        geo: Geo | None = None
        if adapter.capabilities.needs_geo:
            geo = geo_resolver.lookup_zip(probe_zip) if geo_resolver is not None else None
            if geo is None:
                geo = _FALLBACK_PROBE_GEO
        query = AdapterQuery(
            model=model,
            years=years,
            zip=probe_zip,
            radius_mi=probe_radius,
            geo=geo,
        )
        requests = adapter.build_requests(query)
        if not requests:
            continue
        probes[make.slug] = replace(requests[0], max_retries=0)
    return probes


def _default_probe_settings() -> Settings:
    """Read real environment settings (Cloud Run), falling back to local mode when unconfigured."""
    try:
        return Settings()
    except SettingsError:
        return Settings(env="local", edge_auth_enabled=False)


def _unregistered_legacy_probes() -> dict[str, UpstreamRequest]:
    """Temporary Gate 2 fallbacks for unregistered legacy makes; overridden as lanes register."""
    audi_query = (
        "query StockCarSearch("
        "$stockIdentifier: StockIdentifierInput!, "
        "$searchParameter: StockCarSearchParameterInput"
        ") { stockCarSearch("
        "stockIdentifier: $stockIdentifier, "
        "searchParameter: $searchParameter"
        ") { resultNumber } }"
    )
    bmw_query = (
        'query { getInventory(zip: "90210", bucket: BYO, '
        'filter: { locatorRange: 25 excludeStopSale: false series: "i4" '
        'minModelYear: 2026 maxModelYear: 2026 statuses: ["0","1","2","3","4","5"] }, '
        "pagination: { pageIndex: 1, pageSize: 1 }) { numberOfFilteredVehicles } }"
    )
    return {
        "audi": UpstreamRequest(
            method="POST",
            url="https://omnigraph.audi.com/graphql",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "apollographql-client-name": "audiusa",
                "apollographql-client-version": "1.0.0",
            },
            json_body={
                "operationName": "StockCarSearch",
                "query": audi_query,
                "variables": {
                    "stockIdentifier": {
                        "marketIdentifier": {"brand": "A", "country": "us", "language": "en"},
                        "stockCarsType": "NEW",
                    },
                    "searchParameter": {
                        "geo": {"latitude": 34.0901, "longitude": -118.4065, "maxDistance": 25},
                        "paging": {"limit": 1, "offset": 0},
                        "sort": {"id": "BY_DISTANCE", "direction": "ASC"},
                        "criteria": [
                            {"id": "model-range", "items": ["q6etron"]},
                            {"id": "stat-import", "items": ["AGC_USA_JDP"]},
                            {"id": "sold-order", "items": ["no"]},
                        ],
                    },
                },
            },
            max_retries=0,
        ),
        "bmw": UpstreamRequest(
            method="POST",
            url="https://www.bmwusa.com/inventory/graphql",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": "https://www.bmwusa.com/inventory.html",
            },
            json_body={"query": bmw_query},
            max_retries=0,
        ),
        "cadillac": UpstreamRequest(
            method="POST",
            url="https://www.cadillac.com/cadillac/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": "https://www.cadillac.com/shopping/inventory/search/lyriq/2026",
                "oemId": "GM",
                "programId": "CADILLAC",
                "dealerId": "0",
                "tenantId": "0",
                "client": "T1_VSR",
            },
            json_body={
                "filters": {
                    "vehicleCategory": {"values": ["EV"]},
                    "year": {"values": ["2026"]},
                    "model": {"values": ["lyriq"]},
                    "geo": {"zipCode": "90210", "radius": 25},
                },
                "sort": {"name": "distance", "order": "ASC"},
                "paymentTypes": ["CASH"],
                "pagination": {"size": 1},
            },
            max_retries=0,
        ),
        "chevrolet": UpstreamRequest(
            method="POST",
            url="https://www.chevrolet.com/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": "https://www.chevrolet.com/shopping/inventory/search",
                "oemId": "GM",
                "programId": "CHEVROLET",
                "dealerId": "0",
                "tenantId": "0",
                "client": "T1_VSR",
            },
            json_body={
                "filters": {
                    "stockType": {"values": ["DealerStock"]},
                    "year": {"values": ["2026"]},
                    "model": {"values": ["equinox ev"]},
                    "geo": {"zipCode": "90210", "radius": 25},
                },
                "sort": {"name": "distance", "order": "ASC"},
                "paymentTypes": ["CASH"],
                "pagination": {"size": 1},
            },
            max_retries=0,
        ),
        "ford": UpstreamRequest(
            method="GET",
            url=FORD_VEHICLES_URL,
            params=dict(FORD_VEHICLES_PARAMS),
            headers={"Accept": "application/json"},
            max_retries=0,
        ),
        "gmc": UpstreamRequest(
            method="POST",
            url="https://www.gmc.com/gmc/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search",
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Referer": "https://www.gmc.com/",
                "oemId": "GM",
                "programId": "GMC",
                "dealerId": "0",
                "tenantId": "0",
                "client": "T1_VSR",
            },
            json_body={
                "filters": {
                    "geo": {"zipCode": "90210", "radius": 25},
                    "model": {"values": ["sierra ev"]},
                },
                "sort": {"name": "distance", "order": "ASC"},
                "paymentTypes": ["CASH"],
                "pagination": {"size": 1},
            },
            max_retries=0,
        ),
        "volkswagen": UpstreamRequest(
            method="GET",
            url="https://www.vw.com/en/inventory.html",
            headers={"Accept": "text/html,application/json"},
            max_retries=0,
        ),
    }


def build_gate2_probes(
    *,
    catalog: Catalog | None = None,
    registry: AdapterRegistry | None = None,
    geo_resolver: GeoResolver | None = None,
    settings: Settings | None = None,
    probe_zip: str = DEFAULT_PROBE_ZIP,
    probe_radius: int = DEFAULT_PROBE_RADIUS,
) -> tuple[tuple[str, UpstreamRequest], ...]:
    """Gate 2 probe requests: registered adapters via ``build_requests``, plus unregistered fallbacks."""
    cfg = settings if settings is not None else _default_probe_settings()
    active_catalog = catalog if catalog is not None else load_catalog(cfg.catalog_dir)
    active_registry = registry if registry is not None else build_default_registry(cfg)
    active_geo = geo_resolver if geo_resolver is not None else GeoResolver.from_dir(cfg.geo_dir)

    merged = _unregistered_legacy_probes()
    merged.update(
        build_registered_make_probes(
            active_catalog,
            active_registry,
            geo_resolver=active_geo,
            probe_zip=probe_zip,
            probe_radius=probe_radius,
        )
    )
    return tuple(sorted(merged.items()))


# Backwards-compatible alias retained for pre-Wave-1 callers and tests.
build_legacy_make_probes = build_gate2_probes


@dataclass(frozen=True, slots=True)
class ProbeSample:
    endpoint: str
    status: int | None
    ok: bool
    latency_ms: float
    bytes: int
    error: str | None = None


@dataclass(frozen=True, slots=True)
class MakeProbeResult:
    make: str
    endpoint: str
    status: int | None
    ok: bool
    latency_ms: float
    bytes: int
    error: str | None = None


def _validate_nissan_probe_body(body: bytes) -> str | None:
    """Flag GraphQL errors or empty/widened 90210 results so modelNames drift triggers an alert."""
    try:
        payload = json.loads(body.decode("utf-8"))
    except UnicodeDecodeError, json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("errors"):
        return "NISSAN_GRAPHQL_ERROR"
    data = payload.get("data")
    if isinstance(data, dict) and "Inventory" in data:
        inventory = data.get("Inventory")
        inv = inventory.get("getInventory") if isinstance(inventory, dict) else None
        if not isinstance(inv, dict):
            return "NISSAN_INVALID_INVENTORY_PAYLOAD"
        total = inv.get("totalMatches")
        models = inv.get("models")
        if (
            total == 0
            or inv.get("searchRadius") == 0
            or (isinstance(models, list) and len(models) == 0)
        ):
            return "NISSAN_EMPTY_OR_WIDENED_RESULT"
    return None


_MAKE_PROBE_BODY_VALIDATORS: dict[str, Callable[[bytes], str | None]] = {
    "nissan": _validate_nissan_probe_body,
}


async def _send_probe(
    transport: UpstreamTransport,
    request: UpstreamRequest,
    *,
    read_timeout: float,
    make: str | None = None,
) -> tuple[int | None, bool, float, int, str | None]:
    started = time.perf_counter()
    try:
        resp = await transport.send(request, read_timeout=read_timeout)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        ok = 200 <= resp.status_code < 300
        err: str | None = None
        validator = _MAKE_PROBE_BODY_VALIDATORS.get(make) if make else None
        if ok and validator is not None:
            err = validator(resp.body)
            if err is not None:
                ok = False
        return resp.status_code, ok, elapsed_ms, len(resp.body), err
    except UpstreamStatusError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return exc.status_code, False, elapsed_ms, 0, type(exc).__name__
    except UpstreamError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return None, False, elapsed_ms, 0, type(exc).__name__
    except (OSError, TimeoutError, ValueError) as exc:  # pragma: no cover - defensive fallback
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return None, False, elapsed_ms, 0, type(exc).__name__


def _percentile_50(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return round((ordered[mid - 1] + ordered[mid]) / 2.0, 2)


async def run_probe_egress(
    *,
    transport: UpstreamTransport,
    clock: Clock,
    version: str = "2.0.0",
    ford_rounds: int = 5,
    delay_seconds: float = 0.0,
    read_timeout: float = 15.0,
    sleep_fn: SleepFn = asyncio.sleep,
    catalog: Catalog | None = None,
    registry: AdapterRegistry | None = None,
    geo_resolver: GeoResolver | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Execute Gate 1 (Ford UA matrix) and Gate 2 (registered + legacy makes) and return a report."""
    legacy_probes = build_gate2_probes(
        catalog=catalog,
        registry=registry,
        geo_resolver=geo_resolver,
        settings=settings,
    )
    ford_base_req = dict(legacy_probes).get("ford")

    # Gate 1: Ford Akamai UA matrix
    ford_results: dict[str, Any] = {}
    for label, ua in build_ford_ua_matrix(version):
        samples: list[ProbeSample] = []
        ford_vehicles_req = (
            replace(
                ford_base_req,
                headers={**ford_base_req.headers, "User-Agent": ua},
                max_retries=0,
            )
            if ford_base_req is not None
            else UpstreamRequest(
                method="GET",
                url=FORD_VEHICLES_URL,
                params=dict(FORD_VEHICLES_PARAMS),
                headers={"Accept": "application/json", "User-Agent": ua},
                max_retries=0,
            )
        )
        endpoints: tuple[tuple[str, UpstreamRequest], ...] = (
            (
                "nameplates",
                UpstreamRequest(
                    method="GET",
                    url=FORD_NAMEPLATES_URL,
                    headers={"Accept": "application/json", "User-Agent": ua},
                    max_retries=0,
                ),
            ),
            ("vehicles", ford_vehicles_req),
        )
        for _round in range(ford_rounds):
            for ep_name, req in endpoints:
                status, ok, latency_ms, size, err = await _send_probe(
                    transport, req, read_timeout=read_timeout
                )
                samples.append(
                    ProbeSample(
                        endpoint=ep_name,
                        status=status,
                        ok=ok,
                        latency_ms=latency_ms,
                        bytes=size,
                        error=err,
                    )
                )
                if delay_seconds > 0:
                    await sleep_fn(delay_seconds)

        latencies = [s.latency_ms for s in samples if s.ok]
        ok_count = sum(1 for s in samples if s.ok)
        ford_results[label] = {
            "userAgent": ua,
            "totalRequests": len(samples),
            "succeeded": ok_count,
            "failed": len(samples) - ok_count,
            "p50LatencyMs": _percentile_50(latencies),
            "maxLatencyMs": max(latencies) if latencies else None,
            "allPassed": ok_count == len(samples) and len(samples) > 0,
            "samples": [asdict(s) for s in samples],
        }

    # Gate 2: One minimal search probe per make (registered adapters first)
    legacy_results: list[MakeProbeResult] = []
    for make, req in legacy_probes:
        status, ok, latency_ms, size, err = await _send_probe(
            transport, req, read_timeout=read_timeout, make=make
        )
        legacy_results.append(
            MakeProbeResult(
                make=make,
                endpoint=req.url,
                status=status,
                ok=ok,
                latency_ms=latency_ms,
                bytes=size,
                error=err,
            )
        )
        if delay_seconds > 0:
            await sleep_fn(delay_seconds)

    httpx2_ok = bool(ford_results["httpx2_default"]["allPassed"])
    fallback_ok = bool(ford_results["evfinder_fallback"]["allPassed"])
    if httpx2_ok:
        ford_recommendation = "use_httpx2_default_ua"
    elif fallback_ok:
        ford_recommendation = "use_evfinder_fallback_ua"
    else:
        ford_recommendation = "investigate_dedicated_egress"

    legacy_passed = [r.make for r in legacy_results if r.ok]
    legacy_failed = [r.make for r in legacy_results if not r.ok]

    return {
        "timestamp": clock.now().isoformat(),
        "version": version,
        "gate1_ford_ua": {
            "roundsPerEndpoint": ford_rounds,
            "recommendation": ford_recommendation,
            "profiles": ford_results,
        },
        "gate2_legacy_makes": [asdict(r) for r in legacy_results],
        "summary": {
            "fordGatePassed": httpx2_ok or fallback_ok,
            "legacyMakesTotal": len(legacy_results),
            "legacyMakesPassed": len(legacy_passed),
            "legacyMakesFailed": legacy_failed,
        },
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="EVFinder egress probe job (Gates 1 and 2).")
    parser.add_argument("--version", default="2.0.0", help="App version reported in fallback UA.")
    parser.add_argument("--ford-rounds", type=int, default=5, help="Requests per Ford endpoint/UA.")
    parser.add_argument(
        "--delay", type=float, default=1.0, help="Polite delay between requests (s)."
    )
    parser.add_argument("--timeout", type=float, default=15.0, help="Read timeout per request (s).")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if Ford gate or any legacy make probe fails.",
    )
    return parser.parse_args(argv)


async def _async_main(args: argparse.Namespace) -> int:
    clock = SystemClock()
    cfg = _default_probe_settings()
    transport = Httpx2Transport(
        clock=clock,
        version=args.version,
        connect_timeout=10.0,
        read_timeout=args.timeout,
        budgets=HostBudgetRegistry(default_rate_per_minute=40, clock=clock),
        browser_user_agent=cfg.browser_user_agent,
    )
    try:
        report = await run_probe_egress(
            transport=transport,
            clock=clock,
            version=args.version,
            settings=cfg,
            ford_rounds=max(1, args.ford_rounds),
            delay_seconds=max(0.0, args.delay),
            read_timeout=args.timeout,
        )
    finally:
        await transport.close()

    print(json.dumps(report, indent=2, sort_keys=True))
    if args.strict:
        summary = report["summary"]
        if not summary["fordGatePassed"] or summary["legacyMakesFailed"]:
            return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return asyncio.run(_async_main(args))


if __name__ == "__main__":
    sys.exit(main())
