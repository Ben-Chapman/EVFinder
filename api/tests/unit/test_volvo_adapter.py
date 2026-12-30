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

"""Unit tests for the Volvo Car USA GraphQL stockCars adapter."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import MALFORMED_PAGE, AdapterQuery
from evfinder.adapters.volvo import (
    DEFAULT_VOLVO_CLIENT_KEY,
    DEFAULT_VOLVO_CLIENT_NAME,
    DEFAULT_VOLVO_PAGE_SIZE,
    MAX_VOLVO_PAGE_SIZE,
    VOLVO_GRAPHQL_URL,
    VOLVO_IMAGE_ORIGIN,
    VolvoAdapter,
)
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import CatalogModel
from evfinder.clock import FixedClock
from evfinder.schemas.models import Geo
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.conftest import CATALOG_DIR
from tests.support.cassettes import CHALLENGE_403_HTML, read_cassette

_GEO_90210 = Geo(lat=34.0901, lon=-118.4065, precision="ZIP")
_FIXED_CLOCK = FixedClock(datetime(2026, 12, 27, 15, 0, tzinfo=UTC))


def _volvo_model(slug: str = "ex90") -> CatalogModel:
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("volvo")
    assert make is not None
    model = make.model(slug)
    assert model is not None
    return model


def _query(slug: str = "ex90", *, radius: int = 25, geo: Geo | None = _GEO_90210) -> AdapterQuery:
    catalog = load_catalog(CATALOG_DIR)
    model = _volvo_model(slug)
    return AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip="90210",
        radius_mi=radius,
        geo=geo,
    )


def _json_resp(payload: dict[str, Any] | bytes, *, status_code: int = 200) -> UpstreamResponse:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return UpstreamResponse(
        status_code=status_code,
        headers={"content-type": "application/json"},
        body=body,
    )


def test_constructor_rejects_out_of_range_page_size() -> None:
    with pytest.raises(ValueError, match="page_size"):
        VolvoAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        VolvoAdapter(page_size=MAX_VOLVO_PAGE_SIZE + 1)


def test_build_requests_targets_graphql_with_geo_and_model_key() -> None:
    adapter = VolvoAdapter()
    reqs = adapter.build_requests(_query("ex90", radius=50))
    assert len(reqs) == 1
    req = reqs[0]
    assert req.method == "POST"
    assert req.url == VOLVO_GRAPHQL_URL
    assert req.idempotent is True
    assert req.json_body is not None
    assert req.json_body["operationName"] == "VolvoStockCarsSearch"
    flt = req.json_body["variables"]["filter"]
    assert flt["take"] == DEFAULT_VOLVO_PAGE_SIZE
    assert flt["skip"] == 0
    assert flt["referenceLocation"] == {"lat": 34.0901, "lon": -118.4065}
    assert flt["sort"]["field"] == "dealerLocation"
    val = flt["filter"]["value"]
    assert val["marketCode"]["value"]["value"] == "US"
    assert val["distributionChannelType"]["value"]["value"] == "StockCar"
    assert val["engineType"]["value"]["value"] == "BEV"
    assert val["modelKey"]["value"]["value"] == "ex90-bev"
    assert val["available"]["value"]["value"] is True
    assert val["dealerLocation"]["value"]["value"] == {
        "lat": 34.0901,
        "lon": -118.4065,
        "distance": 50,
        "uom": "mi",
    }


def test_build_requests_requires_geo_coordinates() -> None:
    adapter = VolvoAdapter()
    with pytest.raises(ValueError, match="geo coordinates"):
        adapter.build_requests(_query("ex90", geo=None))


def test_next_requests_paginates_by_skip_and_respects_max_pages() -> None:
    adapter = VolvoAdapter(page_size=48)
    p1 = _json_resp(read_cassette("volvo", "ex30_90210_p1.json"))
    q = _query("ex30", radius=25)
    followups = adapter.next_requests(p1, q, max_pages=10)
    assert len(followups) == 1
    assert followups[0].json_body is not None
    assert followups[0].json_body["variables"]["filter"]["skip"] == 48

    # Respects max_pages=1 ceiling.
    assert adapter.next_requests(p1, q, max_pages=1) == []

    # Single-page result needs no follow-up requests.
    ex90_p1 = _json_resp(read_cassette("volvo", "ex90_90210_p1.json"))
    assert adapter.next_requests(ex90_p1, _query("ex90"), max_pages=10) == []


def test_parse_recorded_ex90_cassette_converts_distance_state_swatches_and_media() -> None:
    adapter = VolvoAdapter()
    resp = _json_resp(read_cassette("volvo", "ex90_90210_p1.json"))
    parsed = adapter.parse([resp], _query("ex90"))
    assert parsed.total_reported == 41
    assert len(parsed.vehicles) == 41
    assert parsed.drift == ()

    first = parsed.vehicles[0]
    assert first.vin == "7JDDD3VK0TG060655"
    assert first.model_year == 2026
    assert first.trim == "Plus"
    assert first.drivetrain == "RWD"
    assert first.msrp == 81880.0
    assert first.advertised_price is None
    assert first.exterior_color == "Crystal White"
    assert first.exterior_generic_color == "White"
    assert first.exterior_swatch_hex == "#f2f2f2"
    assert first.interior_color == "Ventilated Charcoal Nordico in Charcoal interior"
    assert first.interior_swatch_hex == "#2c2e30"
    assert first.availability_status == "IN_STOCK"
    assert first.availability_date is None
    assert first.dealer is not None
    assert first.dealer.raw_code == "6US5182"
    assert first.dealer.name == "Culver City Volvo Cars"
    assert first.dealer.city == "Culver City"
    assert first.dealer.state == "CA"
    assert first.dealer.zip == "90230"
    assert first.dealer.lat == pytest.approx(34.00711)
    assert first.dealer.lon == pytest.approx(-118.4133)
    # 10.39 km / 1.609344 = 6.46 mi; verify conversion holds across multiple distances.
    assert first.distance_miles is not None
    assert first.distance_miles == pytest.approx(6.46, abs=0.02)
    farther = parsed.vehicles[-1]
    assert farther.distance_miles is not None
    assert farther.distance_miles > first.distance_miles
    assert farther.distance_miles <= 25.0
    assert first.links.dealer_vehicle_page == "https://www.volvocars.com/us/inventory/cars/djdivdj1"
    assert first.media.primary is not None
    assert first.media.primary.url.startswith(VOLVO_IMAGE_ORIGIN)
    assert "w=960" in first.media.primary.url
    assert first.media.primary.profile_url is not None
    assert first.media.primary.variants is not None
    assert [v.width for v in first.media.primary.variants] == [480, 640, 960, 1280]


def test_parse_recorded_ex60_cassette_maps_in_transit_and_in_production_dates() -> None:
    adapter = VolvoAdapter()
    resp = _json_resp(read_cassette("volvo", "ex60_90210_p1.json"))
    parsed = adapter.parse([resp], _query("ex60", radius=50))
    assert parsed.total_reported == 22
    # 10 of 22 hits carry assigned VINs; the remaining 12 pre-production slots have vin=None.
    assert len(parsed.vehicles) == 10
    assert parsed.drift == ()
    statuses = {v.availability_status for v in parsed.vehicles}
    assert statuses & {"IN_TRANSIT", "IN_PRODUCTION"}
    dated = [v for v in parsed.vehicles if v.availability_status != "IN_STOCK"]
    assert any(v.availability_date is not None for v in dated)
    assert all(v.model_year == 2027 for v in parsed.vehicles)


def test_parse_filters_non_bev_unavailable_and_mismatched_model_rows() -> None:
    adapter = VolvoAdapter()
    base = json.loads(read_cassette("volvo", "ex90_90210_p1.json"))
    good = base["data"]["stockCars"]["hits"][0]

    phev = json.loads(json.dumps(good))
    phev["vehicle"]["vin"] = "YV4H60RMXS1012318"
    phev["vehicle"]["specification"]["engine"]["content"]["engineType"]["value"] = "PHEV"

    wrong_model = json.loads(json.dumps(good))
    wrong_model["vehicle"]["vin"] = "YV4EK3ZK5T2629281"
    wrong_model["vehicle"]["specification"]["model"]["key"] = "ex30-bev"

    unavailable = json.loads(json.dumps(good))
    unavailable["vehicle"]["vin"] = "7JDDD3VK1TG060699"
    unavailable["vehicle"]["availability"]["available"] = False

    bad_vin = json.loads(json.dumps(good))
    bad_vin["vehicle"]["vin"] = "SHORT"

    payload = {
        "data": {
            "stockCars": {
                "metadata": {"totalHits": 5},
                "hits": [good, phev, wrong_model, unavailable, bad_vin],
            }
        }
    }
    parsed = adapter.parse([_json_resp(payload)], _query("ex90"))
    assert [v.vin for v in parsed.vehicles] == [good["vehicle"]["vin"]]
    assert any(d.kind == "INVALID_VIN" for d in parsed.drift)


def test_parse_tolerates_malformed_second_page_but_raises_on_first() -> None:
    adapter = VolvoAdapter()
    p1 = _json_resp(read_cassette("volvo", "ex30_90210_p1.json"))
    bad_p2 = _json_resp({"errors": [{"message": "transient"}]})
    parsed = adapter.parse([p1, bad_p2], _query("ex30"))
    assert len(parsed.vehicles) == 48
    assert any(d.kind == MALFORMED_PAGE and d.value == "2" for d in parsed.drift)

    with pytest.raises(UpstreamPayloadError):
        adapter.parse([bad_p2], _query("ex30"))


def test_parse_detail_recorded_vin_and_not_found_and_challenge() -> None:
    adapter = VolvoAdapter()
    req = adapter.build_detail_request("7JDDD3VK0TG060655", None)
    assert req is not None
    assert req.method == "POST"
    assert req.url == VOLVO_GRAPHQL_URL
    assert adapter.build_detail_request("NOTAVIN", None) is None

    detail_resp = _json_resp(read_cassette("volvo", "vin_detail.json"))
    detail = adapter.parse_detail("7JDDD3VK0TG060655", detail_resp)
    assert not detail.not_listed
    assert detail.model_slug == "ex90"
    assert detail.vehicle is not None
    assert detail.vehicle.msrp == 81880.0
    assert detail.media is not None
    assert detail.media.angles is not None and len(detail.media.angles) >= 2
    labels = {(item.section, item.label): item.value for item in detail.items}
    assert labels[("Pricing", "MSRP")] == "$81,880"
    assert ("Drivetrain & range", "Estimated Electric Range") in labels
    assert ("Options & packages", "Installed Options") in labels
    assert ("Dealer", "Retailer Name") in labels

    # Empty hits -> not_listed
    empty_resp = _json_resp(read_cassette("volvo", "vin_not_found.json"))
    missing = adapter.parse_detail("7JDDD3VK0TG999999", empty_resp)
    assert missing.not_listed is True
    assert missing.vehicle is None

    # Challenge HTML on 403 raises UpstreamStatusError
    challenge = UpstreamResponse(
        status_code=403,
        headers={"content-type": "text/html"},
        body=CHALLENGE_403_HTML,
    )
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail("7JDDD3VK0TG060655", challenge)


def test_parse_recorded_ex30_uses_commercial_model_year_without_drift() -> None:
    adapter = VolvoAdapter(clock=_FIXED_CLOCK)
    p1 = _json_resp(read_cassette("volvo", "ex30_90210_p1.json"))
    p2 = _json_resp(read_cassette("volvo", "ex30_90210_p2.json"))
    parsed = adapter.parse([p1, p2], _query("ex30", radius=25))
    assert parsed.total_reported == 96
    assert len(parsed.vehicles) == 96
    assert parsed.drift == ()
    # Even when carKeyExpanded.modelYear is 2027, commercialModelYear ("2026") wins.
    assert {v.model_year for v in parsed.vehicles} <= {2025, 2026}
    # Historical deliveryDates (e.g. 2026-04-24) are never surfaced as future ETAs.
    for v in parsed.vehicles:
        if v.availability_date is not None:
            assert v.availability_date >= _FIXED_CLOCK.now().date()


def test_parse_recorded_ex40_cassette_and_texas_state_normalization() -> None:
    adapter = VolvoAdapter()
    resp = _json_resp(read_cassette("volvo", "ex40_77072_p1.json"))
    parsed = adapter.parse([resp], _query("ex40", radius=25))
    assert parsed.total_reported == 1
    assert len(parsed.vehicles) == 1
    assert parsed.drift == ()
    v = parsed.vehicles[0]
    assert v.vin == "YV4EH3HK6T2720673"
    assert v.model_year == 2026
    assert v.drivetrain == "RWD"
    assert v.dealer is not None
    assert v.dealer.state == "TX"
    assert v.dealer.city == "Houston"


@pytest.mark.parametrize(
    ("order", "expected_status", "expected_date"),
    [
        (
            {
                "isDealerStock": True,
                "customerDeliveryLeadTime": {"units": "DAYS", "value": 0},
                "deliveryDate": "2026-06-30",
            },
            "IN_STOCK",
            None,
        ),
        (
            {
                "isDealerStock": True,
                "customerDeliveryLeadTime": {"units": "DAYS", "value": 2},
                "deliveryDate": "2025-12-12",
            },
            "IN_STOCK",
            None,
        ),
        (
            {
                "isDealerStock": True,
                "customerDeliveryLeadTime": {"units": "DAYS", "value": 5},
                "deliveryDate": "2027-01-10",
            },
            "IN_TRANSIT",
            date(2027, 1, 10),
        ),
        (
            {
                "isDealerStock": True,
                "customerDeliveryLeadTime": {"units": "WEEKS", "value": 3},
                "deliveryDate": "2027-01-20",
            },
            "IN_TRANSIT",
            date(2027, 1, 20),
        ),
        (
            {
                "isDealerStock": False,
                "customerDeliveryLeadTime": {"units": "DAYS", "value": 2},
                "deliveryDate": "2025-12-12",
            },
            "IN_TRANSIT",
            None,
        ),
        (
            {
                "isDealerStock": False,
                "customerDeliveryLeadTime": {"units": "WEEKS", "value": 7},
                "deliveryDate": "2027-02-15",
            },
            "IN_TRANSIT",
            date(2027, 2, 15),
        ),
        (
            {
                "isDealerStock": False,
                "customerDeliveryLeadTime": {"units": "WEEKS", "value": 8},
                "deliveryDate": "2027-03-01",
            },
            "IN_PRODUCTION",
            date(2027, 3, 1),
        ),
        (
            {"isDealerStock": None, "customerDeliveryLeadTime": {"units": "DAYS", "value": 0}},
            "IN_STOCK",
            None,
        ),
        (
            {"isDealerStock": None},
            "UNKNOWN",
            None,
        ),
    ],
)
def test_availability_boundaries_and_stale_date_guard(
    order: dict[str, Any], expected_status: str, expected_date: date | None
) -> None:
    adapter = VolvoAdapter(clock=_FIXED_CLOCK)
    base = json.loads(read_cassette("volvo", "ex90_90210_p1.json"))
    hit = base["data"]["stockCars"]["hits"][0]
    hit["vehicle"]["order"] = order
    parsed = adapter.parse(
        [_json_resp({"data": {"stockCars": {"metadata": {"totalHits": 1}, "hits": [hit]}}})],
        _query("ex90"),
    )
    assert len(parsed.vehicles) == 1
    assert parsed.vehicles[0].availability_status == expected_status
    assert parsed.vehicles[0].availability_date == expected_date


def test_state_normalization_passthrough_and_unmapped_drift_and_bev_fallbacks() -> None:
    adapter = VolvoAdapter()
    base = json.loads(read_cassette("volvo", "ex90_90210_p1.json"))

    ny_hit = json.loads(json.dumps(base["data"]["stockCars"]["hits"][0]))
    ny_hit["vehicle"]["dealer"]["addresses"][0]["district"] = "ny"
    # Test fuelType fallback when engineType is absent
    ny_hit["vehicle"]["specification"]["engine"]["content"]["engineType"] = {}

    bad_state_hit = json.loads(json.dumps(base["data"]["stockCars"]["hits"][0]))
    bad_state_hit["vehicle"]["vin"] = "7JDDD3VK1TG060699"
    bad_state_hit["vehicle"]["dealer"]["addresses"][0]["district"] = "Atlantis"
    # Test modelKey fallback when engine block is absent
    bad_state_hit["vehicle"]["specification"]["engine"] = {}

    parsed = adapter.parse(
        [
            _json_resp(
                {
                    "data": {
                        "stockCars": {
                            "metadata": {"totalHits": 2},
                            "hits": [ny_hit, bad_state_hit],
                        }
                    }
                }
            )
        ],
        _query("ex90"),
    )
    assert len(parsed.vehicles) == 2
    assert parsed.vehicles[0].dealer is not None and parsed.vehicles[0].dealer.state == "NY"
    assert parsed.vehicles[1].dealer is not None and parsed.vehicles[1].dealer.state is None
    assert any(d.kind == "UNMAPPED_STATE" and d.value == "Atlantis" for d in parsed.drift)


def test_volvo_relay_routing_for_search_pagination_and_detail() -> None:
    assert VolvoAdapter.capabilities.requires_relay is True

    direct = VolvoAdapter()
    q = _query("ex30", radius=25)
    (d_search,) = direct.build_requests(q)
    assert d_search.url == VOLVO_GRAPHQL_URL
    assert RELAY_KEY_HEADER not in d_search.headers
    d_detail = direct.build_detail_request("7JDDD3VK0TG060655", None)
    assert d_detail is not None
    assert d_detail.url == VOLVO_GRAPHQL_URL
    assert RELAY_KEY_HEADER not in d_detail.headers

    relayed = VolvoAdapter(
        relay=UpstreamRelay(url="https://relay.example.workers.dev/", key="volvo-k")
    )
    (r_search,) = relayed.build_requests(q)
    assert r_search.url == "https://relay.example.workers.dev/volvo/graphql"
    assert r_search.headers[RELAY_KEY_HEADER] == "volvo-k"
    assert r_search.headers["apollographql-client-name"] == DEFAULT_VOLVO_CLIENT_NAME
    assert r_search.headers["federated-graph-client-name"] == DEFAULT_VOLVO_CLIENT_NAME
    assert r_search.headers["federated-graph-client-key"] == DEFAULT_VOLVO_CLIENT_KEY

    p1 = _json_resp(read_cassette("volvo", "ex30_90210_p1.json"))
    next_reqs = relayed.next_requests(p1, q, max_pages=5)
    assert len(next_reqs) == 1
    assert next_reqs[0].url == "https://relay.example.workers.dev/volvo/graphql"
    assert next_reqs[0].headers[RELAY_KEY_HEADER] == "volvo-k"

    r_detail = relayed.build_detail_request("7JDDD3VK0TG060655", None)
    assert r_detail is not None
    assert r_detail.url == "https://relay.example.workers.dev/volvo/graphql"
    assert r_detail.headers[RELAY_KEY_HEADER] == "volvo-k"

    cfg = Settings(
        env="test",
        edge_auth_enabled=False,
        relay_url="https://relay.example.workers.dev",
        relay_key=SecretStr("cfg-secret"),
    )
    from_cfg = VolvoAdapter.from_settings(cfg)
    (cfg_req,) = from_cfg.build_requests(q)
    assert cfg_req.url == "https://relay.example.workers.dev/volvo/graphql"
    assert cfg_req.headers[RELAY_KEY_HEADER] == "cfg-secret"
