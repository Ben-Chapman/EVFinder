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

"""Unit tests for the Nissan USA GraphQL inventory adapter ([UPS-001], [UPS-002], [UPS-010], [UPS-011])."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest

from evfinder.adapters.base import MALFORMED_PAGE, AdapterQuery
from evfinder.adapters.nissan import (
    DEFAULT_NISSAN_PAGE_SIZE,
    MAX_NISSAN_PAGE_SIZE,
    MAX_NISSAN_PAGES,
    NISSAN_GRAPHQL_URL,
    RELAY_KEY_HEADER,
    NissanAdapter,
    resolve_model_codes,
)
from evfinder.catalog.models import CatalogModel
from evfinder.schemas.models import Geo
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.support.adapter_contract import (
    assert_adapter_headers_compliant,
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
)

_GEO_90210 = Geo(lat=34.1030032, lon=-118.4104684, precision="ZIP")


@dataclass(frozen=True)
class _StubRelay:
    url: str
    key: str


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
        upstream={
            "modelName": "Nissan LEAF",
            "modelCodes": "30274,30002",
            "yearCode2026": "30274",
            "yearCode2025": "30002",
        },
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
        upstream={
            "modelName": "Nissan ARIYA",
            "modelCodes": "30101",
            "yearCode2025": "30101",
        },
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
                        {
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
                                    "122 City MPGe [[2026_LEAF_1671]] / "
                                    "105 Highway MPGe [[2026_LEAF_1671]]"
                                ),
                            },
                            "details": [
                                {"id": "1-dt", "type": "drivetrain", "value": "FWD"},
                                {
                                    "id": "1-tr",
                                    "type": "transmission",
                                    "value": "Single-speed reduction gear",
                                },
                            ],
                            "fullColour": {
                                "id": "GAT",
                                "label": "Black Diamond Pearl",
                                "price": 0.0,
                            },
                            "upholstery": {
                                "id": "G",
                                "label": "Black Leather",
                                "price": 0.0,
                                "hexCode": None,
                            },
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
                                "geolocation": {
                                    "latitude": 34.1687472,
                                    "longitude": -118.449258,
                                },
                            },
                        },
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
                            "vin": "JN8BF0BE0SM463952",
                            "exactMatch": False,
                            "modelCode": "30101",
                            "modelYear": "2025",
                            "modelName": "Nissan ARIYA",
                            "gradeName": "EVOLVE+ e-4ORCE AWD",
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
                            "windowStickerURI": "https://www.nissanusa.com/vps/JN8BF0BE0SM463952",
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
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.has_window_sticker is True
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.totals_allowed is True
    assert adapter.policy.terms_reviewed_at == date(2026, 12, 14)

    q = _query()
    reqs = adapter.build_requests(q)
    assert len(reqs) == 1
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
    assert variables["modelCodes"] == ["30274", "30002"]

    relayed = NissanAdapter(relay=_StubRelay(url="https://relay.example.workers.dev/", key="k-123"))
    (rreq,) = relayed.build_requests(q)
    assert rreq.url == "https://relay.example.workers.dev/nissan/graphql"
    assert rreq.headers[RELAY_KEY_HEADER] == "k-123"


def test_nissan_build_requests_validation() -> None:
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=MAX_NISSAN_PAGE_SIZE + 1)

    adapter = NissanAdapter()
    with pytest.raises(ValueError, match="geo coordinates"):
        adapter.build_requests(_query(geo=None))

    no_code_model = CatalogModel(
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
    with pytest.raises(ValueError, match="modelCodes"):
        adapter.build_requests(_query(model=no_code_model))


def test_resolve_model_codes_respects_active_year_window() -> None:
    leaf = _leaf_model()
    assert resolve_model_codes(leaf, (2025, 2026)) == ("30274", "30002")
    assert resolve_model_codes(leaf, (2026,)) == ("30274",)
    # Unlisted future year falls back to modelCodes list rather than producing empty codes.
    assert resolve_model_codes(leaf, (2027,)) == ("30274", "30002")


def test_nissan_next_requests_pagination_and_page_cap() -> None:
    adapter = NissanAdapter()
    q = _query()

    # Single page: no follow-ups.
    assert adapter.next_requests(_json_response(_ariya_fixture_payload()), q, max_pages=50) == []

    # 73 matches -> ceil(73 / 12) = 7 pages -> 6 follow-ups (offsets 12..72).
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

    # Huge metro (250 matches = 21 pages) is bounded by MAX_NISSAN_PAGES (10 total -> 9 follow-ups).
    capped = adapter.next_requests(
        _json_response(_leaf_fixture_payload(total_matches=250)), q, max_pages=50
    )
    assert len(capped) == MAX_NISSAN_PAGES - 1
    assert capped[-1].json_body is not None
    assert capped[-1].json_body["variables"]["pagination"]["offset"] == (MAX_NISSAN_PAGES - 1) * 12

    # Caller's smaller max_pages cap is honoured too.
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
    assert v0.links.dealer_vehicle_page is None
    assert v0.links.online_sales is None

    # Second vehicle: In Transit with valid ETA date, interior hex, and VDP/ecom links.
    assert v1.vin == "JN1AZ2EB3TM304827"
    assert v1.trim == "Platinum+"
    assert v1.availability_status == "IN_TRANSIT"
    assert v1.availability_date == date(2027, 1, 15)
    assert v1.interior_swatch_hex == "#2a2c2e"
    assert (
        v1.links.dealer_vehicle_page == "https://www.glendalenissanla.com/vehicle/JN1AZ2EB3TM304827"
    )
    assert v1.links.online_sales == "https://shop.nissanusa.com/JN1AZ2EB3TM304827"

    # ARIYA fixture
    ariya_parsed = adapter.parse(
        [_json_response(_ariya_fixture_payload())], _query(model=_ariya_model())
    )
    assert ariya_parsed.total_reported == 1
    assert ariya_parsed.total_pages == 1
    assert len(ariya_parsed.vehicles) == 1
    a0 = ariya_parsed.vehicles[0]
    assert a0.vin == "JN8BF0BE0SM463952"
    assert a0.model_year == 2025
    assert a0.drivetrain == "AWD"
    assert a0.msrp == 47075.0
    assert a0.dealer is not None
    assert a0.dealer.lat == pytest.approx(33.8250377)
    assert a0.dealer.lon == pytest.approx(-118.2455427)


def test_nissan_parse_drops_non_bev_and_wrong_model_rows_with_drift() -> None:
    payload = _leaf_fixture_payload(total_matches=3)
    models = payload["data"]["Inventory"]["getInventory"]["models"]
    # Add a gas Titan and a valid electric ARIYA into a LEAF search response.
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
            "vin": "JN8BF0BE0SM463952",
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

    # Page 1 GraphQL error raises UpstreamPayloadError.
    gql_err = _json_response({"errors": [{"message": "Limit exceeded"}]})
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([gql_err], q)

    # Page 1 HTTP 500 raises UpstreamStatusError.
    with pytest.raises(UpstreamStatusError):
        adapter.parse([_json_response({}, status_code=500)], q)

    # Page 2 malformed records MALFORMED_PAGE drift while preserving page 1 vehicles.
    page1 = _json_response(_leaf_fixture_payload(total_matches=24))
    bad_page2 = UpstreamResponse(status_code=200, headers={}, body=b"not-json")
    partial = adapter.parse([page1, bad_page2], q)
    assert len(partial.vehicles) == 2
    assert any(obs.kind == MALFORMED_PAGE and obs.value == "2" for obs in partial.drift)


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
