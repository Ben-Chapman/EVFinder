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
    assert variables["pagination"]["pageIndex"] == 1


def test_mini_parse_drops_gas_countryman_rows_and_reports_drift(catalog: Catalog) -> None:
    gas_s = _car(vin="WMZ23GA01S7R00001", code="25GA", fuelType="O")
    jcw = _car(vin="WMZ33GA02S7R00002", code="25JW", fuelType=None)
    wrong_bev = _car(vin="WMZ53GA03S7R00003", code="25XX")  # BEV, but not the queried model
    parsed = MiniAdapter().parse([_response([_car(), gas_s, jcw, wrong_bev])], _query(catalog))

    assert [v.vin for v in parsed.vehicles] == ["WMZ53GA09S7R64823"]
    non_bev = sorted(d.value for d in parsed.drift if d.kind == "NON_BEV_ROW")
    assert non_bev == ["25GA", "25JW", "25XX"]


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
