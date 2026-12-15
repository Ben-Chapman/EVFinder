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

"""Unit tests for shared GM AEC inventory adapter ([MFR-CHE], [MFR-GMC], [MFR-CAD], [UPS-001], [UPS-002], [UPS-003], [UPS-007], [UPS-008], [UPS-010], [CAT-001], [CAT-003])."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.gm_aec import (
    CadillacAdapter,
    ChevroletAdapter,
    GmAecAdapter,
    GmcAdapter,
)
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import RecordingTransport, json_upstream_response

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

CHALLENGE_403_HTML = (
    b"<!DOCTYPE html><html lang='en'><head><title>Access Denied</title></head>"
    b"<body><h1>Access Denied</h1><p>You don't have permission to access this server.</p></body></html>"
)


def _make_gm_hit(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "1GT4EADD1TU603414",
        "make": "GMC",
        "model": "HUMMER EV Pickup",
        "year": "2026",
        "driveType": "4WD",
        "fuelType": "Electric Fuel System",
        "baseExteriorColor": "Black",
        "images": [
            {
                "url": (
                    "https://cgi.gmc.com/mmgprod-us/dynres/prove/image.gen"
                    "?i=2026/TT35743/TT35743__3VL/GBA_0ST_1NF.jpg"
                )
            }
        ],
        "variant": {
            "code": "TT35743_3VL",
            "name": "2X",
            "chromeStyleId": "476097",
        },
        "stockDetails": {
            "type": "DealerStock",
            "stockNumber": "TU603414",
            "condition": "NEW",
        },
        "dealer": {
            "name": "SANTA MONICA GMC",
            "postalCode": "904041906",
            "distance": {"unit": "MILES", "value": 6},
            "bac": "327134",
        },
        "pricing": {
            "cash": {
                "msrp": {"value": "99590.0", "prefix": "$"},
                "netPrice": {"value": "95606.0", "prefix": "$"},
            }
        },
        "status": {"deleted": False, "value": "Available Now"},
    }
    base.update(overrides)
    return base


def test_gm_adapters_satisfy_protocol_capabilities_and_honest_headers(catalog: Catalog) -> None:
    adapters: list[GmAecAdapter] = [ChevroletAdapter(), GmcAdapter(), CadillacAdapter()]
    expected_ids = ["chevrolet", "gmc", "cadillac"]
    assert [a.id for a in adapters] == expected_ids

    with pytest.raises(ValueError):
        ChevroletAdapter(page_size=21)
    with pytest.raises(ValueError):
        ChevroletAdapter(page_size=0)

    for adapter in adapters:
        assert isinstance(adapter, Adapter)
        assert adapter.capabilities.has_detail is True
        assert adapter.capabilities.supports_vin_only_detail is True
        assert adapter.capabilities.distance_ordered is True
        assert adapter.capabilities.accepts_year_list is True
        assert adapter.capabilities.provides_in_transit is True
        assert adapter.capabilities.provides_advertised_price is True
        assert adapter.capabilities.provides_dealer_coordinates is False
        assert adapter.capabilities.max_radius == 250
        assert adapter.capabilities.unreported_fields == ("upstreamDaysOnLot",)
        assert len(adapter.capabilities.image_hosts) >= 2
        assert all(h.startswith("https://") for h in adapter.capabilities.image_hosts)
        assert adapter.policy.max_cache_ttl == 3600
        assert adapter.policy.image_policy == "hotlink_only"
        assert adapter.policy.geo_registry_allowed is True
        assert adapter.policy.totals_allowed is True

        make = catalog.make(adapter.id)
        assert make is not None
        assert make.adapter == adapter.id
        model = next(m for m in make.models if m.lifecycle != "retired" and m.enabled)
        q = AdapterQuery(
            model=model,
            years=catalog.years_in_window(model),
            zip="90210",
            radius_mi=300,  # clamped defensively to 250
        )
        reqs = adapter.build_requests(q)
        assert len(reqs) == 1
        req = reqs[0]
        assert req.method == "POST"
        assert req.url.endswith("/aec-cp-discovery-api/p/v1/vehicles/search")
        # UPS-002 honest headers: no forged browser UA, Origin, or Referer.
        lower_hdrs = {k.lower(): v for k, v in req.headers.items()}
        assert "user-agent" not in lower_hdrs
        assert "referer" not in lower_hdrs
        assert "origin" not in lower_hdrs
        assert lower_hdrs["oemid"] == "GM"
        assert lower_hdrs["programid"] == adapter.id.upper()
        assert lower_hdrs["tenantid"] == "0"
        assert lower_hdrs["dealerid"] == "0"
        assert lower_hdrs["client"] == "T1_VSR"

        body = req.json_body
        assert body is not None
        assert body["sort"] == {"name": "distance", "order": "ASC"}
        assert body["pagination"] == {"size": 20}
        assert body["filters"]["geo"] == {"zipCode": "90210", "radius": 250}
        assert "stockType" not in body["filters"]
        assert body["filters"]["year"] == {"values": [str(y) for y in q.years]}


@pytest.mark.parametrize("adapter_cls", [ChevroletAdapter, GmcAdapter, CadillacAdapter])
def test_gm_relay_routes_every_call_through_the_worker_with_its_key(
    catalog: Catalog,
    adapter_cls: type[ChevroletAdapter | GmcAdapter | CadillacAdapter],
) -> None:
    """§9 Q41: with a relay configured, search, facets and detail go to the Worker on GM's path."""
    direct = adapter_cls.from_settings(Settings(env="test", edge_auth_enabled=False))
    relayed = adapter_cls.from_settings(
        Settings(
            env="test",
            edge_auth_enabled=False,
            relay_url="https://gm-relay.example.workers.dev/",
            relay_key=SecretStr("k3y"),
        )
    )
    make = catalog.make(relayed.id)
    assert make is not None
    model = next(m for m in make.models if m.lifecycle != "retired" and m.enabled)
    q = AdapterQuery(model=model, years=catalog.years_in_window(model), zip="90210", radius_mi=50)

    def calls(adapter: GmAecAdapter) -> list[Any]:
        detail = adapter.build_detail_request("1GT4EADD1TU603414", None, model=model)
        assert detail is not None
        return [adapter.build_requests(q)[0], adapter._facets_request(q), detail]

    brand_path = f"/{relayed.id}/shopping/api/"
    for d, r in zip(calls(direct), calls(relayed), strict=True):
        assert d.url.startswith(f"https://www.{relayed.id}.com{brand_path}")
        assert RELAY_KEY_HEADER not in d.headers
        assert r.url == d.url.replace(
            f"https://www.{relayed.id}.com", "https://gm-relay.example.workers.dev"
        )
        assert r.headers == {**d.headers, RELAY_KEY_HEADER: "k3y"}
        assert r.json_body == d.json_body
        # GM answers the genuine python-httpx2 UA through the relay; it never forwards the visitor's.
        assert not r.forward_user_agent
    assert "k3y" not in repr(relayed._relay)


def test_gm_request_builder_handles_cadillac_v_series_bolt_and_missing_upstream(
    catalog: Catalog,
) -> None:
    chevy = catalog.make("chevrolet")
    cad = catalog.make("cadillac")
    assert chevy is not None and cad is not None

    # 2027 Bolt sends ["2027"] and model ["bolt"].
    bolt = chevy.model("bolt")
    assert bolt is not None
    bolt_req = ChevroletAdapter().build_requests(
        AdapterQuery(model=bolt, years=(2027,), zip="90210", radius_mi=25)
    )[0]
    assert bolt_req.json_body is not None
    assert bolt_req.json_body["filters"]["model"] == {"values": ["bolt"]}
    assert bolt_req.json_body["filters"]["year"] == {"values": ["2027"]}

    # BrightDrop 400/600 are disabled via CAT-005 notice and carry no upstream code.
    bd400 = chevy.model("brightdrop-400")
    assert bd400 is not None
    assert bd400.enabled is False
    assert bd400.notice is not None
    with pytest.raises(ValueError, match="upstream"):
        ChevroletAdapter().build_requests(
            AdapterQuery(model=bd400, years=(2025,), zip="90210", radius_mi=25)
        )

    # Cadillac LYRIQ vs LYRIQ-V partition cleanly by vehicleType=SUV vs series=V-Series.
    lyriq = cad.model("lyriq")
    lyriq_v = cad.model("lyriq-v")
    assert lyriq is not None and lyriq_v is not None
    cad_adapter = CadillacAdapter()

    lyriq_body = cad_adapter.build_requests(
        AdapterQuery(model=lyriq, years=(2025, 2026, 2027), zip="90210", radius_mi=25)
    )[0].json_body
    assert lyriq_body is not None
    assert lyriq_body["filters"]["model"] == {"values": ["lyriq"]}
    assert lyriq_body["filters"]["vehicleType"] == {"values": ["SUV"]}
    assert lyriq_body["filters"]["vehicleCategory"] == {"values": ["EV"]}
    assert "series" not in lyriq_body["filters"]

    lyriq_v_body = cad_adapter.build_requests(
        AdapterQuery(model=lyriq_v, years=(2026, 2027), zip="90210", radius_mi=100)
    )[0].json_body
    assert lyriq_v_body is not None
    assert lyriq_v_body["filters"]["model"] == {"values": ["lyriq"]}
    assert lyriq_v_body["filters"]["series"] == {"values": ["V-Series"]}
    assert lyriq_v_body["filters"]["vehicleCategory"] == {"values": ["EV"]}
    assert "vehicleType" not in lyriq_v_body["filters"]

    optiq_v = cad.model("optiq-v")
    assert optiq_v is not None
    optiq_v_body = cad_adapter.build_requests(
        AdapterQuery(model=optiq_v, years=(2026, 2027), zip="90210", radius_mi=100)
    )[0].json_body
    assert optiq_v_body is not None
    assert optiq_v_body["filters"]["model"] == {"values": ["optiq"]}
    assert optiq_v_body["filters"]["series"] == {"values": ["V-Series"]}
    assert optiq_v_body["filters"]["vehicleCategory"] == {"values": ["EV"]}


def test_gm_pagination_facets_scheduling_and_cursor_termination(catalog: Catalog) -> None:
    gmc = catalog.make("gmc")
    assert gmc is not None
    hummer = gmc.model("hummer-ev-pickup")
    assert hummer is not None
    adapter = GmcAdapter()
    q = AdapterQuery(model=hummer, years=(2025, 2026, 2027), zip="90210", radius_mi=100)

    # 1. Empty result -> 0 follow-up calls (no wasted /facets request).
    empty_resp = json_upstream_response({"status": "success", "data": {"count": 0, "hits": []}})
    assert adapter.next_requests(empty_resp, q, max_pages=10) == []

    # 2. Single-page small result (count <= 20) -> schedules year-less /facets only (fixes MFR-CAD <= 20 defect).
    single_resp = json_upstream_response(
        {
            "status": "success",
            "data": {"count": 5, "hits": [_make_gm_hit()], "pagination": {"size": 5}},
        }
    )
    single_next = adapter.next_requests(single_resp, q, max_pages=10)
    assert len(single_next) == 1
    assert single_next[0].url.endswith("/aec-cp-discovery-api/p/v1/vehicles/facets")
    assert single_next[0].json_body is not None
    assert "year" not in single_next[0].json_body["filters"]
    assert single_next[0].json_body["filters"]["model"] == {"values": ["hummer ev pickup"]}
    assert single_next[0].json_body["filters"]["geo"] == {"zipCode": "90210", "radius": 100}

    # 3. Multi-page result (count=57 -> 3 search pages) capped by max_pages:
    # schedules /facets + page 2 via nextPageToken + page 3 via from=40.
    p1_resp = json_upstream_response(
        {
            "status": "success",
            "data": {
                "count": 57,
                "hits": [_make_gm_hit()],
                "pagination": {"size": 20, "nextPageToken": "CURSOR_P1"},
            },
        }
    )
    follow_ups = adapter.next_requests(p1_resp, q, max_pages=10)
    assert len(follow_ups) == 3
    assert follow_ups[0].url.endswith("/vehicles/facets")
    assert follow_ups[1].json_body is not None
    assert follow_ups[1].json_body["pagination"] == {"size": 20, "nextPageToken": "CURSOR_P1"}
    assert follow_ups[2].json_body is not None
    assert follow_ups[2].json_body["pagination"] == {"size": 20, "from": 40}

    # Page cap enforcement (e.g. count=200 -> 10 pages, capped at max_pages=3 -> facets + p2 + p3).
    large_resp = json_upstream_response(
        {
            "status": "success",
            "data": {
                "count": 200,
                "hits": [_make_gm_hit()],
                "pagination": {"size": 20, "nextPageToken": "CURSOR_LARGE"},
            },
        }
    )
    capped = adapter.next_requests(large_resp, q, max_pages=3)
    assert len(capped) == 3

    # 4. Repeating cursor or stuck non-empty cursor with 0 hits terminates pagination (UPS-003).
    assert adapter.next_requests(p1_resp, q, max_pages=10, seen_tokens={"CURSOR_P1"}) == [
        follow_ups[0]
    ]
    stuck_resp = json_upstream_response(
        {
            "status": "success",
            "data": {"count": 40, "hits": [], "pagination": {"size": 20, "nextPageToken": "STUCK"}},
        }
    )
    assert adapter.next_requests(stuck_resp, q, max_pages=10) == []


def test_gm_inventory_parsing_statuses_dates_recalls_non_bev_and_ported_gmc_cases(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    gmc = catalog.make("gmc")
    assert gmc is not None
    gmc_enabled = replace(gmc, enabled=True)
    hummer = gmc_enabled.model("hummer-ev-pickup")
    assert hummer is not None
    adapter = GmcAdapter()
    q = AdapterQuery(model=hummer, years=(2025, 2026), zip="90210", radius_mi=100)

    hits = [
        # 1. Standard Available Now hit (ported gmc.test.js).
        _make_gm_hit(id="1GT4EADD1TU603414", year="2025"),
        # 2. In Transit hit with GM's English month date "December 16, 2026".
        _make_gm_hit(
            id="1GT4EBDD8TU606204",
            year="2026",
            status={"deleted": False, "value": "In Transit"},
            stockDetails={
                "type": "DealerStock",
                "stockNumber": "TU606204",
                "estimatedDeliveryDate": "December 16, 2026",
                "condition": "NEW",
            },
        ),
        # 3. Ready To Ship To Dealer -> IN_TRANSIT.
        _make_gm_hit(
            id="1GT4EBDD8TU606205",
            year="2026",
            status={"deleted": False, "value": "Ready To Ship To Dealer"},
        ),
        # 4. CentralStock with missing status -> IN_TRANSIT, "In Transit" (MFR-CAD).
        _make_gm_hit(
            id="1GT4EBDD8TU606206",
            year="2026",
            status=None,
            stockDetails={"type": "CentralStock", "condition": "NEW"},
        ),
        # 5. Recalled vehicle (status=None, recall.isRecalled=True) -> KEPT & UNLABELLED (UPS-008, §9 Q3).
        _make_gm_hit(
            id="1GT4EBDD8TU606207",
            year="2026",
            status=None,
            recall={"isRecalled": True, "value": "Temporarily Unavailable"},
        ),
        # 6. Missing pricing, driveType, variant, distance -> clean nulls/UNKNOWN (ported gmc.test.js).
        _make_gm_hit(
            id="1GT4EBDD8TU606208",
            year="2026",
            pricing=None,
            driveType=None,
            variant=None,
            images=None,
            baseExteriorColor=None,
            dealer={"name": "SANTA MONICA GMC", "postalCode": "904041906", "bac": "327134"},
            status=None,
        ),
        # 7. Unlisted model year 2027 (hummer query only passed (2025, 2026); model supported_years patched below).
        _make_gm_hit(id="1GT4EBDD8TU606209", year="2027"),
        # 8. Out-of-window model year 2024 -> dropped by normalize_inventory (UPS-008).
        _make_gm_hit(id="1GT4EBDD8TU606210", year="2024"),
        # 9. Non-BEV vehicle -> excluded by adapter (CAT-001).
        _make_gm_hit(id="1GT4EBDD8TU606211", year="2026", fuelType="Gasoline Fuel"),
        _make_gm_hit(id="1GT4EBDD8TU606212", year="2026", fuelType="Plug-In Electric/Gas"),
        # 10. Duplicate VIN across page 2 -> deduplicated (UPS-003).
        # 11. Unmapped status string -> UNKNOWN + drift (UPS-007).
        _make_gm_hit(
            id="1GT4EBDD8TU606213",
            year="2026",
            status={"deleted": False, "value": "Mystery Hold"},
            driveType="6WD",
        ),
    ]
    facets_resp = json_upstream_response(
        {
            "data": {
                "exteriorColor": [{"displayValue": "Onyx Black", "values": ["GBA"]}],
                "interiorColor": [],
            }
        },
        headers={"content-type": "application/json"},
    )
    p1 = json_upstream_response(
        {"status": "success", "data": {"count": len(hits), "hits": hits[:6]}}
    )
    p2 = json_upstream_response(
        {"status": "success", "data": {"count": len(hits), "hits": [hits[0], *hits[6:]]}}
    )

    hummer_25_26 = replace(hummer, supported_years=(2025, 2026))
    q_narrow = replace(q, model=hummer_25_26)
    parsed = adapter.parse([p1, facets_resp, p2], q_narrow)

    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=gmc_enabled,
        model=hummer_25_26,
        adapter=adapter,
        query=q_narrow,
        geo_resolver=GeoResolver(),
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )

    by_vin = {v.vin: v for v in resp.vehicles}
    # Non-BEV (6211, 6212) and MY2024 (6210) excluded; duplicate 3414 deduplicated.
    assert "1GT4EBDD8TU606210" not in by_vin
    assert "1GT4EBDD8TU606211" not in by_vin
    assert "1GT4EBDD8TU606212" not in by_vin
    assert {v.model_year for v in resp.vehicles} == {2025, 2026, 2027}

    v1 = by_vin["1GT4EADD1TU603414"]
    assert v1.trim == "2X"
    assert v1.exterior_color == "Onyx Black"
    assert v1.interior_color == "Granite Drift"
    assert v1.drivetrain == "4WD"
    assert v1.drivetrain_label == "Four Wheel Drive"
    assert v1.msrp == 99590.0
    assert v1.pricing.advertised == 95606.0
    assert v1.availability.status == "IN_STOCK"
    assert v1.availability.label == "Available Now"
    assert v1.availability.date is None
    assert v1.distance_miles == 6.0
    assert v1.dealer_code == "gmc:327134"
    assert resp.dealers["gmc:327134"].name == "Santa Monica GMC"
    assert resp.dealers["gmc:327134"].zip == "90404"
    assert v1.media.primary is not None
    assert v1.media.primary.kind == "RENDER"
    assert v1.media.hotlink_only is True

    v_it = by_vin["1GT4EBDD8TU606204"]
    assert v_it.availability.status == "IN_TRANSIT"
    assert v_it.availability.label == "In Transit"
    assert v_it.availability.date == date(2026, 12, 16)

    assert by_vin["1GT4EBDD8TU606205"].availability.status == "IN_TRANSIT"
    assert by_vin["1GT4EBDD8TU606206"].availability.status == "IN_TRANSIT"
    assert by_vin["1GT4EBDD8TU606206"].availability.label == "In Transit"

    # Recalled vehicle kept with zero recall labeling!
    v_rec = by_vin["1GT4EBDD8TU606207"]
    assert v_rec.availability.label == "Check With Dealer"
    assert "recall" not in v_rec.availability.label.lower()
    assert "temporarily unavailable" not in v_rec.availability.label.lower()

    # Missing fields -> clean nulls / UNKNOWN (never 0 price or "N/A").
    v_miss = by_vin["1GT4EBDD8TU606208"]
    assert v_miss.msrp is None
    assert v_miss.pricing.advertised is None
    assert v_miss.trim is None
    assert v_miss.exterior_color is None
    assert v_miss.interior_color is None
    assert v_miss.drivetrain == "UNKNOWN"
    assert v_miss.distance_miles is None
    assert v_miss.availability.label == "Check With Dealer"

    # Unmapped status, unmapped drivetrain, and unlisted MY2027 each recorded in drift.
    drift_kinds = {e["driftKind"] for e in drift.events}
    assert "UNMAPPED_STATUS_CODE" in drift_kinds
    assert "UNMAPPED_DRIVETRAIN" in drift_kinds
    assert "UNLISTED_MODEL_YEAR" in drift_kinds


def test_gm_empty_forms_not_found_and_challenge_html_rejection(catalog: Catalog) -> None:
    cad = catalog.make("cadillac")
    assert cad is not None
    lyriq = cad.model("lyriq")
    assert lyriq is not None
    adapter = CadillacAdapter()
    q = AdapterQuery(model=lyriq, years=(2025, 2026, 2027), zip="99701", radius_mi=25)

    # Empty responses list, count=0, legacy inventory.notFound envelope, and 404 search not-found -> empty vehicles.
    assert adapter.parse([], q).vehicles == ()
    assert (
        adapter.parse(
            [json_upstream_response({"status": "success", "data": {"count": 0, "hits": []}})], q
        ).vehicles
        == ()
    )
    not_found_env = json_upstream_response(
        {"status": "failed", "errorDetails": {"key": "inventory.notFound"}}
    )
    assert adapter.parse([not_found_env], q).vehicles == ()
    assert adapter.next_requests(not_found_env, q, max_pages=5) == []
    not_found_404 = json_upstream_response(
        {"status": "failed", "errorDetails": {"key": "inventory.notFound"}}, status_code=404
    )
    assert adapter.parse([not_found_404], q).vehicles == ()

    # Anti-bot challenge 403 HTML or 200 non-JSON HTML must raise UpstreamStatusError/UpstreamPayloadError.
    challenge = UpstreamResponse(
        status_code=403,
        headers={"content-type": "text/html; charset=utf-8"},
        body=CHALLENGE_403_HTML,
    )
    with pytest.raises((UpstreamStatusError, UpstreamPayloadError)):
        adapter.parse([challenge], q)
    with pytest.raises((UpstreamStatusError, UpstreamPayloadError)):
        adapter.next_requests(challenge, q, max_pages=5)

    html_200 = UpstreamResponse(
        status_code=200,
        headers={"content-type": "text/html"},
        body=b"<html><body>Challenge</body></html>",
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([html_200], q)

    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"status": "success", "data": "bad"})], q)


async def test_gm_vin_detail_det003_sections_range_label_and_mpge_guard(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    chevy_adapter = ChevroletAdapter()
    gmc_adapter = GmcAdapter()
    cad_adapter = CadillacAdapter()

    # Invalid VIN -> build_detail_request and detail() return None.
    assert chevy_adapter.build_detail_request("BAD_VIN", None) is None
    assert (
        await chevy_adapter.detail(
            "BAD_VIN",
            None,
            transport=RecordingTransport(lambda _r, _t: json_upstream_response({})),
            clock=fixed_clock,
        )
        is None
    )

    # VIN-only detail request sends honest headers + client=UI and needs no ref or searcher ZIP.
    det_req = chevy_adapter.build_detail_request("3GN7DMRP0TS193541", None)
    assert det_req is not None
    assert det_req.method == "POST"
    assert det_req.url.endswith("/aec-cp-ims-apigateway/p/v1/vehicles/detail")
    lower_hdrs = {k.lower(): v for k, v in det_req.headers.items()}
    assert lower_hdrs["client"] == "UI"
    assert lower_hdrs["programid"] == "CHEVROLET"
    assert "referer" not in lower_hdrs
    assert "origin" not in lower_hdrs
    assert "user-agent" not in lower_hdrs

    # 1. Chevrolet detail with min..max batteryRange (285..319) and bogus 10 MPG placeholder:
    # MFR-CHE requires "{min}–{max} miles" under "EPA Est. Range" (not "MPG"), and bogus 10 MPG omitted!
    chevy_payload = {
        "status": "success",
        "data": {
            "id": "3GN7DMRP0TS193541",
            "year": 2026,
            "make": "Chevrolet",
            "model": "Equinox EV",
            "driveType": "FWD",
            "mileage": 12.0,
            "seatingCapacity": 5,
            "category": {"vehicleType": "SUV", "bodyStyle": "SUV"},
            "variant": {"code": "1MB48_2LT", "name": "LT", "merchandisingModelCode": "1MB48"},
            "extColor": {"optionCode": "GXD", "name": "Sterling Gray Metallic"},
            "intColor": {"optionCode": "EKV", "name": "Black, Cloth seat trim"},
            "packageOemCodes": ["2LT", "PCR"],
            "pricing": {
                "cash": {
                    "msrp": {"value": "40185.0"},
                    "destinationCharge": {"value": "1395.0"},
                    "netPrice": {"value": "39185.0"},
                }
            },
            "techSpecs": {
                "engine": {"horsePower": {"value": 220, "unit": "hp"}},
                "fuel": {
                    "fuelType": {"type": "Electric Fuel System", "description": "Electric"},
                    "performance": {
                        "batteryRange": {"min": 285, "max": 319, "unit": "mi"},
                        "economy": {
                            "city": {"low": 10, "high": 10, "unit": "MPG"},
                            "highway": {"low": 10, "high": 10, "unit": "MPG"},
                            "combined": {"low": 10, "high": 10, "unit": "MPG"},
                        },
                    },
                },
            },
            "installedOptions": [
                {"displayName": "Comfort Package", "pricing": {"value": "1455.0"}},
                {"displayName": "Standard Delete Option", "pricing": {"value": "0"}},
            ],
            "keyFeatures": [
                {"label": "Engine", "value": "Engine, none"},
                {"label": "Transmission", "value": "Transmission, none (electric drive unit)"},
                {"label": "Est. Battery Range", "value": "319 mi"},
                {"label": "Wheel", "value": '19" Aluminum Wheels'},
            ],
            "warranty": [
                {"label": "Basic", "values": ["3 Years/36,000 Miles"]},
                {"label": "Hybrid/Electric Components", "values": ["8 Years/100,000 Miles"]},
            ],
            "media": {
                "images": {
                    "exterior": [
                        {"angle": "deg01", "url": "https://cgi.chevrolet.com/img1.jpg"},
                        {"angle": "deg03", "url": "https://cgi.chevrolet.com/img2.jpg"},
                    ]
                }
            },
            "status": {"value": "In Transit"},
            "stockDetails": {
                "type": "DealerStock",
                "number": "861254",
                "condition": "NEW",
                "estimatedDeliveryDate": "December 23, 2026",
            },
            "dealer": {"bac": "259910", "name": "CHEVROLET VAN NUYS", "postalCode": "914013319"},
        },
    }
    parsed_chevy = await chevy_adapter.detail(
        "3GN7DMRP0TS193541",
        None,
        transport=RecordingTransport(lambda _r, _t: json_upstream_response(chevy_payload)),
        clock=fixed_clock,
    )
    assert parsed_chevy is not None
    assert parsed_chevy.not_listed is False
    assert parsed_chevy.model_slug == "equinox-ev"
    assert parsed_chevy.vehicle is not None
    assert parsed_chevy.vehicle.exterior_color == "Sterling Gray Metallic"
    assert parsed_chevy.vehicle.interior_color == "Black"
    assert parsed_chevy.vehicle.msrp == 40185.0
    assert parsed_chevy.vehicle.advertised_price == 39185.0
    assert parsed_chevy.vehicle.availability_date == date(2026, 12, 23)
    assert parsed_chevy.media is not None
    assert parsed_chevy.media.angles == [
        "https://cgi.chevrolet.com/img1.jpg",
        "https://cgi.chevrolet.com/img2.jpg",
    ]

    # Closed section order invariant & DET-003 cleanliness checks.
    section_indices = [
        CLOSED_SECTION_ORDER.index(it.section) for it in parsed_chevy.items if it.section
    ]
    assert section_indices == sorted(section_indices)
    for it in parsed_chevy.items:
        assert it.label.strip() != ""
        assert it.value.strip() != ""
        low = it.value.lower()
        assert "undefined" not in low
        assert "null" not in low
        assert "nan" not in low
        assert "engine, none" not in low
        assert "transmission, none" not in low

    triples = [(it.section, it.label, it.value) for it in parsed_chevy.items]
    assert ("Pricing", "MSRP", "$40,185") in triples
    assert ("Pricing", "Destination Charge", "$1,395") in triples
    assert ("Pricing", "Net Price", "$39,185") in triples
    assert ("Performance", "Horsepower", "220 hp") in triples
    assert ("Drivetrain & range", "EPA Est. Range", "285–319 miles") in triples
    assert not any("MPG" in it.label for it in parsed_chevy.items)
    assert not any("10 MPGe" in it.value for it in parsed_chevy.items)
    assert ("Options & packages", "Option", "Comfort Package: $1,455") in triples
    assert ("Options & packages", "Option", "Standard Delete Option") in triples
    assert ("Order & production", "Exterior Color Code", "GXD") in triples
    assert ("Order & production", "Interior Color Code", "EKV") in triples
    assert ("Logistics", "Estimated Delivery Date", "Dec 23 2026") in triples
    assert ("Logistics", "Mileage", "12 mi") in triples
    assert ("Dealer", "Dealer Name", "Chevrolet Van Nuys") in triples
    assert ("Dealer", "Dealer Code", "259910") in triples
    assert ("Dealer", "Dealer ZIP", "91401") in triples

    # 2. Standalone V-Series & GMC detail resolution + real MPGe (>= 25) & equal min==max range.
    lyriq_v_detail = {
        "status": "success",
        "data": {
            "id": "1GYXPZRL0VZ600297",
            "year": 2027,
            "make": "Cadillac",
            "model": "LYRIQ",
            "driveType": "AWD",
            "category": {"vehicleType": "Performance", "bodyStyle": "SUV"},
            "variant": {"code": "6MD26_1SV", "name": "V-Series"},
            "techSpecs": {
                "fuel": {
                    "performance": {
                        "batteryRange": {"min": 285, "max": 285, "unit": "mi"},
                        "economy": {
                            "combined": {"low": 88, "high": 92, "unit": "MPG"},
                            "city": {"low": 94, "high": 94, "unit": "MPG"},
                            "highway": {"low": 84, "high": 84, "unit": "MPG"},
                        },
                    }
                }
            },
            "dealer": {"bac": "327118", "name": "CADILLAC OF BEVERLY HILLS", "postalCode": "90211"},
        },
    }
    parsed_lv = cad_adapter.parse_detail(
        "1GYXPZRL0VZ600297", json_upstream_response(lyriq_v_detail)
    )
    assert parsed_lv.model_slug == "lyriq-v"
    lv_triples = [(it.section, it.label, it.value) for it in parsed_lv.items]
    assert ("Drivetrain & range", "EPA Est. Range", "285 miles") in lv_triples
    assert ("Drivetrain & range", "EPA Est. Combined", "88–92 MPGe") in lv_triples
    assert ("Drivetrain & range", "City Efficiency", "94 MPGe") in lv_triples
    assert ("Drivetrain & range", "Highway Efficiency", "84 MPGe") in lv_triples

    gmc_detail = {
        "status": "success",
        "data": {
            "id": "1GT4EBDD5TU601848",
            "year": 2026,
            "make": "GMC",
            "model": "HUMMER EV Pickup",
            "driveType": "4WD",
            "variant": {"name": "2X"},
            "dealer": {"bac": "327134", "name": "SANTA MONICA GMC", "postalCode": "904041906"},
        },
    }
    parsed_gmc = gmc_adapter.parse_detail("1GT4EBDD5TU601848", json_upstream_response(gmc_detail))
    assert parsed_gmc.model_slug == "hummer-ev-pickup"
    assert ("Dealer", "Dealer Name", "Santa Monica GMC") in [
        (it.section, it.label, it.value) for it in parsed_gmc.items
    ]

    # 3. Detail not-found (404, errorDetails.notFound, empty data, VIN mismatch) & error/challenge guards.
    nf_404 = json_upstream_response(
        {"status": "failed", "errorDetails": {"key": "imsApiGateway.inventory.notFound"}},
        status_code=404,
    )
    assert cad_adapter.parse_detail("1GYXPZRL0VZ600297", nf_404).not_listed is True
    assert (
        cad_adapter.parse_detail(
            "1GYXPZRL0VZ600297", json_upstream_response({"status": "success", "data": {}})
        ).not_listed
        is True
    )
    # Mismatched returned VIN -> not_listed=True
    assert (
        cad_adapter.parse_detail(
            "1GYKPURK5VZ305779", json_upstream_response(lyriq_v_detail)
        ).not_listed
        is True
    )

    with pytest.raises(UpstreamStatusError):
        cad_adapter.parse_detail(
            "1GYXPZRL0VZ600297", json_upstream_response({"error": "boom"}, status_code=500)
        )
    with pytest.raises((UpstreamStatusError, UpstreamPayloadError)):
        cad_adapter.parse_detail(
            "1GYXPZRL0VZ600297",
            UpstreamResponse(
                status_code=403,
                headers={"content-type": "text/html"},
                body=CHALLENGE_403_HTML,
            ),
        )
