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

"""Unit tests for the Nissan USA GraphQL inventory and VIN-detail adapter ([UPS-001], [UPS-002], [UPS-010], [UPS-011])."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import MALFORMED_PAGE, AdapterQuery
from evfinder.adapters.nissan import (
    DEFAULT_NISSAN_PAGE_SIZE,
    MAX_NISSAN_PAGE_SIZE,
    MAX_NISSAN_PAGES,
    NISSAN_GRAPHQL_URL,
    NissanAdapter,
)
from evfinder.catalog.models import CatalogModel
from evfinder.schemas.models import Geo
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.support.adapter_contract import (
    assert_adapter_headers_compliant,
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
)
from tests.support.cassettes import read_cassette

_GEO_90210 = Geo(lat=34.1030032, lon=-118.4104684, precision="ZIP")


def _leaf_model() -> CatalogModel:
    return CatalogModel(
        make_slug="nissan",
        slug="leaf",
        display_name="LEAF",
        body_style="Hatchback",
        lifecycle="active",
        commercial=False,
        supported_years=(2025, 2026),
        aliases=("leaf", "nissan leaf"),
        showcase=(),
        enabled=True,
        upstream={"modelName": "Nissan LEAF"},
    )


def _ariya_model() -> CatalogModel:
    return CatalogModel(
        make_slug="nissan",
        slug="ariya",
        display_name="ARIYA",
        body_style="SUV",
        lifecycle="winding-down",
        commercial=False,
        supported_years=(2025,),
        aliases=("ariya", "nissan ariya"),
        showcase=(),
        enabled=True,
        upstream={"modelName": "Nissan ARIYA"},
    )


def _query(
    model: CatalogModel | None = None,
    *,
    years: tuple[int, ...] | None = None,
    zip_code: str = "90210",
    radius_mi: int = 100,
    geo: Geo | None = _GEO_90210,
) -> AdapterQuery:
    m = model or _leaf_model()
    return AdapterQuery(
        model=m,
        years=years if years is not None else m.supported_years,
        zip=zip_code,
        radius_mi=radius_mi,
        geo=geo,
    )


def _json_response(payload: dict[str, Any], *, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


def _leaf_vehicle_row() -> dict[str, Any]:
    return {
        "vin": "JN1AZ2CA8TM302856",
        "exactMatch": False,
        "modelCode": "30274",
        "modelYear": "2026",
        "modelName": "Nissan LEAF",
        "gradeName": "SV+",
        "versionName": "75 kWh lithium-ion battery",
        "price": 37070.0,
        "priceWithoutFeesLevies": 37070.0,
        "destinationHandlingCharge": 1495.0,
        "locationStatus": "On the lot",
        "etaTargetDate": "06/02/26",
        "engine": {
            "driveTrain": "FWD",
            "fuelType": "Electric",
            "power": "160 kW electric motor",
            "fuelEconomy": (
                "122 City MPGe [[2026_LEAF_1671]] / 105 Highway MPGe [[2026_LEAF_1671]]"
            ),
        },
        "details": [
            {"id": "1-dt", "type": "drivetrain", "value": "FWD"},
            {"id": "1-tr", "type": "transmission", "value": "Single-speed reduction gear"},
        ],
        "options": [
            {"value": "Protection Package", "price": 410.0, "category": "Accessory"},
            {"value": "CCS Adapter", "price": 170.0, "category": "Accessory"},
        ],
        "fullColour": {"id": "GAT", "label": "Black Diamond Pearl", "price": 0.0},
        "upholstery": {"id": "G", "label": "Black Leather", "price": 0.0, "hexCode": None},
        "windowStickerURI": "https://www.nissanusa.com/vps/JN1AZ2CA8TM302856",
        "csEntryURL": None,
        "ecomURI": None,
        "fallbackExteriorImage": {
            "srcSet": {
                "small": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2026/nissan-leaf/2026-nissan-nissan-leaf-17216-exterior-gat.png.ximg.s_12_h.smart.png",
                "medium": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2026/nissan-leaf/2026-nissan-nissan-leaf-17216-exterior-gat.png.ximg.m_6_h.smart.png",
                "large": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2026/nissan-leaf/2026-nissan-nissan-leaf-17216-exterior-gat.png.ximg.l_6_h.smart.png",
            }
        },
        "fallbackInteriorImage": {
            "srcSet": {
                "large": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2026/nissan-leaf/2026-nissan-nissan-leaf-17216-interior-glth.png.ximg.l_6_h.smart.png",
            }
        },
        "dealer": {
            "id": "NNA6125",
            "name": "NISSAN OF VAN NUYS",
            "address": {
                "addressLine1": "5425 VAN NUYS BOULEVARD",
                "addressLine2": "",
                "postalCode": "91401",
                "city": "SHERMAN OAKS",
                "stateCode": "CA",
                "state": "California",
            },
            "websiteURL": "https://www.nissanofvannuys.com",
            "inventoryWebsiteURL": "https://www.nissanofvannuys.com/inventory/?model=leaf",
            "distance": {"km": 8.163981, "miles": 5.072861},
            "geolocation": {"latitude": 34.1687472, "longitude": -118.449258},
        },
    }


def _leaf_fixture_payload(*, total_matches: int = 73) -> dict[str, Any]:
    """Hand-checked, scrubbed fixture matching Nissan's live ``getInventory`` LEAF payload."""
    return {
        "data": {
            "Inventory": {
                "getInventory": {
                    "searchRadius": 100,
                    "totalMatches": total_matches,
                    "exactMatches": 0,
                    "closeMatches": total_matches,
                    "offset": 12 if total_matches > 12 else None,
                    "models": [
                        _leaf_vehicle_row(),
                        {
                            "vin": "JN1AZ2EB3TM304827",
                            "exactMatch": False,
                            "modelCode": "30274",
                            "modelYear": "2026",
                            "modelName": "Nissan LEAF",
                            "gradeName": "Platinum+",
                            "versionName": "75 kWh lithium-ion battery",
                            "price": 43920.0,
                            "priceWithoutFeesLevies": 43920.0,
                            "destinationHandlingCharge": 1495.0,
                            "locationStatus": "In Transit",
                            "etaTargetDate": "01/15/27",
                            "engine": {
                                "driveTrain": "FWD",
                                "fuelType": "Electric",
                                "power": "160 kW electric motor",
                            },
                            "details": [{"id": "2-dt", "type": "drivetrain", "value": "FWD"}],
                            "fullColour": {
                                "id": "XKJ",
                                "label": "Everest White Pearl TriCoat / Super Black Two-tone",
                                "price": 0.0,
                            },
                            "upholstery": {
                                "id": "G",
                                "label": "Charcoal TailorFit® with Steel Blue Accents",
                                "price": 0.0,
                                "hexCode": "#2a2c2e",
                            },
                            "windowStickerURI": "https://www.nissanusa.com/vps/JN1AZ2EB3TM304827",
                            "csEntryURL": "https://www.glendalenissanla.com/vehicle/JN1AZ2EB3TM304827",
                            "ecomURI": "https://shop.nissanusa.com/JN1AZ2EB3TM304827",
                            "fallbackExteriorImage": {
                                "srcSet": {
                                    "large": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2026/nissan-leaf/2026-nissan-nissan-leaf-17316-exterior-xkj.png.ximg.l_6_h.smart.png",
                                }
                            },
                            "dealer": {
                                "id": "NNA5788",
                                "name": "GLENDALE NISSAN",
                                "address": {
                                    "addressLine1": "727 S BRAND BLVD",
                                    "addressLine2": "",
                                    "postalCode": "91204",
                                    "city": "GLENDALE",
                                    "stateCode": "CA",
                                },
                                "websiteURL": "https://www.glendalenissanla.com",
                                "distance": {"km": 14.742162, "miles": 9.160352},
                                "geolocation": {
                                    "latitude": 34.1370546,
                                    "longitude": -118.2554113,
                                },
                            },
                        },
                    ],
                }
            }
        }
    }


def _ariya_fixture_payload() -> dict[str, Any]:
    """Hand-checked, scrubbed fixture matching Nissan's live ``getInventory`` ARIYA payload."""
    return {
        "data": {
            "Inventory": {
                "getInventory": {
                    "searchRadius": 100,
                    "totalMatches": 1,
                    "exactMatches": 0,
                    "closeMatches": 1,
                    "offset": None,
                    "models": [
                        {
                            "vin": "JN8DF0BF3SM761560",
                            "exactMatch": False,
                            "modelCode": "30101",
                            "modelYear": "2025",
                            "modelName": "Nissan ARIYA",
                            "gradeName": "EVOLVE+ Dual Motor e-4ORCE® AWD",
                            "versionName": "Estimated Range: Up to 272 Miles",
                            "price": 47075.0,
                            "priceWithoutFeesLevies": 47075.0,
                            "destinationHandlingCharge": 1390.0,
                            "locationStatus": "On the lot",
                            "etaTargetDate": "06/02/26",
                            "engine": {
                                "driveTrain": "AWD",
                                "fuelType": "Electric",
                                "power": "290 kW dual electric motor",
                            },
                            "details": [{"id": "3-dt", "type": "drivetrain", "value": "AWD"}],
                            "fullColour": {
                                "id": "XGH",
                                "label": "Two-tone Boulder Gray Pearl / Black Diamond Pearl",
                                "price": 0.0,
                            },
                            "upholstery": {
                                "id": "G",
                                "label": "Charcoal Leatherette",
                                "price": 0.0,
                                "hexCode": None,
                            },
                            "windowStickerURI": "https://www.nissanusa.com/vps/JN8DF0BF3SM761560",
                            "csEntryURL": None,
                            "ecomURI": None,
                            "fallbackExteriorImage": {
                                "srcSet": {
                                    "large": "https://www.nissanusa.com/content/dam/Nissan/us/assets/2025/nissan-ariya/2025-nissan-nissan-ariya-24315-exterior-xgh.png.ximg.l_6_h.smart.png",
                                }
                            },
                            "dealer": {
                                "id": "NNA6076",
                                "name": "CARSON NISSAN",
                                "address": {
                                    "addressLine1": "1505 E 223RD STREET",
                                    "addressLine2": "",
                                    "postalCode": "90746",
                                    "city": "CARSON",
                                    "stateCode": "CA",
                                },
                                "websiteURL": "https://www.carsonnissan.com",
                                "distance": {"km": 34.467097, "miles": 21.416854},
                                "geolocation": {
                                    "latitude": 33.8250377,
                                    "longitude": -118.2455427,
                                },
                            },
                        }
                    ],
                }
            }
        }
    }


def test_nissan_adapter_protocol_policy_and_challenge_guard() -> None:
    adapter = NissanAdapter()
    assert_adapter_protocol_and_metadata(adapter)
    assert adapter.capabilities.needs_geo is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.supports_vin_only_detail is True
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.has_window_sticker is True
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.totals_allowed is True
    assert adapter.policy.forward_user_agent is True
    assert adapter.policy.terms_reviewed_at == date(2026, 12, 14)

    q = _query()
    reqs = adapter.build_requests(q)
    assert len(reqs) == 1
    assert reqs[0].forward_user_agent is True
    assert_adapter_headers_compliant(adapter, reqs)
    assert_adapter_rejects_challenge_html(adapter, q)


def test_nissan_build_requests_direct_and_relayed() -> None:
    q = _query(radius_mi=500)
    direct = NissanAdapter()
    (req,) = direct.build_requests(q)
    assert req.method == "POST"
    assert req.url == NISSAN_GRAPHQL_URL
    assert RELAY_KEY_HEADER not in req.headers
    assert req.json_body is not None
    assert req.json_body["operationName"] == "getInventory"
    variables = req.json_body["variables"]
    assert variables["market"] == {
        "lang": "en",
        "region": "us",
        "brand": "nissan",
        "application": "inventory",
    }
    assert variables["location"] == {
        "latitude": _GEO_90210.lat,
        "longitude": _GEO_90210.lon,
        "postalCode": "90210",
    }
    assert variables["radius"] == 250
    assert variables["sortMode"] == "relevance"
    assert variables["pagination"] == {"offset": 0, "limit": DEFAULT_NISSAN_PAGE_SIZE}
    assert variables["modelNames"] == ["Nissan LEAF"]

    relayed = NissanAdapter(
        relay=UpstreamRelay(url="https://relay.example.workers.dev", key="k-123")
    )
    (rreq,) = relayed.build_requests(q)
    assert rreq.url == "https://relay.example.workers.dev/nissan/graphql"
    assert rreq.headers[RELAY_KEY_HEADER] == "k-123"
    assert rreq.forward_user_agent is True

    cfg = Settings(
        env="test",
        edge_auth_enabled=False,
        relay_url="https://relay.example.workers.dev",
        relay_key=SecretStr("cfg-secret"),
    )
    from_cfg = NissanAdapter.from_settings(cfg)
    (creq,) = from_cfg.build_requests(q)
    assert creq.url == "https://relay.example.workers.dev/nissan/graphql"
    assert creq.headers[RELAY_KEY_HEADER] == "cfg-secret"


def test_nissan_build_requests_validation() -> None:
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=MAX_NISSAN_PAGE_SIZE + 1)

    adapter = NissanAdapter()
    with pytest.raises(ValueError, match="geo coordinates"):
        adapter.build_requests(_query(geo=None))

    no_name_model = CatalogModel(
        make_slug="nissan",
        slug="leaf",
        display_name="LEAF",
        body_style="Hatchback",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
        aliases=(),
        showcase=(),
        enabled=True,
        upstream={},
    )
    with pytest.raises(ValueError, match="modelName"):
        adapter.build_requests(_query(model=no_name_model))


def test_nissan_next_requests_pagination_and_page_cap() -> None:
    adapter = NissanAdapter()
    q = _query()

    assert adapter.next_requests(_json_response(_ariya_fixture_payload()), q, max_pages=50) == []

    follow_ups = adapter.next_requests(
        _json_response(_leaf_fixture_payload(total_matches=73)), q, max_pages=50
    )
    assert [r.json_body["variables"]["pagination"] for r in follow_ups if r.json_body] == [
        {"offset": 12, "limit": 12},
        {"offset": 24, "limit": 12},
        {"offset": 36, "limit": 12},
        {"offset": 48, "limit": 12},
        {"offset": 60, "limit": 12},
        {"offset": 72, "limit": 12},
    ]

    capped = adapter.next_requests(
        _json_response(_leaf_fixture_payload(total_matches=250)), q, max_pages=50
    )
    assert len(capped) == MAX_NISSAN_PAGES - 1
    assert capped[-1].json_body is not None
    assert capped[-1].json_body["variables"]["pagination"]["offset"] == (MAX_NISSAN_PAGES - 1) * 12

    tight = adapter.next_requests(
        _json_response(_leaf_fixture_payload(total_matches=250)), q, max_pages=3
    )
    assert len(tight) == 2


def test_nissan_parse_leaf_and_ariya_fixtures() -> None:
    adapter = NissanAdapter()

    leaf_parsed = adapter.parse([_json_response(_leaf_fixture_payload(total_matches=73))], _query())
    assert leaf_parsed.total_reported == 73
    assert leaf_parsed.total_pages == 7
    assert leaf_parsed.window_capped is False
    assert leaf_parsed.drift == ()
    assert len(leaf_parsed.vehicles) == 2

    v0, v1 = leaf_parsed.vehicles
    assert v0.vin == "JN1AZ2CA8TM302856"
    assert v0.model_year == 2026
    assert v0.trim == "SV+"
    assert v0.exterior_color == "Black Diamond Pearl"
    assert v0.interior_color == "Black Leather"
    assert v0.drivetrain == "FWD"
    assert v0.drivetrain_label == "Front-Wheel Drive"
    assert v0.msrp == 37070.0
    assert v0.advertised_price is None
    assert v0.availability_status == "IN_STOCK"
    assert v0.availability_label == "On the lot"
    # Stale etaTargetDate on "On the lot" must not be exposed.
    assert v0.availability_date is None
    assert v0.distance_miles == 5.07
    assert v0.dealer is not None
    assert v0.dealer.raw_code == "NNA6125"
    assert v0.dealer.name == "NISSAN OF VAN NUYS"
    assert v0.dealer.city == "SHERMAN OAKS"
    assert v0.dealer.state == "CA"
    assert v0.dealer.zip == "91401"
    assert v0.dealer.lat == pytest.approx(34.1687472)
    assert v0.dealer.lon == pytest.approx(-118.449258)
    assert v0.media.hotlink_only is True
    assert v0.media.primary is not None
    assert v0.media.primary.url.startswith("https://www.nissanusa.com/content/dam/")
    assert v0.links.window_sticker == "https://www.nissanusa.com/vps/JN1AZ2CA8TM302856"
    assert v0.detail_ref is not None

    assert v1.vin == "JN1AZ2EB3TM304827"
    assert v1.trim == "Platinum+"
    assert v1.availability_status == "IN_TRANSIT"
    assert v1.availability_date == date(2027, 1, 15)
    assert v1.interior_swatch_hex == "#2a2c2e"
    assert (
        v1.links.dealer_vehicle_page == "https://www.glendalenissanla.com/vehicle/JN1AZ2EB3TM304827"
    )
    assert v1.links.online_sales == "https://shop.nissanusa.com/JN1AZ2EB3TM304827"

    ariya_parsed = adapter.parse(
        [_json_response(_ariya_fixture_payload())], _query(model=_ariya_model())
    )
    assert ariya_parsed.total_reported == 1
    assert ariya_parsed.total_pages == 1
    assert len(ariya_parsed.vehicles) == 1
    a0 = ariya_parsed.vehicles[0]
    assert a0.vin == "JN8DF0BF3SM761560"
    assert a0.model_year == 2025
    assert a0.drivetrain == "AWD"
    assert a0.msrp == 47075.0
    assert a0.dealer is not None
    assert a0.dealer.lat == pytest.approx(33.8250377)
    assert a0.dealer.lon == pytest.approx(-118.2455427)


def test_nissan_parse_drops_non_bev_and_wrong_model_rows_with_drift() -> None:
    payload = _leaf_fixture_payload(total_matches=3)
    models = payload["data"]["Inventory"]["getInventory"]["models"]
    models.append(
        {
            "vin": "1N6AA1R83JN509579",
            "modelCode": "28538",
            "modelYear": "2026",
            "modelName": "Titan",
            "gradeName": "SV",
            "price": 40580.0,
            "locationStatus": "On the lot",
            "engine": {"driveTrain": "4WD", "fuelType": "Gasoline"},
        }
    )
    models.append(
        {
            "vin": "JN8DF0BF3SM761560",
            "modelCode": "30101",
            "modelYear": "2025",
            "modelName": "Nissan ARIYA",
            "gradeName": "EVOLVE+ FWD",
            "price": 47075.0,
            "locationStatus": "On the lot",
            "engine": {"driveTrain": "FWD", "fuelType": "Electric"},
        }
    )

    parsed = NissanAdapter().parse([_json_response(payload)], _query())
    assert [v.vin for v in parsed.vehicles] == ["JN1AZ2CA8TM302856", "JN1AZ2EB3TM304827"]
    drift_kinds = {obs.kind for obs in parsed.drift}
    assert drift_kinds == {"NON_BEV_ROW", "WRONG_MODEL_ROW"}


def test_nissan_parse_empty_errors_and_malformed_followup() -> None:
    adapter = NissanAdapter()
    q = _query()

    assert adapter.parse([], q).vehicles == ()

    empty = _json_response(
        {
            "data": {
                "Inventory": {
                    "getInventory": {
                        "totalMatches": 0,
                        "exactMatches": 0,
                        "closeMatches": 0,
                        "models": [],
                    }
                }
            }
        }
    )
    parsed_empty = adapter.parse([empty], q)
    assert parsed_empty.vehicles == ()
    assert parsed_empty.total_reported == 0
    assert parsed_empty.total_pages == 1

    with pytest.raises(UpstreamPayloadError):
        adapter.parse([_json_response({"errors": [{"message": "Limit exceeded"}]})], q)

    with pytest.raises(UpstreamStatusError):
        adapter.parse([_json_response({}, status_code=500)], q)

    page1 = _json_response(_leaf_fixture_payload(total_matches=24))
    bad_page2 = UpstreamResponse(status_code=200, headers={}, body=b"not-json")
    partial = adapter.parse([page1, bad_page2], q)
    assert len(partial.vehicles) == 2
    assert any(obs.kind == MALFORMED_PAGE and obs.value == "2" for obs in partial.drift)


def test_nissan_vin_detail_listed_unlisted_non_bev_and_outage() -> None:
    adapter = NissanAdapter()
    req = adapter.build_detail_request("jn1az2ca8tm302856", None)
    assert req is not None
    assert req.method == "POST"
    assert req.url == NISSAN_GRAPHQL_URL
    assert req.forward_user_agent is True
    assert req.json_body is not None
    assert req.json_body["operationName"] == "getInventoryVehiclesById"
    assert req.json_body["variables"]["inventoryIds"] == ["JN1AZ2CA8TM302856"]
    assert adapter.build_detail_request("SHORTVIN", None) is None

    # Listed VIN-only detail infers model_slug="leaf", strips footnote markers, emits options + interior angle.
    listed_resp = _json_response(
        {
            "data": {
                "Inventory": {
                    "getInventoryVehiclesById": {
                        "totalMatches": 1,
                        "models": [_leaf_vehicle_row()],
                    }
                }
            }
        }
    )
    detail = adapter.parse_detail("JN1AZ2CA8TM302856", listed_resp)
    assert detail.not_listed is False
    assert detail.model_slug == "leaf"
    assert detail.vehicle is not None
    assert detail.vehicle.distance_miles is None
    assert detail.media is not None
    assert detail.media.angles is not None and len(detail.media.angles) == 1
    labels = {item.label: item.value for item in detail.items}
    assert labels["Destination and Handling"] == "$1,495"
    assert labels["Total MSRP"] == "$37,070"
    assert labels["Motor"] == "160 kW electric motor"
    assert labels["Protection Package"] == "$410"
    assert "[[2026_LEAF_1671]]" not in labels["EPA Fuel Economy"]

    # Unlisted VIN ExternalError -> not_listed=True (maps to 404 VIN_NOT_LISTED, not 502).
    unlisted_resp = _json_response(
        {
            "data": {"Inventory": None},
            "errors": [
                {
                    "path": ["Inventory", "getInventoryVehiclesById"],
                    "errorType": "ExternalError",
                    "message": "An unrecoverable error occurred with an external service.",
                }
            ],
        }
    )
    unlisted = adapter.parse_detail("JN1AZ2CA0TM000000", unlisted_resp)
    assert unlisted.not_listed is True
    assert unlisted.vehicle is None

    # Non-BEV Nissan VIN (e.g. Titan) is rejected as not_listed with drift.
    gas_row = _leaf_vehicle_row()
    gas_row["vin"] = "1N6AA1R83JN509579"
    gas_row["modelName"] = "Titan"
    gas_row["engine"] = {"driveTrain": "4WD", "fuelType": "Gasoline"}
    gas_detail = adapter.parse_detail(
        "1N6AA1R83JN509579",
        _json_response(
            {
                "data": {
                    "Inventory": {
                        "getInventoryVehiclesById": {"totalMatches": 1, "models": [gas_row]}
                    }
                }
            }
        ),
    )
    assert gas_detail.not_listed is True
    assert any(obs.kind == "NON_BEV_ROW" for obs in gas_detail.drift)

    # HTTP 500 outage raises UpstreamStatusError (maps to 502, never fake 404).
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail("JN1AZ2CA8TM302856", _json_response({}, status_code=500))


def test_nissan_widened_nationwide_fallback_emits_empty_without_pagination() -> None:
    """When Nissan widens a zero-match local search to nationwide (searchRadius=0), emit empty and stop."""
    adapter = NissanAdapter()
    q = _query(zip_code="99701", radius_mi=25)
    far_row = _leaf_vehicle_row()
    far_row["dealer"]["distance"] = {"km": 2666.25, "miles": 1656.73}
    widened = _json_response(
        {
            "data": {
                "Inventory": {
                    "getInventory": {
                        "searchRadius": 0,
                        "totalMatches": 498,
                        "exactMatches": 0,
                        "closeMatches": 498,
                        "offset": 12,
                        "models": [far_row],
                    }
                }
            }
        }
    )
    assert adapter.next_requests(widened, q, max_pages=10) == []
    parsed = adapter.parse([widened], q)
    assert parsed.vehicles == ()
    assert parsed.total_reported == 0
    assert parsed.total_pages == 1


def test_nissan_browse_by_model_exact_match_false_contains_only_requested_model() -> None:
    """Browse-by-model responses mark every row exactMatch=False yet carry only LEAF/ARIYA VINs."""
    adapter = NissanAdapter()

    leaf_raw_pages = [
        read_cassette("nissan", "leaf_90210_p1.json"),
        read_cassette("nissan", "leaf_90210_p2.json"),
    ]
    leaf_rows = [
        row
        for raw in leaf_raw_pages
        for row in json.loads(raw)["data"]["Inventory"]["getInventory"]["models"]
    ]
    assert len(leaf_rows) == 24
    assert all(row.get("exactMatch") is False for row in leaf_rows)
    assert {row.get("modelName") for row in leaf_rows} == {"Nissan LEAF"}
    leaf_parsed = adapter.parse(
        [
            UpstreamResponse(
                status_code=200, headers={"content-type": "application/json"}, body=raw
            )
            for raw in leaf_raw_pages
        ],
        _query(model=_leaf_model(), radius_mi=25),
    )
    assert len(leaf_parsed.vehicles) == 24
    assert leaf_parsed.drift == ()
    assert all(v.vin.startswith(("JN1", "1N4")) for v in leaf_parsed.vehicles)

    ariya_raw = read_cassette("nissan", "ariya_90210_p1.json")
    ariya_rows = json.loads(ariya_raw)["data"]["Inventory"]["getInventory"]["models"]
    assert len(ariya_rows) == 3
    assert all(row.get("exactMatch") is False for row in ariya_rows)
    assert {row.get("modelName") for row in ariya_rows} == {"Nissan ARIYA"}
    ariya_resp = UpstreamResponse(
        status_code=200, headers={"content-type": "application/json"}, body=ariya_raw
    )
    ariya_parsed = adapter.parse([ariya_resp], _query(model=_ariya_model(), radius_mi=100))
    assert len(ariya_parsed.vehicles) == 3
    assert ariya_parsed.drift == ()
    assert all(v.vin.startswith("JN8") for v in ariya_parsed.vehicles)

    # Cross-model guard: ARIYA rows fed to a LEAF query are dropped with WRONG_MODEL_ROW drift.
    cross = adapter.parse([ariya_resp], _query(model=_leaf_model(), radius_mi=100))
    assert cross.vehicles == ()
    assert len(cross.drift) == 3
    assert {obs.kind for obs in cross.drift} == {"WRONG_MODEL_ROW"}


def test_nissan_rejects_untrusted_image_and_sticker_hosts() -> None:
    payload = _leaf_fixture_payload(total_matches=1)
    row = payload["data"]["Inventory"]["getInventory"]["models"][0]
    row["fallbackExteriorImage"]["srcSet"] = {
        "large": "https://evil.example.com/leaf.png",
        "medium": "http://www.nissanusa.com/insecure.png",
    }
    row["windowStickerURI"] = "https://evil.example.com/vps/JN1AZ2CA8TM302856"
    payload["data"]["Inventory"]["getInventory"]["models"] = [row]

    parsed = NissanAdapter().parse([_json_response(payload)], _query())
    assert len(parsed.vehicles) == 1
    assert parsed.vehicles[0].media.primary is None
    assert parsed.vehicles[0].links.window_sticker is None
