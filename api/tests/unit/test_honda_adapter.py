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

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.honda import HONDA_INVENTORY_PATH, HondaAdapter
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import UpstreamPayloadError, UpstreamResponse, UpstreamStatusError
from tests.conftest import json_upstream_response
from tests.support.adapter_contract import (
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
)
from tests.support.cassettes import read_cassette


def _query(catalog: Catalog, *, radius: int = 50, zip_code: str = "90210") -> AdapterQuery:
    make = catalog.make("honda")
    assert make is not None
    model = make.model("prologue")
    assert model is not None
    return AdapterQuery(
        model=model, years=catalog.years_in_window(model), zip=zip_code, radius_mi=radius
    )


def _resp(name: str) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("honda", name),
    )


def _doc(name: str) -> dict[str, Any]:
    return json.loads(read_cassette("honda", name))


def test_protocol_capabilities_and_policy() -> None:
    adapter = HondaAdapter()
    assert isinstance(adapter, Adapter)
    assert_adapter_protocol_and_metadata(adapter)
    assert adapter.capabilities.has_detail is False
    assert adapter.capabilities.needs_geo is False
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.max_cache_ttl == 3600
    assert adapter.policy.max_requests_per_search == 3


def test_one_request_per_model_year_newest_first(catalog: Catalog) -> None:
    reqs = HondaAdapter().build_requests(_query(catalog, zip_code="1001"))
    assert [r.params["modelYear"] for r in reqs if r.params] == ["2026", "2025"]
    for req in reqs:
        assert req.method == "GET"
        assert req.url.endswith(HONDA_INVENTORY_PATH)
        assert req.params is not None
        assert req.params["zipCode"] == "01001"
        assert req.params["modelGroup"] == "prologue"
        assert req.params["productDivisionCode"] == "A"
        assert req.params["maxDealers"] == "50"
        assert set(req.headers) == {"Accept"}


def test_parse_filters_dealers_by_driving_distance_and_sorts_nearest_first(
    catalog: Catalog,
) -> None:
    adapter = HondaAdapter()
    all_miles = sorted(
        d["DrivingDistanceMiles"] for d in _doc("prologue_2026_90210.json")["dealers"]
    )
    for radius in (10, 25, 50):
        parsed = adapter.parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=radius))
        assert parsed.vehicles
        miles = [v.distance_miles for v in parsed.vehicles]
        assert all(m is not None and m <= radius for m in miles)
        assert miles == sorted(m for m in miles if m is not None)
        dealers = {v.dealer.raw_code for v in parsed.vehicles if v.dealer}
        assert len(dealers) <= sum(1 for m in all_miles if m <= radius)


def test_parse_maps_a_vehicle_end_to_end(catalog: Catalog) -> None:
    parsed = HondaAdapter().parse([_resp("prologue_2026_90210.json")], _query(catalog))
    vins = {v.vin for v in parsed.vehicles}
    assert len(vins) == len(parsed.vehicles)
    assert all(
        v.vin is not None and v.vin.startswith("3GP") and len(v.vin) == 17 for v in parsed.vehicles
    )
    v = parsed.vehicles[0]
    assert v.model_year == 2026
    assert v.drivetrain in {"AWD", "FWD"}
    assert v.msrp is not None and v.msrp > 40_000
    assert v.advertised_price is None
    assert v.media.hotlink_only is True
    assert v.dealer is not None and v.dealer.lat is not None and v.dealer.lon is not None
    assert v.links.dealer_vehicle_page is not None
    assert v.links.dealer_vehicle_page.startswith("https://")
    assert v.detail_ref is None


def test_msrp_includes_destination_charge(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    rec = doc["inventory"][0]
    expected = float(rec["ModelMSRP"]) + float(rec["DHCost"])
    parsed = HondaAdapter().parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=250))
    vin = rec["VINs"][0]["VIN"]
    got = next(v for v in parsed.vehicles if v.vin == vin)
    assert got.msrp == pytest.approx(expected)


def test_drivetrain_comes_from_marketing_name(catalog: Catalog) -> None:
    parsed = HondaAdapter().parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=250))
    by_trim = {(v.trim, v.drivetrain) for v in parsed.vehicles}
    assert ("Touring", "FWD") in by_trim
    assert ("Touring", "AWD") in by_trim
    assert not any(v.drivetrain == "UNKNOWN" for v in parsed.vehicles)


def test_availability_follows_on_site_and_in_transit_counts(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    in_transit_only = [
        g for g in doc["inventory"] if g["NumberInTransit"] > 0 and g["NumberOnSite"] == 0
    ]
    on_site_only = [
        g for g in doc["inventory"] if g["NumberOnSite"] > 0 and g["NumberInTransit"] == 0
    ]
    assert in_transit_only
    assert on_site_only
    parsed = HondaAdapter().parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=250))
    by_vin = {v.vin: v for v in parsed.vehicles}
    assert by_vin[in_transit_only[0]["VINs"][0]["VIN"]].availability_status == "IN_TRANSIT"
    assert by_vin[on_site_only[0]["VINs"][0]["VIN"]].availability_status == "IN_STOCK"


def test_window_is_capped_when_every_returned_dealer_is_inside_the_radius(
    catalog: Catalog,
) -> None:
    adapter = HondaAdapter()
    wide = adapter.parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=100))
    narrow = adapter.parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=25))
    assert wide.window_capped is True
    assert narrow.window_capped is False


def test_empty_and_invalid_zip_answers_yield_no_vehicles(catalog: Catalog) -> None:
    adapter = HondaAdapter()
    parsed = adapter.parse([_resp("prologue_2026_99950_empty.json")], _query(catalog, radius=25))
    assert parsed.vehicles == ()
    invalid = json_upstream_response({"IsValidZip": False, "dealers": [], "inventory": []})
    assert adapter.parse([invalid], _query(catalog)).vehicles == ()


def test_duplicate_vins_across_model_year_responses_collapse(catalog: Catalog) -> None:
    resp = _resp("prologue_2026_90210.json")
    one = HondaAdapter().parse([resp], _query(catalog, radius=250))
    two = HondaAdapter().parse([resp, resp], _query(catalog, radius=250))
    assert len(two.vehicles) == len(one.vehicles)


def test_other_model_groups_are_ignored(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    for g in doc["inventory"]:
        g["ModelGroupName"] = "Passport"
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    assert parsed.vehicles == ()


def test_malformed_dealers_and_vins_are_dropped_with_drift(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    doc["dealers"].insert(0, {"DealerNumber": "", "Name": ""})
    doc["inventory"][0]["VINs"][0]["VIN"] = "NOT-A-VIN"
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    kinds = {d.kind for d in parsed.drift}
    assert {"INVALID_VIN", "MALFORMED_RECORD"} <= kinds


def test_challenge_html_and_bad_shapes_are_rejected(catalog: Catalog) -> None:
    adapter = HondaAdapter()
    assert_adapter_rejects_challenge_html(adapter, _query(catalog))
    denied = UpstreamResponse(
        status_code=403,
        headers={"content-type": "text/html"},
        body=b"<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD></HTML>",
    )
    with pytest.raises(UpstreamStatusError):
        adapter.parse([denied], _query(catalog))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response([1, 2])], _query(catalog))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"dealers": {}, "inventory": []})], _query(catalog))
    with pytest.raises(UpstreamStatusError):
        adapter.parse([json_upstream_response({}, status_code=500)], _query(catalog))


def test_pipeline_normalizes_the_search_end_to_end(catalog: Catalog) -> None:
    make = catalog.make("honda")
    assert make is not None
    model = make.model("prologue")
    assert model is not None
    adapter = HondaAdapter()
    query = _query(catalog)
    parsed = adapter.parse(
        [_resp("prologue_2026_90210.json"), _resp("prologue_2025_90210.json")], query
    )
    clock = FixedClock(datetime(2026, 12, 14, 15, 0, tzinfo=UTC))
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=query,
        geo_resolver=GeoResolver(),
        drift=DriftTracker(clock=clock, version="test"),
        fetched_at=clock.now(),
        complete=True,
        warnings=[],
    )
    assert resp.vehicles
    assert {v.model_year for v in resp.vehicles} <= {2025, 2026}
    assert all(v.make_slug == "honda" and v.model_slug == "prologue" for v in resp.vehicles)
    assert resp.meta.totals_allowed is True
    assert resp.meta.disclaimers


def test_relay_swaps_origin_adds_key_and_opts_into_visitor_user_agent(catalog: Catalog) -> None:
    relay = UpstreamRelay(url="https://relay.example.workers.dev", key="k-123")
    reqs = HondaAdapter(relay=relay).build_requests(_query(catalog))
    assert reqs
    for req in reqs:
        assert req.url == f"https://relay.example.workers.dev/honda{HONDA_INVENTORY_PATH}"
        assert req.headers[RELAY_KEY_HEADER] == "k-123"
        assert not any(k.lower() == "user-agent" for k in req.headers)
        assert req.forward_user_agent is True
    direct = HondaAdapter().build_requests(_query(catalog))
    assert all(r.url.startswith("https://automobiles.honda.com/") for r in direct)
    assert all(RELAY_KEY_HEADER not in r.headers for r in direct)
    assert HondaAdapter.policy.forward_user_agent is True


def _html_200() -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "text/html"},
        body=b"<!doctype html><html><body>maintenance</body></html>",
    )


def test_from_settings_uses_the_relay_only_when_configured(catalog: Catalog) -> None:
    on = HondaAdapter.from_settings(
        Settings(
            env="test",
            edge_auth_enabled=False,
            relay_url="https://relay.example.workers.dev",
            relay_key=SecretStr("k-1"),
        )
    )
    off = HondaAdapter.from_settings(Settings(env="test", edge_auth_enabled=False))
    for req in on.build_requests(_query(catalog)):
        assert req.url == f"https://relay.example.workers.dev/honda{HONDA_INVENTORY_PATH}"
        assert req.headers[RELAY_KEY_HEADER] == "k-1"
    for req in off.build_requests(_query(catalog)):
        assert req.url == f"https://automobiles.honda.com{HONDA_INVENTORY_PATH}"
        assert RELAY_KEY_HEADER not in req.headers


def test_a_model_without_a_model_group_cannot_build_requests(catalog: Catalog) -> None:
    query = _query(catalog)
    bare = replace(query.model, upstream={})
    with pytest.raises(ValueError, match="modelGroup"):
        HondaAdapter().build_requests(replace(query, model=bare))


def test_empty_response_list_parses_to_nothing(catalog: Catalog) -> None:
    parsed = HondaAdapter().parse([], _query(catalog))
    assert parsed.vehicles == ()
    assert parsed.total_reported == 0


def test_a_200_html_body_is_a_payload_error_even_on_a_later_year(catalog: Catalog) -> None:
    adapter = HondaAdapter()
    good = _resp("prologue_2026_90210.json")
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([_html_200()], _query(catalog))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([good, _html_200()], _query(catalog))
    with pytest.raises(UpstreamPayloadError):
        adapter.next_requests(_html_200(), _query(catalog), max_pages=3)
    assert adapter.next_requests(good, _query(catalog), max_pages=3) == []


@pytest.mark.parametrize(
    "later",
    [
        json_upstream_response({}, status_code=500),
        UpstreamResponse(status_code=200, headers={}, body=b"not json"),
        json_upstream_response([1, 2]),
        json_upstream_response({"dealers": {}, "inventory": []}),
    ],
    ids=["status", "invalid-json", "non-dict", "missing-lists"],
)
def test_a_failed_later_year_degrades_to_partial_results(
    catalog: Catalog, later: UpstreamResponse
) -> None:
    adapter = HondaAdapter()
    first = _resp("prologue_2026_90210.json")
    alone = adapter.parse([first], _query(catalog, radius=250))
    parsed = adapter.parse([first, later], _query(catalog, radius=250))
    assert len(parsed.vehicles) == len(alone.vehicles) > 0
    assert [(d.kind, d.value) for d in parsed.drift if d.kind == "MALFORMED_PAGE"] == [
        ("MALFORMED_PAGE", "2")
    ]


def test_a_failed_first_year_still_aborts(catalog: Catalog) -> None:
    with pytest.raises(UpstreamStatusError):
        HondaAdapter().parse(
            [json_upstream_response({}, status_code=500), _resp("prologue_2025_90210.json")],
            _query(catalog),
        )


def test_dealers_without_a_distance_are_kept_for_the_haversine_fallback(
    catalog: Catalog,
) -> None:
    doc = _doc("prologue_2026_90210.json")
    code = doc["dealers"][0]["DealerNumber"]
    doc["dealers"][0]["DrivingDistanceMiles"] = None
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    mine = [v for v in parsed.vehicles if v.dealer is not None and v.dealer.raw_code == code]
    assert mine
    assert all(v.distance_miles is None for v in mine)
    assert ("MISSING_DEALER_DISTANCE", code) in {(d.kind, d.value) for d in parsed.drift}


def test_bad_dealer_records_do_not_switch_the_window_cap_off(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    doc["dealers"][0]["DrivingDistanceMiles"] = None
    doc["dealers"][1] = {"DealerNumber": "", "Name": ""}
    doc["dealers"][2] = dict(doc["dealers"][3])
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    assert len(doc["dealers"]) == 50
    assert parsed.window_capped is True


def test_a_capped_window_reports_no_total(catalog: Catalog) -> None:
    adapter = HondaAdapter()
    capped = adapter.parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=100))
    open_ = adapter.parse([_resp("prologue_2026_90210.json")], _query(catalog, radius=25))
    assert capped.total_reported is None
    assert open_.total_reported == len(open_.vehicles)


def test_drivetrain_matches_inside_marketing_names_and_falls_back_to_the_highlight(
    catalog: Catalog,
) -> None:
    doc = _doc("prologue_2026_90210.json")
    models = doc["models"]
    awd_id = next(k for k, m in models.items() if m["ModelMarketingName"] == "EX AWD")
    fwd_id = next(k for k, m in models.items() if m["ModelMarketingName"] == "EX 2WD")
    by_model: dict[str, set[str]] = {}
    for g in doc["inventory"]:
        by_model.setdefault(g["ModelId"], set()).update(v["VIN"] for v in g["VINs"])
    # An empty highlight feature must not matter when the marketing name already says it.
    for mid in (awd_id, fwd_id):
        models[mid]["ModelHighlightFeature"] = ""
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    got = {v.vin: v.drivetrain for v in parsed.vehicles}
    assert {got[v] for v in by_model[awd_id] if v in got} == {"AWD"}
    assert {got[v] for v in by_model[fwd_id] if v in got} == {"FWD"}


def test_an_empty_marketing_name_falls_back_to_the_highlight_feature(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    for m in doc["models"].values():
        m["ModelMarketingName"] = ""
    for g in doc["inventory"]:
        g["ModelMarketingName"] = ""
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    assert {v.drivetrain for v in parsed.vehicles} == {"AWD", "FWD"}


def test_fifty_malformed_dealers_do_not_set_the_window_cap(catalog: Catalog) -> None:
    doc = _doc("prologue_2026_90210.json")
    doc["dealers"] = [{"DealerNumber": "", "Name": ""} for _ in range(50)]
    parsed = HondaAdapter().parse([json_upstream_response(doc)], _query(catalog, radius=250))
    assert parsed.window_capped is False
    assert parsed.vehicles == ()


def test_a_dropped_later_year_leaves_no_total(catalog: Catalog) -> None:
    adapter = HondaAdapter()
    first = _resp("prologue_2026_90210.json")
    ok = adapter.parse([first, _resp("prologue_2025_90210.json")], _query(catalog, radius=25))
    dropped = adapter.parse(
        [first, json_upstream_response({}, status_code=500)], _query(catalog, radius=25)
    )
    assert ok.total_reported == len(ok.vehicles)
    assert dropped.total_reported is None
    assert dropped.window_capped is False


@pytest.mark.parametrize(
    ("model_year", "kind"), [(2024, None), (2027, "UNLISTED_MODEL_YEAR")], ids=["MY2024", "MY2027"]
)
def test_pipeline_drops_pre_window_and_flags_unlisted_model_years(
    catalog: Catalog, model_year: int, kind: str | None
) -> None:
    make = catalog.make("honda")
    assert make is not None
    model = make.model("prologue")
    assert model is not None
    doc = _doc("prologue_2026_90210.json")
    for g in doc["inventory"]:
        g["ModelYear"] = str(model_year)
    adapter = HondaAdapter()
    query = _query(catalog, radius=250)
    parsed = adapter.parse([json_upstream_response(doc)], query)
    assert parsed.vehicles
    clock = FixedClock(datetime(2026, 12, 14, 15, 0, tzinfo=UTC))
    drift = DriftTracker(clock=clock, version="test")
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
    kinds = {e["driftKind"] for e in drift.events}
    if kind is None:
        assert resp.vehicles == []
        assert "UNLISTED_MODEL_YEAR" not in kinds
    else:
        assert resp.vehicles
        assert kind in kinds
