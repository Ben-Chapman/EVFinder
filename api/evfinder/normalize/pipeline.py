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

"""Shared canonical inventory normalization pipeline."""

from __future__ import annotations

from datetime import datetime

from evfinder.adapters.base import (
    Adapter,
    AdapterCapabilities,
    AdapterQuery,
    ParsedInventory,
    RawDealer,
    RawVehicle,
    TermsPolicy,
)
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.core.observability import DriftTracker
from evfinder.core.validation import normalize_listing_id, normalize_vin
from evfinder.normalize.color_family import (
    classify_color_family,
    resolve_exterior_swatch_hex,
    resolve_interior_swatch_hex,
)
from evfinder.normalize.formatters import (
    format_phone_e164,
    normalize_https_url,
    title_case,
)
from evfinder.normalize.geo import GeoResolver, derive_dealer_code, haversine_miles
from evfinder.schemas.models import (
    Attribution,
    Availability,
    Dealer,
    InventoryMeta,
    InventoryQuery,
    InventoryResponse,
    Pricing,
    SearchOrigin,
    Seller,
    Vehicle,
    VehicleCore,
    Warning,
)


def resolve_search_origin(geo_resolver: GeoResolver, zip_code: str) -> SearchOrigin | None:
    """Resolve the offline ZIP centroid into a wire SearchOrigin, or None if unknown."""
    geo = geo_resolver.lookup_zip(zip_code)
    if geo is None or geo.lat is None or geo.lon is None:
        return None
    return SearchOrigin(zip=zip_code, lat=round(geo.lat, 5), lng=round(geo.lon, 5))


def meta_radius_applied(capabilities: AdapterCapabilities) -> bool | None:
    """Wire value of ``InventoryMeta.radius_applied``: False for radius-independent adapters,
    otherwise None (omitted) so radius-filtered payloads stay byte-identical."""
    return False if capabilities.radius_independent else None


def should_clip_by_radius(
    distance_miles: float | None, radius_mi: int, *, radius_applied: bool | None
) -> bool:
    """True when a vehicle at ``distance_miles`` falls outside ``radius_mi`` and must be dropped.

    Unknown distances are always kept; ``radius_applied is False`` (radius-independent makes)
    keeps every vehicle.
    """
    return radius_applied is not False and distance_miles is not None and distance_miles > radius_mi


def normalize_dealer(
    *,
    make_slug: str,
    raw: RawDealer,
    geo_resolver: GeoResolver,
    geo_registry_allowed: bool,
    search_zip: str | None = None,
    reported_distance_miles: float | None = None,
    vdp_url: str | None = None,
    drift: DriftTracker | None = None,
) -> tuple[str, Dealer]:
    code = derive_dealer_code(make_slug, raw)
    geo = geo_resolver.resolve_dealer(
        make_slug=make_slug,
        dealer_code=code,
        dealer=raw,
        geo_registry_allowed=geo_registry_allowed,
        search_zip=search_zip,
        reported_distance_miles=reported_distance_miles,
        vdp_url=vdp_url,
        drift=drift,
    )
    dealer = Dealer(
        name=title_case(raw.name) or raw.name.strip() or "Unknown Dealer",
        code=raw.raw_code.strip() if raw.raw_code and raw.raw_code.strip() else None,
        address=title_case(raw.address) if raw.address else None,
        city=title_case(raw.city) if raw.city else None,
        state=raw.state.strip().upper() if raw.state and raw.state.strip() else None,
        zip=raw.zip.strip()[:5] if raw.zip and raw.zip.strip() else None,
        phone=format_phone_e164(raw.phone),
        website_url=normalize_https_url(raw.website_url),
        kind=raw.kind,
        geo=geo,
    )
    return code, dealer


def normalize_vehicle_core(
    *,
    raw: RawVehicle,
    make: CatalogMake,
    model: CatalogModel,
    dealer_code: str | None,
    policy: TermsPolicy | None = None,
    listing_id: str | None = None,
) -> VehicleCore:
    ext_color = title_case(raw.exterior_color)
    int_color = title_case(raw.interior_color)
    family = classify_color_family(ext_color, generic_color=raw.exterior_generic_color)
    msrp = raw.msrp if raw.msrp is not None and raw.msrp > 0 else None
    advertised = (
        raw.advertised_price
        if raw.advertised_price is not None and raw.advertised_price > 0
        else None
    )
    attribution = raw.attribution
    if policy is not None and policy.required_disclaimers:
        policy_disclaimer = " ".join(policy.required_disclaimers)
        if attribution is None:
            attribution = Attribution(disclaimer=policy_disclaimer)
        elif not attribution.disclaimer:
            attribution = Attribution(
                disclaimer=policy_disclaimer,
                source_label=attribution.source_label,
            )
    norm_vin = normalize_vin(raw.vin)
    resolved_id = listing_id or raw.listing_id or norm_vin or (raw.vin.upper() if raw.vin else "")
    return VehicleCore(
        id=resolved_id,
        vin=norm_vin,
        make=make.name,
        make_slug=make.slug,
        model=model.display_name,
        model_slug=model.slug,
        model_variant=raw.model_variant,
        model_year=raw.model_year,
        trim=raw.trim,
        exterior_color=ext_color,
        exterior_color_family=family,
        exterior_swatch_hex=resolve_exterior_swatch_hex(
            ext_color, family=family, upstream_hex=raw.exterior_swatch_hex
        ),
        interior_color=int_color,
        interior_swatch_hex=resolve_interior_swatch_hex(
            int_color, upstream_hex=raw.interior_swatch_hex
        ),
        drivetrain=raw.drivetrain,
        drivetrain_label=raw.drivetrain_label,
        msrp=msrp,
        pricing=Pricing(advertised=advertised),
        availability=Availability(
            status=raw.availability_status,
            label=raw.availability_label,
            date=raw.availability_date,
        ),
        seller=Seller(type=raw.seller_type),
        dealer_code=dealer_code,
        upstream_days_on_lot=raw.upstream_days_on_lot,
        media=raw.media,
        links=raw.links,
        attribution=attribution,
    )


def sync_cap_warnings(warnings: list[Warning], *, returned: int, make_name: str) -> list[Warning]:
    """Keep PAGE_CAP / UPSTREAM_WINDOW_CAP params and messages aligned with ``returned``."""
    synced: list[Warning] = []
    for w in warnings:
        if w.code == "PAGE_CAP" and w.params is not None:
            params = dict(w.params)
            params["returned"] = returned
            distance_ordered = bool(params.get("distanceOrdered", False))
            message = (
                f"Showing the nearest {returned} vehicles."
                if distance_ordered
                else f"Showing the first {returned} vehicles reported by {make_name}."
            )
            synced.append(Warning(code=w.code, message=message, params=params))
        elif w.code == "UPSTREAM_WINDOW_CAP" and w.params is not None:
            params = dict(w.params)
            params["returned"] = returned
            distance_ordered = bool(params.get("distanceOrdered", True))
            message = (
                f"Showing the nearest {returned} vehicles."
                if distance_ordered
                else f"Showing the first {returned} vehicles reported by {make_name}."
            )
            synced.append(
                Warning(
                    code=w.code,
                    message=message,
                    params=params,
                )
            )
        else:
            synced.append(w)
    return synced


def normalize_inventory(
    *,
    parsed: ParsedInventory,
    catalog: Catalog,
    make: CatalogMake,
    model: CatalogModel,
    adapter: Adapter,
    query: AdapterQuery,
    geo_resolver: GeoResolver,
    drift: DriftTracker,
    fetched_at: datetime,
    complete: bool,
    warnings: list[Warning],
) -> InventoryResponse:
    """Normalize raw adapter output at the bucket radius into a canonical InventoryResponse."""
    for obs in parsed.drift:
        drift.record(make=make.slug, kind=obs.kind, value=obs.value, detail=obs.detail)

    supported_set = set(model.supported_years)
    search_geo = geo_resolver.lookup_zip(query.zip)
    seen_ids: set[str] = set()
    vehicles: list[Vehicle] = []
    dealers: dict[str, Dealer] = {}
    id_format = adapter.capabilities.listing_id_format
    radius_applied = meta_radius_applied(adapter.capabilities)

    for raw in parsed.vehicles:
        raw_key = raw.listing_id if raw.listing_id is not None else raw.vin
        canonical_id = normalize_listing_id(raw_key, fmt=id_format)
        if canonical_id is None or canonical_id in seen_ids:
            continue

        # Drop vehicles below window start; keep & flag unlisted >= window start.
        if raw.model_year < catalog.year_first:
            continue
        if raw.model_year not in supported_set:
            drift.record(
                make=make.slug,
                kind="UNLISTED_MODEL_YEAR",
                value=f"{model.slug}:{raw.model_year}",
                detail=f"Upstream returned MY{raw.model_year} not in supportedYears.",
            )

        # Skip vehicles already known to be beyond the bucket radius before resolving dealers.
        if should_clip_by_radius(
            raw.distance_miles, query.radius_mi, radius_applied=radius_applied
        ):
            continue

        dealer_code: str | None = None
        dealer_obj: Dealer | None = None
        if raw.dealer is not None:
            dealer_code, dealer_obj = normalize_dealer(
                make_slug=make.slug,
                raw=raw.dealer,
                geo_resolver=geo_resolver,
                geo_registry_allowed=adapter.policy.geo_registry_allowed,
                search_zip=query.zip,
                reported_distance_miles=raw.distance_miles,
                vdp_url=raw.links.dealer_vehicle_page,
                drift=drift,
            )

        distance = raw.distance_miles
        if (
            distance is None
            and search_geo is not None
            and search_geo.lat is not None
            and search_geo.lon is not None
            and dealer_obj is not None
            and dealer_obj.geo.lat is not None
            and dealer_obj.geo.lon is not None
        ):
            distance = round(
                haversine_miles(
                    search_geo.lat, search_geo.lon, dealer_obj.geo.lat, dealer_obj.geo.lon
                ),
                1,
            )

        # Keep vehicles inside the bucket radius (or with unknown distance).
        if should_clip_by_radius(distance, query.radius_mi, radius_applied=radius_applied):
            continue

        seen_ids.add(canonical_id)
        if dealer_code is not None and dealer_obj is not None:
            dealers[dealer_code] = dealer_obj

        core = normalize_vehicle_core(
            raw=raw,
            make=make,
            model=model,
            dealer_code=dealer_code,
            policy=adapter.policy,
            listing_id=canonical_id,
        )
        vehicles.append(
            Vehicle(
                **core.model_dump(),
                distance_miles=distance,
                detail_ref=raw.detail_ref,
            )
        )

    # Sort vehicles with unknown distance last while keeping adapter order otherwise.
    vehicles.sort(key=lambda v: (v.distance_miles is None,))

    referenced = {v.dealer_code for v in vehicles if v.dealer_code is not None}
    dealers = {k: d for k, d in dealers.items() if k in referenced}

    synced_warnings = sync_cap_warnings(warnings, returned=len(vehicles), make_name=make.name)

    origin = (
        SearchOrigin(zip=query.zip, lat=round(search_geo.lat, 5), lng=round(search_geo.lon, 5))
        if search_geo is not None and search_geo.lat is not None and search_geo.lon is not None
        else None
    )

    return InventoryResponse(
        query=InventoryQuery(
            make=make.slug,
            model=model.slug,
            zip=query.zip,
            radius=query.radius_mi,
        ),
        vehicles=vehicles,
        dealers=dealers,
        meta=InventoryMeta(
            years=list(query.years),
            total_reported=parsed.total_reported if adapter.policy.totals_allowed else None,
            returned=len(vehicles),
            complete=complete,
            warnings=synced_warnings,
            unreported_fields=list(adapter.capabilities.unreported_fields),
            totals_allowed=adapter.policy.totals_allowed,
            disclaimers=list(adapter.policy.required_disclaimers),
            scope_label=adapter.policy.scope_label,
            fetched_at=fetched_at,
            source=make.slug,
            origin=origin,
            radius_applied=radius_applied,
        ),
    )


def filter_response_by_radius(
    response: InventoryResponse, *, radius: int, make_name: str | None = None
) -> InventoryResponse:
    """Filter a bucketed InventoryResponse down to the user's requested radius.

    Responses with ``meta.radius_applied is False`` keep every vehicle; only ``query.radius``
    changes.
    """
    radius_applied = response.meta.radius_applied
    filtered = [
        v
        for v in response.vehicles
        if not should_clip_by_radius(v.distance_miles, radius, radius_applied=radius_applied)
    ]
    referenced = {v.dealer_code for v in filtered if v.dealer_code is not None}
    dealers = {k: d for k, d in response.dealers.items() if k in referenced}
    resolved_make = (
        make_name
        or (filtered[0].make if filtered else None)
        or (response.vehicles[0].make if response.vehicles else response.meta.source.title())
    )
    synced_warnings = sync_cap_warnings(
        list(response.meta.warnings), returned=len(filtered), make_name=resolved_make
    )
    return InventoryResponse(
        query=InventoryQuery(
            make=response.query.make,
            model=response.query.model,
            zip=response.query.zip,
            radius=radius,
        ),
        vehicles=filtered,
        dealers=dealers,
        meta=InventoryMeta(
            years=list(response.meta.years),
            total_reported=response.meta.total_reported,
            returned=len(filtered),
            complete=response.meta.complete,
            warnings=synced_warnings,
            unreported_fields=list(response.meta.unreported_fields),
            totals_allowed=response.meta.totals_allowed,
            disclaimers=list(response.meta.disclaimers),
            scope_label=response.meta.scope_label,
            fetched_at=response.meta.fetched_at,
            source=response.meta.source,
            origin=response.meta.origin,
            radius_applied=radius_applied,
        ),
    )
