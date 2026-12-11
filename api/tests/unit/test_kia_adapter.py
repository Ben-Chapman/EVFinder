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

"""Unit tests for KiaAdapter ([MFR-KIA], [UPS-001], [UPS-002], [UPS-003], [UPS-007], [UPS-010], [DET-003], [API-004])."""

from __future__ import annotations

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery, TermsPolicy
from evfinder.adapters.kia import KIA_REFERER_HEADER, KiaAdapter
from evfinder.catalog.models import Catalog, CatalogModel
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.conftest import RecordingTransport, json_upstream_response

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


def test_kia_protocol_capabilities_policy_and_declared_referer_exception() -> None:
    adapter = KiaAdapter()
    assert isinstance(adapter, Adapter)
    assert adapter.id == "kia"
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.accepts_year_list is False
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.provides_advertised_price is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.has_window_sticker is False
    assert adapter.capabilities.supports_vin_only_detail is False
    assert adapter.capabilities.image_hosts == ("https://www.kia.com",)

    assert isinstance(adapter.policy, TermsPolicy)
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.geo_registry_allowed is True
    assert adapter.policy.terms_url == "https://www.kia.com/us/en/terms-of-service"

    # UPS-002: owner-approved server-side Referer exception declared in TermsPolicy with reason
    # and notes; never forges User-Agent or Origin.
    declared = adapter.policy.extra_headers
    assert [(h.name, h.value, h.match) for h in declared] == [
        ("Referer", KIA_REFERER_HEADER, "exact")
    ]
    assert KIA_REFERER_HEADER == "https://www.kia.com/"
    assert "403" in declared[0].reason
    assert adapter.policy.notes is not None and "Referer" in adapter.policy.notes
    assert adapter.policy.extra_header_map() == {"Referer": KIA_REFERER_HEADER}
    assert adapter.policy.max_requests_per_search == 9


def test_kia_build_requests_emits_concurrent_per_year_requests_with_series_codes(
    catalog: Catalog,
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    adapter = KiaAdapter()

    expected_series = {
        "ev3": ("9AE", (2027,)),
        "ev6": ("NAE", (2025, 2026, 2027)),
        "ev9": ("PAE", (2025, 2026, 2027)),
        "niro-ev": ("GAE", (2025, 2026)),
    }
    for slug, (series_code, years) in expected_series.items():
        model = kia.model(slug)
        assert model is not None
        assert catalog.years_in_window(model) == years
        q = AdapterQuery(model=model, years=years, zip="01010", radius_mi=300)
        reqs = adapter.build_requests(q)
        assert len(reqs) == len(years) <= 3
        assert [r.json_body["year"] for r in reqs if r.json_body] == list(years)
        for req in reqs:
            assert req.method == "POST"
            assert req.url == "https://www.kia.com/us/services/en/inventory/initial"
            # The Referer exception is for vinInfo detail only; search works without it.
            assert "Referer" not in req.headers
            assert req.headers == {"Accept": "application/json", "Content-Type": "application/json"}
            assert "User-Agent" not in req.headers
            assert "Origin" not in req.headers
            body = req.json_body
            assert body is not None
            assert body["series"] == series_code
            assert body["zipCode"] == "01010"
            assert body["status"] == ["DS", "IT"]
            # Cap at max_radius=250 (SRCH-003).
            assert body["selectedRange"] == 250
            assert body["currentRange"] == 250
            assert "page" not in body

    unmapped = CatalogModel(
        make_slug="kia",
        slug="unknown",
        display_name="Unknown",
        body_style="SUV",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
    )
    with pytest.raises(ValueError, match="series"):
        adapter.build_requests(
            AdapterQuery(model=unmapped, years=(2026,), zip="90210", radius_mi=25)
        )


def _make_kia_vehicle(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "vin": "5XYC44JA7TG015075",
        "year": "2026",
        "model": "Ev6",
        "trim": "GT-Line RWD",
        "edwTrim": "GTL RWD",
        "status": "DS",
        "msrp": "51090",
        "dealerPrice": "49890",
        "extColor": "Nebular Blue",
        "intColor": "Saturn Black Syntex W/ Off-white Syntex Seat Trim",
        "dealer": {
            "code": "CA320",
            "name": "Van Nuys Kia",
            "distance": "7.053016106923555",
            "url": "http://VANNUYSKIA.COM",
            "vdp_URL": None,
        },
        "exteriorImages": {
            "exteriorProfile": (
                "/us/content/dam/kia/us/en/vehicles/ev6/2026/trims/gt-line-rwd/exterior/357ceb/360/05.png"
            ),
            "exterior360": (
                "/us/content/dam/kia/us/en/vehicles/ev6/2026/trims/gt-line-rwd/exterior/357ceb/360"
            ),
        },
    }
    base.update(overrides)
    return base


def _make_kia_payload(
    vehicles: list[dict[str, object]],
    *,
    year: int = 2026,
    dealers: list[dict[str, object]] | None = None,
    vehicle_count: int | None = None,
    page: int = 1,
    page_size: int = 210,
) -> dict[str, object]:
    default_dealers: list[dict[str, object]] = [
        {
            "code": "CA320",
            "name": "Van Nuys Kia",
            "url": "http://VANNUYSKIA.COM",
            "distance": "7.05",
            "location": {
                "street1": "6115 Van Nuys Blvd",
                "street2": None,
                "city": "Van Nuys",
                "state": "CA",
                "zipCode": "91401",
                "latitude": "34.1818",
                "longitude": "-118.4488",
            },
        }
    ]
    return {
        "vehicleCount": len(vehicles) if vehicle_count is None else vehicle_count,
        "filterSet": {
            "series": "NAE",
            "year": str(year),
            "zipCode": "90210",
            "page": page,
            "pageSize": page_size,
            "sortOrder": "DISTANCE_ASC",
            "criteriaGroups": [
                {
                    "groupName": "Colors",
                    "groupCriteria": [
                        {
                            "name": "Exterior",
                            "elements": [
                                {
                                    "name": "Nebular Blue",
                                    "value": "Nebular Blue",
                                    "baseHex": "3b6ccb",
                                }
                            ],
                        }
                    ],
                }
            ],
            "dealers": default_dealers if dealers is None else dealers,
        },
        "inventoryVehicles": vehicles,
    }


def test_kia_inventory_mapping_legacy_pinned_cases_missing_dealer_and_multiyear_dedupe(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    ev6 = kia.model("ev6")
    assert ev6 is not None
    adapter = KiaAdapter()
    q = AdapterQuery(model=ev6, years=(2025, 2026, 2027), zip="90210", radius_mi=100)

    # Empty forms: {}, empty dealers (nationwide near-matches), plain-text non-JSON 200 -> 0 vehicles.
    assert adapter.parse([], q).vehicles == ()
    assert adapter.parse([json_upstream_response({})], q).vehicles == ()
    assert (
        adapter.parse(
            [json_upstream_response(_make_kia_payload([_make_kia_vehicle()], dealers=[]))], q
        ).vehicles
        == ()
    )
    non_json_plain = UpstreamResponse(
        200,
        {"content-type": "application/json"},
        b"Failed : HTTP error code : 500, Entity: [NullPointerException] null | rootCause: none",
    )
    assert adapter.parse([non_json_plain], q).vehicles == ()

    # HTML / anti-bot challenge 200 MUST raise UpstreamPayloadError (never swallowed as empty!).
    challenge_html = UpstreamResponse(
        200,
        {"content-type": "text/html"},
        b"<!DOCTYPE html><html><head><title>Attention Required! | Cloudflare</title></head></html>",
    )
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.parse([challenge_html], q)
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.next_requests(challenge_html, q, max_pages=50)

    # Multi-year responses: 2025 (1 vehicle + 1 out-of-radius), 2026 (main + missing-dealer + null-images + dup), 2027 (non-JSON empty).
    resp_2025 = json_upstream_response(
        _make_kia_payload(
            [
                _make_kia_vehicle(
                    vin="5XYC44JA7SG010001",
                    year="2025",
                    trim="Wind AWD",
                    edwTrim="WIND AWD",
                    status="IT",
                    extColor=None,
                    intColor=None,
                    exteriorImages=None,
                    dealer={
                        "code": "CA320",
                        "name": "Van Nuys Kia",
                        "distance": "12.4",
                        "url": "http://VANNUYSKIA.COM",
                        "vdp_URL": None,
                    },
                ),
                # Out-of-radius fallback (358.53 mi > 100 mi) -> filtered out server-side!
                _make_kia_vehicle(
                    vin="5XYC44JA7SG010099",
                    year="2025",
                    dealer={"code": "CA320", "distance": "358.529072"},
                ),
            ],
            year=2025,
        )
    )
    resp_2026 = json_upstream_response(
        _make_kia_payload(
            [
                _make_kia_vehicle(),
                # Duplicate VIN across responses -> deduplicated!
                _make_kia_vehicle(),
                # Missing-dealer vehicle (CA999 not in filterSet.dealers) -> kept with null dealer + drift!
                _make_kia_vehicle(
                    vin="5XYC44JA7TG015088",
                    extColor="Glacial White",
                    exteriorImages=None,
                    edwTrim="WAVE",
                    status="ZZ",
                    dealer={"code": "CA999", "name": "Ghost Kia", "distance": "18.888"},
                ),
            ],
            year=2026,
        )
    )
    parsed = adapter.parse([resp_2025, resp_2026, non_json_plain], q)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=kia,
        model=ev6,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    by_vin = {v.vin: v for v in inv.vehicles}
    assert set(by_vin.keys()) == {"5XYC44JA7TG015075", "5XYC44JA7SG010001", "5XYC44JA7TG015088"}
    # Distance-ordered across merged years: 7.05, 12.4, 18.89.
    assert [v.distance_miles for v in inv.vehicles] == [7.05, 12.4, 18.89]

    v_main = by_vin["5XYC44JA7TG015075"]
    assert v_main.model_year == 2026
    # MFR-KIA: full trim name used for trim; edwTrim used for drivetrain derivation.
    assert v_main.trim == "GT-Line RWD"
    assert v_main.drivetrain == "RWD"
    assert v_main.drivetrain_label == "Rear Wheel Drive"
    assert v_main.exterior_color == "Nebular Blue"
    assert v_main.exterior_swatch_hex == "#3b6ccb"
    assert v_main.interior_color == "Saturn Black Syntex W/ Off-White Syntex Seat Trim"
    assert v_main.msrp == 51090.0
    assert v_main.pricing.advertised == 49890.0
    assert v_main.availability.status == "IN_STOCK"
    assert v_main.availability.label == "Available"
    assert v_main.distance_miles == 7.05
    assert v_main.dealer_code == "kia:CA320"
    assert v_main.media.primary is not None
    assert v_main.media.primary.url == (
        "https://www.kia.com/us/content/dam/kia/us/en/vehicles/ev6/2026/trims/gt-line-rwd/exterior/357ceb/360/05.png"
    )
    assert v_main.media.primary.kind == "RENDER"
    assert v_main.media.hotlink_only is True

    dealer = inv.dealers["kia:CA320"]
    assert dealer.name == "Van Nuys Kia"
    assert dealer.city == "Van Nuys"
    assert dealer.state == "CA"
    assert dealer.zip == "91401"
    assert dealer.website_url == "https://vannuyskia.com"
    assert dealer.geo.precision == "EXACT"
    assert dealer.geo.lat == pytest.approx(34.1818)
    assert dealer.geo.lon == pytest.approx(-118.4488)

    v_25 = by_vin["5XYC44JA7SG010001"]
    assert v_25.model_year == 2025
    assert v_25.drivetrain == "AWD"
    assert v_25.availability.status == "IN_TRANSIT"
    assert v_25.availability.label == "Arriving Soon"
    assert v_25.exterior_color is None
    assert v_25.interior_color is None
    assert v_25.media.primary is None

    v_missing = by_vin["5XYC44JA7TG015088"]
    assert v_missing.dealer_code is None
    assert v_missing.exterior_color == "Glacial White"
    assert v_missing.drivetrain == "UNKNOWN"
    assert v_missing.drivetrain_label == "Unknown"
    assert v_missing.availability.status == "UNKNOWN"
    assert v_missing.availability.label == "ZZ"
    drift_kinds = {e["driftKind"] for e in drift.events}
    assert "MISSING_DEALER" in drift_kinds
    assert "UNMAPPED_STATUS_CODE" in drift_kinds


def test_kia_unlisted_model_year_2028_is_flagged_and_retained(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    ev6 = kia.model("ev6")
    assert ev6 is not None
    adapter = KiaAdapter()
    q = AdapterQuery(model=ev6, years=(2025, 2026, 2027), zip="90210", radius_mi=100)
    vin_2028 = "5XYC44JA7TG015075"

    parsed = adapter.parse(
        [
            json_upstream_response(
                _make_kia_payload([_make_kia_vehicle(vin=vin_2028, year="2028")], year=2026)
            )
        ],
        q,
    )
    # The adapter keeps an out-of-window future model year rather than dropping the unit.
    assert [(v.vin, v.model_year) for v in parsed.vehicles] == [(vin_2028, 2028)]

    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=kia,
        model=ev6,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    (vehicle,) = inv.vehicles
    assert (vehicle.vin, vehicle.model_year) == (vin_2028, 2028)
    assert any(e["driftKind"] == "UNLISTED_MODEL_YEAR" for e in drift.events)


def test_kia_pagination_next_requests_only_when_truncated_and_respects_budget(
    catalog: Catalog,
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    ev6 = kia.model("ev6")
    assert ev6 is not None
    adapter = KiaAdapter()
    q_3yr = AdapterQuery(model=ev6, years=(2025, 2026, 2027), zip="90210", radius_mi=250)

    # 1. Live unpaginated behavior: vehicleCount=293 and all 293 items already returned -> 0 follow-ups!
    all_returned = json_upstream_response(
        _make_kia_payload(
            [_make_kia_vehicle(vin=f"5XYC44JA7TG{i:06d}") for i in range(10)],
            vehicle_count=10,
            page_size=4,
        )
    )
    assert adapter.next_requests(all_returned, q_3yr, max_pages=50) == []

    # 2. Truncated page 1 (vehicleCount=10, pageSize=4, len(items)=4) -> emits pages 2 and 3!
    truncated_p1 = json_upstream_response(
        _make_kia_payload(
            [_make_kia_vehicle(vin=f"5XYC44JA7TG{i:06d}") for i in range(4)],
            year=2026,
            vehicle_count=10,
            page=1,
            page_size=4,
        )
    )
    follow_ups = adapter.next_requests(truncated_p1, q_3yr, max_pages=50)
    assert [r.json_body["page"] for r in follow_ups if r.json_body] == [2, 3]
    assert all(r.json_body["year"] == 2026 for r in follow_ups if r.json_body)

    # 3. Budget cap accounts for the 3 initial per-year requests (max_pages=4 -> only 1 extra page allowed).
    capped = adapter.next_requests(truncated_p1, q_3yr, max_pages=4)
    assert [r.json_body["page"] for r in capped if r.json_body] == [2]

    # 4. Search-wide budget (9 requests): 3 initial per-year requests leave 6 follow-up pages.
    huge_p1 = json_upstream_response(
        _make_kia_payload(
            [_make_kia_vehicle(vin=f"5XYC44JA7TG{i:06d}") for i in range(4)],
            year=2026,
            vehicle_count=400,
            page_size=4,
        )
    )
    assert len(adapter.next_requests(huge_p1, q_3yr, max_pages=50)) == 6

    # 5. total_pages counts each year's pages once: page 1 implies 3 pages and fetching pages
    # 1..3 does not double count; an unsupported-year plain-text 200 adds one page.
    pages = [
        json_upstream_response(
            _make_kia_payload(
                [_make_kia_vehicle(vin=f"5XYC44JA7TG{p:06d}")],
                year=2026,
                vehicle_count=10,
                page=p,
                page_size=4,
            )
        )
        for p in (1, 2, 3)
    ]
    assert adapter.parse(pages[:1], q_3yr).total_pages == 3
    assert adapter.parse(pages, q_3yr).total_pages == 3
    plain_text_year = UpstreamResponse(
        200, {"content-type": "application/json"}, b"Failed : HTTP error code : 500"
    )
    assert adapter.parse([plain_text_year, *pages], q_3yr).total_pages == 4


def test_kia_from_settings_uses_adapter_page_size_override_when_upstream_omits_it(
    catalog: Catalog,
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    ev3 = kia.model("ev3")
    assert ev3 is not None
    adapter = KiaAdapter.from_settings(
        Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"kia": 3})
    )
    q = AdapterQuery(model=ev3, years=(2027,), zip="90210", radius_mi=25)
    payload = _make_kia_payload(
        [_make_kia_vehicle(vin=f"5XYC44JA7TG{i:06d}") for i in range(2)],
        year=2027,
        vehicle_count=7,
    )
    filter_set = payload["filterSet"]
    assert isinstance(filter_set, dict)
    del filter_set["pageSize"]
    follow_ups = adapter.next_requests(json_upstream_response(payload), q, max_pages=50)
    assert [r.json_body["page"] for r in follow_ups if r.json_body] == [2, 3]


def _make_kia_vin_payload(
    vehicle_overrides: dict[str, object] | None = None,
    dealer_overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    vehicle: dict[str, object] = {
        "vin": "5XYC3DJC6TG016805",
        "dealerCode": "CA333",
        "year": {"year": "2026"},
        "model": {"model": "EV6"},
        "modelCode": "NAE5445",
        "trim": {
            "name": "Light Long Range AWD",
            "longName": "Light Long Range AWD",
            "desc": "Light Long Range AWD",
        },
        "msrp": "47440",
        "dealerPrice": "46418",
        "exteriorColor": {
            "code": "PML",
            "name": "Panthera Metal",
            "baseHex": "515357",
            "images": {
                "exteriorProfile": (
                    "/us/content/dam/kia/us/en/vehicles/ev6/2026/trims/light-lr-awd/exterior/616161/360/05.png"
                )
            },
        },
        "interiorColor": {
            "code": "WK",
            "name": "Saturn Black Recycled Fabric W/ Syntex Seat Trim",
            "description": (
                "Saturn Black Recycled Fabric W/ Syntex Seat Trim Recycled Fabric w/ Vegan SynTex Seat Trim"
            ),
        },
        "transmission": {"transmission": "Awd Auto"},
        "options": ["Cargo Mat w/Luggage Board", "Carpeted Floor Mats", "Cargo Cover"],
        "bodyDescription": "5dr Sport Utility",
        "engineDisplacement": "239kw Electric Motor",
        "engineCylinders": {"engineCylinders": "Electric Motor"},
        "mileage": "117 City 95 Highway",
        "features": [
            {
                "title": "TOP FEATURES",
                "options": ["84 kWh Lithium Ion Battery", "Single Electric Motor (225hp)"],
            },
            {"title": "SAFETY", "options": ["Dual Front Advanced Airbags"]},
        ],
        "optionPackageCode": "STD",
        "seriesId": "NAE",
        "edwTrim": "LT LR AWD",
        "status": "IT",
    }
    if vehicle_overrides:
        vehicle.update(vehicle_overrides)

    dealer: dict[str, object] = {
        "name": "VAN NUYS KIA",
        "code": "CA333",
        "url": "http://KIASANTAMONICA.COM",
        "distance": "5.5015304825233065",
        "location": {
            "street1": "2440 Santa Monica Blvd.",
            "street2": None,
            "city": "SANTA MONICA",
            "state": "CA",
            "zipCode": "90404",
            "latitude": "34.03193",
            "longitude": "-118.47563",
        },
        "phones": [{"number": "3105550100", "type": "business"}],
    }
    if dealer_overrides:
        dealer.update(dealer_overrides)

    return {"statusCode": "200", "vehicles": [vehicle], "dealers": [dealer]}


async def test_kia_vin_detail_request_parsing_det003_and_error_branches(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    kia = catalog.make("kia")
    assert kia is not None
    ev6 = kia.model("ev6")
    assert ev6 is not None
    adapter = KiaAdapter()

    # Ref without dealer_zip cannot resolve (never leaks searcher ZIP).
    assert adapter.build_detail_request("5XYC3DJC6TG016805", None, model=ev6) is None
    assert (
        adapter.build_detail_request(
            "5XYC3DJC6TG016805", {"model_slug": "ev6", "model_year": 2026}, model=ev6
        )
        is None
    )
    assert (
        await adapter.detail(
            "5XYC3DJC6TG016805",
            None,
            transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
            clock=fixed_clock,
            model=ev6,
        )
        is None
    )

    ref = {"model_slug": "ev6", "model_year": 2026, "dealer_code": "CA333", "dealer_zip": "90404"}
    req = adapter.build_detail_request("5XYC3DJC6TG016805", ref, model=ev6)
    assert req is not None
    assert req.method == "GET"
    assert req.url == "https://www.kia.com/us/services/en/inventory/vinInfo/90404/5XYC3DJC6TG016805"
    assert req.headers == {"Accept": "application/json", "Referer": "https://www.kia.com/"}
    assert "User-Agent" not in req.headers

    transport = RecordingTransport(lambda _r, _t: json_upstream_response(_make_kia_vin_payload()))
    parsed = await adapter.detail(
        "5XYC3DJC6TG016805", ref, transport=transport, clock=fixed_clock, model=ev6
    )
    assert parsed is not None
    assert parsed.not_listed is False
    assert parsed.vehicle is not None
    assert parsed.vehicle.trim == "Light Long Range AWD"
    assert parsed.vehicle.drivetrain == "AWD"
    assert parsed.vehicle.exterior_swatch_hex == "#515357"
    assert parsed.vehicle.availability_status == "IN_TRANSIT"
    assert parsed.vehicle.availability_label == "Arriving Soon"
    assert parsed.vehicle.dealer is not None
    assert parsed.vehicle.dealer.lat == pytest.approx(34.03193)
    assert parsed.media is not None
    assert parsed.media.primary is not None
    assert parsed.media.primary.url.startswith("https://www.kia.com/us/content/dam/kia/")

    # Closed section order invariant & DET-003 cleanliness.
    section_indices = [CLOSED_SECTION_ORDER.index(it.section) for it in parsed.items if it.section]
    assert section_indices == sorted(section_indices)
    for it in parsed.items:
        assert it.label.strip() != ""
        assert it.value.strip() != ""
        low = it.value.lower()
        assert "nan" not in low
        assert "undefined" not in low
        assert "null" not in low

    by_label = {(it.section, it.label): it.value for it in parsed.items}
    assert by_label[("Pricing", "MSRP")] == "$47,440"
    assert by_label[("Pricing", "Dealer Price")] == "$46,418"
    assert by_label[("Performance", "Engine Displacement")] == "239kw Electric Motor"
    assert by_label[("Performance", "Engine Cylinders")] == "Electric Motor"
    assert by_label[("Performance", "Transmission")] == "Awd Auto"
    assert by_label[("Drivetrain & range", "Drivetrain")] == "All Wheel Drive"
    assert by_label[("Drivetrain & range", "Mileage")] == "117 City 95 Highway"
    assert by_label[("Options & packages", "Option Package Code")] == "STD"
    assert (
        by_label[("Options & packages", "Options")]
        == "Cargo Mat w/Luggage Board, Carpeted Floor Mats, Cargo Cover"
    )
    assert (
        by_label[("Options & packages", "Top Features")]
        == "84 kWh Lithium Ion Battery, Single Electric Motor (225hp)"
    )
    assert by_label[("Order & production", "Model Code")] == "NAE5445"
    assert by_label[("Order & production", "Series ID")] == "NAE"
    assert by_label[("Order & production", "Exterior Color Code")] == "PML"
    assert by_label[("Order & production", "Interior Color Code")] == "WK"
    assert by_label[("Order & production", "Body Description")] == "5dr Sport Utility"
    assert by_label[("Logistics", "Inventory Status")] == "Arriving Soon"
    assert by_label[("Dealer", "Dealer Name")] == "Van Nuys Kia"
    assert by_label[("Dealer", "Dealer Code")] == "CA333"
    assert by_label[("Dealer", "Address")] == "2440 Santa Monica Blvd., Santa Monica, CA 90404"
    assert by_label[("Dealer", "Phone")] == "(310) 555-0100"
    assert by_label[("Dealer", "Website")] == "https://kiasantamonica.com"
    assert all("Miles from ZIP" not in it.label for it in parsed.items)

    # Ported kia.test.js drivetrain & status variations on detail.
    rwd_detail = adapter.parse_detail(
        "5XYC3DJC6TG016805",
        json_upstream_response(_make_kia_vin_payload({"edwTrim": "WIND RWD", "status": "DS"})),
        ref=ref,
        model=ev6,
    )
    assert rwd_detail.vehicle is not None
    assert rwd_detail.vehicle.drivetrain == "RWD"
    assert rwd_detail.vehicle.availability_label == "Available"

    unk_dt_detail = adapter.parse_detail(
        "5XYC3DJC6TG016805",
        json_upstream_response(_make_kia_vin_payload({"edwTrim": ""})),
        ref=ref,
        model=ev6,
    )
    assert unk_dt_detail.vehicle is not None
    assert unk_dt_detail.vehicle.drivetrain == "UNKNOWN"
    assert unk_dt_detail.vehicle.drivetrain_label == "Unknown"

    # Not-listed cases: 404, empty vehicles, Failed to locate VIN, mismatched VIN.
    assert (
        adapter.parse_detail(
            "5XYC3DJC6TG016805", UpstreamResponse(404, {}, b""), ref=ref, model=ev6
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "5XYC3DJC6TG016805",
            json_upstream_response({"statusCode": "200", "vehicles": []}),
            ref=ref,
            model=ev6,
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "5XYC3DJC6TG016805",
            json_upstream_response({"status": "Failed to locate VIN", "statusCode": "100"}),
            ref=ref,
            model=ev6,
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "5XYC3DJC6TG016805",
            json_upstream_response(_make_kia_vin_payload({"vin": "5XYC44JA7TG015075"})),
            ref=ref,
            model=ev6,
        ).not_listed
        is True
    )

    # Upstream errors & challenge HTML on detail raise UpstreamStatusError / UpstreamPayloadError.
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(
            "5XYC3DJC6TG016805", UpstreamResponse(500, {}, b"err"), ref=ref, model=ev6
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            "5XYC3DJC6TG016805",
            UpstreamResponse(403, {"content-type": "text/html"}, b"<html>Access Denied</html>"),
            ref=ref,
            model=ev6,
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            "5XYC3DJC6TG016805",
            UpstreamResponse(200, {"content-type": "text/plain"}, b"not-json"),
            ref=ref,
            model=ev6,
        )


def test_kia_edge_branches(catalog: Catalog) -> None:
    with pytest.raises(ValueError):
        KiaAdapter(default_page_size=0)

    kia = catalog.make("kia")
    assert kia is not None
    ev6 = kia.model("ev6")
    assert ev6 is not None
    adapter = KiaAdapter()
    q = AdapterQuery(model=ev6, years=(2026,), zip="90210", radius_mi=100)

    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response(["not-a-dict"])], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"unexpected": True})], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [
                json_upstream_response(
                    {"filterSet": {"dealers": [{"code": "CA1"}]}, "inventoryVehicles": "bad"}
                )
            ],
            q,
        )
    with pytest.raises(UpstreamStatusError):
        adapter.parse([UpstreamResponse(502, {}, b"bad gateway")], q)

    # Malformed page 1 followed by malformed page 2: page 1 ok, page 2 emits MALFORMED_PAGE drift.
    p1 = json_upstream_response(
        _make_kia_payload(
            [
                {"vin": "BAD"},
                {"vin": "5XYC44JA7TG015075", "year": None},
                _make_kia_vehicle(
                    vin="5XYC44JA7TG015076",
                    edwTrim="",
                    drivetrain={"description": "FWD"},
                ),
                _make_kia_vehicle(
                    vin="5XYC44JA7TG015077",
                    edwTrim="",
                    drivetrain="HoverDrive",
                ),
            ]
        )
    )
    p2_bad = UpstreamResponse(500, {}, b"fail")
    parsed = adapter.parse([p1, p2_bad], q)
    by_vin = {v.vin: v for v in parsed.vehicles}
    assert by_vin["5XYC44JA7TG015076"].drivetrain == "FWD"
    assert by_vin["5XYC44JA7TG015077"].drivetrain == "UNKNOWN"
    drift_kinds = {d.kind for d in parsed.drift}
    assert {
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
        "UNMAPPED_DRIVETRAIN",
        "MALFORMED_PAGE",
    } <= drift_kinds
