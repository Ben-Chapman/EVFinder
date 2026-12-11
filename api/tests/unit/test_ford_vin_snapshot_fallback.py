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

"""VIN detail 404 fallback to the cached search-row snapshot ([API-004], [MFR-FRD], [UPS-010]).

Ford's ``/vehicles/{vin}`` answers 404 for E-Transit vans that ``/vehicles`` still lists. The VIN
service must then serve the fresh search-row snapshot (within Ford's 15-minute TTL) instead of telling
the user an in-stock vehicle is "no longer in dealer inventory". Anything else stays an honest 404.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from evfinder.adapters.base import AdapterRegistry
from evfinder.adapters.ford import FordAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.cache import MemoryCache, SingleFlight, VinIndex
from evfinder.core.errors import ApiError
from evfinder.core.observability import DriftTracker, MetricsRecorder
from evfinder.normalize.geo import GeoResolver
from evfinder.services.inventory import InventoryService
from evfinder.services.vin_detail import VinDetailService
from tests.conftest import REPO_ROOT, make_test_settings
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.ford_fixture import enable_ford_catalog, register_ford_e2e_routes


class _NoSnapshotFord(FordAdapter):
    """Ford without the opt-in: proves adapters that do not declare the model keep strict 404s."""

    capabilities = replace(FordAdapter.capabilities, detail_404_snapshot_models=())


class _Services:
    def __init__(
        self, catalog: Catalog, clock: FixedClock, adapter: FordAdapter | None = None
    ) -> None:
        settings = make_test_settings()
        self.clock = clock
        self.transport = CassetteTransport()
        register_ford_e2e_routes(self.transport)
        self.metrics = MetricsRecorder()
        cache = MemoryCache(clock=clock)
        vin_index = VinIndex(clock=clock)
        geo = GeoResolver.from_dir(REPO_ROOT / "data" / "geo")
        shared = {
            "catalog": enable_ford_catalog(catalog),
            "registry": AdapterRegistry([adapter or FordAdapter()]),
            "transport": self.transport,
            "cache": cache,
            "single_flight": SingleFlight(),
            "vin_index": vin_index,
            "geo_resolver": geo,
            "drift": DriftTracker(clock=clock, version="2.0.0-test"),
            "metrics": self.metrics,
            "clock": clock,
            "settings": settings,
        }
        self.inventory = InventoryService(**shared)
        self.vin = VinDetailService(**shared)

    async def search_etransit(self):
        return await self.inventory.search(
            make_slug="ford",
            model_slug="e-transit",
            zip_code="90210",
            radius=250,
            request_id="req-search",
        )

    async def search_mache(self):
        return await self.inventory.search(
            make_slug="ford",
            model_slug="mustang-mach-e",
            zip_code="90210",
            radius=50,
            request_id="req-search-mache",
        )

    def detail_calls(self) -> list[str]:
        return [
            req.url.rsplit("/", 1)[-1]
            for req in self.transport.requests_for(host="www.ford.com")
            if "/vehicles/" in req.url
        ]


async def test_in_stock_etransit_404_detail_is_served_from_fresh_search_snapshot(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    svc = _Services(catalog, fixed_clock)
    search = await svc.search_etransit()
    row = search.response.vehicles[0]
    svc.transport.reset_counts()

    with_ref = await svc.vin.get_detail(
        make_slug="ford", vin=row.vin, raw_ref=row.detail_ref, request_id="req-ref"
    )

    listing = with_ref.response.listing
    assert listing.vin == row.vin
    assert listing.model_slug == "e-transit"
    assert listing.dealer is not None and listing.dealer.name == (
        search.response.dealers[row.dealer_code or ""].name
    )
    assert listing.msrp == row.msrp
    assert with_ref.response.links.window_sticker == row.links.window_sticker
    assert with_ref.response.items == []
    # The detail endpoint was asked once (it may recover someday) and its 404 never reached the user.
    assert svc.detail_calls() == [row.vin]
    assert svc.metrics.vin_outcomes[("ford", "listed", "snapshot")] == 1
    # The snapshot lives exactly as long as the search row it came from: never past Ford's 15 min.
    assert with_ref.expires_at == search.fetched_at + timedelta(seconds=900)

    # Served again from the VIN cache: no second upstream detail call.
    again = await svc.vin.get_detail(
        make_slug="ford", vin=row.vin, raw_ref=row.detail_ref, request_id="req-again"
    )
    assert again.response == with_ref.response
    assert svc.detail_calls() == [row.vin]

    # A bare VIN lookup (no ref) resolves through the same fallback.
    other = search.response.vehicles[1]
    bare = await svc.vin.get_detail(
        make_slug="ford", vin=other.vin, raw_ref=None, request_id="req-bare"
    )
    assert bare.response.listing.vin == other.vin


async def test_etransit_404_detail_is_honest_not_listed_after_snapshot_expires(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    svc = _Services(catalog, fixed_clock)
    search = await svc.search_etransit()
    vin = search.response.vehicles[0].vin

    fixed_clock.set(fixed_clock.now() + timedelta(seconds=901))
    with pytest.raises(ApiError) as exc_info:
        await svc.vin.get_detail(make_slug="ford", vin=vin, raw_ref=None, request_id="req-late")

    assert exc_info.value.status_code == 404
    assert exc_info.value.code == "VIN_NOT_LISTED"
    assert svc.metrics.vin_outcomes[("ford", "not_listed", "adapter")] == 1


async def test_vin_never_seen_in_a_search_is_not_listed_even_when_snapshots_exist(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    svc = _Services(catalog, fixed_clock)
    await svc.search_etransit()

    with pytest.raises(ApiError) as exc_info:
        await svc.vin.get_detail(
            make_slug="ford", vin="1FTBW3XM5VKA00000", raw_ref=None, request_id="req-unknown"
        )

    assert exc_info.value.code == "VIN_NOT_LISTED"
    assert ("ford", "listed", "snapshot") not in svc.metrics.vin_outcomes


async def test_adapter_without_snapshot_opt_in_keeps_strict_not_listed(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    svc = _Services(catalog, fixed_clock, adapter=_NoSnapshotFord())
    search = await svc.search_etransit()

    with pytest.raises(ApiError) as exc_info:
        await svc.vin.get_detail(
            make_slug="ford", vin=search.response.vehicles[0].vin, raw_ref=None, request_id="req-1"
        )

    assert exc_info.value.code == "VIN_NOT_LISTED"


async def test_mache_404_detail_stays_not_listed_even_when_the_vin_is_in_a_fresh_search(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    """Only E-Transit is exempt: a sold Mach-E (upstream VEHICLE_NOT_FOUND) is never reported as listed."""
    svc = _Services(catalog, fixed_clock)
    search = await svc.search_mache()
    vin = search.response.vehicles[0].vin
    svc.transport.inject_fault(
        "status",
        host="www.ford.com",
        path_contains="/vehicles/",
        status_code=404,
        as_response=True,
        body=read_cassette("ford", "vin_not_found.json"),
    )

    with pytest.raises(ApiError) as exc_info:
        await svc.vin.get_detail(make_slug="ford", vin=vin, raw_ref=None, request_id="req-mache")

    assert exc_info.value.code == "VIN_NOT_LISTED"
    assert ("ford", "listed", "snapshot") not in svc.metrics.vin_outcomes
