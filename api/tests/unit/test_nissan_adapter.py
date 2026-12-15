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

import copy
import json
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import MALFORMED_PAGE, AdapterQuery
from evfinder.adapters.nissan import (
    MAX_NISSAN_PAGE_SIZE,
    MAX_NISSAN_PAGES,
    NISSAN_GRAPHQL_URL,
    NissanAdapter,
)
from evfinder.catalog.models import Catalog, CatalogModel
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


def _model(catalog: Catalog, slug: str) -> CatalogModel:
    make = catalog.make("nissan")
    assert make is not None
    model = make.model(slug)
    assert model is not None
    return model


def _query(
    catalog: Catalog,
    slug: str = "leaf",
    *,
    zip_code: str = "90210",
    radius_mi: int = 25,
    geo: Geo | None = _GEO_90210,
) -> AdapterQuery:
    model = _model(catalog, slug)
    return AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip=zip_code,
        radius_mi=radius_mi,
        geo=geo,
    )


def _cassette_resp(name: str) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("nissan", name),
    )


def _cassette_doc(name: str) -> dict[str, Any]:
    return json.loads(read_cassette("nissan", name))


def _json_response(payload: dict[str, Any], *, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


def test_nissan_adapter_protocol_policy_and_challenge_guard(catalog: Catalog) -> None:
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
    assert _model(catalog, "leaf").display_name == "LEAF®"
    assert _model(catalog, "ariya").display_name == "ARIYA®"

    q = _query(catalog)
    reqs = adapter.build_requests(q)
    assert len(reqs) == 1
    assert reqs[0].forward_user_agent is True
    assert_adapter_headers_compliant(adapter, reqs)
    assert_adapter_rejects_challenge_html(adapter, q)


def test_nissan_build_requests_direct_and_relayed(catalog: Catalog) -> None:
    q = _query(catalog, radius_mi=500)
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
    assert variables["pagination"] == {"offset": 0, "limit": MAX_NISSAN_PAGE_SIZE}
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


def test_nissan_build_requests_validation(catalog: Catalog) -> None:
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        NissanAdapter(page_size=MAX_NISSAN_PAGE_SIZE + 1)

    adapter = NissanAdapter()
    with pytest.raises(ValueError, match="geo coordinates"):
        adapter.build_requests(_query(catalog, geo=None))

    no_name_model = replace(_model(catalog, "leaf"), upstream={})
    with pytest.raises(ValueError, match="modelName"):
        adapter.build_requests(
            AdapterQuery(
                model=no_name_model,
                years=catalog.years_in_window(no_name_model),
                zip="90210",
                radius_mi=25,
                geo=_GEO_90210,
            )
        )


def test_nissan_next_requests_pagination_and_page_cap(catalog: Catalog) -> None:
    adapter = NissanAdapter()
    leaf_q = _query(catalog, "leaf", radius_mi=25)
    ariya_q = _query(catalog, "ariya", radius_mi=100)

    # Single-page ARIYA cassette (3 matches <= 12): no follow-ups.
    assert adapter.next_requests(_cassette_resp("ariya_90210_p1.json"), ariya_q, max_pages=50) == []

    # Recorded LEAF cassette (66 matches -> 6 pages -> 5 follow-ups at offsets 12..60).
    follow_ups = adapter.next_requests(_cassette_resp("leaf_90210_p1.json"), leaf_q, max_pages=50)
    assert [r.json_body["variables"]["pagination"] for r in follow_ups if r.json_body] == [
        {"offset": 12, "limit": 12},
        {"offset": 24, "limit": 12},
        {"offset": 36, "limit": 12},
        {"offset": 48, "limit": 12},
        {"offset": 60, "limit": 12},
    ]

    # Large metro (250 matches = 21 pages) caps at MAX_NISSAN_PAGES (10 total -> 9 follow-ups).
    large_doc = _cassette_doc("leaf_90210_p1.json")
    large_doc["data"]["Inventory"]["getInventory"]["totalMatches"] = 250
    large_resp = _json_response(large_doc)
    capped = adapter.next_requests(large_resp, leaf_q, max_pages=50)
    assert len(capped) == MAX_NISSAN_PAGES - 1
    assert capped[-1].json_body is not None
    assert capped[-1].json_body["variables"]["pagination"]["offset"] == (MAX_NISSAN_PAGES - 1) * 12

    tight = adapter.next_requests(large_resp, leaf_q, max_pages=3)
    assert len(tight) == 2


def test_nissan_parse_recorded_leaf_ariya_and_link_eta_edge_cases(catalog: Catalog) -> None:
    adapter = NissanAdapter()

    leaf_parsed = adapter.parse([_cassette_resp("leaf_90210_p1.json")], _query(catalog, "leaf"))
    assert leaf_parsed.total_reported == 66
    assert leaf_parsed.total_pages == 6
    assert leaf_parsed.window_capped is False
    assert leaf_parsed.drift == ()
    assert len(leaf_parsed.vehicles) == 12

    v0 = leaf_parsed.vehicles[0]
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
    assert v0.distance_miles == 5.08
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
    assert v0.detail_ref is not None

    # ARIYA cassette: includes both FWD and Dual Motor e-4ORCE AWD trims.
    ariya_parsed = adapter.parse(
        [_cassette_resp("ariya_90210_p1.json")], _query(catalog, "ariya", radius_mi=100)
    )
    assert ariya_parsed.total_reported == 3
    assert ariya_parsed.total_pages == 1
    assert len(ariya_parsed.vehicles) == 3
    assert {v.drivetrain for v in ariya_parsed.vehicles} == {"FWD", "AWD"}

    # Edge-case row mutation: In Transit exposes ETA date, and csEntryURL maps to online_sales
    # (never dealer_vehicle_page), with ecomURI taking precedence when present.
    doc = _cassette_doc("leaf_90210_p1.json")
    row_cs = copy.deepcopy(doc["data"]["Inventory"]["getInventory"]["models"][0])
    row_cs["locationStatus"] = "In Transit"
    row_cs["etaTargetDate"] = "01/15/27"
    row_cs["upholstery"]["hexCode"] = "#2a2c2e"
    row_cs["csEntryURL"] = "https://carnow.example.com/buy/JN1AZ2CA8TM302856"
    row_cs["ecomURI"] = None

    row_ecom = copy.deepcopy(doc["data"]["Inventory"]["getInventory"]["models"][1])
    row_ecom["csEntryURL"] = "https://carnow.example.com/buy/fallback"
    row_ecom["ecomURI"] = "https://shop.nissanusa.com/JN1AZ2CA0TM304228"
    doc["data"]["Inventory"]["getInventory"]["models"] = [row_cs, row_ecom]

    edge = adapter.parse([_json_response(doc)], _query(catalog, "leaf"))
    assert len(edge.vehicles) == 2
    assert edge.vehicles[0].availability_status == "IN_TRANSIT"
    assert edge.vehicles[0].availability_date == date(2027, 1, 15)
    assert edge.vehicles[0].interior_swatch_hex == "#2a2c2e"
    assert edge.vehicles[0].links.dealer_vehicle_page is None
    assert edge.vehicles[0].links.online_sales == "https://carnow.example.com/buy/JN1AZ2CA8TM302856"
    assert edge.vehicles[1].links.dealer_vehicle_page is None
    assert edge.vehicles[1].links.online_sales == "https://shop.nissanusa.com/JN1AZ2CA0TM304228"


def test_nissan_parse_drops_non_bev_and_wrong_model_rows_with_drift(catalog: Catalog) -> None:
    doc = _cassette_doc("leaf_90210_p1.json")
    models = doc["data"]["Inventory"]["getInventory"]["models"][:2]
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
        _cassette_doc("ariya_90210_p1.json")["data"]["Inventory"]["getInventory"]["models"][0]
    )
    doc["data"]["Inventory"]["getInventory"]["models"] = models

    parsed = NissanAdapter().parse([_json_response(doc)], _query(catalog, "leaf"))
    assert len(parsed.vehicles) == 2
    assert {obs.kind for obs in parsed.drift} == {"NON_BEV_ROW", "WRONG_MODEL_ROW"}


def test_nissan_parse_empty_errors_and_malformed_followup(catalog: Catalog) -> None:
    adapter = NissanAdapter()
    q = _query(catalog, "leaf")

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

    bad_page2 = UpstreamResponse(status_code=200, headers={}, body=b"not-json")
    partial = adapter.parse([_cassette_resp("leaf_90210_p1.json"), bad_page2], q)
    assert len(partial.vehicles) == 12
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

    # Recorded listed detail cassette infers model_slug="leaf", emits MSRP, options, and interior angle.
    detail = adapter.parse_detail("JN1AZ2CA8TM302856", _cassette_resp("vin_detail.json"))
    assert detail.not_listed is False
    assert detail.model_slug == "leaf"
    assert detail.vehicle is not None
    assert detail.vehicle.distance_miles is None
    assert detail.media is not None
    assert detail.media.angles is not None and len(detail.media.angles) == 1
    labels = {item.label: item.value for item in detail.items}
    item_pairs = [(item.label, item.value) for item in detail.items]
    assert labels["Destination and Handling"] == "$1,495"
    assert labels["MSRP"] == "$37,070"
    assert labels["Motor"] == "160 kW electric motor"
    assert labels["CCS Adapter"] == "$170"
    assert ("Protection Package", "$410") in item_pairs
    assert ("Protection Package", "$255") in item_pairs

    # Footnote markers like [[2026_LEAF_1671]] in fuelEconomy are stripped cleanly.
    foot_doc = _cassette_doc("vin_detail.json")
    foot_doc["data"]["Inventory"]["getInventoryVehiclesById"]["models"][0]["engine"][
        "fuelEconomy"
    ] = "122 City MPGe [[2026_LEAF_1671]] / 105 Highway MPGe [[2026_LEAF_1671]]"
    foot_detail = adapter.parse_detail("JN1AZ2CA8TM302856", _json_response(foot_doc))
    foot_labels = {item.label: item.value for item in foot_detail.items}
    assert foot_labels["EPA Fuel Economy"] == "122 City MPGe / 105 Highway MPGe"

    # Recorded unlisted VIN cassette (ExternalError) -> not_listed=True (404, not 502).
    unlisted = adapter.parse_detail("JN1AZ2CA0TM000000", _cassette_resp("vin_not_found.json"))
    assert unlisted.not_listed is True
    assert unlisted.vehicle is None

    # Non-BEV Nissan VIN (e.g. Titan) is rejected as not_listed with drift.
    gas_doc = _cassette_doc("vin_detail.json")
    gas_row = gas_doc["data"]["Inventory"]["getInventoryVehiclesById"]["models"][0]
    gas_row["vin"] = "1N6AA1R83JN509579"
    gas_row["modelName"] = "Titan"
    gas_row["engine"] = {"driveTrain": "4WD", "fuelType": "Gasoline"}
    gas_detail = adapter.parse_detail("1N6AA1R83JN509579", _json_response(gas_doc))
    assert gas_detail.not_listed is True
    assert any(obs.kind == "NON_BEV_ROW" for obs in gas_detail.drift)

    # HTTP 500 outage raises UpstreamStatusError (maps to 502, never fake 404).
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail("JN1AZ2CA8TM302856", _json_response({}, status_code=500))


def test_nissan_widened_nationwide_fallback_emits_empty_without_pagination(
    catalog: Catalog,
) -> None:
    """When Nissan widens a zero-match local search to nationwide (searchRadius=0), emit empty and stop."""
    adapter = NissanAdapter()
    q = _query(catalog, "leaf", zip_code="99701", radius_mi=25)
    widened = _cassette_resp("leaf_99701_widened.json")

    assert adapter.next_requests(widened, q, max_pages=10) == []
    parsed = adapter.parse([widened], q)
    assert parsed.vehicles == ()
    assert parsed.total_reported == 0
    assert parsed.total_pages == 1


def test_nissan_browse_by_model_exact_match_false_contains_only_requested_model(
    catalog: Catalog,
) -> None:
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
        [_cassette_resp("leaf_90210_p1.json"), _cassette_resp("leaf_90210_p2.json")],
        _query(catalog, "leaf", radius_mi=25),
    )
    assert len(leaf_parsed.vehicles) == 24
    assert leaf_parsed.drift == ()
    assert all(v.vin.startswith(("JN1", "1N4")) for v in leaf_parsed.vehicles)

    ariya_rows = _cassette_doc("ariya_90210_p1.json")["data"]["Inventory"]["getInventory"]["models"]
    assert len(ariya_rows) == 3
    assert all(row.get("exactMatch") is False for row in ariya_rows)
    assert {row.get("modelName") for row in ariya_rows} == {"Nissan ARIYA"}
    ariya_resp = _cassette_resp("ariya_90210_p1.json")
    ariya_parsed = adapter.parse([ariya_resp], _query(catalog, "ariya", radius_mi=100))
    assert len(ariya_parsed.vehicles) == 3
    assert ariya_parsed.drift == ()
    assert all(v.vin.startswith("JN8") for v in ariya_parsed.vehicles)

    # Cross-model guard: ARIYA rows fed to a LEAF query are dropped with WRONG_MODEL_ROW drift.
    cross = adapter.parse([ariya_resp], _query(catalog, "leaf", radius_mi=100))
    assert cross.vehicles == ()
    assert len(cross.drift) == 3
    assert {obs.kind for obs in cross.drift} == {"WRONG_MODEL_ROW"}


def test_nissan_rejects_untrusted_image_and_sticker_hosts(catalog: Catalog) -> None:
    doc = _cassette_doc("leaf_90210_p1.json")
    row = doc["data"]["Inventory"]["getInventory"]["models"][0]
    row["fallbackExteriorImage"]["srcSet"] = {
        "large": "https://evil.example.com/leaf.png",
        "medium": "http://www.nissanusa.com/insecure.png",
    }
    row["windowStickerURI"] = "https://evil.example.com/vps/JN1AZ2CA8TM302856"
    doc["data"]["Inventory"]["getInventory"]["models"] = [row]

    parsed = NissanAdapter().parse([_json_response(doc)], _query(catalog, "leaf"))
    assert len(parsed.vehicles) == 1
    assert parsed.vehicles[0].media.primary is None
    assert parsed.vehicles[0].links.window_sticker is None
