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

"""Unit tests for GenesisAdapter ([MFR-GEN], [UPS-001], [UPS-002], [UPS-007], [UPS-008], [UPS-010], [DET-003], [DET-004], [API-004])."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery, TermsPolicy
from evfinder.adapters.genesis import GenesisAdapter
from evfinder.adapters.registry import build_default_registry
from evfinder.catalog.models import Catalog, CatalogModel
from evfinder.clock import FixedClock, SystemClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.conftest import RecordingTransport, json_upstream_response, make_test_settings


def test_genesis_protocol_capabilities_policy_and_honest_headers(fixed_clock: FixedClock) -> None:
    adapter = GenesisAdapter(clock=fixed_clock)
    assert isinstance(adapter, Adapter)
    assert adapter.id == "genesis"
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.has_window_sticker is True
    assert adapter.capabilities.accepts_year_list is False
    assert adapter.capabilities.provides_dealer_coordinates is False
    assert adapter.capabilities.supports_vin_only_detail is False
    assert adapter.capabilities.image_hosts == ("https://www.genesis.com",)

    assert isinstance(adapter.policy, TermsPolicy)
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.geo_registry_allowed is True
    assert adapter.policy.terms_url == "https://www.genesis.com/us/en/terms-of-use"


def test_genesis_build_requests_covers_gv60_magma_and_omits_year_and_forged_headers(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    genesis = catalog.make("genesis")
    assert genesis is not None
    adapter = GenesisAdapter(clock=fixed_clock)

    gv60 = genesis.model("gv60")
    assert gv60 is not None
    reqs_gv60 = adapter.build_requests(
        AdapterQuery(model=gv60, years=(2025, 2026, 2027), zip="01010", radius_mi=300)
    )
    assert len(reqs_gv60) == 2
    assert [r.params["model"] for r in reqs_gv60 if r.params] == ["gv60", "gv60-magma"]
    for req in reqs_gv60:
        assert req.params is not None
        assert req.method == "GET"
        assert req.url == "https://www.genesis.com/bin/api/v2/inventory/search"
        assert req.params == {
            "model": req.params["model"],
            "zip": "01010",
            "radius": "250",
            "maxdealers": "100",
        }
        assert "year" not in (req.params or {})
        assert "User-Agent" not in req.headers
        assert "Referer" not in req.headers
        assert "Origin" not in req.headers

    gv70 = genesis.model("electrified-gv70")
    assert gv70 is not None
    reqs_gv70 = adapter.build_requests(
        AdapterQuery(model=gv70, years=(2025, 2026, 2027), zip="90210", radius_mi=50)
    )
    assert len(reqs_gv70) == 1
    assert reqs_gv70[0].params == {
        "model": "electrified-gv70",
        "zip": "90210",
        "radius": "50",
        "maxdealers": "100",
    }

    unmapped = CatalogModel(
        make_slug="genesis",
        slug="unknown",
        display_name="Unknown",
        body_style="SUV",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
    )
    with pytest.raises(ValueError, match="code"):
        adapter.build_requests(
            AdapterQuery(model=unmapped, years=(2026,), zip="90210", radius_mi=25)
        )


def _make_genesis_item(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "VIN": "KMUKCDSC9TU031563",
        "ModelYear": "2026",
        "Model": "Gv60",
        "TrimDesc": "Advanced",
        "SortablePrice": 62145.0,
        "FormattedPrice": "$62,145",
        "ExtColorDesc": "Vik Black",
        "ExtColor": "Black",
        "IntColor": "obsidian black",
        "Drivetrain": "AWD",
        "PlannedDeliveryDate": "2026-06-04T07:00:00",
        "DealerCd": "CA739",
        "DlrName": "GENESIS SANTA MONICA",
        "Address1": "2450 SANTA MONICA BLVD",
        "Address2": "",
        "City": "SANTA MONICA",
        "State": "CA",
        "DlrZipCode": "90404",
        "Distance": 5.61,
    }
    base.update(overrides)
    return base


def test_genesis_inventory_filtering_availability_magma_variant_and_window_sticker(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    genesis = catalog.make("genesis")
    assert genesis is not None
    gv60 = genesis.model("gv60")
    assert gv60 is not None
    adapter = GenesisAdapter(clock=fixed_clock)
    q = AdapterQuery(model=gv60, years=(2025, 2026, 2027), zip="90210", radius_mi=125)

    # Empty forms: [], {}, and "No records found" without vehicles key -> 0 vehicles.
    assert adapter.parse([], q).vehicles == ()
    assert adapter.parse([json_upstream_response({})], q).vehicles == ()
    assert (
        adapter.parse(
            [
                json_upstream_response(
                    {"status": "SUCCESS", "result": {"status": "No records found"}}
                )
            ],
            q,
        ).vehicles
        == ()
    )

    # Cloudflare challenge HTML on 200 or 403 MUST raise UpstreamPayloadError (blocked error).
    cf_html = UpstreamResponse(
        200,
        {"content-type": "text/html"},
        b"<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>",
    )
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.parse([cf_html], q)
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.next_requests(cf_html, q, max_pages=10)

    # Response 1 (model=gv60): past date, future date, null date, MY2024 (dropped),
    # Distance=200 (dropped > 125 mi), MY2028 (kept + UNLISTED_MODEL_YEAR drift).
    r_gv60 = json_upstream_response(
        {
            "status": "SUCCESS",
            "result": {
                "status": "SUCCESS",
                "vehicles": [
                    _make_genesis_item(),  # 2026-06-04 < 2026-12-07 -> In Stock, dist 5.61
                    _make_genesis_item(
                        VIN="KMUKCDSC9TU031564",
                        ModelYear="2027",
                        Drivetrain="RWD",
                        PlannedDeliveryDate="2099-01-01T07:00:00",
                        Distance=9.74,
                    ),
                    _make_genesis_item(
                        VIN="KMUKCDSC9SU031565",
                        ModelYear="2025",
                        PlannedDeliveryDate=None,
                        Distance=15.2,
                    ),
                    _make_genesis_item(
                        VIN="KMUKCDSC9RU031566",
                        ModelYear="2024",  # Below window start -> dropped!
                        Distance=4.0,
                    ),
                    _make_genesis_item(
                        VIN="KMUKCDSC9TU031567",
                        ModelYear="2026",
                        Distance=200.0,  # Beyond 125 mi -> dropped!
                    ),
                    _make_genesis_item(
                        VIN="KMUKCDSC9WU031568",
                        ModelYear="2028",  # Unlisted >= window start -> kept + drift!
                        PlannedDeliveryDate="2026-12-07T08:00:00",  # Today -> In Stock
                        Distance=20.0,
                    ),
                ],
            },
        }
    )
    # Response 2 (model=gv60-magma): GV60 Magma at dist 7.0 + duplicate VIN ignored.
    r_magma = json_upstream_response(
        {
            "status": "SUCCESS",
            "result": {
                "status": "SUCCESS",
                "vehicles": [
                    _make_genesis_item(
                        VIN="KMUKCDSD8VU033753",
                        ModelYear="2027",
                        Model="Gv60 Magma",
                        TrimDesc="Magma",
                        SortablePrice=72405.0,
                        Distance=7.0,
                        PlannedDeliveryDate="2026-12-10T07:00:00",
                    ),
                    _make_genesis_item(),  # duplicate VIN -> deduplicated
                ],
            },
        }
    )

    parsed = adapter.parse([r_gv60, r_magma], q)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=genesis,
        model=gv60,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    # Merged & strictly distance-ordered: 5.61, 7.0, 9.74, 15.2, 20.0.
    assert [v.distance_miles for v in inv.vehicles] == [5.61, 7.0, 9.74, 15.2, 20.0]
    by_vin = {v.vin: v for v in inv.vehicles}
    assert "KMUKCDSC9RU031566" not in by_vin
    assert "KMUKCDSC9TU031567" not in by_vin

    v_past = by_vin["KMUKCDSC9TU031563"]
    assert v_past.model_variant is None
    assert v_past.trim == "Advanced"
    assert v_past.msrp == 62145.0
    assert v_past.exterior_color == "Vik Black"
    assert v_past.exterior_color_family == "BLACK"
    assert v_past.interior_color == "Obsidian Black"
    assert v_past.drivetrain == "AWD"
    assert v_past.availability.status == "IN_STOCK"
    assert v_past.availability.label == "In Stock"
    assert v_past.availability.date == date(2026, 6, 4)
    assert v_past.links.window_sticker == (
        "https://www.genesis.com/us/en/services/windowsticker"
        "?refreshToken=2026-12-07&vehicleType=new&VIN=KMUKCDSC9TU031563&vehicleModel=gv60"
    )
    assert inv.dealers["genesis:CA739"].name == "Genesis Santa Monica"
    assert inv.dealers["genesis:CA739"].address == "2450 Santa Monica Blvd"

    v_magma = by_vin["KMUKCDSD8VU033753"]
    assert v_magma.model_variant == "GV60 Magma"
    assert v_magma.trim == "Magma"
    assert v_magma.availability.status == "IN_TRANSIT"
    assert v_magma.availability.label == "In Transit"
    assert v_magma.links.window_sticker == (
        "https://www.genesis.com/us/en/services/windowsticker"
        "?refreshToken=2026-12-07&vehicleType=new&VIN=KMUKCDSD8VU033753&vehicleModel=gv60-magma"
    )

    v_future = by_vin["KMUKCDSC9TU031564"]
    assert v_future.drivetrain == "RWD"
    assert v_future.availability.status == "IN_TRANSIT"
    assert v_future.availability.label == "In Transit"

    v_null = by_vin["KMUKCDSC9SU031565"]
    assert v_null.availability.status == "IN_STOCK"
    assert v_null.availability.label == "In Stock"
    assert v_null.availability.date is None

    v_2028 = by_vin["KMUKCDSC9WU031568"]
    assert v_2028.model_year == 2028
    assert v_2028.availability.status == "IN_STOCK"
    assert any(e["driftKind"] == "UNLISTED_MODEL_YEAR" for e in drift.events)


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


def _make_genesis_detail_payload(
    vehicle_overrides: dict[str, object] | None = None,
    dealer_overrides: dict[str, object] | None = None,
) -> dict[str, object]:
    vehicle: dict[str, object] = {
        "VIN": "KMUKB4SA8VU034801",
        "MAPPrice": 47795.0,
        "DealerPrice": 49097.0,
        "Model": "Gv60",
        "ModelYear": "2027",
        "ModelGroupCd": "6S60",
        "SAPModelCd": "6S0ARZHZW5AZ",
        "msrp": 46780.0,
        "totalExtColorPrice": 650.0,
        "totalIntColorPrice": 0.0,
        "totalPackagePrice": 0.0,
        "TotalAccessoryPrice": 260.0,
        "Freight": "$1,545",
        "FormattedPrice": "$48,975",
        "DealerVDPUrl": "https://www.genesissantamonica.com/catcher.esl?vehicleId=a3724a06",
        "ModelTitle": "2027 GENESIS GV60 STANDARD RWD",
        "TrimDesc": "STANDARD",
        "ExtColorDesc": "Ceres Blue",
        "ExtColorCd": "Asa",
        "IntColor": "Ash Gray/glacier White",
        "IntColorCd": "G2W",
        "EpaClassDesc": "TBD",
        "Seating": "NA",
        "Drivetrain": "RWD",
        "DrivetrainDesc": "REAR WHEEL DRIVE",
        "Trans": "AUTO",
        "HorsePower": 225,
        "CityMPGRating": 119,
        "EPAEstAvgMPGRating": 110,
        "HighwayMPGRating": 101,
        "EVRange": "294 miles",
        "EVMotor": "168 kW Rear Motor",
        "Mileage": "New",
        "PlannedDeliveryDate": "2026-12-10T08:00:00",
        "inventoryStatus": "IT",
        "Packages": [
            {"PackageCd": "P1", "PackageNm": "NO PACKAGE"},
            {"PackageCd": "P2", "PackageNm": "WINTER PACKAGE", "PackagePrice": 500},
        ],
        "Accessories": [
            {"AccessoryNm": "CARGO TRAY", "AccessoryPrice": 195.0},
            {"AccessoryNm": "FIRST AID KIT", "AccessoryPrice": 65.0},
        ],
        "MainImage": {
            "URL": "/content/dam/genesis/us/com/2027/gv60/standard/exterior/360/base/ceres-blue/inventory-001.png"
        },
        "AllImage": [
            {
                "URL": "/content/dam/genesis/us/com/2027/gv60/standard/exterior/360/base/ceres-blue/inventory-001.png"
            },
            {
                "URL": "/content/dam/genesis/us/com/2027/gv60/standard/exterior/360/base/ceres-blue/inventory-002.png"
            },
        ],
    }
    if vehicle_overrides:
        vehicle.update(vehicle_overrides)

    dealer: dict[str, object] = {
        "DealerCd": "CA739",
        "DlrName": "GENESIS SANTA MONICA",
        "Address1": "2450 SANTA MONICA BLVD",
        "Address2": None,  # MFR-GEN / D14: null Address2 must NOT render literal "Null"!
        "City": "SANTA MONICA",
        "State": "CA",
        "DlrZipCode": "90404",
        "Phone": "3105550100",
        "DealerUrl": "www.genesissantamonica.com",
        "Latitude": 34.032268,
        "Longitude": -118.475128,
    }
    if dealer_overrides:
        dealer.update(dealer_overrides)

    return {"status": "SUCCESS", "data": [{"Vehicle": [vehicle], "dealer": [dealer]}]}


async def test_genesis_vin_detail_parsing_det003_null_address_and_media(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    genesis = catalog.make("genesis")
    assert genesis is not None
    gv60 = genesis.model("gv60")
    assert gv60 is not None
    adapter = GenesisAdapter(clock=fixed_clock)

    assert adapter.build_detail_request("KMUKB4SA8VU034801", None, model=gv60) is None
    assert (
        adapter.build_detail_request(
            "KMUKB4SA8VU034801", {"model_slug": "gv60", "model_year": 2027}, model=gv60
        )
        is None
    )
    assert (
        await adapter.detail(
            "KMUKB4SA8VU034801",
            None,
            transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
            clock=fixed_clock,
            model=gv60,
        )
        is None
    )

    ref = {"model_slug": "gv60", "model_year": 2027, "dealer_code": "CA739", "dealer_zip": "90404"}
    req = adapter.build_detail_request("KMUKB4SA8VU034801", ref, model=gv60)
    assert req is not None
    assert req.method == "GET"
    assert req.url == "https://www.genesis.com/bin/api/v1/vehicledetails.json"
    assert req.params == {"zip": "90404", "vin": "KMUKB4SA8VU034801"}
    assert "Referer" not in req.headers
    assert "User-Agent" not in req.headers

    transport = RecordingTransport(
        lambda _r, _t: json_upstream_response(_make_genesis_detail_payload())
    )
    parsed = await adapter.detail(
        "KMUKB4SA8VU034801", ref, transport=transport, clock=fixed_clock, model=gv60
    )
    assert parsed is not None
    assert parsed.not_listed is False
    assert parsed.vehicle is not None
    assert parsed.vehicle.trim == "Standard"
    assert parsed.vehicle.msrp == 46780.0
    assert parsed.vehicle.advertised_price == 49097.0
    assert parsed.vehicle.availability_status == "IN_TRANSIT"
    assert parsed.vehicle.availability_label == "In Transit"
    assert parsed.vehicle.dealer is not None
    assert parsed.vehicle.dealer.lat == pytest.approx(34.032268)
    assert parsed.links.dealer_vehicle_page == (
        "https://www.genesissantamonica.com/catcher.esl?vehicleId=a3724a06"
    )
    assert parsed.links.window_sticker == (
        "https://www.genesis.com/us/en/services/windowsticker"
        "?refreshToken=2026-12-07&vehicleType=new&VIN=KMUKB4SA8VU034801&vehicleModel=gv60"
    )
    assert parsed.media is not None
    assert parsed.media.primary is not None
    assert parsed.media.primary.url.startswith("https://www.genesis.com/content/dam/genesis/")
    assert parsed.media.angles is not None and len(parsed.media.angles) == 2

    # Closed section order & DET-003 cleanliness (specifically no "Null" in address!).
    section_indices = [CLOSED_SECTION_ORDER.index(it.section) for it in parsed.items if it.section]
    assert section_indices == sorted(section_indices)
    for it in parsed.items:
        assert it.label.strip() != ""
        assert it.value.strip() != ""
        low = it.value.lower()
        assert "nan" not in low
        assert "undefined" not in low
        assert "null" not in low

    by_pair = [(it.section, it.label, it.value) for it in parsed.items]
    assert ("Pricing", "MSRP", "$46,780") in by_pair
    assert ("Pricing", "Total Price", "$48,975") in by_pair
    assert ("Pricing", "Freight", "$1,545") in by_pair
    assert ("Pricing", "Exterior Color Price", "$650") in by_pair
    assert ("Pricing", "Accessory Price", "$260") in by_pair
    assert ("Pricing", "Market Adjustment Price", "$47,795") in by_pair
    assert ("Pricing", "Dealer Price", "$49,097") in by_pair
    assert ("Performance", "Horsepower", "225 hp") in by_pair
    assert ("Performance", "EV Motor(s)", "168 kW Rear Motor") in by_pair
    assert ("Performance", "Transmission", "Auto") in by_pair
    assert ("Drivetrain & range", "Drivetrain", "Rear Wheel Drive") in by_pair
    assert ("Drivetrain & range", "EV Range", "294 miles") in by_pair
    assert ("Drivetrain & range", "EPA Est. Combined", "110 MPGe") in by_pair
    assert ("Options & packages", "Package", "Winter Package: $500") in by_pair
    assert ("Options & packages", "Accessory", "Cargo Tray: $195") in by_pair
    assert ("Options & packages", "Accessory", "First Aid Kit: $65") in by_pair
    assert ("Order & production", "Model Code", "6S0ARZHZW5AZ") in by_pair
    assert ("Order & production", "Exterior Color Code", "ASA") in by_pair
    assert ("Order & production", "Interior Color Code", "G2W") in by_pair
    assert ("Logistics", "Inventory Status", "In Transit") in by_pair
    assert ("Logistics", "Planned Delivery Date", "Dec 10 2026") in by_pair
    assert ("Dealer", "Dealer Name", "Genesis Santa Monica") in by_pair
    assert ("Dealer", "Dealer Code", "CA739") in by_pair
    assert ("Dealer", "Address", "2450 Santa Monica Blvd, Santa Monica, CA 90404") in by_pair
    assert ("Dealer", "Phone", "(310) 555-0100") in by_pair
    assert ("Dealer", "Website", "https://www.genesissantamonica.com") in by_pair
    # Zero-value prices and "NA"/"NO PACKAGE" placeholders omitted.
    labels = {it.label for it in parsed.items}
    assert "Interior Color Price" not in labels
    assert "Package Price" not in labels
    assert "Seating" not in labels

    # Not-listed cases: 404, empty data, empty Vehicle, mismatched VIN.
    assert (
        adapter.parse_detail(
            "KMUKB4SA8VU034801", UpstreamResponse(404, {}, b""), ref=ref, model=gv60
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "KMUKB4SA8VU034801",
            json_upstream_response({"status": "SUCCESS", "data": []}),
            ref=ref,
            model=gv60,
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "KMUKB4SA8VU034801",
            json_upstream_response({"status": "SUCCESS", "data": [{"Vehicle": []}]}),
            ref=ref,
            model=gv60,
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            "KMUKB4SA8VU034801",
            json_upstream_response(_make_genesis_detail_payload({"VIN": "KMUKCDSC9TU031563"})),
            ref=ref,
            model=gv60,
        ).not_listed
        is True
    )

    # Error & challenge HTML cases.
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(
            "KMUKB4SA8VU034801", UpstreamResponse(500, {}, b"err"), ref=ref, model=gv60
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            "KMUKB4SA8VU034801",
            UpstreamResponse(
                403, {"content-type": "text/html"}, b"<html>Attention Required!</html>"
            ),
            ref=ref,
            model=gv60,
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            "KMUKB4SA8VU034801",
            json_upstream_response({"status": "ERROR"}),
            ref=ref,
            model=gv60,
        )


def test_genesis_edge_branches(catalog: Catalog, fixed_clock: FixedClock) -> None:
    with pytest.raises(ValueError):
        GenesisAdapter(max_dealers=0)

    genesis = catalog.make("genesis")
    assert genesis is not None
    gv60 = genesis.model("gv60")
    assert gv60 is not None
    adapter = GenesisAdapter(clock=fixed_clock)
    q = AdapterQuery(model=gv60, years=(2025, 2026, 2027), zip="90210", radius_mi=100)

    assert (
        adapter.next_requests(
            json_upstream_response({"status": "SUCCESS", "result": {}}), q, max_pages=5
        )
        == []
    )
    with pytest.raises(UpstreamStatusError):
        adapter.next_requests(UpstreamResponse(503, {}, b"down"), q, max_pages=5)
    with pytest.raises(UpstreamPayloadError):
        adapter.next_requests(json_upstream_response({"unexpected": True}), q, max_pages=5)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response(["bad"])], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"unexpected": True})], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"result": {"vehicles": "bad"}})], q)
    with pytest.raises(UpstreamStatusError):
        adapter.parse([UpstreamResponse(500, {}, b"err")], q)

    p1 = json_upstream_response(
        {
            "status": "SUCCESS",
            "result": {
                "vehicles": [
                    "not-dict",
                    {"VIN": "SHORT"},
                    {"VIN": "KMUKB4SA8VU034801", "ModelYear": None},
                    _make_genesis_item(
                        VIN="KMUKB4SA8VU034802",
                        Drivetrain="HoverDrive",
                        DrivetrainDesc=None,
                        SortablePrice=None,
                        FormattedPrice="$55,000",
                    ),
                ]
            },
        }
    )
    p2_bad = UpstreamResponse(500, {}, b"err")
    parsed = adapter.parse([p1, p2_bad], q)
    assert len(parsed.vehicles) == 1
    assert parsed.vehicles[0].msrp == 55000.0
    assert parsed.vehicles[0].drivetrain == "UNKNOWN"
    drift_kinds = {d.kind for d in parsed.drift}
    assert {
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
        "UNMAPPED_DRIVETRAIN",
        "MALFORMED_PAGE",
    } <= drift_kinds


def test_genesis_nonfirst_challenge_html_raises_instead_of_drift(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    genesis = catalog.make("genesis")
    assert genesis is not None
    gv60 = genesis.model("gv60")
    assert gv60 is not None
    adapter = GenesisAdapter(clock=fixed_clock)
    q = AdapterQuery(model=gv60, years=(2025, 2026, 2027), zip="90210", radius_mi=125)

    good = json_upstream_response(
        {"status": "SUCCESS", "result": {"vehicles": [_make_genesis_item()]}}
    )
    challenge = UpstreamResponse(
        200,
        {"content-type": "text/html"},
        b"<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>",
    )
    plain_html = UpstreamResponse(
        200, {"content-type": "text/html"}, b"<!doctype html><html><body>oops</body></html>"
    )
    # A later page that is a challenge or HTML page MUST raise, never degrade to MALFORMED_PAGE.
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.parse([good, challenge], q)
    with pytest.raises(UpstreamPayloadError, match="challenge|HTML"):
        adapter.parse([good, plain_html], q)
    # A later page that is merely non-JSON (not HTML/challenge) still degrades to drift.
    malformed_json = UpstreamResponse(200, {"content-type": "application/json"}, b"{not json")
    parsed = adapter.parse([good, malformed_json], q)
    assert len(parsed.vehicles) == 1
    assert {d.kind for d in parsed.drift} == {"MALFORMED_PAGE"}


def test_default_registry_injects_clock_into_genesis_adapter(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    cfg = make_test_settings()
    registry = build_default_registry(cfg, clock=fixed_clock)
    adapter = registry.get("genesis")
    assert isinstance(adapter, GenesisAdapter)
    assert adapter._clock is fixed_clock

    genesis = catalog.make("genesis")
    assert genesis is not None
    gv60 = genesis.model("gv60")
    assert gv60 is not None
    q = AdapterQuery(model=gv60, years=(2026,), zip="90210", radius_mi=125)
    payload = json_upstream_response(
        {
            "status": "SUCCESS",
            "result": {
                "vehicles": [
                    _make_genesis_item(PlannedDeliveryDate="2099-01-01T07:00:00"),
                ]
            },
        }
    )

    # fixed_clock is 2026-12-07: future planned date -> In Transit, sticker refreshed that day.
    first = adapter.parse([payload], q).vehicles[0]
    assert first.availability_status == "IN_TRANSIT"
    assert "refreshToken=2026-12-07" in (first.links.window_sticker or "")

    # Advancing the injected clock flips availability and the sticker token deterministically.
    fixed_clock.set(datetime(2099, 6, 1, 12, 0, 0, tzinfo=UTC))
    second = adapter.parse([payload], q).vehicles[0]
    assert second.availability_status == "IN_STOCK"
    assert "refreshToken=2099-06-01" in (second.links.window_sticker or "")

    # Without an injected clock the adapter keeps the unchanged SystemClock default.
    default_genesis = build_default_registry(cfg).get("genesis")
    assert isinstance(default_genesis, GenesisAdapter)
    assert isinstance(default_genesis._clock, SystemClock)
