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
"""Unit tests for the Subaru adapter: radius-driven dealer set, inventory mapping, VIN detail."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.subaru import (
    SUBARU_DEALERS_URL,
    SUBARU_DETAIL_URL,
    SUBARU_INVENTORY_URL,
    SubaruAdapter,
)
from evfinder.catalog.models import Catalog, CatalogModel
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import json_upstream_response
from tests.support.adapter_contract import (
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
)
from tests.support.cassettes import read_cassette
from tests.support.euro_cassettes import AEM_UNKNOWN_VIN_HTML

DETAIL_VIN = "JTMBEAGC6VA001543"


def _model(catalog: Catalog, slug: str) -> CatalogModel:
    make = catalog.make("subaru")
    assert make is not None
    model = make.model(slug)
    assert model is not None
    return model


def _query(
    catalog: Catalog, slug: str = "solterra", *, zip_code: str = "90210", radius: int = 50
) -> AdapterQuery:
    model = _model(catalog, slug)
    return AdapterQuery(
        model=model, years=catalog.years_in_window(model), zip=zip_code, radius_mi=radius
    )


def _dealers_resp(name: str = "dealers_90210_r50.json") -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("subaru", name),
    )


def _inventory_resp(slug: str = "solterra") -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("subaru", f"{slug}_90210_r50_inventory.json"),
    )


def _dealer_distances() -> list[float]:
    return sorted(
        e["distance"] for e in json.loads(read_cassette("subaru", "dealers_90210_r50.json"))
    )


def test_protocol_capabilities_and_policy() -> None:
    adapter = SubaruAdapter()
    assert isinstance(adapter, Adapter)
    assert_adapter_protocol_and_metadata(adapter)
    assert adapter.policy.max_requests_per_search == 3
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.capabilities.needs_geo is False
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.distance_ordered is True


def test_first_request_is_dealer_lookup_for_zip_only(catalog: Catalog) -> None:
    (req,) = SubaruAdapter().build_requests(_query(catalog, zip_code="1001", radius=25))
    assert req.method == "GET"
    assert req.url == SUBARU_DEALERS_URL
    assert req.params is not None
    assert req.params["zipcode"] == "01001"
    assert req.params["type"] == "Active"
    assert "/rawdata/" not in req.url


@pytest.mark.parametrize("radius", [10, 25, 50])
def test_inventory_post_targets_exactly_the_dealers_inside_the_radius(
    catalog: Catalog, radius: int
) -> None:
    adapter = SubaruAdapter()
    query = _query(catalog, radius=radius)
    (post,) = adapter.next_requests(_dealers_resp(), query, max_pages=3)
    assert post.method == "POST"
    assert post.url == SUBARU_INVENTORY_URL
    assert post.json_body is not None
    assert post.json_body["models"] == "SOL"
    codes = post.json_body["dealerCode"].split(",")
    expected = sum(1 for d in _dealer_distances() if d <= radius)
    assert len(codes) == expected
    assert len(set(codes)) == expected


def test_radius_smaller_than_nearest_dealer_means_no_inventory_post(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    nearest = _dealer_distances()[0]
    query = _query(catalog, radius=int(nearest) - 1)
    assert adapter.next_requests(_dealers_resp(), query, max_pages=3) == []
    parsed = adapter.parse([_dealers_resp()], query)
    assert parsed.vehicles == ()
    assert parsed.total_reported == 0


def test_no_dealer_in_radius_for_remote_zip_is_empty(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    query = _query(catalog, zip_code="99950", radius=25)
    empty = _dealers_resp("dealers_99950_r25_empty.json")
    assert adapter.next_requests(empty, query, max_pages=3) == []
    assert adapter.parse([empty], query).vehicles == ()


@pytest.mark.parametrize(
    ("slug", "code"), [("solterra", "SOL"), ("trailseeker", "TSK"), ("uncharted", "UNC")]
)
def test_each_model_posts_its_model_code(catalog: Catalog, slug: str, code: str) -> None:
    (post,) = SubaruAdapter().next_requests(_dealers_resp(), _query(catalog, slug), max_pages=3)
    assert post.json_body is not None
    assert post.json_body["models"] == code


@pytest.mark.parametrize("slug", ["solterra", "trailseeker", "uncharted"])
def test_parse_recorded_inventory_maps_vehicles_with_dealer_distance(
    catalog: Catalog, slug: str
) -> None:
    adapter = SubaruAdapter()
    query = _query(catalog, slug)
    parsed = adapter.parse([_dealers_resp(), _inventory_resp(slug)], query)
    assert parsed.vehicles
    assert parsed.total_reported == len(parsed.vehicles)
    for v in parsed.vehicles:
        assert v.vin is not None and v.vin.startswith("JTM") and len(v.vin) == 17
        assert v.dealer is not None
        assert v.dealer.lat is not None and v.dealer.lon is not None
        assert v.distance_miles is not None and v.distance_miles <= query.radius_mi
        assert v.msrp is not None and v.msrp > 0
        assert "<" not in (v.trim or "")
    distances = [v.distance_miles for v in parsed.vehicles]
    assert distances == sorted(distances)  # type: ignore[type-var]


def test_parse_drops_vehicles_of_other_models_and_marks_malformed_rows(catalog: Catalog) -> None:
    doc: dict[str, Any] = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    items = doc["pagedListWrapper"]["items"]
    stray = {**items[0], "modelCode": "TSK", "vinNumber": "JTMZZZZZ0VA000001"}
    doc["pagedListWrapper"]["items"] = [stray, "garbage", *items]
    parsed = SubaruAdapter().parse([_dealers_resp(), json_upstream_response(doc)], _query(catalog))
    assert "JTMZZZZZ0VA000001" not in {v.vin for v in parsed.vehicles}
    assert len(parsed.vehicles) == len(items)
    assert any(d.value == "item:1" for d in parsed.drift)


def test_parse_rejects_challenge_html_errors_and_missing_wrapper(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    assert_adapter_rejects_challenge_html(adapter, _query(catalog))
    query = _query(catalog)
    with pytest.raises(UpstreamStatusError):
        adapter.parse([UpstreamResponse(status_code=500, headers={}, body=b"")], query)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([_dealers_resp(), json_upstream_response({"nope": 1})], query)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"not": "a list"})], query)


def test_detail_request_targets_vin_endpoint_only(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    req = adapter.build_detail_request(DETAIL_VIN, {"model_slug": "solterra"}, model=None)
    assert req is not None
    assert req.method == "GET"
    assert req.url == f"{SUBARU_DETAIL_URL}/{DETAIL_VIN}"
    assert adapter.build_detail_request("not-a-vin", {}, model=None) is None


def test_parse_detail_recorded_cassette_renders_features_not_option_codes(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("subaru", "vin_detail.json"),
    )
    detail = adapter.parse_detail(DETAIL_VIN, resp, ref={"model_slug": "solterra"}, model=None)
    assert detail is not None
    assert not detail.not_listed
    assert detail.vehicle is not None
    assert detail.items
    values = " ".join(i.value for i in detail.items)
    assert "Keyless Access" in values or "Blind-Spot" in values
    assert "<sup>" not in values and "&reg;" not in values
    assert detail.links.window_sticker is not None
    assert detail.links.window_sticker.startswith(
        "https://www.subaru.com/services/vehicles/windowsticker/"
    )


def test_parse_detail_unknown_vin_is_not_listed(catalog: Catalog) -> None:
    adapter = SubaruAdapter()
    for status in (404, 500):
        resp = UpstreamResponse(
            status_code=status,
            headers={"content-type": "text/html; charset=utf-8"},
            body=AEM_UNKNOWN_VIN_HTML,
        )
        detail = adapter.parse_detail(DETAIL_VIN, resp, ref=None, model=None)
        assert detail is not None and detail.not_listed
    mismatched = json.loads(read_cassette("subaru", "vin_detail.json"))
    mismatched["vinNumber"] = "JTMZZZZZ0VA000001"
    other = adapter.parse_detail(
        DETAIL_VIN, json_upstream_response(mismatched), ref=None, model=None
    )
    assert other.not_listed
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(DETAIL_VIN, json_upstream_response([]), ref=None, model=None)


def test_inventory_post_missing_with_dealers_in_radius_raises(catalog: Catalog) -> None:
    with pytest.raises(UpstreamPayloadError):
        SubaruAdapter().parse([_dealers_resp()], _query(catalog))


def test_msrp_is_total_msrp_so_discounts_are_not_markups(catalog: Catalog) -> None:
    doc = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    by_vin = {i["vinNumber"]: i for i in doc["pagedListWrapper"]["items"]}
    parsed = SubaruAdapter().parse([_dealers_resp(), _inventory_resp()], _query(catalog))
    discounted = [
        v for v in parsed.vehicles if by_vin[v.vin]["internetPrice"] < by_vin[v.vin]["tsrp"]
    ]
    assert discounted, "cassette must include a vehicle priced below its total MSRP"
    for v in discounted:
        assert v.msrp == by_vin[v.vin]["tsrp"]
        assert v.msrp is not None
        assert v.advertised_price is not None and v.advertised_price < v.msrp


def test_rows_from_dealers_outside_the_radius_are_dropped(catalog: Catalog) -> None:
    doc: dict[str, Any] = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    dealers = json.loads(read_cassette("subaru", "dealers_90210_r50.json"))
    far = next(e["dealer"]["id"] for e in dealers if e["distance"] > 30)
    items = doc["pagedListWrapper"]["items"]
    doc["pagedListWrapper"]["items"] = [
        {**items[0], "vinNumber": "JTMZZZZZ0VA000002", "dealerCode": far},
        {**items[0], "vinNumber": "JTMZZZZZ0VA000003", "dealerCode": "NOSUCH"},
        *items,
    ]
    parsed = SubaruAdapter().parse(
        [_dealers_resp(), json_upstream_response(doc)], _query(catalog, radius=10)
    )
    vins = {v.vin for v in parsed.vehicles}
    assert not vins & {"JTMZZZZZ0VA000002", "JTMZZZZZ0VA000003"}
    assert all(v.distance_miles is not None and v.distance_miles <= 10 for v in parsed.vehicles)


def test_radius_compares_unrounded_distance(catalog: Catalog) -> None:
    dealers = json.loads(read_cassette("subaru", "dealers_90210_r50.json"))[:1]
    dealers[0]["distance"] = 25.004
    resp = json_upstream_response(dealers)
    adapter = SubaruAdapter()
    assert adapter.next_requests(resp, _query(catalog, radius=25), max_pages=3) == []
    assert adapter.next_requests(resp, _query(catalog, radius=26), max_pages=3)


def test_years_outside_the_supported_list_are_left_to_the_pipeline(catalog: Catalog) -> None:
    model = _model(catalog, "solterra")
    below = catalog.year_first - 1
    unlisted = catalog.year_last + 1
    assert unlisted not in model.supported_years
    doc: dict[str, Any] = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    items = doc["pagedListWrapper"]["items"]
    doc["pagedListWrapper"]["items"] = [
        {**items[0], "vinNumber": "JTMZZZZZ0VA000004", "year": below},
        {**items[0], "vinNumber": "JTMZZZZZ0VA000006", "year": unlisted},
        *items,
    ]
    query = _query(catalog)
    adapter = SubaruAdapter()
    parsed = adapter.parse([_dealers_resp(), json_upstream_response(doc)], query)
    clock = FixedClock(datetime(2026, 12, 13, 15, 0, tzinfo=UTC))
    drift = DriftTracker(clock=clock, version="test")
    make = catalog.make("subaru")
    assert make is not None
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=query,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=clock.now(),
        complete=True,
        warnings=[],
    )
    vins = {v.vin for v in resp.vehicles}
    assert "JTMZZZZZ0VA000004" not in vins
    assert "JTMZZZZZ0VA000006" in vins
    assert any(
        e["driftKind"] == "UNLISTED_MODEL_YEAR" and e["driftValue"] == f"solterra:{unlisted}"
        for e in drift.events
    )


def test_non_electric_rows_are_excluded(catalog: Catalog) -> None:
    doc: dict[str, Any] = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    items = doc["pagedListWrapper"]["items"]
    doc["pagedListWrapper"]["items"] = [
        {**items[0], "vinNumber": "JTMZZZZZ0VA000005", "fuel": "Gas"},
        *items,
    ]
    parsed = SubaruAdapter().parse([_dealers_resp(), json_upstream_response(doc)], _query(catalog))
    assert "JTMZZZZZ0VA000005" not in {v.vin for v in parsed.vehicles}


def test_truncation_is_reported_once_through_window_cap(catalog: Catalog) -> None:
    doc: dict[str, Any] = json.loads(read_cassette("subaru", "solterra_90210_r50_inventory.json"))
    adapter = SubaruAdapter()
    whole = adapter.parse([_dealers_resp(), json_upstream_response(doc)], _query(catalog))
    assert whole.window_capped is False
    doc["pagedListWrapper"]["pager"].update({"totalItems": 1200, "totalPages": 3})
    capped = adapter.parse([_dealers_resp(), json_upstream_response(doc)], _query(catalog))
    assert capped.window_capped is True
    assert capped.total_pages == 1


@pytest.mark.parametrize(
    "mutation", [{"modelCode": "FOR"}, {"modelCode": ""}, {"fuel": "Gasoline"}]
)
def test_detail_rejects_non_bev_payloads_even_with_a_model_ref(
    mutation: dict[str, str],
) -> None:
    doc = {**json.loads(read_cassette("subaru", "vin_detail.json")), **mutation}
    detail = SubaruAdapter().parse_detail(
        DETAIL_VIN,
        json_upstream_response(doc),
        ref={"model_slug": "solterra"},
        model=None,
    )
    assert detail.not_listed and detail.vehicle is None


def test_detail_rejects_model_mismatching_the_ref() -> None:
    detail = SubaruAdapter().parse_detail(
        DETAIL_VIN,
        json_upstream_response(json.loads(read_cassette("subaru", "vin_detail.json"))),
        ref={"model_slug": "uncharted"},
    )
    assert detail.not_listed


def test_detail_names_the_dealer_from_the_payload() -> None:
    detail = SubaruAdapter().parse_detail(
        DETAIL_VIN,
        json_upstream_response(json.loads(read_cassette("subaru", "vin_detail.json"))),
    )
    assert detail.vehicle is not None and detail.vehicle.dealer is not None
    assert detail.vehicle.dealer.raw_code == "406037"
    assert detail.vehicle.dealer.name == "Santa Monica Subaru"
    assert not any(d.kind == "UNKNOWN_DEALER" for d in detail.drift)


def test_detail_500_that_is_not_the_aem_unknown_vin_page_is_an_upstream_error() -> None:
    adapter = SubaruAdapter()
    for body, ctype in (
        (b"", "text/plain"),
        (b'{"error":"boom"}', "application/json"),
        (b"<html><body>Bad gateway</body></html>", "text/html"),
        (AEM_UNKNOWN_VIN_HTML, "application/json"),
    ):
        resp = UpstreamResponse(status_code=500, headers={"content-type": ctype}, body=body)
        with pytest.raises(UpstreamStatusError):
            adapter.parse_detail(DETAIL_VIN, resp)
