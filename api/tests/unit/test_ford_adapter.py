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

"""Unit tests for FordAdapter ([MFR-FRD], [UPS-001], [UPS-002], [UPS-007], [UPS-010], [DET-003], [API-004])."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.detail_ref import decode_detail_ref
from evfinder.adapters.ford import (
    FORD_AGENT_BASE_URL,
    FORD_COLORS_REFERENCE_ZIP,
    FORD_IMAGE_ATTRIBUTION,
    FORD_PRICING_DISCLAIMER,
    FORD_SCOPE_LABEL,
    FordAdapter,
    FordColorsCache,
    FordNameplateEntry,
    extract_paint_code_from_image_url,
)
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import RecordingTransport, json_upstream_response, load_cassette_bytes
from tests.support.ford_fixture import make_ford_search_vehicle


def test_ford_protocol_capabilities_terms_policy_and_request_builder(catalog: Catalog) -> None:
    with pytest.raises(ValueError, match="page_size"):
        FordAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        FordAdapter(page_size=51)

    adapter = FordAdapter()
    assert isinstance(adapter, Adapter)
    assert adapter.id == "ford"
    assert adapter.version == "1.0.0"

    # Capabilities (UPS-001, MFR-FRD)
    caps = adapter.capabilities
    assert caps.needs_geo is False
    assert caps.has_detail is True
    assert caps.has_window_sticker is True
    assert caps.max_radius == 250
    assert caps.result_window_cap == 50
    assert caps.provides_in_transit is True
    assert caps.provides_advertised_price is False
    assert caps.provides_days_on_lot is False
    assert caps.accepts_year_list is True
    assert caps.provides_dealer_coordinates is False
    assert caps.distance_ordered is True
    assert caps.supports_vin_only_detail is True
    assert caps.unreported_fields == ("interiorColor", "upstreamDaysOnLot")
    assert caps.allowed_transports == ("server",)
    assert caps.image_hosts == ("https://build.ford.com",)

    # TermsPolicy (UPS-010, §9 Q39)
    pol = adapter.policy
    assert pol.max_cache_ttl == 900
    assert pol.history_allowed is False
    assert pol.panel_allowed is False
    assert pol.max_requests_per_search == 5
    assert pol.max_retries == 1
    assert pol.required_disclaimers == (FORD_PRICING_DISCLAIMER,)
    assert pol.link_policy == "unchanged"
    assert pol.image_policy == "hotlink_only"
    assert pol.geo_registry_allowed is True
    assert pol.totals_allowed is False
    assert pol.terms_url == "https://www.ford.com/inventory/docs/agents.md"
    assert pol.terms_reviewed_at == date(2026, 12, 8)
    assert FORD_SCOPE_LABEL == "participating Ford dealers"
    assert pol.scope_label == FORD_SCOPE_LABEL
    assert pol.extra_headers == ()
    assert caps.detail_404_snapshot_models == ("e-transit",)

    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    etransit = ford.model("e-transit")
    lightning = ford.model("f-150-lightning")
    assert mache is not None and etransit is not None and lightning is not None

    # Mach-E request: maps mustang-mach-e -> mach-e, zero-pads ZIP, clamps radius <= 250, omits year & color
    q_mache = AdapterQuery(model=mache, years=(2026,), zip="1010", radius_mi=500)
    reqs = adapter.build_requests(q_mache)
    assert len(reqs) == 1
    req = reqs[0]
    assert req.method == "GET"
    assert req.url == f"{FORD_AGENT_BASE_URL}/vehicles"
    assert req.params == {
        "nameplate": "mach-e",
        "postalCode": "01010",
        "radius": "250",
        "pageSize": "50",
    }
    assert "year" not in (req.params or {})
    assert "color" not in (req.params or {})
    # Honest headers (UPS-002): no forged browser UA, Origin, or Referer
    header_keys = {k.lower() for k in req.headers}
    assert "user-agent" not in header_keys
    assert "origin" not in header_keys
    assert "referer" not in header_keys
    assert req.headers == {"Accept": "application/json"}
    assert req.fallback_user_agent == "EVFinder/2.0.0 (+https://theevfinder.com)"
    assert req.max_retries == 1
    assert req.idempotent is True

    # E-Transit multi-year query still builds ONE yearless pageSize=50 request
    q_et = AdapterQuery(model=etransit, years=(2026, 2027), zip="90210", radius_mi=250)
    et_reqs = adapter.build_requests(q_et)
    assert len(et_reqs) == 1
    assert et_reqs[0].params == {
        "nameplate": "e-transit",
        "postalCode": "90210",
        "radius": "250",
        "pageSize": "50",
    }

    # Retired F-150 Lightning has no upstream code -> refuses to build an upstream request
    q_ret = AdapterQuery(model=lightning, years=(), zip="90210", radius_mi=50)
    with pytest.raises(ValueError, match="f-150-lightning"):
        adapter.build_requests(q_ret)


def test_ford_search_mapping_window_cap_vdp_extraction_bev_guardrail_and_pagination(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    etransit = ford.model("e-transit")
    assert mache is not None and etransit is not None

    adapter = FordAdapter()
    q_mache = AdapterQuery(model=mache, years=(2026,), zip="90210", radius_mi=50)

    vdp_escaped = (
        "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3R77TMA11633/"
        "USA%7C00969%7CF71026%7CF/90404"
    )
    items = [
        # 1. Standard Mach-E: RWD, in_stock, netPriceAfterIncentives ignored, escaped USA|00969|...
        make_ford_search_vehicle(vin="3FMTK3R77TMA11633", vdpUrl=vdp_escaped),
        # 2. AWD, in_transit, unescaped pipe USA|05173|..., 0 MSRP sentinel -> None
        make_ford_search_vehicle(
            vin="3FMTK3SU0TMA01882",
            trim="Rally",
            drivetrain="awd",
            pricing={
                "msrp": 0,
                "netPriceAfterIncentives": 0,
                "disclaimer": FORD_PRICING_DISCLAIMER,
            },
            availability={"status": "in_transit", "asOf": "2026-12-08T20:00:00.000Z"},
            dealer={
                "name": "Starks Ford of Queens",
                "city": "Woodside",
                "state": "New York",
                "distanceMiles": 11.27,
            },
            vdpUrl=(
                "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3SU0TMA01882/"
                "USA|05173|F13033|F/11377"
            ),
            images=[],
        ),
        # 3. Missing drivetrain -> UNKNOWN without UNMAPPED_DRIVETRAIN drift; unmapped status -> UNKNOWN + drift
        make_ford_search_vehicle(
            vin="3FMTK3SU2TMA05593",
            drivetrain=None,
            availability={"status": "on_order"},
        ),
        # 4. Unmapped drivetrain -> UNKNOWN + UNMAPPED_DRIVETRAIN drift
        make_ford_search_vehicle(
            vin="3FMTK1R48TMA05494",
            drivetrain="6x6",
            availability={"status": "in_production"},
        ),
        # 5. Non-BEV combustion F-150 leaked by upstream -> must be excluded (CAT-001)
        make_ford_search_vehicle(
            vin="1FTEW1EP6GFC99064",
            nameplate="f150",
            trim="Lariat",
            powertrain="gas",
        ),
        # 6. Non-BEV hybrid powertrain leaked under valid nameplate -> must be excluded (CAT-001)
        make_ford_search_vehicle(
            vin="3FMTK1R40TMA08695",
            powertrain="hybrid",
        ),
    ]

    # Window cap: totalResults == 50 -> window_capped=True
    resp_50 = json_upstream_response(
        {
            "pagination": {"totalResults": 50, "pageSize": 50, "nextCursor": None},
            "searchContext": {"postalCode": "90210", "radius": 50},
            "vehicles": items,
        }
    )
    parsed = adapter.parse([resp_50], q_mache)
    assert parsed.window_capped is True
    assert parsed.total_reported == 50

    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    normalized = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=ford,
        model=mache,
        adapter=adapter,
        query=q_mache,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=not parsed.window_capped,
        warnings=[],
    )

    by_vin = {v.vin: v for v in normalized.vehicles}
    # Non-BEV records excluded
    assert "1FTEW1EP6GFC99064" not in by_vin
    assert "3FMTK1R40TMA08695" not in by_vin
    assert len(by_vin) == 4

    # totalsAllowed=False -> total_reported suppressed to None in normalized wire response
    assert normalized.meta.totals_allowed is False
    assert normalized.meta.total_reported is None
    assert normalized.meta.complete is False
    assert normalized.meta.unreported_fields == ["interiorColor", "upstreamDaysOnLot"]

    v1 = by_vin["3FMTK3R77TMA11633"]
    assert v1.msrp == 49975.0
    assert v1.pricing.advertised is None  # netPriceAfterIncentives ignored
    assert v1.interior_color is None
    assert v1.upstream_days_on_lot is None
    assert v1.drivetrain == "RWD"
    assert v1.drivetrain_label == "Rear Wheel Drive"
    assert v1.availability.status == "IN_STOCK"
    assert v1.availability.label == "In Stock"
    assert v1.availability.date is None
    assert v1.distance_miles == 5.9
    assert v1.dealer_code == "ford:00969"
    assert normalized.dealers["ford:00969"].code == "00969"
    assert normalized.dealers["ford:00969"].state == "CA"
    assert normalized.dealers["ford:00969"].zip == "90404"
    # vdpUrl byte-for-byte unchanged (UPS-010)
    assert v1.links.dealer_vehicle_page == vdp_escaped
    assert (
        v1.links.window_sticker
        == "https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=3FMTK3R77TMA11633"
    )
    assert v1.media.primary is not None
    assert v1.media.primary.kind == "RENDER"
    assert v1.media.hotlink_only is True
    assert v1.media.attribution == FORD_IMAGE_ATTRIBUTION
    assert v1.attribution is not None
    assert v1.attribution.disclaimer == FORD_PRICING_DISCLAIMER
    assert v1.attribution.source_label is None

    v2 = by_vin["3FMTK3SU0TMA01882"]
    assert v2.msrp is None
    assert v2.drivetrain == "AWD"
    assert v2.drivetrain_label == "All Wheel Drive"
    assert v2.availability.status == "IN_TRANSIT"
    assert v2.availability.label == "In Transit"
    assert v2.dealer_code == "ford:05173"
    assert normalized.dealers["ford:05173"].state == "NY"
    assert normalized.dealers["ford:05173"].zip == "11377"
    assert v2.media.primary is None
    assert v2.media.hotlink_only is True

    v3 = by_vin["3FMTK3SU2TMA05593"]
    assert v3.drivetrain == "UNKNOWN"
    assert v3.availability.status == "UNKNOWN"
    assert v3.availability.label == "on_order"

    v4 = by_vin["3FMTK1R48TMA05494"]
    assert v4.drivetrain == "UNKNOWN"
    assert v4.availability.status == "IN_PRODUCTION"
    assert v4.availability.label == "In Production"

    # Drift: exactly 1 UNMAPPED_STATUS_CODE ("on_order") and 1 UNMAPPED_DRIVETRAIN ("6x6"), none for missing drivetrain
    dt_drifts = [e for e in drift.events if e["driftKind"] == "UNMAPPED_DRIVETRAIN"]
    st_drifts = [e for e in drift.events if e["driftKind"] == "UNMAPPED_STATUS_CODE"]
    assert len(dt_drifts) == 1 and dt_drifts[0]["driftValue"] == "6x6"
    assert len(st_drifts) == 1 and st_drifts[0]["driftValue"] == "on_order"

    # Commercial E-Transit: bare /{code}/{zip} vdpUrl, omitted powertrain allowed, redundant "E-Transit " trim prefix stripped, < 50 -> not window capped
    q_et = AdapterQuery(model=etransit, years=(2026, 2027), zip="90210", radius_mi=250)
    et_item = make_ford_search_vehicle(
        vin="1FTBW9CM0VKA07679",
        nameplate="e-transit",
        year=2027,
        trim="E-Transit Cargo Van",
        bodyStyle="truck",
        powertrain=None,
        drivetrain=None,
        dealer={
            "name": "Rush Truck Center, Whittier",
            "city": "Whittier",
            "state": "California",
            "distanceMiles": 21.1,
        },
        vdpUrl="https://www.ford.com/inventory/details/e-transit/vin/1FTBW9CM0VKA07679/05162/90601",
    )
    resp_under = json_upstream_response(
        {
            "pagination": {"totalResults": 18, "pageSize": 50, "nextCursor": None},
            "vehicles": [et_item],
        }
    )
    parsed_et = adapter.parse([resp_under], q_et)
    assert parsed_et.window_capped is False
    assert len(parsed_et.vehicles) == 1
    rv_et = parsed_et.vehicles[0]
    assert rv_et.trim == "Cargo Van"
    assert rv_et.dealer is not None
    assert rv_et.dealer.raw_code == "05162"
    assert rv_et.dealer.zip == "90601"
    assert rv_et.dealer.state == "CA"

    # detailRef determinism across different searcher ZIPs and radii (API-004)
    q_other = AdapterQuery(model=mache, years=(2026,), zip="10001", radius_mi=250)
    parsed_other = adapter.parse([resp_50], q_other)
    assert parsed_other.vehicles[0].detail_ref == parsed.vehicles[0].detail_ref
    decoded = decode_detail_ref(parsed.vehicles[0].detail_ref, make=ford)
    assert decoded == {
        "model_slug": "mustang-mach-e",
        "model_year": 2026,
        "dealer_code": "00969",
        "dealer_zip": "90404",
    }

    # Cursor pagination when page_size < 50: opaque cursor followed, capped by max_pages / max_requests_per_search
    paged_adapter = FordAdapter(page_size=10)
    p1 = json_upstream_response(
        {"pagination": {"totalResults": 25, "pageSize": 10, "nextCursor": "MTA="}, "vehicles": []}
    )
    follow = paged_adapter.next_requests(p1, q_et, max_pages=5)
    assert len(follow) == 1
    assert follow[0].params is not None and follow[0].params["cursor"] == "MTA="
    assert paged_adapter.next_requests(p1, q_et, max_pages=1) == []
    assert adapter.next_requests(resp_50, q_mache, max_pages=5) == []


async def test_ford_background_colors_cache_decode_ttl_and_drift(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    # Paint-code extraction covers Mach-E (~PNxxx) and E-Transit (.Pxx.) URLs
    assert (
        extract_paint_code_from_image_url(
            "https://build.ford.com/dig/Ford/Mache/2026/HD-TILE[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~000SJ.~PN4LH.~YZBCA]/EXT/1/vehicle.png"
        )
        == "PN4LH"
    )
    assert (
        extract_paint_code_from_image_url(
            "https://build.ford.com/dig/Ford/E-Transit/2026/HD-TILE[INTBCK]/Image%5B%7CFord%7CE-Transit%7C2026%7C1%7C1.%7C701A...PYZ..88V.89K.%5D/EXT/1/vehicle.png"
        )
        == "YZ"
    )
    assert (
        extract_paint_code_from_image_url(
            "https://build.ford.com/dig/Ford/E-Transit/2027/HD-TILE[INTBCK]/Image%5B%7CFord%7CE-Transit%7C2027%7C1%7C1.%7C101A...PUM..88V.%5D/EXT/1/vehicle.png"
        )
        == "UM"
    )
    assert extract_paint_code_from_image_url("https://build.ford.com/dig/Ford/no-code.png") is None
    assert extract_paint_code_from_image_url(None) is None

    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    etransit = ford.model("e-transit")
    assert mache is not None and etransit is not None

    cache = FordColorsCache(clock=fixed_clock, ttl_seconds=3600)
    adapter = FordAdapter(colors_cache=cache)
    q_mache = AdapterQuery(model=mache, years=(2026,), zip="90210", radius_mi=50)
    q_et = AdapterQuery(model=etransit, years=(2026, 2027), zip="90210", radius_mi=250)

    # 1. Cold cache: exterior_color is None and COLORS_CACHE_MISS drift emitted (never calls /colors!)
    cold_resp = json_upstream_response(
        {
            "pagination": {"totalResults": 1, "pageSize": 50, "nextCursor": None},
            "vehicles": [make_ford_search_vehicle(vin="3FMTK3R77TMA11633")],
        }
    )
    parsed_cold = adapter.parse([cold_resp], q_mache)
    assert parsed_cold.vehicles[0].exterior_color is None
    assert any(
        d.kind == "COLORS_CACHE_MISS" and d.value == "mach-e:PN4LH" for d in parsed_cold.drift
    )

    # 2. Background refresh fetches /colors with neutral reference ZIP (48124) and probe priority
    def _colors_handler(req: UpstreamRequest, _timeout: float | None) -> UpstreamResponse:
        assert req.url == f"{FORD_AGENT_BASE_URL}/colors"
        assert req.priority == "probe"
        assert req.params is not None
        assert req.params["postalCode"] == FORD_COLORS_REFERENCE_ZIP == "48124"
        np = req.params["nameplate"]
        if np == "mach-e":
            return json_upstream_response(
                {
                    "nameplate": "mach-e",
                    "colors": [
                        {"code": "PN4LH", "name": "Glacier Gray Metallic Tri-coat "},
                        {"code": "PN4A7", "name": "Race Red "},
                    ],
                }
            )
        return json_upstream_response(
            {
                "nameplate": "e-transit",
                "colors": [
                    {"code": "YZ", "name": "Oxford White "},
                    {"code": "UM", "name": "Agate Black Metallic"},
                ],
            }
        )

    transport = RecordingTransport(_colors_handler)
    refreshed = await adapter.refresh_colors(transport=transport)
    assert len(transport.calls) == 2
    assert refreshed["mach-e"]["PN4LH"] == "Glacier Gray Metallic Tri-coat"
    assert refreshed["e-transit"]["YZ"] == "Oxford White"

    # 3. Warm cache decodes Mach-E (~PN4LH) and E-Transit (.PYZ.) with trailing spaces trimmed; unknown code -> None + UNMAPPED_COLOR_CODE
    warm_mache_resp = json_upstream_response(
        {
            "pagination": {"totalResults": 2, "pageSize": 50, "nextCursor": None},
            "vehicles": [
                make_ford_search_vehicle(vin="3FMTK3R77TMA11633"),
                make_ford_search_vehicle(
                    vin="3FMTK3SU0TMA01882",
                    images=[
                        {
                            "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-TILE[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN9ZZ.]/EXT/1/vehicle.png",
                            "role": "primary",
                        }
                    ],
                ),
            ],
        }
    )
    parsed_warm = adapter.parse([warm_mache_resp], q_mache)
    assert len(transport.calls) == 2  # Zero extra network calls during parse()
    assert parsed_warm.vehicles[0].exterior_color == "Glacier Gray Metallic Tri-coat"
    assert parsed_warm.vehicles[1].exterior_color is None
    assert any(
        d.kind == "UNMAPPED_COLOR_CODE" and d.value == "mach-e:PN9ZZ" for d in parsed_warm.drift
    )

    et_resp = json_upstream_response(
        {
            "pagination": {"totalResults": 1, "pageSize": 50, "nextCursor": None},
            "vehicles": [
                make_ford_search_vehicle(
                    vin="1FTBW9CM0VKA07679",
                    nameplate="e-transit",
                    year=2027,
                    trim="Cargo Van",
                    powertrain=None,
                    images=[
                        {
                            "url": "https://build.ford.com/dig/Ford/E-Transit/2027/HD-TILE[INTBCK]/Image%5B%7CFord%7CE-Transit%7C2027%7C1%7C1.%7C101A...PYZ..88V.%5D/EXT/1/vehicle.png",
                            "role": "primary",
                        }
                    ],
                    vdpUrl="https://www.ford.com/inventory/details/e-transit/vin/1FTBW9CM0VKA07679/05162/90601",
                )
            ],
        }
    )
    parsed_et = adapter.parse([et_resp], q_et)
    assert parsed_et.vehicles[0].exterior_color == "Oxford White"

    # 4. After 1 h (3601 s), cache entry expires -> returns None + COLORS_CACHE_MISS drift
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=3601))
    parsed_expired = adapter.parse([cold_resp], q_mache)
    assert parsed_expired.vehicles[0].exterior_color is None
    assert any(d.kind == "COLORS_CACHE_MISS" for d in parsed_expired.drift)


def test_ford_nameplates_directory_and_catalog_drift_check(catalog: Catalog) -> None:
    adapter = FordAdapter()
    req = adapter.build_nameplates_request()
    assert req.method == "GET"
    assert req.url == f"{FORD_AGENT_BASE_URL}/nameplates"
    assert req.priority == "probe"
    assert {k.lower() for k in req.headers} == {"accept"}

    resp = UpstreamResponse(
        200,
        {"content-type": "application/json"},
        load_cassette_bytes("ford/nameplates.json"),
    )
    directory = adapter.parse_nameplates_response(resp)
    assert "mach-e" in directory
    assert "e-transit" in directory
    assert "f150-lightning" not in directory
    assert "f-150-lightning" not in directory
    assert directory["mach-e"].years == (2026,)
    assert directory["e-transit"].years == (2026, 2027)
    assert "Lightning" not in " ".join(directory["f150"].trims)

    ford = catalog.make("ford")
    assert ford is not None
    # Recorded live directory matches catalog/makes/ford.yaml with zero drift
    assert adapter.check_nameplate_drift(directory, ford) == ()

    # Simulated upstream drift: Mach-E adds 2027 and E-Transit disappears
    drifted_dir = {
        "mach-e": FordNameplateEntry(
            slug="mach-e",
            display_name="Mustang Mach-E®",
            body_style="suv",
            years=(2026, 2027),
            trims=("Select", "Premium"),
        )
    }
    drift_obs = adapter.check_nameplate_drift(drifted_dir, ford)
    kinds = {(d.kind, d.value) for d in drift_obs}
    assert ("SUPPORTED_YEARS_DRIFT", "mustang-mach-e") in kinds
    assert ("NAMEPLATE_MISSING", "e-transit") in kinds


def test_ford_empty_forms_malformed_items_partial_pages_and_challenge_html_rejection(
    catalog: Catalog,
) -> None:
    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    assert mache is not None
    adapter = FordAdapter()
    q = AdapterQuery(model=mache, years=(2026,), zip="90210", radius_mi=50)

    # Empty response list & empty vehicles array
    assert adapter.parse([], q).vehicles == ()
    empty_resp = UpstreamResponse(
        200, {"content-type": "application/json"}, load_cassette_bytes("ford/mache_empty.json")
    )
    parsed_empty = adapter.parse([empty_resp], q)
    assert parsed_empty.vehicles == ()
    assert parsed_empty.window_capped is False
    assert parsed_empty.total_reported == 0

    # Invalid VIN and missing year are skipped with drift; valid item kept; follow-up page 500 + malformed kept as partial
    p1 = json_upstream_response(
        {
            "pagination": {"totalResults": 3, "pageSize": 10, "nextCursor": "MTA="},
            "vehicles": [
                make_ford_search_vehicle(vin="BAD_VIN"),
                make_ford_search_vehicle(vin="3FMTK3SU0TMA01882", year=None),
                make_ford_search_vehicle(vin="3FMTK3R77TMA11633"),
                "not-a-dict",
            ],
        }
    )
    p2_500 = UpstreamResponse(500, {"content-type": "application/json"}, b'{"error":{}}')
    p3_bad_shape = json_upstream_response({"unexpected": True})
    parsed_partial = adapter.parse([p1, p2_500, p3_bad_shape], q)
    assert [v.vin for v in parsed_partial.vehicles] == ["3FMTK3R77TMA11633"]
    drift_kinds = {d.kind for d in parsed_partial.drift}
    assert {
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
        "UPSTREAM_PAGE_STATUS",
        "MALFORMED_PAGE",
    } <= drift_kinds

    # Page 1 HTTP 400 error cassette -> UpstreamStatusError
    err_400 = UpstreamResponse(
        400,
        {"content-type": "application/json"},
        load_cassette_bytes("ford/error_invalid_parameter.json"),
    )
    with pytest.raises(UpstreamStatusError):
        adapter.parse([err_400], q)
    with pytest.raises(UpstreamStatusError):
        adapter.next_requests(err_400, q, max_pages=5)

    # Non-JSON 200 HTML -> UpstreamPayloadError
    html_200 = UpstreamResponse(
        200, {"content-type": "text/html"}, b"<!DOCTYPE html><html><body>Maintenance</body></html>"
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([html_200], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.next_requests(html_200, q, max_pages=5)

    # 403 Akamai / Cloudflare anti-bot challenge HTML -> rejected, never parsed (UPS-002)
    akamai_403 = UpstreamResponse(
        403,
        {"content-type": "text/html", "server": "AkamaiGHost"},
        b"<html><head><title>Access Denied</title></head><body><h1>Access Denied</h1></body></html>",
    )
    with pytest.raises(UpstreamStatusError) as blocked:
        adapter.parse([akamai_403], q)
    assert blocked.value.status_code == 403

    # /colors and /nameplates error guards
    with pytest.raises(UpstreamStatusError):
        adapter.parse_colors_response(err_400)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_colors_response(json_upstream_response({"bad": True}))
    with pytest.raises(UpstreamStatusError):
        adapter.parse_nameplates_response(err_400)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_nameplates_response(json_upstream_response({"bad": True}))


async def test_ford_vin_detail_mapping_404_not_listed_and_det003_invariants(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    CLOSED_SECTION_ORDER = [
        "Pricing",
        "Performance",
        "Drivetrain & range",
        "Options & packages",
        "Order & production",
        "Logistics",
        "Specs & warranty",
        "Dealer",
    ]

    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    assert mache is not None
    adapter = FordAdapter()

    # Invalid VIN -> build_detail_request returns None
    assert adapter.build_detail_request("NOTAVIN", None) is None
    assert (
        await adapter.detail(
            "NOTAVIN",
            None,
            transport=RecordingTransport(lambda r, t: json_upstream_response({})),
            clock=fixed_clock,
        )
        is None
    )

    # VIN-only detail request (no ref needed!) carries zero searcher ZIP and honest headers
    req = adapter.build_detail_request("3fmtk3r77tma11633", None)
    assert req is not None
    assert req.method == "GET"
    assert req.url == f"{FORD_AGENT_BASE_URL}/vehicles/3FMTK3R77TMA11633"
    assert req.params is None
    assert req.headers == {"Accept": "application/json"}

    # Full detail payload including trailing spaces on color/package, 9-digit ZIP, phone, 0 netPrice & 0 distance
    detail_payload = {
        "vin": "3FMTK3R77TMA11633",
        "nameplate": "mach-e",
        "displayName": "2026 Ford Mustang Mach-E Premium",
        "year": 2026,
        "trim": "Premium",
        "bodyStyle": "suv",
        "powertrain": "ev",
        "drivetrain": "rwd",
        "exteriorColor": "Race Red ",
        "pricing": {
            "msrp": 49975,
            "netPriceAfterIncentives": 0,
            "currency": "USD",
            "disclaimer": FORD_PRICING_DISCLAIMER,
        },
        "availability": {
            "status": "in_stock",
            "asOf": "2026-12-09T01:47:30.846Z",
        },
        "dealer": {
            "name": "Santa Monica Ford",
            "city": "Santa Monica",
            "state": "CA",
            "distanceMiles": 0,
            "address": "1402 Santa Monica Blvd., Santa Monica, CA 904041798",
            "phone": "(310) 555-0188",
            "websiteUrl": "https://www.santamonicaford.net",
        },
        "images": [
            {
                "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-TILE[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN4A7.]/EXT/1/vehicle.png",
                "role": "primary",
                "width": 768,
            },
            {
                "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-FULL[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN4A7.]/EXT/1/vehicle.png",
                "role": "exterior",
                "width": 1920,
            },
            {
                "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-FULL[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN4A7.]/INT/1/vehicle.png",
                "role": "interior",
                "width": 1920,
            },
        ],
        "vdpUrl": "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3R77TMA11633/USA%7C00969%7CF71026%7CF/90404",
        "optionPackages": [
            {"name": "Comfort Package"},
            {"name": "Panoramic Roof Package "},
            {"name": "Sport Appearance Package", "price": 1495},
        ],
    }

    transport = RecordingTransport(lambda _r, _t: json_upstream_response(detail_payload))
    parsed = await adapter.detail("3FMTK3R77TMA11633", None, transport=transport, clock=fixed_clock)
    assert parsed is not None
    assert parsed.not_listed is False
    assert parsed.model_slug == "mustang-mach-e"
    assert parsed.vehicle is not None

    rv = parsed.vehicle
    assert rv.exterior_color == "Race Red"  # trailing space trimmed
    assert rv.interior_color is None
    assert rv.msrp == 49975.0
    assert rv.advertised_price is None  # netPriceAfterIncentives: 0 ignored!
    assert rv.distance_miles is None  # detail distanceMiles: 0 ignored!
    assert rv.dealer is not None
    assert rv.dealer.raw_code == "00969"
    assert rv.dealer.address == "1402 Santa Monica Blvd."
    assert rv.dealer.city == "Santa Monica"
    assert rv.dealer.state == "CA"
    assert rv.dealer.zip == "90404"
    assert rv.dealer.phone == "(310) 555-0188"
    assert rv.dealer.website_url == "https://www.santamonicaford.net"
    assert (
        parsed.links.dealer_vehicle_page
        == "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3R77TMA11633/USA%7C00969%7CF71026%7CF/90404"
    )
    assert (
        parsed.links.window_sticker
        == "https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=3FMTK3R77TMA11633"
    )

    # DetailMedia upgrades primary to 1920px HD-FULL with [768, 1920] variants + interior angle
    assert parsed.media is not None
    assert parsed.media.hotlink_only is True
    assert parsed.media.primary is not None
    assert "HD-FULL" in parsed.media.primary.url
    assert parsed.media.primary.variants is not None
    assert [v.width for v in parsed.media.primary.variants] == [768, 1920]
    assert parsed.media.angles == [
        "https://build.ford.com/dig/Ford/Mache/2026/HD-FULL[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN4A7.]/INT/1/vehicle.png"
    ]

    # DET-003 invariants: closed section order, formatted strings, zero placeholders/NaN/null/interior/MPGe
    section_indices = [CLOSED_SECTION_ORDER.index(it.section) for it in parsed.items if it.section]
    assert section_indices == sorted(section_indices)
    by_label = {(it.section, it.label): it.value for it in parsed.items}
    assert by_label[("Pricing", "MSRP")] == "$49,975"
    assert ("Pricing", "Net Price") not in by_label
    assert by_label[("Drivetrain & range", "Drivetrain")] == "Rear Wheel Drive"
    pkg_vals = [it.value for it in parsed.items if it.section == "Options & packages"]
    assert pkg_vals == [
        "Comfort Package",
        "Panoramic Roof Package",
        "Sport Appearance Package: $1,495",
    ]
    assert by_label[("Order & production", "Exterior Color Code")] == "PN4A7"
    assert by_label[("Order & production", "Exterior Color")] == "Race Red"
    assert by_label[("Logistics", "Inventory Status")] == "In Stock"
    assert by_label[("Dealer", "Name")] == "Santa Monica Ford"
    assert by_label[("Dealer", "Dealer Code")] == "00969"
    assert by_label[("Dealer", "Address")] == "1402 Santa Monica Blvd., Santa Monica, CA 90404-1798"
    assert by_label[("Dealer", "Phone")] == "(310) 555-0188"
    assert by_label[("Dealer", "Website")] == "https://www.santamonicaford.net"

    for it in parsed.items:
        assert it.label.strip()
        assert it.value.strip()
        low = it.value.lower()
        assert "nan" not in low and "undefined" not in low and low != "null" and low != "n/a"
        assert "interior" not in it.label.lower()
        assert "mpge" not in it.label.lower()

    # 404 VEHICLE_NOT_FOUND cassette -> not_listed=True ("no longer in dealer inventory")
    not_found_resp = UpstreamResponse(
        404,
        {"content-type": "application/json"},
        load_cassette_bytes("ford/vin_not_found.json"),
    )
    nf_parsed = adapter.parse_detail("3FMTK3R77TMA00000", not_found_resp, model=mache)
    assert nf_parsed.not_listed is True
    assert nf_parsed.vehicle is None

    # Non-BEV VIN returned by detail (e.g. ICE F-150) -> not_listed=True (CAT-001)
    ice_detail = json_upstream_response(
        {**detail_payload, "nameplate": "f150", "powertrain": "gas"}
    )
    assert adapter.parse_detail("3FMTK3R77TMA11633", ice_detail).not_listed is True

    # Mismatched VIN -> not_listed=True
    mismatch = json_upstream_response({**detail_payload, "vin": "3FMTK3SU0TMA01882"})
    assert adapter.parse_detail("3FMTK3R77TMA11633", mismatch).not_listed is True

    # 500 or 403 challenge HTML on detail -> UpstreamStatusError
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(
            "3FMTK3R77TMA11633",
            UpstreamResponse(500, {"content-type": "application/json"}, b"{}"),
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            "3FMTK3R77TMA11633",
            UpstreamResponse(200, {"content-type": "text/html"}, b"<html>bad</html>"),
        )


def test_ford_year_window_filtering_dedup_and_detail_address_edge_cases(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    ford = catalog.make("ford")
    assert ford is not None
    mache = ford.model("mustang-mach-e")
    assert mache is not None

    cache = FordColorsCache(clock=fixed_clock)
    cache.put("mach-e", {"PN4LH": "Glacier Gray Metallic Tri-coat"})
    adapter = FordAdapter(colors_cache=cache)
    assert adapter.colors_cache is cache

    q = AdapterQuery(model=mache, years=(2026,), zip="90210", radius_mi=50)
    p1 = json_upstream_response(
        {
            "pagination": {"totalResults": 4, "pageSize": 10, "nextCursor": "MTA="},
            "vehicles": [
                # Out-of-window MY2024 -> dropped by normalization pipeline (UPS-008)
                make_ford_search_vehicle(vin="3FMTK3R77TMA11631", year=2024),
                # Supported MY2026 -> kept
                make_ford_search_vehicle(vin="3FMTK3R77TMA11633", year=2026),
                # Unlisted MY2027 >= 2025 -> kept + raises 1 UNLISTED_MODEL_YEAR drift (CAT-003, UPS-007)
                make_ford_search_vehicle(vin="3FMTK3R77TMA11634", year=2027),
            ],
        }
    )
    p2 = json_upstream_response(
        {
            "pagination": {"totalResults": 4, "pageSize": 10, "nextCursor": None},
            "vehicles": [
                # Duplicate VIN across pages -> deduplicated (UPS-003)
                make_ford_search_vehicle(vin="3FMTK3R77TMA11633", year=2026),
            ],
        }
    )
    parsed = adapter.parse([p1, p2], q)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=ford,
        model=mache,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    assert [v.vin for v in resp.vehicles] == ["3FMTK3R77TMA11633", "3FMTK3R77TMA11634"]
    assert [v.model_year for v in resp.vehicles] == [2026, 2027]
    unlisted = [e for e in drift.events if e["driftKind"] == "UNLISTED_MODEL_YEAR"]
    assert len(unlisted) == 1 and unlisted[0]["driftValue"] == "mustang-mach-e:2027"

    # Detail edge cases: 2-part address ("Livonia MI 481501925"), street-only address, missing exteriorColor decoded from cache, string package
    detail_two_part = json_upstream_response(
        {
            "vin": "3FMTK3R77TMA11633",
            "nameplate": "mach-e",
            "year": 2026,
            "trim": "Mustang Mach-E GT",
            "pricing": {"msrp": 54995},
            "availability": {"status": "in_stock"},
            "dealer": {
                "name": "Bill Brown Ford",
                "address": "32222 Plymouth Rd, Livonia MI 481501925",
            },
            "images": [
                {
                    "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-TILE[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~PN4LH.]/EXT/1/vehicle.png",
                    "role": "primary",
                }
            ],
            "optionPackages": ["Mobile Power Cord"],
        }
    )
    det = adapter.parse_detail(
        "3FMTK3R77TMA11633",
        detail_two_part,
        ref={"model_slug": "mustang-mach-e", "dealer_code": "01234", "dealer_zip": "48150"},
    )
    assert det.vehicle is not None
    assert det.vehicle.trim == "GT"
    assert det.vehicle.exterior_color == "Glacier Gray Metallic Tri-coat"
    assert det.vehicle.dealer is not None
    assert det.vehicle.dealer.address == "32222 Plymouth Rd"
    assert det.vehicle.dealer.city == "Livonia"
    assert det.vehicle.dealer.state == "MI"
    assert det.vehicle.dealer.zip == "48150"
    assert any(it.value == "Mobile Power Cord" for it in det.items)
