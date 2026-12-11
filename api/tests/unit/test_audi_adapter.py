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

"""Unit tests for AudiAdapter ([MFR-AUD], [DET-003], [UPS-001], [UPS-003], [UPS-007], [UPS-008], [UPS-010])."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from evfinder.adapters.audi import AudiAdapter
from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.schemas.models import Geo
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse
from tests.conftest import json_upstream_response


def test_audi_protocol_page_size_guard_and_request_builder(catalog: Catalog) -> None:
    with pytest.raises(ValueError, match="page_size"):
        AudiAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        AudiAdapter(page_size=201)

    adapter = AudiAdapter(page_size=48)
    assert isinstance(adapter, Adapter)
    assert adapter.id == "audi"
    assert adapter.capabilities.needs_geo is True
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.accepts_year_list is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.supports_vin_only_detail is True
    assert adapter.capabilities.image_hosts == ("https://mediaservice.audi.com",)
    assert adapter.policy.geo_registry_allowed is True
    assert adapter.policy.image_policy == "hotlink_only"

    make = catalog.make("audi")
    assert make is not None
    q6_sb = make.model("q6-sportback-etron")
    a6_sb = make.model("a6-sportback-etron")
    q4 = make.model("q4-etron")
    assert q6_sb is not None and a6_sb is not None and q4 is not None

    # Missing geo fails fast for needs_geo adapter.
    with pytest.raises(ValueError, match="geo"):
        adapter.build_requests(
            AdapterQuery(model=q6_sb, years=(2025, 2026, 2027), zip="90210", radius_mi=50, geo=None)
        )

    geo = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")

    # 1. Split Q6/SQ6 models use carline criterion so SUV and Sportback never mix upstream.
    reqs_q6sb = adapter.build_requests(
        AdapterQuery(model=q6_sb, years=(2025, 2026, 2027), zip="90210", radius_mi=50, geo=geo)
    )
    assert len(reqs_q6sb) == 1
    req = reqs_q6sb[0]
    assert req.method == "POST"
    assert req.url == "https://omnigraph.audi.com/graphql"
    assert req.headers["apollographql-client-name"] == "audiusa"
    assert req.headers["apollographql-client-version"] == "1.0.0"
    lower_hdrs = {k.lower() for k in req.headers}
    assert "user-agent" not in lower_hdrs
    assert "referer" not in lower_hdrs
    assert "origin" not in lower_hdrs

    assert req.json_body is not None
    variables = req.json_body["variables"]
    assert variables["groupIds"] == ["renderImagesPNG"]
    assert variables["imageIds"] == ["sc5c01", "sc4c03", "sc4c11"]
    sp = variables["searchParameter"]
    assert sp["geo"] == {"latitude": 34.10052, "longitude": -118.41463, "maxDistance": 50}
    assert sp["paging"] == {"limit": 48, "offset": 0}
    assert sp["sort"] == {"id": "BY_DISTANCE", "direction": "ASC"}
    crit_by_id = {c["id"]: c["items"] for c in sp["criteria"]}
    assert crit_by_id["carline"] == ["q6sbetron"]
    assert "model-range" not in crit_by_id
    assert crit_by_id["sales-model-year"] == ["2025", "2026", "2027"]
    assert crit_by_id["stat-import"] == ["AGC_USA_JDP"]
    assert crit_by_id["sold-order"] == ["no"]

    # 2. Models without split carline use model-range (e.g., q4-etron -> "q4", a6 -> "a6etron").
    req_q4 = adapter.build_requests(
        AdapterQuery(model=q4, years=(2025, 2026), zip="90210", radius_mi=25, geo=geo)
    )[0]
    assert req_q4.json_body is not None
    q4_crit = {
        c["id"]: c["items"] for c in req_q4.json_body["variables"]["searchParameter"]["criteria"]
    }
    assert q4_crit["model-range"] == ["q4"]
    assert q4_crit["sales-model-year"] == ["2025", "2026"]

    # 3. Offset pagination capped by max_pages.
    q = AdapterQuery(model=q6_sb, years=(2025, 2026, 2027), zip="90210", radius_mi=50, geo=geo)
    first = json_upstream_response(
        {"data": {"stockCarSearch": {"resultNumber": 250, "results": {"cars": []}}}}
    )
    follow = adapter.next_requests(first, q, max_pages=4)
    offsets = [
        r.json_body["variables"]["searchParameter"]["paging"]["offset"]
        for r in follow
        if r.json_body
    ]
    assert offsets == [48, 96, 144]


def _make_audi_car(**stock_overrides: Any) -> dict[str, Any]:
    distance = float(stock_overrides.pop("_distance", 12.5))
    formatted_dist = stock_overrides.pop("_formatted_distance", f"{distance:.1f}")
    stock_car: dict[str, Any] = {
        "id": "test-id-123",
        "vin": "WAUZZZ4MXND123456",
        "titleText": "2026 Audi Q4 e-tron",
        "subtitleText": "Premium Plus",
        "model": {"name": "Q4 e-tron", "salesModelyear": 2026},
        "modelInfo": {"modelyear": 2026, "genericModel": {"code": "F4", "text": "Q4 e-tron"}},
        "carline": {"id": "q4etron", "name": "Q4 e-tron®"},
        "dealer": {"id": "USA22A50", "name": "Audi Beverly Hills", "region": "West"},
        "carPrices": [
            {
                "label": None,
                "price": {
                    "value": 48900,
                    "valueAsText": "48,900.00",
                    "formattedValue": "$48,900.00",
                },
                "type": "list",
            },
            {
                "label": None,
                "price": {
                    "value": 46900,
                    "valueAsText": "46,900.00",
                    "formattedValue": "$46,900.00",
                },
                "type": "sale",
            },
        ],
        "weblink": "https://www.audibeverlyhills.com/en/inventory/vehicle/?vehicleId=WAUZZZ4MXND123456",
        "salesInfo": {
            "availableFromDateInfo": {"type": "DATE", "value": "2026-03-01"},
            "orderStatusText": "In Transit",
            "saleOrderTypeText": "Dealer Order",
        },
        "colorInfo": {
            "exteriorColor": {
                "colorInfo": {"text": "Mythos Black Metallic"},
                "baseColorInfo": {"code": "MB", "text": "Black"},
            },
            "interiorColor": {
                "colorInfo": {"text": "Black"},
                "baseColorInfo": {"code": "BK", "text": "Black"},
            },
        },
        "driveText": "quattro®",
        "gearText": "Automatic",
        "images": [
            {
                "url": "https://www.audibeverlyhills.com/photos/lot1.jpg",
                "type": "photo",
                "mimeType": "image/jpeg",
                "id": {"group": "dealerImages", "image": "1"},
            },
            {
                "url": "https://mediaservice.audi.com/media/fast/hero_sc5c01.png",
                "type": "render",
                "mimeType": "image/png",
                "id": {"group": "renderImagesPNG", "image": "sc5c01"},
            },
            {
                "url": "https://mediaservice.audi.com/media/fast/side_sc4c03.png",
                "type": "render",
                "mimeType": "image/png",
                "id": {"group": "renderImagesPNG", "image": "sc4c03"},
            },
        ],
    }
    stock_car.update(stock_overrides)
    return {
        "geoDistance": {
            "unitText": "mile",
            "value": {"formatted": str(formatted_dist), "number": float(distance)},
        },
        "stockCar": stock_car,
    }


def _make_audi_response(
    cars: list[dict[str, object]], *, total: int | None = None
) -> UpstreamResponse:
    return json_upstream_response(
        {
            "data": {
                "stockCarSearch": {
                    "resultNumber": len(cars) if total is None else total,
                    "results": {"cars": cars},
                }
            }
        }
    )


def test_audi_inventory_mapping_ported_cases_pricing_status_media_and_window(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("audi")
    assert make is not None
    q4 = make.model("q4-etron")
    assert q4 is not None
    adapter = AudiAdapter()
    geo = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q = AdapterQuery(model=q4, years=(2025, 2026), zip="90210", radius_mi=50, geo=geo)

    # 1. Empty cars and missing results object return clean empty inventory.
    assert adapter.parse([_make_audi_response([])], q).vehicles == ()
    missing_results = json_upstream_response({"data": {"stockCarSearch": {"resultNumber": 0}}})
    assert adapter.parse([missing_results], q).vehicles == ()

    # 2. Missing stockCarSearch, GraphQL error, or Akamai HTML challenge raises UpstreamPayloadError.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"data": {}})], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [json_upstream_response({"errors": [{"message": "VTP error"}], "data": None})], q
        )
    html_challenge = UpstreamResponse(
        status_code=200,
        headers={"content-type": "text/html"},
        body=b"<html><head><title>Access Denied</title></head><body>Reference #18.1</body></html>",
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([html_challenge], q)

    # 3. Ported field extraction, missing list price -> null (never 0), sentinel 2090 date,
    #    saleOrderTypeText fallback, year window (<2025 dropped, unlisted 2027 kept + drift), and dedupe.
    cars = [
        _make_audi_car(),
        # Duplicate VIN across pages -> deduplicated.
        _make_audi_car(subtitleText="Duplicate Ignored"),
        # Missing list price -> msrp is None, advertised falls back to dealerPrice; weblink omitted.
        _make_audi_car(
            vin="WAUZZZ4MXND123457",
            titleText="2025 Audi e-tron GT",
            model={"name": "e-tron GT", "salesModelyear": 2025},
            carPrices=[{"label": None, "price": {"value": 51200}, "type": "dealerPrice"}],
            weblink=None,
            driveText="Rear-wheel drive",
            salesInfo={
                "availableFromDateInfo": {
                    "type": "timestamp",
                    "value": "2090-01-01T00:00:00.00+01:00",
                },
                "orderStatusText": None,
                "saleOrderTypeText": "dealer-stock",
            },
        ),
        # Empty carPrices -> both msrp and advertised are None; empty orderStatusText falls back.
        _make_audi_car(
            vin="WAUZZZ4MXND123458",
            carPrices=[],
            driveText="All-wheel drive",
            salesInfo={
                "availableFromDateInfo": {"type": "text", "value": "Immediately"},
                "orderStatusText": "",
                "saleOrderTypeText": "Port Stock",
            },
        ),
        # Out-of-window MY2024 -> dropped by pipeline (UPS-008).
        _make_audi_car(
            vin="WAUZZZ4MXND123459",
            titleText="2024 Audi Q4 Sportback e-tron",
            model={"name": "Q4 Sportback e-tron", "salesModelyear": 2024},
        ),
        # Unlisted MY2027 on q4-etron (supportedYears=[2025, 2026]) -> kept + UNLISTED_MODEL_YEAR drift.
        _make_audi_car(
            vin="WAUZZZ4MXND123460",
            titleText="2027 Audi Q4 Sportback e-tron",
            model={"name": "Q4 Sportback e-tron", "salesModelyear": 2027},
            salesInfo={
                "availableFromDateInfo": None,
                "orderStatusText": "Factory Order",
                "saleOrderTypeText": None,
            },
        ),
    ]
    parsed = adapter.parse([_make_audi_response(cars, total=6)], q)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=q4,
        adapter=adapter,
        query=q,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    by_vin = {v.vin: v for v in inv.vehicles}
    assert set(by_vin) == {
        "WAUZZZ4MXND123456",
        "WAUZZZ4MXND123457",
        "WAUZZZ4MXND123458",
        "WAUZZZ4MXND123460",
    }

    v0 = by_vin["WAUZZZ4MXND123456"]
    assert v0.model_variant == "Q4 e-tron"
    assert v0.trim == "Premium Plus"
    assert v0.distance_miles == 12.5
    assert v0.drivetrain == "AWD"
    assert v0.drivetrain_label == "quattro®"
    assert v0.msrp == 48900.0
    assert v0.pricing.advertised == 46900.0
    assert v0.exterior_color == "Mythos Black Metallic"
    assert v0.exterior_color_family == "BLACK"
    assert v0.interior_color == "Black"
    assert v0.availability.status == "IN_TRANSIT"
    assert v0.availability.label == "In Transit"
    assert v0.availability.date == date(2026, 3, 1)
    assert v0.dealer_code == "audi:USA22A50"
    assert inv.dealers["audi:USA22A50"].name == "Audi Beverly Hills"
    assert inv.dealers["audi:USA22A50"].website_url is None
    assert (
        v0.links.dealer_vehicle_page
        == "https://www.audibeverlyhills.com/en/inventory/vehicle/?vehicleId=WAUZZZ4MXND123456"
    )
    # Media uses renderImagesPNG only (never dealerImages photo) with WebP variants.
    assert v0.media.primary is not None
    assert v0.media.primary.kind == "RENDER"
    assert (
        v0.media.primary.url
        == "https://mediaservice.audi.com/media/fast/hero_sc5c01.png?wid=960&mimetype=image/webp"
    )
    assert (
        v0.media.primary.profile_url
        == "https://mediaservice.audi.com/media/fast/side_sc4c03.png?wid=960&mimetype=image/webp"
    )
    assert [mv.width for mv in (v0.media.primary.variants or [])] == [480, 640, 960, 1280]

    v1 = by_vin["WAUZZZ4MXND123457"]
    assert v1.model_variant == "e-tron GT"
    assert v1.msrp is None
    assert v1.pricing.advertised == 51200.0
    assert v1.links.dealer_vehicle_page is None
    assert v1.drivetrain == "RWD"
    assert v1.availability.status == "IN_STOCK"
    assert v1.availability.label == "Dealer Stock"
    # 2090-01-01 sentinel timestamp must never surface as an arrival date.
    assert v1.availability.date is None

    v2 = by_vin["WAUZZZ4MXND123458"]
    assert v2.msrp is None
    assert v2.pricing.advertised is None
    assert v2.drivetrain == "AWD"
    assert v2.drivetrain_label == "All Wheel Drive"
    assert v2.availability.status == "IN_TRANSIT"
    assert v2.availability.label == "Port Stock"
    assert v2.availability.date is None

    v3 = by_vin["WAUZZZ4MXND123460"]
    assert v3.model_year == 2027
    assert v3.availability.status == "IN_PRODUCTION"
    assert any(ev["driftKind"] == "UNLISTED_MODEL_YEAR" for ev in drift.events)


def test_audi_defensive_carline_isolation_for_split_q6_models(catalog: Catalog) -> None:
    make = catalog.make("audi")
    assert make is not None
    q6_suv = make.model("q6-etron")
    assert q6_suv is not None
    adapter = AudiAdapter()
    geo = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q = AdapterQuery(model=q6_suv, years=(2025, 2026, 2027), zip="90210", radius_mi=50, geo=geo)

    cars = [
        _make_audi_car(vin="WA114BGF4VA000769", carline={"id": "q6etron", "name": "Q6 e-tron®"}),
        _make_audi_car(
            vin="WA1D4BGF1VA002329", carline={"id": "q6sbetron", "name": "Q6 Sportback e-tron®"}
        ),
    ]
    parsed = adapter.parse([_make_audi_response(cars)], q)
    assert [v.vin for v in parsed.vehicles] == ["WA114BGF4VA000769"]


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


def _make_audi_vin_car(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "vin-test-id",
        "vin": "WAUJ8BFW5S7901084",
        "weblink": "https://www.audibeverlyhills.com/en/inventory/vehicle/?vehicleId=WAUJ8BFW5S7901084",
        "commissionNumber": "524249",
        "titleText": "2025 Audi e-tron GT",
        "subtitleText": "Premium Plus",
        "cartypeText": "Sedan",
        "driveText": "quattro®",
        "carline": {"id": "setrongt", "name": "S e-tron GT"},
        "model": {"id": {"year": 2025, "code": "FW"}, "name": "e-tron GT", "salesModelyear": 2025},
        "modelInfo": {"modelyear": 2025, "genericModel": {"code": "FW", "text": "e-tron GT"}},
        "dealer": {"id": "USA22A50", "name": "Audi Beverly Hills", "region": None},
        "carPrices": [
            {"label": None, "type": "list", "price": {"value": 125500}},
            {"label": None, "type": "sale", "price": {"value": 119500}},
        ],
        "descriptionByDealer": "<p>Great <b>electric</b> car &amp; ready now!</p>",
        "colorInfo": {
            "exteriorColor": {
                "label": "Exterior",
                "colorInfo": {"text": "Kemora Gray Metallic", "code": "GY"},
                "baseColorInfo": {"text": "Gray", "code": "GY"},
            },
            "interiorColor": {
                "label": "Interior",
                "colorInfo": {"text": "Black", "code": "BK"},
                "baseColorInfo": {"text": "Black", "code": "BK"},
            },
        },
        "images": [
            {
                "id": {"group": "renderImagesPNG", "image": "sc5c01"},
                "type": "render",
                "url": "https://mediaservice.audi.com/media/fast/vin_sc5c01.png",
            },
            {
                "id": {"group": "renderImagesPNG", "image": "sc4c14"},
                "type": "render",
                "url": "https://mediaservice.audi.com/media/fast/vin_sc4c14.png",
            },
        ],
        "salesInfo": {
            "availableFromDateInfo": {"type": "DATE", "value": "2025-01-15"},
            "orderStatusText": "Dealer Stock",
            "saleOrderTypeText": None,
        },
        "engineInfo": {"fuel": {"code": "E", "text": "Electric"}},
        "techDataGroups": [
            {
                "id": "performance",
                "label": "Performance",
                "techDataList": [
                    {"id": "max_output", "text": "456 hp HP", "label": "Max. output"},
                    {"id": "topSpeed", "text": "152 mph", "label": "Top Speed"},
                    {"id": "acceleration", "text": "3.1 sec", "label": "0-60 mph"},
                    {"id": "empty", "text": None, "label": "Empty Field"},
                ],
            },
            {
                "id": "dimensions",
                "label": "Dimensions",
                "techDataList": [
                    {"id": "seating_capacity", "text": "5", "label": "Seating capacity"},
                ],
            },
        ],
        "manufacturerSpecificItems": {
            "cdbCategories": [
                {
                    "id": "comfort",
                    "label": "Comfort & Convenience",
                    "categories": [
                        {
                            "id": "seats",
                            "label": "Seats",
                            "features": [
                                {"text": "Heated Front Seats", "featureType": "standard"},
                                {"text": "Ventilated Front Seats", "featureType": "standard"},
                                {"text": "Heated Front Seats", "featureType": "standard"},
                            ],
                        }
                    ],
                },
                {
                    "id": "empty",
                    "label": "Empty Section",
                    "categories": [],
                },
            ]
        },
    }
    base.update(overrides)
    return base


async def test_audi_vin_only_detail_ported_cases_html_strip_and_section_order(
    fixed_clock: FixedClock,
) -> None:
    from evfinder.upstream.types import UpstreamStatusError
    from tests.conftest import RecordingTransport

    adapter = AudiAdapter()
    vin = "WAUJ8BFW5S7901084"

    # VIN-only detail request needs no ref and no searcher ZIP.
    req = adapter.build_detail_request(vin, None)
    assert req is not None
    assert req.url == "https://omnigraph.audi.com/graphql"
    assert req.json_body is not None
    crit = {c["id"]: c["items"] for c in req.json_body["variables"]["searchParameter"]["criteria"]}
    assert crit["t_vin"] == [vin]
    assert crit["stat-import"] == ["AGC_USA_JDP"]

    transport = RecordingTransport(
        lambda _r, _t: json_upstream_response(
            {
                "data": {
                    "stockCarSearch": {
                        "resultNumber": 1,
                        "results": {"cars": [{"stockCar": _make_audi_vin_car()}]},
                    }
                }
            }
        )
    )
    parsed = await adapter.detail(vin, None, transport=transport, clock=fixed_clock)
    assert parsed is not None
    assert parsed.not_listed is False
    assert parsed.model_slug == "etron-gt"
    assert parsed.vehicle is not None
    assert parsed.vehicle.msrp == 125500.0
    assert parsed.vehicle.advertised_price == 119500.0
    assert parsed.media is not None
    assert parsed.media.angles is not None and len(parsed.media.angles) == 1

    # Verify closed section order and absence of placeholders / N/A / HTML tags.
    seen_sections: list[str] = []
    for item in parsed.items:
        assert item.section in CLOSED_SECTION_ORDER
        assert item.label.strip() != ""
        assert item.value.strip().lower() not in {"n/a", "null", "none", "undefined", "tbd", "$nan"}
        if not seen_sections or seen_sections[-1] != item.section:
            seen_sections.append(item.section)
    assert seen_sections == sorted(seen_sections, key=CLOSED_SECTION_ORDER.index)

    by_label = {it.label: it.value for it in parsed.items}
    assert by_label["MSRP"] == "$125,500"
    assert by_label["Sale Price"] == "$119,500"
    assert by_label["Horsepower"] == "456 hp"
    assert by_label["Top Speed"] == "152 mph"
    assert by_label["0-60 mph"] == "3.1 sec"
    assert "Empty Field" not in by_label
    assert "Empty Section" not in by_label
    assert "Vehicle Mileage" not in by_label
    # #7: each option in a category is on its own line, deduped, no blank lines.
    comfort = by_label["Comfort & Convenience"]
    assert comfort == "Heated Front Seats\nVentilated Front Seats"
    assert "" not in comfort.split("\n")
    assert by_label["Dealer Note"] == "Great electric car & ready now!"
    assert by_label["Body Type"] == "Sedan"
    assert by_label["Seating capacity"] == "5"

    # Null descriptionByDealer, empty techDataGroups, null manufacturerSpecificItems, and cartypeText="N".
    sparse_resp = json_upstream_response(
        {
            "data": {
                "stockCarSearch": {
                    "resultNumber": 1,
                    "results": {
                        "cars": [
                            {
                                "stockCar": _make_audi_vin_car(
                                    descriptionByDealer=None,
                                    techDataGroups=[],
                                    manufacturerSpecificItems=None,
                                    cartypeText="N",
                                )
                            }
                        ]
                    },
                }
            }
        }
    )
    sparse = adapter.parse_detail(vin, sparse_resp)
    sparse_labels = {it.label for it in sparse.items}
    assert "Dealer Note" not in sparse_labels
    assert "Body Type" not in sparse_labels

    # Not-found forms: 404 status, empty cars list, or mismatched returned VIN -> not_listed=True.
    assert adapter.parse_detail(vin, UpstreamResponse(404, {}, b"")).not_listed is True
    empty_vin = json_upstream_response(
        {"data": {"stockCarSearch": {"resultNumber": 0, "results": {"cars": []}}}}
    )
    assert adapter.parse_detail(vin, empty_vin).not_listed is True
    mismatch_vin = json_upstream_response(
        {
            "data": {
                "stockCarSearch": {
                    "resultNumber": 1,
                    "results": {
                        "cars": [{"stockCar": _make_audi_vin_car(vin="WA114BGF4VA000769")}]
                    },
                }
            }
        }
    )
    assert adapter.parse_detail(vin, mismatch_vin).not_listed is True

    # Non-200/404 status raises UpstreamStatusError.
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(vin, UpstreamResponse(503, {}, b"Unavailable"))


async def test_audi_drift_malformed_followup_page_and_slug_inference(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    from tests.conftest import RecordingTransport

    make = catalog.make("audi")
    assert make is not None
    q6 = make.model("q6-etron")
    assert q6 is not None
    adapter = AudiAdapter(page_size=12)
    geo = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q = AdapterQuery(model=q6, years=(2025, 2026, 2027), zip="90210", radius_mi=50, geo=geo)

    assert adapter.parse([], q).total_pages == 0
    assert adapter.build_detail_request("BAD-VIN", None) is None
    transport = RecordingTransport(lambda _r, _t: UpstreamResponse(200, {}, b"{}"))
    assert await adapter.detail("BAD-VIN", None, transport=transport, clock=fixed_clock) is None

    p1 = _make_audi_response(
        [
            _make_audi_car(
                vin="WA114BGF4VA000769",
                carline={"id": "q6etron", "name": "Q6 e-tron®"},
                driveText="Experimental Tri-Motor",
                salesInfo={
                    "availableFromDateInfo": {"type": "text", "value": "Immediately"},
                    "orderStatusText": None,
                    "saleOrderTypeText": None,
                },
                images=[],
            ),
            _make_audi_car(
                vin="WA114BGF4VA000770",
                carline={"id": "q6etron", "name": "Q6 e-tron®"},
                driveText="Front-wheel drive",
                salesInfo={
                    "availableFromDateInfo": None,
                    "orderStatusText": "Mystery Status",
                    "saleOrderTypeText": None,
                },
                images=[
                    {
                        "url": "https://cdn.example.com/render.png",
                        "type": "render",
                        "id": {"group": "renderImagesPNG", "image": "custom"},
                    }
                ],
            ),
            # Invalid VIN and missing year emit drift and are skipped cleanly.
            _make_audi_car(vin="SHORT", carline={"id": "q6etron", "name": "Q6 e-tron®"}),
            _make_audi_car(
                vin="WA114BGF4VA000771",
                carline={"id": "q6etron", "name": "Q6 e-tron®"},
                model={},
                modelInfo={},
            ),
        ],
        total=20,
    )
    bad_p2 = UpstreamResponse(200, {"content-type": "text/html"}, b"<html>gateway error</html>")
    parsed = adapter.parse([p1, bad_p2], q)
    assert len(parsed.vehicles) == 2
    kinds = {d.kind for d in parsed.drift}
    assert {
        "MALFORMED_PAGE",
        "UNMAPPED_DRIVETRAIN",
        "UNMAPPED_STATUS_CODE",
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
    }.issubset(kinds)
    assert parsed.vehicles[0].availability_status == "IN_STOCK"
    assert parsed.vehicles[0].availability_label == "Available Now"
    assert parsed.vehicles[0].media.primary is None
    assert parsed.vehicles[1].drivetrain == "FWD"
    assert parsed.vehicles[1].media.primary is not None
    assert parsed.vehicles[1].media.primary.variants is None

    # Title-based model slug fallback when carline is absent in detail payload.
    for title_val, expected_slug in (
        ("2027 Audi RS e-tron GT performance", "rs-etron-gt"),
        ("2027 Audi SQ6 Sportback e-tron", "sq6-sportback-etron"),
        ("2027 Audi SQ6 e-tron", "sq6-etron"),
        ("2027 Audi Q6 Sportback e-tron", "q6-sportback-etron"),
        ("2027 Audi A6 Sportback e-tron", "a6-sportback-etron"),
        ("2027 Audi S6 Sportback e-tron", "s6-sportback-etron"),
        ("2025 Audi Q8 e-tron", "q8-etron"),
        ("2025 Audi SQ8 e-tron", "sq8-etron"),
        ("2026 Audi Q4 e-tron", "q4-etron"),
    ):
        det = adapter.parse_detail(
            "WAUJ8BFW5S7901084",
            json_upstream_response(
                {
                    "data": {
                        "stockCarSearch": {
                            "resultNumber": 1,
                            "results": {
                                "cars": [
                                    {
                                        "stockCar": _make_audi_vin_car(
                                            carline=None, titleText=title_val
                                        )
                                    }
                                ]
                            },
                        }
                    }
                }
            ),
        )
        assert det.model_slug == expected_slug
