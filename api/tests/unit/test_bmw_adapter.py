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

"""Unit tests for BmwAdapter ([MFR-BMW], [NFR-003], [DET-003], [UPS-001], [UPS-003], [UPS-007], [UPS-008], [UPS-010])."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.bmw import BmwAdapter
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
from tests.conftest import RecordingTransport, json_upstream_response


def test_bmw_protocol_page_size_guard_parameterized_variables_and_pagination(
    catalog: Catalog,
) -> None:
    with pytest.raises(ValueError, match="page_size"):
        BmwAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        BmwAdapter(page_size=2001)

    adapter = BmwAdapter()
    assert isinstance(adapter, Adapter)
    assert adapter.id == "bmw"
    assert adapter.capabilities.needs_geo is False
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.accepts_year_list is True
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.provides_advertised_price is False
    assert adapter.capabilities.provides_days_on_lot is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.supports_vin_only_detail is True
    assert adapter.capabilities.unreported_fields == ("pricing.advertised",)
    assert adapter.capabilities.image_hosts == ("https://prod.cosy.bmw.cloud",)
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.geo_registry_allowed is True

    make = catalog.make("bmw")
    assert make is not None
    ix = make.model("ix")
    ix3 = make.model("ix3")
    i3 = make.model("i3")
    assert ix is not None and ix3 is not None and i3 is not None
    assert ix.upstream["code"] == "9"
    assert ix3.upstream["code"] == "iX3"
    assert i3.upstream["code"] == "i3"

    q = AdapterQuery(model=ix, years=(2025, 2026, 2027), zip="90210", radius_mi=50)
    reqs = adapter.build_requests(q)
    assert len(reqs) == 1
    req = reqs[0]
    assert req.method == "POST"
    assert req.url == "https://www.bmwusa.com/inventory/graphql"

    # Honest headers: no forged User-Agent, Referer, or Origin.
    lower_hdrs = {k.lower() for k in req.headers}
    assert "user-agent" not in lower_hdrs
    assert "referer" not in lower_hdrs
    assert "origin" not in lower_hdrs

    # NFR-003 / MFR-BMW: GraphQL variables ONLY; user inputs never appear in query text.
    assert req.json_body is not None
    query_text = req.json_body["query"]
    assert "90210" not in query_text
    assert '"9"' not in query_text
    variables = req.json_body["variables"]
    assert variables["zip"] == "90210"
    assert variables["filter"] == {
        "locatorRange": 50,
        "excludeStopSale": False,
        "series": "9",
        "minModelYear": 2025,
        "maxModelYear": 2027,
        "statuses": ["0", "1", "2", "3", "4", "5"],
    }
    assert variables["sorting"] == [
        {"order": "ASC", "criteria": "DISTANCE_TO_LOCATOR_ZIP"},
        {"order": "ASC", "criteria": "PRICE"},
    ]
    assert variables["pagination"] == {"pageIndex": 1, "pageSize": 2000}

    # Pagination beyond page size uses totalPages / numberOfFilteredVehicles capped by max_pages.
    paged_adapter = BmwAdapter(page_size=24)
    first_resp = json_upstream_response(
        {
            "data": {
                "getInventory": {
                    "numberOfFilteredVehicles": 120,
                    "pageNumber": 1,
                    "totalPages": 5,
                    "result": [],
                    "dealerInfo": [],
                }
            }
        }
    )
    follow = paged_adapter.next_requests(first_resp, q, max_pages=4)
    pages = [r.json_body["variables"]["pagination"]["pageIndex"] for r in follow if r.json_body]
    assert pages == [2, 3, 4]


def _make_bmw_dealer(center_id: str = "21390", **overrides: Any) -> dict[str, Any]:
    sales: dict[str, Any] = {
        "dealerName": "BMW of Beverly Hills",
        "dealerURL": "https://www.bmwofbeverlyhills.com",
        "distance": "5.2",
        "latitude": "34.061833",
        "longitude": "-118.339477",
        "phoneNumber": "3105550100",
        "address": [
            {
                "lineOne": "5070 Wilshire Blvd",
                "lineTwo": "",
                "city": "Los Angeles",
                "state": "CA",
                "zipcode": "90036",
            }
        ],
    }
    sales.update(overrides)
    return {"centerID": center_id, "newVehicleSales": [sales]}


def _make_bmw_car(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "name": "i4 eDrive40 Gran Coupe",
        "modelYear": 2026,
        "vin": "WBY73AW08RFR82345",
        "code": "G26",
        "totalMsrp": 65900,
        "orderStatus": "1",
        "daysOnLot": 14,
        "dealerId": "21390",
        "dealerLocation": "Beverly Hills, CA",
        "distanceToLocatorZip": "5.2456",
        "engineDriveType": {"name": "RWD/sDrive"},
        "bodyStyle": {"name": "Gran Coupe"},
        "series": {"code": "i4", "name": "4 Series"},
        "interiorGenericColor": "Black",
        "exteriorGenericColor": "Black",
        "dealerEstArrivalDate": "2026-08-07",
        "vehicleDetailsPage": "https://www.bmwofbeverlyhills.com/new/BMW/WBY73AW08RFR82345.htm",
        "initialCOSYURL": "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-front",
        "cosy": {
            "driverSideViewUrlPart": "COSY-EU-100-side",
            "exteriorRearViewUrlPart": "COSY-EU-100-rear",
        },
        "options": [
            {"name": "Jet Black", "isPaint": True, "isUpholstery": False},
            {"name": "Black Perforated SensaTec", "isPaint": False, "isUpholstery": True},
            {"name": "Navigation System", "isPaint": False, "isUpholstery": False},
        ],
    }
    base.update(overrides)
    return base


def _make_bmw_response(
    cars: list[dict[str, Any]],
    dealers: list[dict[str, Any]] | None = None,
    *,
    total: int | None = None,
) -> UpstreamResponse:
    dealer_list = (
        dealers
        if dealers is not None
        else [_make_bmw_dealer(str(c.get("dealerId") or "21390")) for c in cars]
    )
    return json_upstream_response(
        {
            "data": {
                "getInventory": {
                    "numberOfFilteredVehicles": len(cars) if total is None else total,
                    "pageNumber": 1,
                    "totalPages": 1,
                    "result": cars,
                    "dealerInfo": dealer_list,
                }
            }
        }
    )


def test_bmw_inventory_ported_cases_status_split_exact_geo_no_row_leak_and_window(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("bmw")
    assert make is not None
    i4 = make.model("i4")
    assert i4 is not None
    adapter = BmwAdapter()
    q = AdapterQuery(model=i4, years=(2025, 2026, 2027), zip="90210", radius_mi=50)

    # 1. Empty inventory and error/HTML challenge handling.
    assert adapter.parse([_make_bmw_response([])], q).vehicles == ()
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"data": {}})], q)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [
                json_upstream_response(
                    {"errors": [{"message": "fail"}], "data": {"getInventory": None}}
                )
            ],
            q,
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [UpstreamResponse(200, {"content-type": "text/html"}, b"<html>Access Denied</html>")],
            q,
        )

    # 2. Ported bmw.test.js drivetrain, color fallback, orderStatus 0-5 split, EXACT dealer geo,
    #    D5 regression (no shared tmp leak across rows + missing dealer match resilience), and window.
    cars = [
        # Row 0: RWD/sDrive, orderStatus "1" -> IN_STOCK, paint/upholstery options, daysOnLot=14.
        _make_bmw_car(vin="WBY73AW08RFR82340", orderStatus="1"),
        # Row 1: AWD/xDrive, orderStatus "0" -> IN_STOCK, generic color fallback when options=[].
        _make_bmw_car(
            vin="WBY73AW08RFR82341",
            orderStatus="0",
            engineDriveType={"name": "AWD/xDrive"},
            options=[],
            exteriorGenericColor="Blue",
            interiorGenericColor="Beige",
            daysOnLot=None,
            vehicleDetailsPage=None,
        ),
        # Row 2: xDrive-only, orderStatus "2" -> IN_TRANSIT, null colors (never leaks Row 1 or "N/A"),
        #        missing dealerInfo match (never throws TypeError) and missing price -> None.
        _make_bmw_car(
            vin="WBY73AW08RFR82342",
            orderStatus="2",
            engineDriveType={"name": "xDrive"},
            options=[],
            exteriorGenericColor=None,
            interiorGenericColor=None,
            totalMsrp=0,
            dealerId="99999",
            dealerLocation="Pasadena, CA",
            dealerEstArrivalDate=None,
        ),
        # Row 3: orderStatus "3" -> IN_TRANSIT.
        _make_bmw_car(vin="WBY73AW08RFR82343", orderStatus="3"),
        # Row 4: orderStatus "4" -> IN_PRODUCTION.
        _make_bmw_car(vin="WBY73AW08RFR82344", orderStatus="4"),
        # Row 5: orderStatus "5" -> IN_PRODUCTION.
        _make_bmw_car(vin="WBY73AW08RFR82345", orderStatus="5"),
        # Row 6: unmapped orderStatus "9" -> UNKNOWN + UNMAPPED_STATUS_CODE drift.
        _make_bmw_car(vin="WBY73AW08RFR82346", orderStatus="9"),
        # Row 7: duplicate VIN -> deduplicated.
        _make_bmw_car(vin="WBY73AW08RFR82340", name="Duplicate Ignored"),
        # Row 8: out-of-window MY2024 -> dropped (UPS-008).
        _make_bmw_car(vin="WBY73AW08RFR82347", modelYear=2024),
        # Row 9: unlisted MY2028 -> kept + UNLISTED_MODEL_YEAR drift (UPS-007).
        _make_bmw_car(vin="WBY73AW08RFR82348", modelYear=2028),
    ]
    parsed = adapter.parse([_make_bmw_response(cars, dealers=[_make_bmw_dealer("21390")])], q)
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    geo_resolver = GeoResolver(zip5={"90210": (34.10052, -118.41463)})
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=i4,
        adapter=adapter,
        query=q,
        geo_resolver=geo_resolver,
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    by_vin = {v.vin: v for v in inv.vehicles}
    assert "WBY73AW08RFR82347" not in by_vin
    assert len(by_vin) == 8

    v0 = by_vin["WBY73AW08RFR82340"]
    assert v0.trim == "i4 eDrive40 Gran Coupe"
    assert v0.msrp == 65900.0
    assert v0.pricing.advertised is None
    assert v0.drivetrain == "RWD"
    assert v0.drivetrain_label == "RWD sDrive"
    assert v0.exterior_color == "Jet Black"
    assert v0.interior_color == "Black Perforated SensaTec"
    assert v0.distance_miles == 5.25
    assert v0.upstream_days_on_lot == 14
    assert v0.availability.status == "IN_STOCK"
    assert v0.availability.label == "At Dealership"
    assert v0.availability.date == date(2026, 8, 7)
    assert (
        v0.links.dealer_vehicle_page
        == "https://www.bmwofbeverlyhills.com/new/BMW/WBY73AW08RFR82345.htm"
    )
    assert v0.media.primary is not None
    assert v0.media.primary.kind == "RENDER"
    assert v0.media.primary.url == "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-front"
    assert (
        v0.media.primary.profile_url == "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-side"
    )

    # EXACT dealer coordinates from dealerInfo.newVehicleSales.
    dealer = inv.dealers["bmw:21390"]
    assert dealer.name == "BMW Of Beverly Hills"
    assert dealer.website_url == "https://www.bmwofbeverlyhills.com"
    assert dealer.address == "5070 Wilshire Blvd"
    assert dealer.city == "Los Angeles"
    assert dealer.state == "CA"
    assert dealer.zip == "90036"
    assert dealer.phone == "+13105550100"
    assert dealer.geo.precision == "EXACT"
    assert dealer.geo.lat == pytest.approx(34.061833)
    assert dealer.geo.lon == pytest.approx(-118.339477)

    v1 = by_vin["WBY73AW08RFR82341"]
    assert v1.drivetrain == "AWD"
    assert v1.drivetrain_label == "AWD xDrive"
    assert v1.exterior_color == "Blue"
    assert v1.interior_color == "Beige"
    assert v1.availability.status == "IN_STOCK"
    assert v1.links.dealer_vehicle_page is None
    assert v1.upstream_days_on_lot is None

    v2 = by_vin["WBY73AW08RFR82342"]
    assert v2.drivetrain == "AWD"
    assert v2.drivetrain_label == "xDrive"
    assert v2.exterior_color is None
    assert v2.interior_color is None
    assert v2.msrp is None
    assert v2.availability.status == "IN_TRANSIT"
    assert v2.availability.label == "Arriving Soon"
    assert v2.dealer_code == "bmw:99999"

    assert by_vin["WBY73AW08RFR82343"].availability.status == "IN_TRANSIT"
    assert by_vin["WBY73AW08RFR82344"].availability.status == "IN_PRODUCTION"
    assert by_vin["WBY73AW08RFR82344"].availability.label == "In Production"
    assert by_vin["WBY73AW08RFR82345"].availability.status == "IN_PRODUCTION"
    assert by_vin["WBY73AW08RFR82346"].availability.status == "UNKNOWN"
    assert by_vin["WBY73AW08RFR82348"].model_year == 2028

    drift_kinds = {ev["driftKind"] for ev in drift.events}
    assert "UNMAPPED_STATUS_CODE" in drift_kinds
    assert "UNLISTED_MODEL_YEAR" in drift_kinds


def test_bmw_malformed_followup_page_and_row_edge_cases(catalog: Catalog) -> None:
    make = catalog.make("bmw")
    assert make is not None
    i5 = make.model("i5")
    assert i5 is not None
    adapter = BmwAdapter(page_size=2)
    q = AdapterQuery(model=i5, years=(2026, 2027), zip="90210", radius_mi=50)

    assert adapter.parse([], q).vehicles == ()

    p1 = _make_bmw_response(
        [
            _make_bmw_car(vin="BAD", name="Invalid VIN"),
            _make_bmw_car(vin="WBY73AW08RFR82340", modelYear=None),
            _make_bmw_car(
                vin="WBY73AW08RFR82341",
                engineDriveType={"name": "FWD"},
                initialCOSYURL=None,
                cosy={"exteriorFrontViewUrlPart": "COSY-EU-100-front-part"},
            ),
            _make_bmw_car(
                vin="WBY73AW08RFR82342",
                engineDriveType={"name": "Quad-Motor Experimental"},
                initialCOSYURL=None,
                cosy={},
            ),
        ],
        dealers=[
            {
                "centerID": "21390",
                "newVehicleSales": [
                    {
                        "dealerName": "BMW of Beverly Hills",
                        "latitude": 34.0618,
                        "longitude": -118.3395,
                        "address": {
                            "lineOne": "5070 Wilshire Blvd",
                            "lineTwo": "Suite 100",
                            "city": "Los Angeles",
                            "state": "CA",
                            "zipcode": "90036",
                        },
                    }
                ],
            }
        ],
        total=6,
    )
    p2_bad = json_upstream_response({"errors": [{"message": "timeout"}]})
    p3_bad_result = json_upstream_response({"data": {"getInventory": {"result": "not-a-list"}}})
    parsed = adapter.parse([p1, p2_bad, p3_bad_result], q)
    assert len(parsed.vehicles) == 2
    assert parsed.vehicles[0].drivetrain == "FWD"
    assert (
        parsed.vehicles[0].media.primary is not None
        and parsed.vehicles[0].media.primary.url
        == "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-front-part"
    )
    assert parsed.vehicles[1].drivetrain == "UNKNOWN"
    assert parsed.vehicles[1].media.primary is None

    drift_kinds = {d.kind for d in parsed.drift}
    assert {
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
        "UNMAPPED_DRIVETRAIN",
        "MALFORMED_PAGE",
    } <= drift_kinds


async def test_bmw_detail_sections_injection_rejection_unlisted_and_slug_inference(
    fixed_clock: FixedClock,
) -> None:
    adapter = BmwAdapter()

    # 1. NFR-003: VIN injection attempts or malformed VINs return None without building any query.
    assert adapter.build_detail_request('WBY73AW08"RFR8234', None) is None
    assert adapter.build_detail_request("WBY73AW08}RFR8234", None) is None
    assert adapter.build_detail_request("WBY73AW08$RFR8234", None) is None
    assert adapter.build_detail_request("WBY73AW08\nRFR8234", None) is None
    assert (
        adapter.build_detail_request("WBY73AW08RFR8234O", None) is None
    )  # 'O' is never a VIN char
    assert adapter.build_detail_request("SHORTVIN", None) is None

    vin = "WBY63HG07VCY49603"
    req = adapter.build_detail_request(vin.lower(), None)
    assert req is not None
    assert req.method == "POST"
    assert req.url == "https://www.bmwusa.com/inventory/graphql"
    assert req.json_body is not None
    assert vin not in req.json_body["query"]
    assert req.json_body["variables"] == {"identifier": vin}

    # 2. Full detail payload parses all DET-003 closed sections in order, deduplicating repeated
    #    packages and never emitting "$NaN" on missing prices.
    detail_payload: dict[str, Any] = {
        "data": {
            "getInventoryByIdentifier": {
                "dealerInfo": [
                    _make_bmw_dealer(
                        "20268",
                        dealerName="Century West BMW",
                        dealerURL="https://www.centurywestbmw.com",
                        phoneNumber="8185550199",
                    )
                ],
                "result": [
                    {
                        "code": "275T",
                        "qualifiedModelCode": "275T",
                        "dealerId": "20268",
                        "dealerLocation": "01",
                        "vin": vin,
                        "baseMsrp": 67100,
                        "totalMsrp": 78100,
                        "destinationAndHandling": 1175,
                        "name": "i5 eDrive40",
                        "powertrain": "Rear-wheel drive",
                        "fuelType": "E",
                        "orderStatus": "1",
                        "orderType": "Priority Stock",
                        "daysOnLot": 9,
                        "dealerEstArrivalDate": "2026-11-21",
                        "technicalText": "Single all-electric motor",
                        "acceleration": 5.4,
                        "horsepower": 335.0,
                        "milesPerGallonEqv": 116.0,
                        "modelYear": 2027,
                        "productionNumber": "6763127",
                        "vehicleDetailsPage": "https://www.centurywestbmw.com/inventory/i5",
                        "initialCOSYURL": "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-front",
                        "interiorCOSYURL": "https://prod.cosy.bmw.cloud/vsr/cosySec?COSY-EU-100-interior",
                        "cosy": {
                            "driverSideViewUrlPart": "COSY-EU-100-side",
                            "exteriorRearViewUrlPart": "COSY-EU-100-rear",
                            "dashboardViewUrlPart": "COSY-EU-100-dash",
                        },
                        "series": {"code": "i5", "name": "5 Series"},
                        "bodyStyle": {"code": "02", "name": "Sedan"},
                        "engineDriveType": {"code": "HR", "name": "RWD/sDrive"},
                        "options": [
                            {
                                "name": "Black Sapphire Metallic",
                                "code": "P0475",
                                "price": 650,
                                "isPaint": True,
                                "isUpholstery": False,
                                "isPackage": False,
                                "isAccessory": False,
                            },
                            {
                                "name": "Black M Veganza/Alcantara",
                                "code": "FKTSW",
                                "price": 0,
                                "isPaint": False,
                                "isUpholstery": True,
                                "isPackage": False,
                                "isAccessory": False,
                            },
                            # Duplicate package rows (as seen in live BMW GraphQL responses)
                            {
                                "name": "Premium Package",
                                "code": "S0ZPP",
                                "price": 2250,
                                "isPaint": False,
                                "isUpholstery": False,
                                "isPackage": True,
                                "isAccessory": False,
                            },
                            {
                                "name": "Premium Package",
                                "code": "S0ZPP",
                                "price": 2250,
                                "isPaint": False,
                                "isUpholstery": False,
                                "isPackage": True,
                                "isAccessory": False,
                            },
                            {
                                "name": "All-Weather Floor Mats",
                                "code": "S0ZAW",
                                "price": 245,
                                "isPaint": False,
                                "isUpholstery": False,
                                "isPackage": False,
                                "isAccessory": True,
                            },
                            {
                                "name": '20" M Aero Wheels',
                                "code": "S03GQ",
                                "price": 800,
                                "isPaint": False,
                                "isUpholstery": False,
                                "isPackage": False,
                                "isAccessory": False,
                            },
                            {
                                "name": "Heated Steering Wheel",
                                "code": "S0248",
                                "price": 0,
                                "isPaint": False,
                                "isUpholstery": False,
                                "isPackage": False,
                                "isAccessory": False,
                            },
                        ],
                    }
                ],
            }
        }
    }

    def _handler(_r: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        return json_upstream_response(detail_payload)

    transport = RecordingTransport(_handler)
    parsed_detail = await adapter.detail(vin, None, transport=transport, clock=fixed_clock)
    assert parsed_detail is not None
    assert parsed_detail.not_listed is False
    assert parsed_detail.model_slug == "i5"
    assert parsed_detail.vehicle is not None
    assert parsed_detail.vehicle.vin == vin
    assert parsed_detail.links.dealer_vehicle_page == "https://www.centurywestbmw.com/inventory/i5"
    assert parsed_detail.media is not None
    assert parsed_detail.media.angles is not None
    assert len(parsed_detail.media.angles) == 4

    # Closed DET-003 section ordering and no "$NaN" values.
    allowed_order = [
        "Pricing",
        "Performance",
        "Drivetrain & range",
        "Options & packages",
        "Order & production",
        "Logistics",
        "Specs & warranty",
        "Dealer",
    ]
    seen_sections: list[str] = []
    for item in parsed_detail.items:
        assert "$NaN" not in item.value
        assert item.section is not None
        if not seen_sections or seen_sections[-1] != item.section:
            seen_sections.append(item.section)
    assert seen_sections == [s for s in allowed_order if s in seen_sections]

    by_label = {(it.section, it.label): it.value for it in parsed_detail.items}
    assert by_label[("Pricing", "Base MSRP")] == "$67,100"
    assert by_label[("Pricing", "Destination and Handling")] == "$1,175"
    assert by_label[("Pricing", "Total MSRP")] == "$78,100"
    assert by_label[("Performance", "Horsepower")] == "335 hp"
    assert by_label[("Performance", "0-60 mph")] == "5.4 sec"
    assert by_label[("Drivetrain & range", "Drivetrain")] == "RWD sDrive"
    assert by_label[("Drivetrain & range", "EPA Est. Combined")] == "116 MPGe"
    assert by_label[("Drivetrain & range", "Powertrain")] == "Rear-wheel drive"
    assert by_label[("Drivetrain & range", "Fuel")] == "Electric"
    assert by_label[("Order & production", "Production Number")] == "6763127"
    assert by_label[("Order & production", "Model Code")] == "275T"
    assert by_label[("Order & production", "Paint Code")] == "P0475"
    assert by_label[("Order & production", "Upholstery Code")] == "FKTSW"
    assert by_label[("Order & production", "Body Style")] == "Sedan"
    assert by_label[("Logistics", "Inventory Status")] == "At Dealership"
    assert by_label[("Logistics", "Days on Lot")] == "9"
    assert by_label[("Logistics", "Order Type")] == "Priority Stock"
    assert by_label[("Dealer", "Dealer Name")] == "Century West BMW"
    assert by_label[("Dealer", "Phone")] == "(818) 555-0199"

    pkg_items = [
        it.value
        for it in parsed_detail.items
        if it.section == "Options & packages" and it.label == "Package"
    ]
    assert pkg_items == ["Premium Package: $2,250"]

    # 3. Missing prices never emit "$NaN", and series code "9" infers slug "ix".
    no_price_car = dict(detail_payload["data"]["getInventoryByIdentifier"]["result"][0])
    no_price_car.update(
        {
            "baseMsrp": None,
            "totalMsrp": "",
            "destinationAndHandling": 0,
            "series": {"code": "9", "name": "i Series"},
            "name": "iX xDrive50",
        }
    )
    no_price_resp = json_upstream_response(
        {"data": {"getInventoryByIdentifier": {"dealerInfo": [], "result": [no_price_car]}}}
    )
    np_detail = adapter.parse_detail(vin, no_price_resp)
    assert np_detail.not_listed is False
    assert np_detail.model_slug == "ix"
    assert all(it.section != "Pricing" for it in np_detail.items)

    # 4. Unlisted VIN conditions (404, empty result, live BMW INTERNAL_ERROR, VIN mismatch) -> not_listed.
    assert adapter.parse_detail(vin, UpstreamResponse(404, {}, b"")).not_listed is True
    assert (
        adapter.parse_detail(
            vin, json_upstream_response({"data": {"getInventoryByIdentifier": {"result": []}}})
        ).not_listed
        is True
    )
    assert (
        adapter.parse_detail(
            vin,
            json_upstream_response(
                {
                    "errors": [
                        {
                            "message": "INTERNAL_ERROR for 494580c5-4b92-ce77-36c3-e7153836602a",
                            "path": ["getInventoryByIdentifier"],
                            "extensions": {"classification": "INTERNAL_ERROR"},
                        }
                    ]
                }
            ),
        ).not_listed
        is True
    )
    assert adapter.parse_detail("WBY73AW08RFR82340", no_price_resp).not_listed is True

    # 5. Non-200 HTTP errors and genuine GraphQL validation errors raise upstream errors.
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(vin, UpstreamResponse(503, {}, b"Service Unavailable"))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            json_upstream_response(
                {
                    "errors": [
                        {
                            "message": "Validation error of type FieldUndefined",
                            "extensions": {"classification": "ValidationError"},
                        }
                    ]
                }
            ),
        )


def test_bmw_graphql_error_guard_not_listed_vs_upstream_failure() -> None:
    """Consumer-visible split: only BMW's genuine ``INTERNAL_ERROR`` on the VIN field means the VIN is
    unlisted (route -> 404 ``VIN_NOT_LISTED``); every other GraphQL failure must raise an upstream
    error (route -> 502 ``UPSTREAM_ERROR``) instead of a bogus "no longer listed"."""
    adapter = BmwAdapter()
    vin = "WBY63HG07VCY49603"
    unlisted_error: dict[str, Any] = {
        "message": "INTERNAL_ERROR for 494580c5-4b92-ce77-36c3-e7153836602a",
        "locations": [{"line": 2, "column": 3}],
        "path": ["getInventoryByIdentifier"],
        "extensions": {"classification": "INTERNAL_ERROR"},
    }

    # Recorded vin_not_found.json shape -> not_listed (consumer sees VIN_NOT_LISTED).
    assert (
        adapter.parse_detail(vin, json_upstream_response({"errors": [unlisted_error]})).not_listed
        is True
    )
    # Same VIN field path but a non-INTERNAL_ERROR classification -> upstream error, never a 404.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            json_upstream_response(
                {
                    "errors": [
                        {
                            "message": "Validation error of type FieldUndefined",
                            "path": ["getInventoryByIdentifier"],
                            "extensions": {"classification": "ValidationError"},
                        }
                    ]
                }
            ),
        )
    # A mixed error list (unlisted-shaped entry plus an unrelated failure) is an upstream error.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            json_upstream_response({"errors": [unlisted_error, {"message": "upstream timeout"}]}),
        )
    # A deeper path (["getInventoryByIdentifier", "vin"]) is not the unlisted-VIN shape.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            json_upstream_response(
                {
                    "errors": [
                        {
                            "message": "boom",
                            "path": ["getInventoryByIdentifier", "vin"],
                            "extensions": {"classification": "INTERNAL_ERROR"},
                        }
                    ]
                }
            ),
        )
    # A 200 text/html anti-bot challenge body is never JSON -> upstream error, never a 404.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            UpstreamResponse(200, {"content-type": "text/html"}, b"<html>Access Denied</html>"),
        )


def test_bmw_next_requests_computed_pages_and_request_cap(catalog: Catalog) -> None:
    """Consumer-visible pagination: follow-up pages come from ``totalPages`` or, when the upstream
    omits it, are recomputed from ``numberOfFilteredVehicles``; both are bounded by the page budget
    and the adapter's request policy, and every follow-up stays parameterized (variables only)."""
    make = catalog.make("bmw")
    assert make is not None
    i5 = make.model("i5")
    assert i5 is not None
    q = AdapterQuery(model=i5, years=(2025, 2026, 2027), zip="90210", radius_mi=50)
    adapter = BmwAdapter(page_size=24)

    def _page_indices(total_pages: Any, count: int, *, max_pages: int) -> list[int]:
        resp = json_upstream_response(
            {
                "data": {
                    "getInventory": {
                        "numberOfFilteredVehicles": count,
                        "pageNumber": 1,
                        "totalPages": total_pages,
                        "result": [],
                        "dealerInfo": [],
                    }
                }
            }
        )
        follow = adapter.next_requests(resp, q, max_pages=max_pages)
        return [r.json_body["variables"]["pagination"]["pageIndex"] for r in follow if r.json_body]

    # totalPages omitted (None): recompute from the reported count (120 / 24 -> 5 pages).
    assert _page_indices(None, 120, max_pages=50) == [2, 3, 4, 5]
    # The page budget bounds the follow-ups (never fetches beyond max_pages total pages).
    assert _page_indices(100, 2400, max_pages=4) == [2, 3, 4]
    # policy.max_requests_per_search (50) bounds an unbounded upstream page count.
    assert _page_indices(100, 2400, max_pages=100) == list(range(2, 51))
    # A single page needs no follow-up (count fits the page size, or the recorded empty cassette).
    assert _page_indices(1, 24, max_pages=50) == []
    assert _page_indices(0, 0, max_pages=50) == []

    # Follow-up pages stay parameterized: the searched ZIP appears only in variables.
    first = adapter.next_requests(
        json_upstream_response(
            {
                "data": {
                    "getInventory": {
                        "numberOfFilteredVehicles": 120,
                        "totalPages": 5,
                        "result": [],
                        "dealerInfo": [],
                    }
                }
            }
        ),
        q,
        max_pages=50,
    )[0]
    assert first.json_body is not None
    assert "90210" not in first.json_body["query"]
    assert first.json_body["variables"]["zip"] == "90210"
    assert first.json_body["variables"]["filter"]["series"] == "i5"
