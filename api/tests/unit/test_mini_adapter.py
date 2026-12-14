# Copyright (C) 2023 - 2026 Ben Chapman
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""MINI USA adapter (MFR-MINI): BMW Group core config, BEV guard, media, advertised price, detail."""

from __future__ import annotations

from typing import Any

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.mini import MINI_GRAPHQL_URL, MiniAdapter
from evfinder.catalog.models import Catalog, CatalogModel
from evfinder.upstream.types import UpstreamResponse
from tests.conftest import json_upstream_response, load_cassette_bytes

_IMG = "https://mini.assets.shiftdigitalinventory.com/largeimages"


def _countryman(catalog: Catalog) -> CatalogModel:
    make = catalog.make("mini")
    assert make is not None
    model = make.model("countryman-se-all4")
    assert model is not None
    return model


def _query(catalog: Catalog, *, years: tuple[int, ...] = (2025, 2026, 2027)) -> AdapterQuery:
    return AdapterQuery(
        model=_countryman(catalog), years=years, zip="90210", radius_mi=25, geo=None
    )


def _car(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "vin": "WMZ53GA09S7R64823",
        "code": "25MP",
        "fuelType": "E",
        "modelYear": 2025,
        "orderStatus": "1",
        "totalMsrp": 46195,
        "internetPrice": "44195.0",
        "dealerId": "20268",
        "engineDriveType": {"code": "AR", "name": "xDrive"},
        "exteriorColorDescription": "Midnight Black II",
        "vehicleDetailsPage": "https://www.miniuniversalcity.com/inventory/new-2025-countryman",
        "images": f"{_IMG}/A_1.jpg|{_IMG}/A_2.jpg|{_IMG}/A_1.jpg|https://evil.example/x.jpg",
    }
    base.update(overrides)
    return base


def _dealer(center_id: str = "20268") -> dict[str, Any]:
    return {
        "centerID": center_id,
        "newVehicleSales": [
            {
                "dealerName": "MINI of Universal City",
                "distance": "4.5",
                "latitude": "34.1490663",
                "longitude": "-118.3480",
                "dealerURL": "https://www.miniuniversalcity.com",
                "address": [
                    {
                        "lineOne": "3550 Cahuenga Blvd W",
                        "city": "Los Angeles",
                        "state": "CA",
                        "zipcode": "90068",
                    }
                ],
            }
        ],
    }


def _response(cars: list[dict[str, Any]]) -> UpstreamResponse:
    return json_upstream_response(
        {
            "data": {
                "getInventory": {
                    "numberOfFilteredVehicles": len(cars),
                    "pageNumber": 1,
                    "totalPages": 1,
                    "result": cars,
                    "dealerInfo": [_dealer()],
                }
            }
        }
    )


def test_mini_request_uses_typed_variables_model_codes_and_mandatory_pagination(
    catalog: Catalog,
) -> None:
    adapter = MiniAdapter()
    assert isinstance(adapter, Adapter)
    assert adapter.id == "mini"
    assert adapter.capabilities.provides_advertised_price is True
    assert adapter.capabilities.provides_dealer_coordinates is True

    (req,) = adapter.build_requests(_query(catalog, years=(2027, 2025)))
    assert req.method == "POST"
    assert req.url == MINI_GRAPHQL_URL
    assert not {"referer", "origin"} & {h.lower() for h in req.headers}
    body = req.json_body
    assert body is not None
    assert "brand: MI" in body["query"]
    assert "90210" not in body["query"]  # NFR-003: ZIP travels only as a typed variable
    variables = body["variables"]
    assert variables["zip"] == "90210"
    assert variables["filter"]["models"] == ["25MP", "27MP"]
    assert variables["filter"]["fuelTypes"] == ["E"]
    assert variables["filter"]["locatorRange"] == 25
    # New, unsold stock only, as MINI's own client asks (MFR-MINI); ``sold`` is never sent.
    assert variables["filter"]["used"] is False
    assert variables["filter"]["serviceLoaner"] is False
    assert variables["filter"]["excludeStopSale"] is False
    assert variables["filter"]["priorities"] == ["2", "3", "4", "5"]
    assert "sold" not in variables["filter"]
    assert variables["pagination"]["pageIndex"] == 1


def test_mini_parse_keeps_only_new_countryman_se_rows_and_reports_drift_by_kind(
    catalog: Catalog,
) -> None:
    rows = [
        _car(),
        _car(vin="WMZ53GA04S7R00004", fuelType="e"),  # fuel compared case-insensitively
        _car(vin="WMZ23GA01S7R00001", code="25GA", fuelType="O"),  # gas Countryman S
        _car(vin="WMZ33GA02S7R00002", code="25JW", fuelType=None),  # JCW, no fuel reported
        _car(vin="WMZ53GA03S7R00003", code="25XX"),  # BEV, unknown model code
        _car(vin="WMZ53GA05S7R00005", code=None),  # BEV, no model code
        _car(vin="WMZ53GA06S7R00006", used=True),
        _car(vin="WMZ53GA07S7R00007", serviceloaner=True),
        _car(vin="WMZ53GA08S7R00008", priorityCode="1"),  # customer-sold order
    ]
    parsed = MiniAdapter().parse([_response(rows)], _query(catalog))

    assert [v.vin for v in parsed.vehicles] == ["WMZ53GA09S7R64823", "WMZ53GA04S7R00004"]
    kinds = sorted((d.kind, d.value) for d in parsed.drift if d.kind.endswith("_ROW"))
    assert kinds == [
        ("NON_BEV_ROW", "25GA"),
        ("NON_BEV_ROW", "25JW"),
        ("NOT_NEW_STOCK_ROW", "25MP"),
        ("NOT_NEW_STOCK_ROW", "25MP"),
        ("NOT_NEW_STOCK_ROW", "25MP"),
        ("WRONG_MODEL_ROW", "25XX"),
        ("WRONG_MODEL_ROW", "unknown"),
    ]


def _detail_response(item: dict[str, Any]) -> UpstreamResponse:
    return json_upstream_response(
        {"data": {"getInventoryByIdentifier": {"result": [item], "dealerInfo": [_dealer()]}}}
    )


@pytest.mark.parametrize(
    ("item", "kind"),
    [
        ({"code": "25GA", "fuelType": "O"}, "NON_BEV_ROW"),  # gas Countryman S
        ({"code": "25JW", "fuelType": None}, "NON_BEV_ROW"),  # JCW
        ({"code": "275T", "fuelType": "E"}, "WRONG_MODEL_ROW"),  # a BMW i5 code
        ({"code": None, "fuelType": "E"}, "WRONG_MODEL_ROW"),
        ({"used": True}, "NOT_NEW_STOCK_ROW"),
    ],
)
@pytest.mark.parametrize("with_model", [True, False])
def test_mini_vin_detail_lists_only_new_countryman_se(
    catalog: Catalog, item: dict[str, Any], kind: str, with_model: bool
) -> None:
    vin = "WMZ23GA01S7R00001"
    model = _countryman(catalog) if with_model else None
    parsed = MiniAdapter().parse_detail(vin, _detail_response(_car(vin=vin, **item)), model=model)
    assert parsed.not_listed is True
    assert parsed.vehicle is None
    assert [d.kind for d in parsed.drift] == [kind]


def test_mini_reports_no_days_on_lot_even_when_upstream_sends_one(catalog: Catalog) -> None:
    (vehicle,) = MiniAdapter().parse([_response([_car(daysOnLot=12)])], _query(catalog)).vehicles
    assert vehicle.upstream_days_on_lot is None


def test_mini_row_maps_advertised_price_photos_dealer_coordinates_and_vdp(
    catalog: Catalog,
) -> None:
    (vehicle,) = MiniAdapter().parse([_response([_car()])], _query(catalog)).vehicles

    assert vehicle.msrp == 46195
    assert vehicle.advertised_price == 44195
    assert vehicle.trim is None  # ``name`` is the model itself; never shown twice
    assert vehicle.drivetrain == "AWD"
    assert vehicle.availability_status == "IN_STOCK"
    assert vehicle.media.hotlink_only is True
    assert vehicle.media.primary is not None
    assert vehicle.media.primary.url == f"{_IMG}/A_1.jpg"
    assert vehicle.media.primary.kind == "PHOTO"
    assert vehicle.links.dealer_vehicle_page == (
        "https://www.miniuniversalcity.com/inventory/new-2025-countryman"
    )
    assert vehicle.dealer is not None
    assert vehicle.dealer.name == "MINI of Universal City"
    assert vehicle.dealer.lat == pytest.approx(34.1490663)
    assert vehicle.dealer.lon == pytest.approx(-118.348)


def test_mini_internet_price_equal_to_msrp_is_still_the_advertised_price(
    catalog: Catalog,
) -> None:
    row = _car(internetPrice="46195.0")
    (vehicle,) = MiniAdapter().parse([_response([row])], _query(catalog)).vehicles
    assert vehicle.advertised_price == vehicle.msrp == 46195


@pytest.mark.parametrize("price", ["0.0", None, "", "-1"])
def test_mini_missing_or_zero_internet_price_is_not_advertised(
    catalog: Catalog, price: Any
) -> None:
    (vehicle,) = (
        MiniAdapter().parse([_response([_car(internetPrice=price)])], _query(catalog)).vehicles
    )
    assert vehicle.advertised_price is None
    assert vehicle.msrp == 46195


def test_mini_detail_cassette_parses_with_photo_angles_and_unlisted_vin() -> None:
    adapter = MiniAdapter()
    req = adapter.build_detail_request("wmz53ga09s7r64823", None)
    assert req is not None and req.json_body is not None
    assert req.json_body["variables"] == {"identifier": "WMZ53GA09S7R64823"}
    assert "WMZ53GA09S7R64823" not in req.json_body["query"]

    found = adapter.parse_detail(
        "WMZ53GA09S7R64823",
        UpstreamResponse(200, {}, load_cassette_bytes("mini/vin_detail.json")),
    )
    assert found.not_listed is False
    assert found.model_slug == "countryman-se-all4"
    assert found.vehicle is not None and found.vehicle.vin == "WMZ53GA09S7R64823"
    assert found.media is not None and found.media.primary is not None
    assert found.media.primary.url.startswith(f"{_IMG}/")
    assert found.media.angles

    missing = adapter.parse_detail(
        "WMZ53GA00S7R00000",
        UpstreamResponse(200, {}, load_cassette_bytes("mini/vin_not_found.json")),
    )
    assert missing.not_listed is True
    assert missing.vehicle is None
