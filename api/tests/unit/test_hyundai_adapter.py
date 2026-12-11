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

"""Unit tests for HyundaiAdapter and detailRef codec ([MFR-HYU], [DET-003], [UPS-001], [UPS-007], [API-004], [URL-008])."""

from __future__ import annotations

import base64
import json
from datetime import date

import pytest

from evfinder.adapters.base import AdapterQuery
from evfinder.adapters.detail_ref import decode_detail_ref, encode_detail_ref
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.upstream.types import UpstreamPayloadError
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


def _make_bsi_item(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "vin": "7YAKN4DA0TY064624",
        "modelYear": 2026,
        "model": "IONIQ 5",
        "trim": "SEL",
        "msrp": 42145.0,
        "dealerInternetPrice": 40995.0,
        "exteriorColor": "ATLAS WHITE",
        "exteriorGenericColor": "white",
        "exteriorColorCode": "SAW",
        "interiorColor": "BLACK",
        "interiorColorCode": "NNB",
        "drivetrain": "REAR WHEEL DRIVE",
        "drivetrainName": "RWD",
        "plannedDeliveryDate": "2026-06-01 07:00:00",
        "inventoryStatusCode": "DS",
        "dealerName": "Ontario Hyundai",
        "dealerAddress": "1307 Kettering Drive",
        "dealerCode": "CA121",
        "dealerVDPURL": "https://www.ontariohyundai.com/inventory/new-2026-hyundai-ioniq-5/",
        "distanceFromOrigin": "4.2",
        "exteriorImage": "//s7d1.scene7.com/is/image/hyundai/ioniq5-hero",
        "bsiExteriorImage": "//s7d1.scene7.com/is/image/hyundai/ioniq5-profile",
        "bsiSwatchImages": {"exterior": ["#F2F2EF"]},
    }
    base.update(overrides)
    return base


def test_hyundai_page_size_guard_and_request_builder(catalog: Catalog) -> None:
    with pytest.raises(ValueError):
        HyundaiAdapter(page_size=25)
    with pytest.raises(ValueError):
        HyundaiAdapter(page_size=0)

    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None

    adapter = HyundaiAdapter(page_size=24)
    q = AdapterQuery(model=model, years=(2025, 2026, 2027), zip="90210", radius_mi=10)
    reqs = adapter.build_requests(q)
    assert len(reqs) == 1
    body = reqs[0].json_body
    assert body is not None
    assert body["zipCode"] == "90210"
    # Hyundai BSI rejects < 25 mi; adapter clamps defensively.
    assert body["distance"] == 25
    assert body["page"] == 1
    assert body["pageSize"] == 24
    assert body["modelYear"] == [2025, 2026, 2027]
    assert body["modelName"] == [{"code": "5004", "trims": []}]
    assert body["sort"] == {"attributeName": "distance", "order": "asc"}
    assert adapter.capabilities.distance_ordered is True

    # Follow-up pagination capped by max_pages.
    first = json_upstream_response({"data": {"totalPages": 10, "total": 240, "items": []}})
    next_reqs = adapter.next_requests(first, q, max_pages=4)
    assert [r.json_body["page"] for r in next_reqs if r.json_body] == [2, 3, 4]


def test_hyundai_inventory_pinned_behaviors_and_multi_year_and_drift(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    adapter = HyundaiAdapter()
    q = AdapterQuery(model=model, years=(2025, 2026, 2027), zip="90210", radius_mi=25)

    items = [
        _make_bsi_item(
            vin="7YAKN4DA0TY064624",
            modelYear=2025,
            inventoryStatusCode="DS",
            plannedDeliveryDate=None,
        ),
        _make_bsi_item(
            vin="7YAKN4DA0TY064625",
            modelYear=2026,
            inventoryStatusCode="TN",
            plannedDeliveryDate="2026-06-30 07:00:00",
            drivetrain="ALL WHEEL DRIVE",
            drivetrainName="AWD",
        ),
        _make_bsi_item(
            vin="7YAKN4DA0TY064626",
            modelYear=2027,
            inventoryStatusCode="VA",
            plannedDeliveryDate=None,
        ),
        _make_bsi_item(
            vin="7YAKN4DA0TY064627",
            modelYear=2026,
            inventoryStatusCode="AA",
            plannedDeliveryDate=None,
        ),
        _make_bsi_item(
            vin="7YAKN4DA0TY064628",
            modelYear=2026,
            inventoryStatusCode="PA",
            plannedDeliveryDate=None,
        ),
        # 5 vehicles with unmapped status ZZ -> must yield UNKNOWN, label="ZZ", and 1 drift event.
        *[
            _make_bsi_item(
                vin=f"7YAKN4DA0TY06463{i}",
                modelYear=2026,
                inventoryStatusCode="ZZ",
                plannedDeliveryDate=None,
            )
            for i in range(5)
        ],
    ]
    parsed = adapter.parse(
        [json_upstream_response({"data": {"total": len(items), "totalPages": 1, "items": items}})],
        q,
    )
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    by_vin = {v.vin: v for v in resp.vehicles}
    assert {v.model_year for v in resp.vehicles} == {2025, 2026, 2027}

    v0 = by_vin["7YAKN4DA0TY064624"]
    assert v0.trim == "SEL"
    assert v0.exterior_color == "Atlas White"
    assert v0.exterior_color_family == "WHITE"
    assert v0.exterior_swatch_hex == "#f2f2ef"
    assert v0.interior_color == "Black"
    assert v0.drivetrain == "RWD"
    assert v0.drivetrain_label == "Rear Wheel Drive"
    assert v0.msrp == 42145.0
    assert v0.pricing.advertised == 40995.0
    assert v0.availability.status == "IN_STOCK"
    assert v0.availability.label == "Available Now"
    assert v0.availability.date is None
    assert v0.media.primary is not None
    assert v0.media.primary.url == (
        "https://s7d1.scene7.com/is/image/hyundai/ioniq5-hero?wid=960&fmt=webp-alpha&qlt=85"
    )
    assert v0.media.primary.profile_url == (
        "https://s7d1.scene7.com/is/image/hyundai/ioniq5-profile?wid=960&fmt=webp-alpha&qlt=85"
    )
    assert v0.media.primary.kind == "RENDER"
    assert v0.media.hotlink_only is True
    assert (
        v0.links.dealer_vehicle_page
        == "https://www.ontariohyundai.com/inventory/new-2026-hyundai-ioniq-5/"
    )

    v_tn = by_vin["7YAKN4DA0TY064625"]
    assert v_tn.drivetrain == "AWD"
    assert v_tn.drivetrain_label == "All Wheel Drive"
    assert v_tn.availability.status == "IN_TRANSIT"
    assert v_tn.availability.label == "Ready for Shipment"
    assert v_tn.availability.date == date(2026, 6, 30)

    assert by_vin["7YAKN4DA0TY064626"].availability.label == "In Transit"
    assert by_vin["7YAKN4DA0TY064627"].availability.label == "At Sea"
    assert by_vin["7YAKN4DA0TY064628"].availability.label == "Port Arrival"

    v_zz = by_vin["7YAKN4DA0TY064630"]
    assert v_zz.availability.status == "UNKNOWN"
    assert v_zz.availability.label == "ZZ"
    assert len([e for e in drift.events if e["driftKind"] == "UNMAPPED_STATUS_CODE"]) == 1


def test_hyundai_vin_detail_parsing_and_det003_invariants(catalog: Catalog) -> None:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    adapter = HyundaiAdapter()

    # Legacy pinned VIN detail shape (accessories=None -> falls back to WebDCSAccessories).
    payload = {
        "status": "SUCCESS",
        "data": [
            {
                "vehicle": [
                    {
                        "vin": "7YAKN4DA0TY064624",
                        "MAPPrice": 0.0,
                        "DI": {"DealerVDPURL": "https://dealer.example.com/vdp/1"},
                        "modelNm": "Ioniq 5",
                        "modelYear": 2026,
                        "modelGroupCd": "5004",
                        "modelCd": "51442REZ",
                        "freight": 1600.0,
                        "msrp": 40545.0,
                        "DealerPrice": 39995.0,
                        "dealerCd": "CA121",
                        "trimDesc": "SEL",
                        "extColorDesc": "Atlas White",
                        "intColorDesc": "Black",
                        "drivetrain": "RWD",
                        "drivetrainDesc": "REAR WHEEL DRIVE",
                        "transmissionDesc": "AUTO",
                        "horsepower": 225,
                        "cityMpg": 129,
                        "highwayMpg": 100,
                        "epaEstAvgMpg": 114,
                        "epaClassDesc": "TBD",
                        "accessories": None,
                        "colors": [
                            {"SAPExteriorColorCode": "SAW", "ExtColorLongDesc": "Atlas White"}
                        ],
                        "inventoryStatus": "TN",
                        "plannedDeliveryDate": "2026-06-01T07:00:00",
                        "DDCSpecialProgam": [{"DDCincentiveID": 242948}],
                        "WebDCSAccessories": [
                            {"Part": "Carpet Floor Mats", "PartPrice": 173.0},
                            {"Part": "Cargo Net", "PartPrice": 68.0},
                        ],
                        "GERPModelCd": "I54ARZHZW5AZ",
                    }
                ],
                "dealer": [
                    {
                        "dealerCd": "CA121",
                        "dealerNm": "ONTARIO HYUNDAI",
                        "address1": "1307 KETTERING DRIVE",
                        "city": "ONTARIO",
                        "state": "CA",
                        "zipCd": "91761",
                        "phone": "9095550100",
                        "dealerUrl": "www.ontariohyundai.com",
                        "latitude": 34.0633,
                        "longitude": -117.6509,
                    }
                ],
            }
        ],
    }
    parsed = adapter.parse_detail(
        "7YAKN4DA0TY064624",
        json_upstream_response(payload),
        ref={"model_slug": "ioniq-5", "model_year": 2026},
        model=model,
    )
    assert parsed.not_listed is False
    assert parsed.vehicle is not None
    assert parsed.links.dealer_vehicle_page == "https://dealer.example.com/vdp/1"

    # Closed section order invariant (DET-003).
    section_indices = [CLOSED_SECTION_ORDER.index(it.section) for it in parsed.items if it.section]
    assert section_indices == sorted(section_indices)

    # Generic DET-003 cleanliness validator: no empty labels, NaN, undefined, or null substrings.
    for it in parsed.items:
        assert it.label.strip() != ""
        assert it.value.strip() != ""
        low = it.value.lower()
        assert "nan" not in low
        assert "undefined" not in low
        assert "null" not in low

    by_label = [(it.section, it.label, it.value) for it in parsed.items]
    assert ("Pricing", "MSRP", "$40,545") in by_label
    assert ("Pricing", "Freight Charge", "$1,600") in by_label
    assert ("Pricing", "Dealer Price", "$39,995") in by_label
    assert ("Performance", "Horsepower", "225 hp") in by_label
    assert ("Drivetrain & range", "EPA Est. Combined", "114 MPGe") in by_label
    assert ("Options & packages", "Accessory", "Carpet Floor Mats: $173") in by_label
    assert ("Options & packages", "Accessory", "Cargo Net: $68") in by_label
    assert ("Logistics", "Inventory Status", "Ready for Shipment") in by_label
    assert ("Logistics", "Planned Delivery Date", "Jun 01 2026") in by_label
    assert ("Dealer", "Phone", "(909) 555-0100") in by_label
    # Zero MAPPrice and "TBD" placeholders omitted; no raw DI/WebDCSAccessories/colors keys.
    labels = {it.label for it in parsed.items}
    assert "EPA Class" not in labels
    assert "Market Adjustment Price" not in labels
    assert "DI" not in labels
    assert "WebDCSAccessories" not in labels

    # Empty data -> not_listed=True
    empty = adapter.parse_detail(
        "7YAKN4DA0TY064624",
        json_upstream_response({"status": "SUCCESS", "data": []}),
        ref={"model_slug": "ioniq-5", "model_year": 2026},
        model=model,
    )
    assert empty.not_listed is True


def test_detail_ref_is_deterministic_and_rejects_invalid_inputs(catalog: Catalog) -> None:
    hyundai = catalog.make("hyundai")
    kia = catalog.make("kia")
    audi = catalog.make("audi")
    ford = catalog.make("ford")
    vw = catalog.make("volkswagen")
    chevrolet = catalog.make("chevrolet")
    assert (
        hyundai is not None
        and kia is not None
        and audi is not None
        and ford is not None
        and vw is not None
        and chevrolet is not None
    )

    # Deterministic equality & canonical compact `~`-delimited encoding.
    ref_a = encode_detail_ref(model_slug="ioniq-5", model_year=2026, dealer_code="CA393")
    ref_b = encode_detail_ref(model_slug="ioniq-5", model_year=2026, dealer_code="CA393")
    assert ref_a == ref_b == "ioniq-5~2026~CA393"
    assert len(ref_a) < 80

    # Roundtrip across all positional combinations (including empty middle segments & dot slugs).
    roundtrip_cases = [
        (
            encode_detail_ref(model_slug="q6-etron", model_year=2027, dealer_code="USA08B14"),
            "q6-etron~2027~USA08B14",
            audi,
            {"model_slug": "q6-etron", "model_year": 2027, "dealer_code": "USA08B14"},
        ),
        (
            encode_detail_ref(model_slug="ioniq-5", model_year=2027),
            "ioniq-5~2027",
            hyundai,
            {"model_slug": "ioniq-5", "model_year": 2027},
        ),
        (
            encode_detail_ref(
                model_slug="mustang-mach-e",
                model_year=2026,
                dealer_code="01234",
                dealer_zip="90210",
            ),
            "mustang-mach-e~2026~01234~90210",
            ford,
            {
                "model_slug": "mustang-mach-e",
                "model_year": 2026,
                "dealer_code": "01234",
                "dealer_zip": "90210",
            },
        ),
        (
            encode_detail_ref(model_slug="ev6", dealer_code="CA123"),
            "ev6~~CA123",
            kia,
            {"model_slug": "ev6", "dealer_code": "CA123"},
        ),
        (
            encode_detail_ref(model_slug="ev6", model_year=2026, dealer_zip="90210"),
            "ev6~2026~~90210",
            kia,
            {"model_slug": "ev6", "model_year": 2026, "dealer_zip": "90210"},
        ),
        (
            encode_detail_ref(model_slug="ev6", dealer_zip="90210"),
            "ev6~~~90210",
            kia,
            {"model_slug": "ev6", "dealer_zip": "90210"},
        ),
        (
            encode_detail_ref(model_slug="ioniq-5"),
            "ioniq-5",
            hyundai,
            {"model_slug": "ioniq-5"},
        ),
        (
            encode_detail_ref(
                model_slug="id.4",
                model_year=2026,
                dealer_code="USA22507VW260498",
                dealer_zip="91343",
            ),
            "id.4~2026~USA22507VW260498~91343",
            vw,
            {
                "model_slug": "id.4",
                "model_year": 2026,
                "dealer_code": "USA22507VW260498",
                "dealer_zip": "91343",
            },
        ),
        (
            encode_detail_ref(model_slug="ioniq-5", model_year=2020, dealer_code="A" * 32),
            f"ioniq-5~2020~{'A' * 32}",
            hyundai,
            {"model_slug": "ioniq-5", "model_year": 2020, "dealer_code": "A" * 32},
        ),
        (
            encode_detail_ref(model_slug="ioniq-5", model_year=2100),
            "ioniq-5~2100",
            hyundai,
            {"model_slug": "ioniq-5", "model_year": 2100},
        ),
    ]
    for encoded, expected_ref, make, expected_decoded in roundtrip_cases:
        assert encoded == expected_ref
        assert decode_detail_ref(encoded, make=make) == expected_decoded

    # Invalid optional fields passed to encode_detail_ref are dropped and trailing empties trimmed.
    assert (
        encode_detail_ref(
            model_slug="ioniq-5",
            model_year=1900,
            dealer_code="bad/code!",
            dealer_zip="00000",
        )
        == "ioniq-5"
    )
    assert (
        encode_detail_ref(
            model_slug="ev6",
            model_year=2026,
            dealer_code="bad/code!",
            dealer_zip="90210",
        )
        == "ev6~2026~~90210"
    )

    # Legacy base64url-JSON refs (valid-looking or forged) are strictly rejected (no fallback).
    legacy_valid = (
        base64.urlsafe_b64encode(json.dumps({"m": "ioniq-5", "y": 2026, "dc": "CA393"}).encode())
        .decode()
        .rstrip("=")
    )
    legacy_forged = (
        base64.urlsafe_b64encode(json.dumps({"m": "ioniq-5", "y": 2026, "zip": "90210"}).encode())
        .decode()
        .rstrip("=")
    )
    assert legacy_valid.startswith("eyJ")
    assert decode_detail_ref(legacy_valid, make=hyundai) is None
    assert decode_detail_ref(legacy_forged, make=hyundai) is None

    # Wrong make, unknown model, retired model.
    assert decode_detail_ref("ioniq-5~2026~CA393", make=kia) is None
    assert decode_detail_ref("nonexistent-ev~2026", make=hyundai) is None
    assert decode_detail_ref("bolt-ev~2026", make=chevrolet) is None
    assert decode_detail_ref("f-150-lightning~2026", make=ford) is None

    # Structural, length, character, and field validation failures all return None.
    invalid_hyundai_refs: list[str | None] = [
        None,
        "",
        "~",
        "~2026",
        "~~CA393",
        "ioniq-5~",  # trailing ~
        "ioniq-5~2026~",  # trailing ~
        "ioniq-5~2026~CA393~",  # trailing ~
        "ioniq-5~~~",  # trailing ~
        "ioniq-5~2026~CA393~90210~extra",  # > 4 parts
        "ioniq-5~2026~CA393~90210~",  # > 4 parts + trailing ~
        "ioniq-5~" + "A" * 125,  # > 128 chars
        "ioniq-5~2026~CA/393",  # invalid char '/'
        "ioniq-5~2026~CA 393",  # invalid char ' '
        "ioniq-5~2026!",  # invalid char '!'
        "ioniq-5~2026\n",  # trailing newline
        "ioniq-5~2026%7ECA393",  # percent-encoded char '%'
        "ioniq-5~1900",  # year below min
        "ioniq-5~2019",  # year below min boundary
        "ioniq-5~2101",  # year above max boundary
        "ioniq-5~26",  # non-4-digit year
        "ioniq-5~02026",  # 5-digit year
        "ioniq-5~abcd",  # non-numeric year
        "ioniq-5~2026~" + "A" * 33,  # dealer_code > 32 chars
        "ioniq-5~2026~CA393~00000",  # invalid zip (below 00501)
        "ioniq-5~2026~CA393~99951",  # invalid zip (above 99950)
        "ioniq-5~2026~CA393~9021",  # 4-digit zip
        "ioniq-5~2026~CA393~abcde",  # non-numeric zip
    ]
    for bad_ref in invalid_hyundai_refs:
        assert decode_detail_ref(bad_ref, make=hyundai) is None, f"expected None for {bad_ref!r}"


async def test_hyundai_adapter_edge_branches_for_inventory_and_detail(
    catalog: Catalog, fixed_clock
) -> None:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    adapter = HyundaiAdapter()
    q = AdapterQuery(model=model, years=(2026,), zip="90210", radius_mi=25, geo=None)

    # Empty responses list -> empty ParsedInventory.
    empty_parsed = adapter.parse([], q)
    assert empty_parsed.vehicles == ()
    assert empty_parsed.total_reported == 0

    # Malformed page 1 raises UpstreamPayloadError; malformed page 2 is skipped safely.
    with pytest.raises(UpstreamPayloadError):
        adapter.next_requests(json_upstream_response(["not-dict"]), q, max_pages=5)
    with pytest.raises(UpstreamPayloadError):
        adapter.next_requests(json_upstream_response({"data": "bad"}), q, max_pages=5)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"data": "bad"})], q)

    # Exercise image URL normalization, list/string swatches, malformed vehicle entries,
    # alternate price fields, and non-list/malformed page 2.
    page1 = json_upstream_response(
        {
            "data": {
                "total": 2,
                "totalPages": 2,
                "items": [
                    "not-a-dict",
                    {"vin": "BAD"},
                    {"vin": "7YAKN4DA0TY064690"},
                    {
                        "vin": "7YAKN4DA0TY064699",
                        "modelYear": "2026",
                        "trim": "LIMITED",
                        "msrp": "bad",
                        "price": "52000",
                        "dealerInternetPrice": 0,
                        "exteriorColor": "CYBER GRAY",
                        "interiorColor": "DARK GREEN",
                        "drivetrain": "4WD",
                        "inventoryStatusCode": "",
                        "plannedDeliveryDate": "not-a-date",
                        "distanceFromOrigin": "NaN",
                        "dealerName": "PACIFIC HYUNDAI",
                        "dealerCode": "CA900",
                        "dealerAddress": "1 Ocean Ave",
                        "dealerCity": "Santa Monica",
                        "dealerState": "CA",
                        "dealerZip": "90401",
                        "dealerPhone": "3105551212",
                        "dealerUrl": "https://pacific.example.com",
                        "exteriorImage": "//s7d1.scene7.com/is/image/hyundai/ioniq5",
                        "bsiExteriorImage": "http://example.com/insecure.png",
                        "bsiSwatchImages": {"exterior": [123, "#112233"]},
                    },
                    {
                        "vin": "7YAKN4DA0TY064698",
                        "modelYear": 2026,
                        "trimDesc": "SEL",
                        "msrp": True,
                        "dealerInternetPrice": 46500,
                        "drivetrain": "Custom Drive",
                        "inventoryStatusCode": "VA",
                        "bsiExteriorImage": "https://s7d1.scene7.com/is/image/hyundai/v2-profile",
                        "bsiSwatchImages": {"exterior": "#AABBCC"},
                    },
                ],
            }
        }
    )
    page2_malformed = json_upstream_response({"data": None})
    page3_bad_items = json_upstream_response({"data": {"items": "not-a-list"}})
    parsed = adapter.parse([page1, page2_malformed, page3_bad_items], q)
    assert len(parsed.vehicles) == 2
    by_vin = {v.vin: v for v in parsed.vehicles}
    v99 = by_vin["7YAKN4DA0TY064699"]
    assert v99.msrp is None
    assert v99.media.primary is not None
    assert v99.media.primary.url == (
        "https://s7d1.scene7.com/is/image/hyundai/ioniq5?wid=960&fmt=webp-alpha&qlt=85"
    )
    assert v99.media.primary.profile_url is None
    assert v99.exterior_swatch_hex == "#112233"
    assert v99.availability_status == "UNKNOWN"
    assert v99.drivetrain == "4WD"
    v98 = by_vin["7YAKN4DA0TY064698"]
    assert v98.msrp is None
    assert v98.advertised_price == 46500.0
    assert v98.exterior_swatch_hex == "#aabbcc"
    assert v98.drivetrain == "UNKNOWN"
    assert v98.dealer is None
    assert v98.media.primary is not None
    assert v98.media.primary.url == (
        "https://s7d1.scene7.com/is/image/hyundai/v2-profile?wid=960&fmt=webp-alpha&qlt=85"
    )

    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"data": {"items": "bad"}})], q)

    # Detail request returns None when ref is absent or lacks model/year.
    assert adapter.build_detail_request("7YAKN4DA0TY064699", None) is None
    assert (
        await adapter.detail(
            "7YAKN4DA0TY064699",
            None,
            transport=RecordingTransport(lambda _r, _t: page1),
            clock=fixed_clock,
        )
        is None
    )

    # Detail parsing with packages (dict w/ price, dict w/o price, str), installed accessories,
    # interior color code, mileage, cylinders, and non-dict entries.
    rich_detail = {
        "status": "SUCCESS",
        "data": [
            {
                "vehicle": [
                    {
                        "vin": "7YAKN4DA0TY064699",
                        "modelYear": 2026,
                        "msrp": 55000,
                        "cylinders": 0,
                        "mileage": 15,
                        "drivetrain": "AWD",
                        "packages": [
                            {"packageDesc": "VISION PACKAGE", "packagePrice": 1200},
                            {"name": "TECH PACK"},
                            "WINTER PACKAGE",
                            123,
                        ],
                        "accessories": [
                            "bad-entry",
                            {"accessoryNm": "MUDGUARDS", "accessoryPrice": 130},
                            {"accessoryDesc": "FIRST AID KIT"},
                        ],
                        "colors": [
                            {
                                "SAPExteriorColorCode": "C5G",
                                "SAPInteriorColorCode": [{"SAPInteriorColorCode": "NNB"}],
                            }
                        ],
                        "inventoryStatus": "DS",
                        "exteriorImage": "//s7d1.scene7.com/is/image/hyundai/detail-main",
                    }
                ],
                "dealer": [],
            }
        ],
    }
    parsed_rich = adapter.parse_detail(
        "7YAKN4DA0TY064699",
        json_upstream_response(rich_detail),
        ref={"model_slug": "ioniq-5", "model_year": 2026},
        model=model,
    )
    items_map = [(it.section, it.label, it.value) for it in parsed_rich.items]
    assert ("Options & packages", "Package", "Vision Package: $1,200") in items_map
    assert ("Options & packages", "Package", "Tech Pack") in items_map
    assert ("Options & packages", "Package", "Winter Package") in items_map
    assert ("Options & packages", "Accessory", "Mudguards: $130") in items_map
    assert ("Options & packages", "Accessory", "First Aid Kit") in items_map
    assert ("Order & production", "Interior Color Code", "NNB") in items_map
    assert ("Logistics", "Mileage", "15 mi") in items_map

    # String packages + non-dict detail payload error.
    str_pkg_detail = {
        "status": "SUCCESS",
        "data": [
            {
                "vehicle": [
                    {
                        "vin": "7YAKN4DA0TY064699",
                        "modelYear": 2026,
                        "cylinders": 4,
                        "packages": "CONVENIENCE PACKAGE",
                        "WebDCSAccessories": ["skip", {"Part": "CARGO TRAY"}],
                    }
                ],
                "dealer": [{}],
            }
        ],
    }
    parsed_str = adapter.parse_detail(
        "7YAKN4DA0TY064699",
        json_upstream_response(str_pkg_detail),
        ref={"model_slug": "ioniq-5", "model_year": 2026},
        model=model,
    )
    assert any(
        it.label == "Packages" and it.value == "Convenience Package" for it in parsed_str.items
    )
    assert any(it.label == "Cylinders" and it.value == "4" for it in parsed_str.items)

    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail("7YAKN4DA0TY064699", json_upstream_response(["bad"]), ref=None)


def test_hyundai_scene7_media_variants_and_interior_swatch(catalog: Catalog) -> None:
    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None
    adapter = HyundaiAdapter()
    q = AdapterQuery(model=model, years=(2025, 2026, 2027), zip="90210", radius_mi=25)

    items = [
        # 1. Scene7 hero + profile + existing wid override + direct upstream interior hex.
        _make_bsi_item(
            vin="7YAKN4DA0TY064701",
            exteriorImage="//s7d1.scene7.com/is/image/hyundai/ioniq5-hero?wid=400&bgc=fff",
            bsiExteriorImage="//s7d1.scene7.com/is/image/hyundai/ioniq5-profile",
            bsiSwatchImages={"exterior": ["#203c40"], "interior": ["#3A4B5C"]},
        ),
        # 2. Profile-only Scene7 image + Scene7 URL interior swatch (not hex).
        _make_bsi_item(
            vin="7YAKN4DA0TY064702",
            exteriorImage=None,
            bsiExteriorImage="//s7d1.scene7.com/is/image/hyundai/ioniq5-profile",
            bsiSwatchImages={
                "exterior": "#112233",
                "interior": "//s7d1.scene7.com/is/image/hyundai/swatch-dark-green",
            },
        ),
        # 3. Non-Scene7 HTTPS image passes through unchanged without synthetic variants.
        _make_bsi_item(
            vin="7YAKN4DA0TY064703",
            exteriorImage="https://www.hyundaiusa.com/assets/ioniq5.png",
            bsiExteriorImage=None,
            bsiSwatchImages={"exterior": ["#445566"], "interior": "#778899"},
        ),
    ]
    parsed = adapter.parse(
        [json_upstream_response({"data": {"total": 3, "totalPages": 1, "items": items}})], q
    )
    by_vin = {v.vin: v for v in parsed.vehicles}

    v1 = by_vin["7YAKN4DA0TY064701"]
    assert v1.interior_swatch_hex == "#3a4b5c"
    assert v1.media.primary is not None
    assert v1.media.primary.url == (
        "https://s7d1.scene7.com/is/image/hyundai/ioniq5-hero?bgc=fff&wid=960&fmt=webp-alpha&qlt=85"
    )
    assert v1.media.primary.variants is not None
    assert [var.width for var in v1.media.primary.variants] == [480, 640, 960, 1280, 1600]
    assert v1.media.primary.profile_variants is not None
    assert [var.width for var in v1.media.primary.profile_variants] == [480, 640, 960, 1280, 1600]

    v2 = by_vin["7YAKN4DA0TY064702"]
    assert v2.interior_swatch_hex is None
    assert v2.media.primary is not None
    assert "ioniq5-profile?wid=960&fmt=webp-alpha&qlt=85" in v2.media.primary.url
    assert v2.media.primary.variants is not None
    assert len(v2.media.primary.variants) == 5

    v3 = by_vin["7YAKN4DA0TY064703"]
    assert v3.interior_swatch_hex == "#778899"
    assert v3.media.primary is not None
    assert v3.media.primary.url == "https://www.hyundaiusa.com/assets/ioniq5.png"
    assert v3.media.primary.variants is None


def test_hyundai_header_exception_and_from_settings_contract(catalog: Catalog) -> None:
    """UPS-002 / §9 Q39: BSI sends no Origin/Referer; VIN detail matches its declared Referer prefix."""
    from evfinder.settings import Settings
    from tests.support.adapter_contract import assert_adapter_headers_compliant

    make = catalog.make("hyundai")
    assert make is not None
    model = make.model("ioniq-5")
    assert model is not None

    # Mixed-case adapter_page_sizes normalizes cleanly; out-of-range page sizes raise instead of clamping.
    cfg_ok = Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"Hyundai": 12})
    adapter = HyundaiAdapter.from_settings(cfg_ok)
    assert adapter._page_size == 12

    cfg_bad = Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"hyundai": 50})
    with pytest.raises(ValueError, match="between 1 and 24"):
        HyundaiAdapter.from_settings(cfg_bad)

    # Policy declares the verified VIN-detail Referer prefix and never splats it into BSI search.
    assert len(adapter.policy.extra_headers) == 1
    exc = adapter.policy.extra_headers[0]
    assert exc.name == "Referer"
    assert exc.match == "prefix"
    assert exc.value == "https://www.hyundaiusa.com/us/en/inventory-search/details?"
    assert "403" in exc.reason
    assert adapter.policy.notes and "Referer" in adapter.policy.notes
    assert adapter.policy.extra_header_map() == {}

    # BSI search sends zero Origin/Referer/User-Agent headers.
    search_reqs = adapter.build_requests(
        AdapterQuery(model=model, years=(2026,), zip="90210", radius_mi=25, geo=None)
    )
    for req in search_reqs:
        lower_hdrs = {k.lower() for k in req.headers}
        assert "origin" not in lower_hdrs
        assert "referer" not in lower_hdrs
        assert "user-agent" not in lower_hdrs

    # VIN-detail request sets the declared Referer prefix and satisfies header compliance.
    detail_req = adapter.build_detail_request(
        "7YAKR4DA8VY083865", {"model_slug": "ioniq-5", "model_year": 2027}, model=model
    )
    assert detail_req is not None
    assert detail_req.headers["Referer"].startswith(exc.value)
    assert_adapter_headers_compliant(adapter, [*search_reqs, detail_req])
