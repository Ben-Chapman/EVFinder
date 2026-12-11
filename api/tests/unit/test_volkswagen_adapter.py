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

"""Unit tests for VolkswagenAdapter ([MFR-VW], [UPS-005], [DET-003], [UPS-001], [UPS-003], [UPS-007], [UPS-008], [UPS-011])."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.detail_ref import decode_detail_ref
from evfinder.adapters.volkswagen import VolkswagenAdapter, carid_to_bff_key
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.schemas.models import Geo
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTimeoutError,
)
from tests.conftest import RecordingTransport, json_upstream_response


def test_vw_protocol_capabilities_km_conversion_and_pagination(catalog: Catalog) -> None:
    with pytest.raises(ValueError, match="page_size"):
        VolkswagenAdapter(page_size=0)
    with pytest.raises(ValueError, match="page_size"):
        VolkswagenAdapter(page_size=13)

    adapter = VolkswagenAdapter(
        fallback_bff_host="v3-128-1.gsl.feature-app.io",
        fallback_api_key="test-cfg-key",
    )
    assert isinstance(adapter, Adapter)
    assert adapter.id == "volkswagen"
    assert adapter.capabilities.needs_geo is True
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.accepts_year_list is False
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.provides_advertised_price is False
    assert adapter.capabilities.provides_days_on_lot is False
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.supports_vin_only_detail is False
    assert adapter.capabilities.image_hosts == ("https://media.volkswagen.com",)
    assert adapter.policy.image_policy == "hotlink_only"

    make = catalog.make("volkswagen")
    assert make is not None
    id4 = make.model("id.4")
    buzz = make.model("id.buzz")
    assert id4 is not None and buzz is not None
    assert id4.upstream["code"] == "BQIE"
    assert buzz.upstream["code"] == "BQII"
    assert id4.supported_years == (2025, 2026)
    assert buzz.supported_years == (2025,)

    # Missing geo raises ValueError.
    with pytest.raises(ValueError, match="geo"):
        adapter.build_requests(
            AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=10, geo=None)
        )

    origin = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q10 = AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=10, geo=origin)
    reqs = adapter.build_requests(q10)
    assert len(reqs) == 1
    req = reqs[0]
    assert req.method == "GET"
    parsed_url = urlsplit(req.url)
    assert parsed_url.scheme == "https"
    assert parsed_url.netloc == "v3-128-1.gsl.feature-app.io"
    assert parsed_url.path == "/bff/car/search"

    # Honest headers: no forged User-Agent, Origin, or Referer.
    lower_hdrs = {k.lower() for k in req.headers}
    assert "user-agent" not in lower_hdrs
    assert "origin" not in lower_hdrs
    assert "referer" not in lower_hdrs

    qs = parse_qs(parsed_url.query)
    assert qs["t_cartype"] == ["N"]
    assert qs["t_manuf"] == ["BQ"]
    assert qs["t_model"] == ["BQIE"]
    # ceil(10 * 1.60934) == 17 km; no upstream year filter sent (MFR-VW).
    assert qs["t_geo"] == ["34.10052,-118.41463,17"]
    assert qs["sort"] == ["DISTANCE"]
    assert qs["sortdirection"] == ["ASC"]
    assert qs["pageitems"] == ["12"]
    assert qs["page"] == ["1"]
    assert qs["oneapiKey"] == ["test-cfg-key"]
    assert "t_my_fr" not in qs and "t_my_to" not in qs

    # Pagination follows meta.pageMax capped by max_pages.
    first_resp = json_upstream_response(
        {"cars": [], "meta": {"page": 1, "pageItems": 12, "pageMax": 5, "resultNumber": 54}}
    )
    follow = adapter.next_requests(first_resp, q10, max_pages=3)
    pages = [parse_qs(urlsplit(r.url).query)["page"][0] for r in follow]
    assert pages == ["2", "3"]

    # The BFF ignores `pageitems` and always serves 12 rows per page; a configured smaller page size
    # must not over-compute pages from resultNumber (50 rows / 12 = 5 pages, never 50 / 6 = 9).
    small_pages = VolkswagenAdapter(page_size=6)
    follow_all = small_pages.next_requests(first_resp, q10, max_pages=20)
    assert [parse_qs(urlsplit(r.url).query)["page"][0] for r in follow_all] == [
        "2",
        "3",
        "4",
        "5",
    ]


def _make_vw_car(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "vin": "1V2CRPE89TC001353",
        "carid": "USA22507VW260498",
        "key": carid_to_bff_key("USA22507VW260498"),
        "cartype": {"code": "N", "value": "New vehicle"},
        "title": "2026 Volkswagen ID.4 Pro",
        "trimName": "Pro",
        "subtitle": {"value": "Pro"},
        "model": {"value": "Volkswagen ID.4", "mbv": {"code": "E813RN"}},
        "modelyear": {"value": "2026"},
        "salesModelYear": {"value": "2026"},
        "salesModelCode": "E813MN",
        "color": {"in": [], "out": {"code": "08", "value": "Pure Gray"}},
        "drive": {"value": "Rear-wheel drive"},
        "parsedPrice": {"value": 47004},
        "deliveryInfo": {"value": "NEW in stock"},
        "availableFrom": "Immediately",
        "businessModel": "dealer_stock",
        "powerLabel": " (282 HP)",
        "buildMyDealLinks": {
            "onlineSalesUrl": "https://dealer.example.com/inventory/id4-1V2CRPE89TC001353/",
        },
        "images": [
            {
                "key": "front_right_false_",
                "type": "render",
                "href": "https://media.volkswagen.com/Vilma/V/E81/2026/Front_Right/abc.png?width=1920",
            },
            {
                "key": "side_left_false_",
                "type": "render",
                "href": "https://media.volkswagen.com/Vilma/V/E81/2026/Side_Left/def.png?width=1920",
            },
        ],
        "dealer": {
            "hid": "22507",
            "key": "USA22507",
            "name": {"value": "Galpin VW of San Fernando Valley"},
            "street": {"value": "15421 Roscoe Blvd"},
            "city": {"value": "North Hills"},
            "region": {"value": "CA"},
            "zip": {"value": "91343"},
            "phone": {"value": "8185550100"},
            "position": {
                "latitude": {"value": "34.2217"},
                "longitude": {"value": "-118.469"},
            },
        },
    }
    base.update(overrides)
    return base


def test_vw_ported_inventory_cases_km_regression_4motion_dealer_fields_and_fairbanks_empty(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("volkswagen")
    assert make is not None
    id4 = make.model("id.4")
    buzz = make.model("id.buzz")
    assert id4 is not None and buzz is not None

    adapter = VolkswagenAdapter(fallback_api_key="test-key")
    origin_la = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q_la = AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=50, geo=origin_la)

    # 1. Empty responses ({}, {"cars": []}) and Fairbanks, AK (99701) -> vehicles: [].
    assert adapter.parse([json_upstream_response({})], q_la).vehicles == ()
    assert adapter.parse([json_upstream_response({"cars": []})], q_la).vehicles == ()

    origin_ak = Geo(lat=64.84529, lon=-147.7221, precision="ZIP")
    q_ak = AdapterQuery(model=id4, years=(2025, 2026), zip="99701", radius_mi=50, geo=origin_ak)
    ak_parsed = adapter.parse(
        [json_upstream_response({"cars": [], "meta": {"pageMax": 0, "resultNumber": 0}})], q_ak
    )
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    geo_resolver = GeoResolver(
        zip5={"90210": (34.10052, -118.41463), "99701": (64.84529, -147.7221)}
    )
    ak_inv = normalize_inventory(
        parsed=ak_parsed,
        catalog=catalog,
        make=make,
        model=id4,
        adapter=adapter,
        query=q_ak,
        geo_resolver=geo_resolver,
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    assert ak_inv.vehicles == []
    assert ak_inv.dealers == {}

    # Malformed / error payload on page 1 raises UpstreamPayloadError.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([json_upstream_response({"message": "Internal Server Error"})], q_la)
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [UpstreamResponse(200, {"content-type": "text/html"}, b"<html>Error</html>")], q_la
        )

    # 2. Ported volkswagen.test.js cases + live 2026 title-without-year + 4MOTION + CPO filter + window:
    cars = [
        # Row 0: base RWD, dealer_stock, empty color.in -> None (never "N/A"), dealer city/state/zip/phone.
        _make_vw_car(vin="1V2CRPE89TC001350"),
        # Row 1: ID. Buzz style year-prefixed title ignoring verbose subtitle + GALAXY BLACK interior + AWD.
        _make_vw_car(
            vin="1V2CRPE89TC001351",
            title="2025 Volkswagen ID.4 Pro S",
            trimName=None,
            modelyear={"value": "2025"},
            subtitle={
                "value": "ID.4 Pro long wheelbase 210 kW, all-wheel drive, 1-speed automatic"
            },
            color={"in": [{"value": "GALAXY BLACK"}], "out": {"value": "PURE GRAY"}},
            drive={"value": "All-Wheel Drive"},
        ),
        # Row 2: Live 2026 BFF title WITHOUT year prefix ("Volkswagen ID.4 Pro S" while subtitle is "Pro") + 4MOTION!
        _make_vw_car(
            vin="1V2CRPE89TC001352",
            title="Volkswagen ID.4 Pro S",
            trimName="Pro S",
            subtitle={"value": "Pro"},
            drive={"value": "4MOTION"},
        ),
        # Row 3: Unexpected title falls back to subtitle + FWD + in_transit with ISO availableFrom.
        _make_vw_car(
            vin="1V2CRPE89TC001353",
            title="Some Unexpected Title",
            trimName=None,
            subtitle={"value": "Pro S Plus"},
            drive={"value": "Front-wheel drive"},
            businessModel="in_transit",
            availableFrom="2026-09-15",
            parsedPrice={"value": 0},
        ),
        # Row 4: CPO vehicle (cartype.code == "U") -> dropped!
        _make_vw_car(
            vin="1V2CRPE89TC001354",
            cartype={"code": "U", "value": "Certified Pre-Owned"},
        ),
        # Row 5: Out-of-window MY2024 -> dropped by normalize_inventory (UPS-008).
        _make_vw_car(vin="1V2CRPE89TC001355", modelyear={"value": "2024"}),
        # Row 6: Unlisted MY2027 -> kept + UNLISTED_MODEL_YEAR drift (UPS-007).
        _make_vw_car(vin="1V2CRPE89TC001356", modelyear={"value": "2027"}),
        # Row 7: Same VIN as row 0 -> deduplicated by the shared normalization pipeline.
        _make_vw_car(vin="1V2CRPE89TC001350", trimName="Duplicate Ignored"),
    ]
    parsed = adapter.parse(
        [json_upstream_response({"cars": cars, "meta": {"pageMax": 1, "resultNumber": 7}})], q_la
    )
    inv = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=id4,
        adapter=adapter,
        query=q_la,
        geo_resolver=geo_resolver,
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    by_vin = {v.vin: v for v in inv.vehicles}
    assert "1V2CRPE89TC001354" not in by_vin  # CPO dropped
    assert "1V2CRPE89TC001355" not in by_vin  # MY2024 dropped
    assert len(by_vin) == 5

    v0 = by_vin["1V2CRPE89TC001350"]
    assert v0.trim == "Pro"
    assert v0.exterior_color == "Pure Gray"
    assert v0.interior_color is None
    assert v0.drivetrain == "RWD"
    assert v0.drivetrain_label == "Rear Wheel Drive"
    assert v0.msrp == 47004.0
    assert v0.availability.status == "IN_STOCK"
    assert v0.availability.label == "In Stock"
    assert v0.availability.date is None
    assert v0.distance_miles == pytest.approx(8.93, abs=0.05)
    assert v0.links.online_sales == "https://dealer.example.com/inventory/id4-1V2CRPE89TC001353/"
    assert v0.media.primary is not None
    assert v0.media.primary.kind == "RENDER"
    assert "width=960" in v0.media.primary.url
    assert v0.media.primary.profile_url is not None
    assert "Side_Left" in v0.media.primary.profile_url

    # Dealer city, state, ZIP, phone, and EXACT coordinates emitted (MFR-VW).
    dlr = inv.dealers["volkswagen:22507"]
    assert dlr.name == "Galpin VW Of San Fernando Valley"
    assert dlr.address == "15421 Roscoe Blvd"
    assert dlr.city == "North Hills"
    assert dlr.state == "CA"
    assert dlr.zip == "91343"
    assert dlr.phone == "+18185550100"
    assert dlr.geo.precision == "EXACT"
    assert dlr.geo.lat == pytest.approx(34.2217)
    assert dlr.geo.lon == pytest.approx(-118.469)

    # detailRef decodes cleanly and carries carid + dealer ZIP (zero searcher data).
    decoded_ref = decode_detail_ref(v0.detail_ref, make=make)
    assert decoded_ref == {
        "model_slug": "id.4",
        "model_year": 2026,
        "dealer_code": "USA22507VW260498",
        "dealer_zip": "91343",
    }

    v1 = by_vin["1V2CRPE89TC001351"]
    assert v1.trim == "Pro S"
    assert v1.interior_color == "Galaxy Black"
    assert v1.drivetrain == "AWD"
    assert v1.drivetrain_label == "All Wheel Drive"

    v2 = by_vin["1V2CRPE89TC001352"]
    assert v2.trim == "Pro S"
    assert v2.drivetrain == "AWD"
    assert v2.drivetrain_label == "4MOTION"

    v3 = by_vin["1V2CRPE89TC001353"]
    assert v3.trim == "Pro S Plus"
    assert v3.drivetrain == "FWD"
    assert v3.msrp is None
    assert v3.availability.status == "IN_TRANSIT"
    assert v3.availability.label == "In Transit"
    assert v3.availability.date == date(2026, 9, 15)

    assert by_vin["1V2CRPE89TC001356"].model_year == 2027
    assert any(ev["driftKind"] == "UNLISTED_MODEL_YEAR" for ev in drift.events)

    # 3. KM-conversion regression (MFR-VW): a 10-mile search sends 17 km (10.56 mi) upstream,
    #    retains the ~8.93-mile dealer (North Hills), and excludes an ~11.0-mile dealer!
    q10 = AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=10, geo=origin_la)
    near_car = _make_vw_car(vin="1V2CRPE89TC001360")  # ~8.93 mi from 90210
    far_11mi_car = _make_vw_car(
        vin="1V2CRPE89TC001361",
        dealer={
            "hid": "22999",
            "name": {"value": "VW 11 Miles Away"},
            "city": {"value": "Burbank"},
            "region": {"value": "CA"},
            "zip": {"value": "91502"},
            # ~11.02 miles north-east of 90210 (within 17 km = 10.56 mi? No, 11.02 mi > 10.0 mi)
            "position": {
                "latitude": {"value": "34.2600"},
                "longitude": {"value": "-118.41463"},
            },
        },
    )
    km_parsed = adapter.parse([json_upstream_response({"cars": [near_car, far_11mi_car]})], q10)
    assert km_parsed.vehicles[0].distance_miles == pytest.approx(8.93, abs=0.05)
    assert km_parsed.vehicles[1].distance_miles == pytest.approx(11.02, abs=0.1)
    km_inv = normalize_inventory(
        parsed=km_parsed,
        catalog=catalog,
        make=make,
        model=id4,
        adapter=adapter,
        query=q10,
        geo_resolver=geo_resolver,
        drift=drift,
        fetched_at=fixed_clock.now(),
        complete=True,
        warnings=[],
    )
    assert [v.vin for v in km_inv.vehicles] == ["1V2CRPE89TC001360"]


async def test_discovery_rejects_oversized_host_labels(fixed_clock: FixedClock) -> None:
    for label_length in (63, 64, 100_000):
        label = "a" * label_length
        html = f'<script>{{"baseUrl":"https://{label}.gsl.feature-app.io",'
        html += '"featureAppApiKey":"discovered-key"}</script>'
        transport = RecordingTransport(
            lambda _req, _timeout, body=html: UpstreamResponse(200, {}, body.encode())
        )
        adapter = VolkswagenAdapter(
            fallback_bff_host="fallback.gsl.feature-app.io", fallback_api_key="fallback-key"
        )
        config = await adapter.discover_bff_config(transport=transport, clock=fixed_clock)
        if label_length == 63:
            assert config == (f"{label}.gsl.feature-app.io", "discovered-key")
        else:
            assert config == ("fallback.gsl.feature-app.io", "fallback-key")


async def test_vw_ups005_bff_discovery_success_regex_miss_fetch_failure_and_ttl_expiry(
    catalog: Catalog, fixed_clock: FixedClock
) -> None:
    make = catalog.make("volkswagen")
    assert make is not None
    id4 = make.model("id.4")
    assert id4 is not None
    origin = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q = AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=25, geo=origin)

    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    adapter = VolkswagenAdapter(
        discovery_url="https://www.vw.com/en/inventory.html",
        fallback_bff_host="v3-fallback.gsl.feature-app.io",
        fallback_api_key="cfg-fallback-key",
        config_ttl_seconds=21600,
    )

    mode = "fetch_fail"

    def _handler(req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        if req.url == "https://www.vw.com/en/inventory.html":
            if mode == "fetch_fail":
                raise UpstreamTimeoutError("vw.com discovery timed out")
            if mode == "http_503":
                return UpstreamResponse(503, {"content-type": "text/html"}, b"Service Unavailable")
            if mode == "regex_miss":
                return UpstreamResponse(
                    200,
                    {"content-type": "text/html"},
                    b"<html><body>No GSL config here</body></html>",
                )
            if mode == "v1":
                html = (
                    b'<html><script>{"baseUrl":"https://v3-200-1.gsl.feature-app.io",'
                    b'"featureAppApiKey":"discovered-key-v1"}</script></html>'
                )
                return UpstreamResponse(200, {"content-type": "text/html"}, html)
            html2 = (
                b'<html><script>{"baseUrl":"https://v3-201-0.gsl.feature-app.io",'
                b'"featureAppApiKey":"discovered-key-v2"}</script></html>'
            )
            return UpstreamResponse(200, {"content-type": "text/html"}, html2)

        # Fake BFF search responds 200 to whichever host/key is active.
        return json_upstream_response(
            {"cars": [_make_vw_car()], "meta": {"page": 1, "pageMax": 1, "resultNumber": 1}}
        )

    transport = RecordingTransport(_handler)

    # 1. Cold-start discovery fetch failure falls back to configured defaults, emits drift alert,
    #    and search STILL succeeds against the fake BFF!
    host0, key0 = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host0, key0) == ("v3-fallback.gsl.feature-app.io", "cfg-fallback-key")
    assert any(ev["driftKind"] == "BFF_DISCOVERY_FAILED" for ev in drift.events)
    search_req0 = adapter.build_requests(q)[0]
    assert urlsplit(search_req0.url).netloc == "v3-fallback.gsl.feature-app.io"
    search_resp0 = await transport.send(search_req0)
    assert len(adapter.parse([search_resp0], q).vehicles) == 1

    # A failed discovery is not retried for 60 s (no hammering vw.com on every search).
    calls_after_failure = len(transport.calls)
    mode = "v1"
    await adapter.discover_bff_config(transport=transport, clock=fixed_clock, drift=drift)
    assert len(transport.calls) == calls_after_failure

    # 2. Past the backoff, discovery success caches (v3-200-1, discovered-key-v1) for 6 hours.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=61))
    host1, key1 = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host1, key1) == ("v3-200-1.gsl.feature-app.io", "discovered-key-v1")
    calls_after_v1 = len(transport.calls)

    # Within 6h TTL (e.g. +3h), zero discovery requests are made.
    fixed_clock.set(fixed_clock.now() + timedelta(hours=3))
    host1b, key1b = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host1b, key1b) == ("v3-200-1.gsl.feature-app.io", "discovered-key-v1")
    assert len(transport.calls) == calls_after_v1

    # 3. After 6h TTL expiry, regex miss falls back to LAST-KNOWN-GOOD (v3-200-1), NOT cold defaults!
    fixed_clock.set(fixed_clock.now() + timedelta(hours=3, seconds=1))
    mode = "regex_miss"
    host_lkg, key_lkg = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host_lkg, key_lkg) == ("v3-200-1.gsl.feature-app.io", "discovered-key-v1")

    # HTTP 503 on discovery also falls back to last-known-good (after the failure backoff).
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=61))
    mode = "http_503"
    host_503, key_503 = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host_503, key_503) == ("v3-200-1.gsl.feature-app.io", "discovered-key-v1")

    # 4. Subsequent re-discovery (past the backoff) updates cache to v2.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=61))
    mode = "v2"
    host2, key2 = await adapter.discover_bff_config(
        transport=transport, clock=fixed_clock, drift=drift
    )
    assert (host2, key2) == ("v3-201-0.gsl.feature-app.io", "discovered-key-v2")
    req_v2 = adapter.build_requests(q)[0]
    assert urlsplit(req_v2.url).netloc == "v3-201-0.gsl.feature-app.io"
    assert parse_qs(urlsplit(req_v2.url).query)["oneapiKey"] == ["discovered-key-v2"]


async def test_vw_detail_live_bff_car_get_and_ported_legacy_vin_cases(
    fixed_clock: FixedClock,
) -> None:
    adapter = VolkswagenAdapter(
        fallback_bff_host="v3-128-1.gsl.feature-app.io",
        fallback_api_key="test-detail-key",
    )

    # Without ref (or malformed VIN), build_detail_request returns None.
    assert adapter.build_detail_request("1V2CRPE80TC001130", None) is None
    assert adapter.build_detail_request("BADVIN", {"dealer_code": "USA22507VW260090"}) is None

    vin = "1V2CRPE80TC001130"
    ref = {
        "model_slug": "id.4",
        "model_year": 2026,
        "dealer_code": "USA22507VW260090",
        "dealer_zip": "91343",
    }
    dreq = adapter.build_detail_request(vin, ref)
    assert dreq is not None
    assert dreq.method == "GET"
    qs = parse_qs(urlsplit(dreq.url).query)
    assert urlsplit(dreq.url).path == "/bff/car/get"
    assert qs["key"] == ["VVNBMjI1MDdWVzI2MDA5MA="]

    # 1. Live /bff/car/get detail payload maps DET-003 sections in strict closed order.
    bff_detail = _make_vw_car(
        vin=vin,
        carid="USA22507VW260090",
        key="VVNBMjI1MDdWVzI2MDA5MA=",
        dateproduction="2025-10-22T00:00:00Z",
        msrpNetAmount=45597,
        parsedPrice={"value": 47072},
        parsedPriceDetailsShort={
            "items": [
                {"label": "MSRP", "amount": " $ 45,597"},
                {"label": "Destination charge", "amount": " $ 1,475"},
                {"label": "Total MSRP", "amount": " $ 47,072"},
            ]
        },
        motor={
            "fuel": {"code": "E", "value": "Electric"},
            "powerPs": {"raw_value": 282, "unit": "HP"},
        },
        batteryCapacityAndRange=[
            {"key": "battery-capacity", "name": "Battery capacity", "text": "77 kWh"},
            {"key": "max-charging-power-dc", "name": "Maximum DC charging power", "text": "175 kW"},
            {
                "key": "battery-charging-dc-max-10-80",
                "name": "Charging time 10-80%",
                "text": "00:28 h",
            },
        ],
        hypermediaTechData={
            "EngineDataBusiness": {
                "consumption": {
                    "data": [
                        {
                            "values": [
                                {
                                    "key": "EPA",
                                    "values": [
                                        {
                                            "values": [
                                                {"key": "URBAN", "rawValue": 122, "unit": "MPGe"},
                                                {
                                                    "key": "EXTRAURBAN",
                                                    "rawValue": 104,
                                                    "unit": "MPGe",
                                                },
                                                {
                                                    "key": "COMBINED",
                                                    "rawValue": 113,
                                                    "unit": "MPGe",
                                                },
                                            ]
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                }
            }
        },
        equipmentTabs=[
            {
                "key": "serie_equip",
                "headline": "Standard equipment",
                "items": [
                    {
                        "headline": "Interior equipment",
                        "values": [{"text": "Climatronic dual-zone climate control"}],
                    }
                ],
            }
        ],
    )

    def _handler(r: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        if r.url == "https://www.vw.com/en/inventory.html":
            return UpstreamResponse(
                200,
                {"content-type": "text/html"},
                b'{"baseUrl":"https://v3-128-1.gsl.feature-app.io","featureAppApiKey":"test-detail-key"}',
            )
        return json_upstream_response(bff_detail)

    transport = RecordingTransport(_handler)
    pd = await adapter.detail(vin, ref, transport=transport, clock=fixed_clock)
    assert pd is not None
    assert pd.not_listed is False
    assert pd.model_slug == "id.4"
    assert pd.vehicle is not None and pd.vehicle.vin == vin
    assert pd.media is not None and pd.media.angles == [
        "https://media.volkswagen.com/Vilma/V/E81/2026/Side_Left/def.png?width=960"
    ]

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
    for it in pd.items:
        assert it.section is not None
        if not seen_sections or seen_sections[-1] != it.section:
            seen_sections.append(it.section)
    assert seen_sections == [s for s in allowed_order if s in seen_sections]

    by_lbl = {(it.section, it.label): it.value for it in pd.items}
    assert by_lbl[("Pricing", "MSRP")] == "$45,597"
    assert by_lbl[("Pricing", "Destination Charge")] == "$1,475"
    assert by_lbl[("Pricing", "Total MSRP")] == "$47,072"
    assert by_lbl[("Performance", "Horsepower")] == "282 hp"
    assert by_lbl[("Drivetrain & range", "Battery Capacity")] == "77 kWh"
    assert by_lbl[("Drivetrain & range", "City EPA Est.")] == "122 MPGe"
    assert by_lbl[("Drivetrain & range", "Highway EPA Est.")] == "104 MPGe"
    assert (
        by_lbl[("Options & packages", "Interior equipment")]
        == "Climatronic dual-zone climate control"
    )
    assert by_lbl[("Order & production", "Production Date")] == "Oct 22 2025"

    # Unlisted /bff/car/get HTTP 500 "No car was found for this car ID." and HTTP 404 -> not_listed.
    assert (
        adapter.parse_detail(
            vin,
            UpstreamResponse(
                500, {"content-type": "application/json"}, b'"No car was found for this car ID."'
            ),
        ).not_listed
        is True
    )
    assert adapter.parse_detail(vin, UpstreamResponse(404, {}, b"")).not_listed is True
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(vin, UpstreamResponse(502, {}, b"Bad Gateway"))

    # 2. Ported volkswagenVin.test.js cases (structured vehicle detail + null vehicle -> not_listed).
    legacy_vin = "1V2CRPE85TC000927"
    legacy_resp = json_upstream_response(
        {
            "data": {
                "vehicle": {
                    "vin": legacy_vin,
                    "model": "ID.4",
                    "modelCode": "E813MN",
                    "modelYear": "2026",
                    "trimLevel": "Pro",
                    "msrp": 46961,
                    "destinationCharge": 1475,
                    "mpgCity": 115,
                    "mpgHighway": 98,
                    "engineDescription": "Electric Motor",
                    "exteriorColorDescription": "Pure Gray",
                    "exteriorColorCode": "08",
                    "interiorColorDescription": "Stone",
                    "interiorColorCode": "ZA",
                    "highlightFeatures": [{"code": "A1", "name": "Heated Seats"}],
                    "dealerInstalledAccessories": [
                        {"optionDescription": "Carpeted Mats", "price": 235}
                    ],
                    "specifications": [
                        {
                            "optionCode": "X1",
                            "optionDescription": "Heat Pump",
                            "salesFamily": "Comfort",
                        }
                    ],
                }
            }
        }
    )
    l_pd = adapter.parse_detail(legacy_vin, legacy_resp)
    assert l_pd.not_listed is False
    assert l_pd.model_slug == "id.4"
    assert l_pd.vehicle is not None
    assert l_pd.vehicle.trim == "Pro"
    assert l_pd.vehicle.exterior_color == "Pure Gray"
    assert l_pd.vehicle.interior_color == "Stone"
    l_by_lbl = {(it.section, it.label): it.value for it in l_pd.items}
    assert l_by_lbl[("Pricing", "MSRP")] == "$46,961"
    assert l_by_lbl[("Pricing", "Destination Charge")] == "$1,475"
    assert "Heated Seats" in l_by_lbl[("Options & packages", "Highlighted Features")]
    assert l_by_lbl[("Options & packages", "Accessory")] == "Carpeted Mats: $235"
    assert l_by_lbl[("Specs & warranty", "Comfort Specs")] == "Heat Pump"

    null_pd = adapter.parse_detail(legacy_vin, json_upstream_response({"data": {"vehicle": None}}))
    assert null_pd.not_listed is True

    missing_year = json_upstream_response({"data": {"vehicle": {"vin": legacy_vin}}})
    with pytest.raises(UpstreamPayloadError, match="missing model year"):
        adapter.parse_detail(legacy_vin, missing_year)

    factory_year = json_upstream_response(
        {"data": {"vehicle": {"vin": legacy_vin, "factoryModelYear": "2025"}}}
    )
    factory_detail = adapter.parse_detail(legacy_vin, factory_year)
    assert factory_detail.vehicle is not None
    assert factory_detail.vehicle.model_year == 2025


def test_vw_malformed_followup_pages_and_detail_edge_branches(catalog: Catalog) -> None:
    make = catalog.make("volkswagen")
    assert make is not None
    id4 = make.model("id.4")
    assert id4 is not None
    origin = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")
    q = AdapterQuery(model=id4, years=(2025, 2026), zip="90210", radius_mi=25, geo=origin)
    adapter = VolkswagenAdapter(fallback_api_key="test-key")

    assert adapter.parse([], q).vehicles == ()

    p1 = json_upstream_response(
        {
            "cars": [
                _make_vw_car(vin="BAD"),
                _make_vw_car(vin="1V2CRPE89TC001370", modelyear=None, salesModelYear=None),
                _make_vw_car(
                    vin="1V2CRPE89TC001371",
                    drive={"value": "Experimental Tri-Motor"},
                    businessModel="factory_production",
                    images=[],
                    dealer={"name": "Slim Dealer", "position": {}},
                    distance=7.5,
                ),
            ],
            "meta": {"page": 1, "pageMax": 3, "resultNumber": 3},
        }
    )
    p2_err = json_upstream_response({"message": "Internal Server Error"})
    p3_bad_cars = json_upstream_response({"cars": "not-a-list", "meta": {}})
    parsed = adapter.parse([p1, p2_err, p3_bad_cars], q)
    assert len(parsed.vehicles) == 1
    v = parsed.vehicles[0]
    assert v.drivetrain == "UNKNOWN"
    assert v.availability_status == "IN_PRODUCTION"
    assert v.distance_miles == 7.5
    assert v.media.primary is None
    drift_kinds = {d.kind for d in parsed.drift}
    assert {
        "INVALID_VIN",
        "MISSING_MODEL_YEAR",
        "UNMAPPED_DRIVETRAIN",
        "MALFORMED_PAGE",
    } <= drift_kinds

    # Detail fallback pricing (msrpNetAmount + parsedPrice without parsedPriceDetailsShort),
    # powerLabel HP fallback, VIN mismatch -> not_listed, and 500 without "no car was found" -> raises.
    fallback_car = _make_vw_car(
        vin="1V2CRPE89TC001371",
        title="Volkswagen ID. Buzz Pro S",
        model={"value": "Volkswagen ID. Buzz"},
        msrpNetAmount=59995,
        parsedPrice={"value": 61545},
        parsedPriceDetailsShort=None,
        motor={},
        powerLabel=" (282 HP)",
    )
    fb_detail = adapter.parse_detail("1V2CRPE89TC001371", json_upstream_response(fallback_car))
    assert fb_detail.not_listed is False
    assert fb_detail.model_slug == "id.buzz"
    fb_by_lbl = {(it.section, it.label): it.value for it in fb_detail.items}
    assert fb_by_lbl[("Pricing", "MSRP")] == "$59,995"
    assert fb_by_lbl[("Pricing", "Total MSRP")] == "$61,545"
    assert fb_by_lbl[("Performance", "Horsepower")] == "282 hp"

    assert (
        adapter.parse_detail("1V2CRPE89TC001370", json_upstream_response(fallback_car)).not_listed
        is True
    )
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail("1V2CRPE89TC001371", UpstreamResponse(500, {}, b"Database Down"))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail("1V2CRPE89TC001371", json_upstream_response({}))

    # Legacy GraphQL detail with dealer object and VIN mismatch.
    legacy_dlr_resp = json_upstream_response(
        {
            "data": {
                "vehicle": {
                    "vin": "1V2CRPE89TC001371",
                    "model": "ID. Buzz",
                    "modelYear": "2025",
                    "msrp": 61545,
                    "dealer": {
                        "dealerid": "22507",
                        "dealername": "Galpin VW",
                        "city": "North Hills",
                        "state": "CA",
                        "postalcode": "91343",
                        "phone": "8185550100",
                    },
                }
            }
        }
    )
    l_ok = adapter.parse_detail("1V2CRPE89TC001371", legacy_dlr_resp)
    assert l_ok.not_listed is False and l_ok.model_slug == "id.buzz"
    assert adapter.parse_detail("1V2CRPE89TC001370", legacy_dlr_resp).not_listed is True


async def test_vw_prepare_coalesces_concurrent_cold_start_and_records_drift_once(
    fixed_clock: FixedClock,
) -> None:
    adapter = VolkswagenAdapter(
        fallback_bff_host="v3-fallback.gsl.feature-app.io", fallback_api_key="cfg-key"
    )
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")

    def _down(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        return UpstreamResponse(503, {"content-type": "text/html"}, b"down")

    transport = RecordingTransport(_down)
    await asyncio.gather(
        *(adapter.prepare(transport=transport, clock=fixed_clock, drift=drift) for _ in range(8))
    )
    # One discovery fetch for eight concurrent first searches, one alert, configured fallback used.
    assert len(transport.calls) == 1
    assert [ev["driftKind"] for ev in drift.events] == ["BFF_DISCOVERY_FAILED"]
    assert adapter._active_bff_config() == ("v3-fallback.gsl.feature-app.io", "cfg-key")  # pyright: ignore[reportPrivateUsage]


class _HangingDiscoveryTransport:
    """Transport whose discovery fetch never returns (simulates a wedged www.vw.com)."""

    def __init__(self) -> None:
        self.calls = 0

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        self.calls += 1
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")

    async def close(self) -> None:  # pragma: no cover - protocol completeness
        return None

    def is_ready(self) -> bool:
        return True


async def test_vw_prepare_timeout_records_alert_and_backoff_then_propagates_cancellation(
    fixed_clock: FixedClock,
) -> None:
    # The search service wraps prepare() in asyncio.wait_for; when discovery outlives the deadline
    # the adapter must alert + back off (so the next search uses fallback instead of re-requesting),
    # while genuine cancellation still propagates (UPS-005).
    drift = DriftTracker(clock=fixed_clock, version="2.0.0")
    adapter = VolkswagenAdapter(
        fallback_bff_host="v3-fallback.gsl.feature-app.io", fallback_api_key="cfg-key"
    )
    hanging = _HangingDiscoveryTransport()

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(
            adapter.prepare(transport=hanging, clock=fixed_clock, drift=drift, read_timeout=0.01),
            timeout=0.01,
        )

    assert hanging.calls == 1
    assert [ev["driftKind"] for ev in drift.events] == ["BFF_DISCOVERY_FAILED"]
    assert adapter._retry_at is not None  # pyright: ignore[reportPrivateUsage]
    assert adapter._active_bff_config() == (
        "v3-fallback.gsl.feature-app.io",
        "cfg-key",
    )  # pyright: ignore[reportPrivateUsage]

    # Within the 60 s backoff no discovery request is made, even for another search.
    await adapter.prepare(transport=hanging, clock=fixed_clock, drift=drift, read_timeout=None)
    assert hanging.calls == 1

    # Real outer cancellation is re-raised, never swallowed.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=61))
    with pytest.raises(asyncio.CancelledError):
        task = asyncio.create_task(
            adapter.prepare(transport=hanging, clock=fixed_clock, drift=drift, read_timeout=None)
        )
        await asyncio.sleep(0.01)
        task.cancel()
        await task
    assert hanging.calls == 2


def test_vw_from_settings_reads_discovery_source_fallback_and_page_size() -> None:
    cfg = Settings(
        env="test",
        edge_auth_enabled=False,
        vw_bff_host="v3-9-9.gsl.feature-app.io",
        vw_bff_api_key=SecretStr("settings-key"),
        vw_discovery_url="https://example.test/inventory.html",
        vw_config_ttl_seconds=120,
        adapter_page_sizes={"volkswagen": 6},
    )
    adapter = VolkswagenAdapter.from_settings(cfg)
    assert adapter._active_bff_config() == ("v3-9-9.gsl.feature-app.io", "settings-key")  # pyright: ignore[reportPrivateUsage]
    assert adapter._page_size == 6  # pyright: ignore[reportPrivateUsage]
    assert "settings-key" not in repr(cfg)  # SecretStr never leaks into logs/reprs
