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

"""Direct-sales locations: Dealer.kind, radius-independent pipelines, and HUB/override-only geo."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import get_args

import pytest

from evfinder.adapters.base import AdapterQuery, ParsedInventory, RawDealer, RawVehicle
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import (
    filter_response_by_radius,
    normalize_dealer,
    normalize_inventory,
)
from evfinder.schemas.models import (
    Dealer,
    DealerKind,
    Geo,
    InventoryMeta,
    InventoryResponse,
    Links,
    Media,
)

SEARCH_ZIP = "90210"
SEARCH_LATLON = (34.10052, -118.41463)
# ~330 mi from 90210 (Fremont, CA) and ~7 mi (Santa Monica, CA).
FAR_ZIP, FAR_LATLON = "94538", (37.52770, -121.96910)
NEAR_ZIP, NEAR_LATLON = "90401", (34.01480, -118.49390)


class _RadiusIndependentHyundai(HyundaiAdapter):
    capabilities = replace(HyundaiAdapter.capabilities, radius_independent=True)


def _dump(model: Dealer | InventoryMeta) -> dict[str, object]:
    return json.loads(model.model_dump_json(by_alias=True))


def _meta(**overrides: object) -> InventoryMeta:
    base: dict[str, object] = {
        "years": [2026],
        "total_reported": None,
        "returned": 0,
        "complete": True,
        "warnings": [],
        "unreported_fields": [],
        "totals_allowed": False,
        "fetched_at": "2026-12-27T15:00:00Z",
        "source": "lucid",
    }
    return InventoryMeta.model_validate({**base, **overrides})


# --- Wire schema -------------------------------------------------------------------------------


def test_dealer_kind_omitted_when_none() -> None:
    dealer = Dealer(name="Test Hyundai", geo=Geo(lat=None, lon=None, precision="NONE"))
    assert "kind" not in _dump(dealer)


@pytest.mark.parametrize("kind", get_args(DealerKind))
def test_dealer_kind_serializes_and_round_trips(kind: str) -> None:
    dealer = Dealer.model_validate(
        {"name": "Lucid Studio", "kind": kind, "geo": {"lat": 1.0, "lon": 2.0, "precision": "ZIP"}}
    )
    dumped = _dump(dealer)
    assert dumped["kind"] == kind
    assert Dealer.model_validate(dumped) == dealer


def test_dealer_kind_rejects_unknown_value() -> None:
    with pytest.raises(ValueError):
        Dealer.model_validate(
            {
                "name": "X",
                "kind": "WAREHOUSE",
                "geo": {"lat": None, "lon": None, "precision": "NONE"},
            }
        )


def test_inventory_meta_radius_applied_omitted_by_default_and_false_serialized() -> None:
    assert "radiusApplied" not in _dump(_meta())
    assert _dump(_meta(radius_applied=False))["radiusApplied"] is False


def test_pre_upgrade_payload_without_new_fields_deserializes() -> None:
    """L2 cache entries written before this release lack radiusApplied/kind and must still load."""
    payload = {
        "query": {"make": "hyundai", "model": "ioniq-5", "zip": SEARCH_ZIP, "radius": 25},
        "vehicles": [],
        "dealers": {
            "hyundai:CA1": {
                "name": "Test Hyundai",
                "geo": {"lat": 34.1, "lon": -118.4, "precision": "ZIP"},
            }
        },
        "meta": json.loads(_meta().model_dump_json(by_alias=True)),
    }
    assert "radiusApplied" not in payload["meta"]
    resp = InventoryResponse.model_validate_json(json.dumps(payload))
    assert resp.meta.radius_applied is None
    assert resp.dealers["hyundai:CA1"].kind is None
    # Re-serialization is byte-identical to the pre-upgrade shape (no new keys leak).
    assert json.loads(resp.model_dump_json(by_alias=True)) == payload


# --- Pipeline radius exemption -----------------------------------------------------------------


def _raw(vin: str, dist: float | None, dealer: RawDealer) -> RawVehicle:
    return RawVehicle(
        vin=vin,
        model_year=2026,
        model_variant=None,
        trim="Limited",
        exterior_color="ATLAS WHITE",
        exterior_generic_color="white",
        exterior_swatch_hex="#ffffff",
        interior_color="BLACK",
        drivetrain="RWD",
        drivetrain_label="Rear Wheel Drive",
        msrp=48000.0,
        advertised_price=None,
        availability_status="IN_STOCK",
        availability_label="Available Now",
        availability_date=None,
        seller_type="DEALER",
        dealer=dealer,
        distance_miles=dist,
        upstream_days_on_lot=None,
        media=Media(hotlink_only=True),
        links=Links(),
        detail_ref="ref",
    )


@pytest.fixture
def geo() -> GeoResolver:
    return GeoResolver(zip5={SEARCH_ZIP: SEARCH_LATLON, FAR_ZIP: FAR_LATLON, NEAR_ZIP: NEAR_LATLON})


def _normalize(
    adapter: HyundaiAdapter, catalog: Catalog, geo: GeoResolver, clock: FixedClock
) -> InventoryResponse:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    parsed = ParsedInventory(
        vehicles=(
            # Reported distance beyond the bucket.
            _raw(
                "7YAKR4DA8VY000001", 310.0, RawDealer(raw_code="FAR1", name="Far Hub", kind="HUB")
            ),
            # No reported distance; computed from the ZIP centroid (~330 mi).
            _raw("7YAKR4DA8VY000002", None, RawDealer(raw_code="FAR2", name="Far", zip=FAR_ZIP)),
            _raw("7YAKR4DA8VY000003", 7.0, RawDealer(raw_code="NEAR", name="Near", zip=NEAR_ZIP)),
            # Unknown distance (no dealer geo): kept and sorted last either way.
            _raw("7YAKR4DA8VY000004", None, RawDealer(raw_code="UNK", name="Unknown")),
        ),
        total_reported=None,
    )
    return normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=AdapterQuery(model=model, years=(2026,), zip=SEARCH_ZIP, radius_mi=25),
        geo_resolver=geo,
        drift=DriftTracker(clock=clock, version="test"),
        fetched_at=clock.now(),
        complete=True,
        warnings=[],
    )


def test_radius_independent_keeps_out_of_radius_vehicles(
    catalog: Catalog, fixed_clock: FixedClock, geo: GeoResolver
) -> None:
    resp = _normalize(_RadiusIndependentHyundai(), catalog, geo, fixed_clock)
    vins = [v.vin for v in resp.vehicles]
    assert vins == [
        "7YAKR4DA8VY000001",
        "7YAKR4DA8VY000002",
        "7YAKR4DA8VY000003",
        "7YAKR4DA8VY000004",
    ]
    assert resp.vehicles[0].distance_miles == 310.0
    assert resp.vehicles[1].distance_miles is not None and resp.vehicles[1].distance_miles > 300
    assert resp.meta.radius_applied is False
    assert resp.meta.returned == 4
    assert resp.dealers["hyundai:FAR1"].kind == "HUB"
    wire = json.loads(resp.model_dump_json(by_alias=True))
    assert wire["meta"]["radiusApplied"] is False
    assert wire["dealers"]["hyundai:FAR1"]["kind"] == "HUB"
    assert "kind" not in wire["dealers"]["hyundai:NEAR"]

    narrowed = filter_response_by_radius(resp, radius=10)
    assert [v.vin for v in narrowed.vehicles] == vins
    assert narrowed.dealers == resp.dealers
    assert narrowed.query.radius == 10
    assert narrowed.meta.radius_applied is False
    assert narrowed.meta.returned == 4


def test_radius_dependent_still_clips_and_omits_radius_applied(
    catalog: Catalog, fixed_clock: FixedClock, geo: GeoResolver
) -> None:
    resp = _normalize(HyundaiAdapter(), catalog, geo, fixed_clock)
    assert [v.vin for v in resp.vehicles] == ["7YAKR4DA8VY000003", "7YAKR4DA8VY000004"]
    assert set(resp.dealers) == {"hyundai:NEAR", "hyundai:UNK"}
    assert resp.meta.radius_applied is None
    assert "radiusApplied" not in json.loads(resp.model_dump_json(by_alias=True))["meta"]

    narrowed = filter_response_by_radius(resp, radius=5)
    assert [v.vin for v in narrowed.vehicles] == ["7YAKR4DA8VY000004"]
    assert set(narrowed.dealers) == {"hyundai:UNK"}
    assert narrowed.meta.radius_applied is None


def test_normalize_dealer_propagates_kind(geo: GeoResolver) -> None:
    code, dealer = normalize_dealer(
        make_slug="lucid",
        raw=RawDealer(raw_code="lucid-studio-1", name="Lucid Studio", zip=NEAR_ZIP, kind="STUDIO"),
        geo_resolver=geo,
        geo_registry_allowed=True,
    )
    assert code == "lucid:lucid-studio-1"
    assert dealer.kind == "STUDIO"
    _, franchised = normalize_dealer(
        make_slug="hyundai",
        raw=RawDealer(raw_code="CA1", name="Test Hyundai"),
        geo_resolver=geo,
        geo_registry_allowed=True,
    )
    assert franchised.kind is None


# --- GeoResolver: override-only drift and HUB bypass -------------------------------------------


@pytest.fixture
def override_only_geo() -> GeoResolver:
    """A make with a reviewed override file but no Overture extract."""
    return GeoResolver(
        zip5={SEARCH_ZIP: SEARCH_LATLON, NEAR_ZIP: NEAR_LATLON},
        places={("santa monica", "CA"): (34.01091, -118.49824)},
        dealers={"lucid": {"lucid:known": (34.0, -118.4)}},
    )


def _drift_kinds(drift: DriftTracker) -> list[str]:
    return [e["driftKind"] for e in drift.events]


def test_override_only_make_known_center_resolves_address_without_drift(
    override_only_geo: GeoResolver, fixed_clock: FixedClock
) -> None:
    drift = DriftTracker(clock=fixed_clock, version="test")
    geo = override_only_geo.resolve_dealer(
        make_slug="lucid",
        dealer_code="lucid:known",
        dealer=RawDealer(raw_code="known", name="Lucid Studio", zip=NEAR_ZIP, kind="STUDIO"),
        geo_registry_allowed=True,
        drift=drift,
    )
    assert geo.precision == "ADDRESS"
    assert drift.events == []


@pytest.mark.parametrize(
    ("dealer", "precision"),
    [
        (RawDealer(raw_code="new", name="New Studio", zip=NEAR_ZIP, kind="STUDIO"), "ZIP"),
        (
            RawDealer(raw_code="new", name="New Studio", city="Santa Monica", state="CA"),
            "CITY",
        ),
        (RawDealer(raw_code="new", name="New Studio", kind="DELIVERY_CENTER"), "NONE"),
    ],
)
def test_override_only_make_unknown_center_emits_unmatched_drift(
    override_only_geo: GeoResolver, fixed_clock: FixedClock, dealer: RawDealer, precision: str
) -> None:
    drift = DriftTracker(clock=fixed_clock, version="test")
    geo = override_only_geo.resolve_dealer(
        make_slug="lucid",
        dealer_code="lucid:new",
        dealer=dealer,
        geo_registry_allowed=True,
        search_zip=SEARCH_ZIP,
        drift=drift,
    )
    assert geo.precision == precision
    assert _drift_kinds(drift) == ["DEALER_GEO_UNMATCHED"]
    assert SEARCH_ZIP not in json.dumps(drift.events)


def test_make_without_registry_emits_no_unmatched_drift(
    override_only_geo: GeoResolver, fixed_clock: FixedClock
) -> None:
    drift = DriftTracker(clock=fixed_clock, version="test")
    geo = override_only_geo.resolve_dealer(
        make_slug="rivian",
        dealer_code="rivian:x",
        dealer=RawDealer(raw_code="x", name="X", zip=NEAR_ZIP),
        geo_registry_allowed=True,
        drift=drift,
    )
    assert geo.precision == "ZIP"
    assert drift.events == []


@pytest.mark.parametrize(
    ("dealer", "precision"),
    [
        (RawDealer(raw_code="known", name="Hub", zip=NEAR_ZIP, kind="HUB"), "ZIP"),
        (
            RawDealer(raw_code="known", name="Hub", city="Santa Monica", state="CA", kind="HUB"),
            "CITY",
        ),
        (RawDealer(raw_code="known", name="Hub", kind="HUB"), "NONE"),
    ],
)
def test_hub_bypasses_registry_and_never_emits_unmatched_drift(
    override_only_geo: GeoResolver, fixed_clock: FixedClock, dealer: RawDealer, precision: str
) -> None:
    """HUBs resolve via ZIP/CITY even when their code collides with a registry entry."""
    drift = DriftTracker(clock=fixed_clock, version="test")
    geo = override_only_geo.resolve_dealer(
        make_slug="lucid",
        dealer_code="lucid:known",
        dealer=dealer,
        geo_registry_allowed=True,
        search_zip=SEARCH_ZIP,
        drift=drift,
    )
    assert geo.precision == precision
    assert drift.events == []


def test_hub_zip_centroid_still_respects_distance_tolerance(
    override_only_geo: GeoResolver, fixed_clock: FixedClock
) -> None:
    drift = DriftTracker(clock=fixed_clock, version="test")
    hub = RawDealer(raw_code="hub", name="Hub", zip=NEAR_ZIP, kind="HUB")
    kept = override_only_geo.resolve_dealer(
        make_slug="lucid",
        dealer_code="lucid:hub",
        dealer=hub,
        geo_registry_allowed=True,
        search_zip=SEARCH_ZIP,
        reported_distance_miles=7.0,
        drift=drift,
    )
    assert kept.precision == "ZIP"
    assert drift.events == []

    demoted = override_only_geo.resolve_dealer(
        make_slug="lucid",
        dealer_code="lucid:hub",
        dealer=hub,
        geo_registry_allowed=True,
        search_zip=SEARCH_ZIP,
        reported_distance_miles=300.0,
        drift=drift,
    )
    assert demoted.precision == "NONE"
    assert _drift_kinds(drift) == ["DEALER_GEO_MISMATCH"]
