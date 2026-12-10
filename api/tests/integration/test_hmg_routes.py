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

"""Hyundai Motor Group lane integration tests: Hyundai EV models, Kia, Genesis (MFR-HYU, MFR-KIA, MFR-GEN).

Full ASGI round trips over the offline fixture transport (the routes the Playwright fixture
server replays), covering the plan's integration matrix for each lane make: inventory + VIN
routes, request budgets, partial failure, per-make cache TTL, declared header exceptions, CSP
image hosts, the showcase-enabled EV3 now searching real inventory, a synthetic-disabled CAT-005
model and CAT-006 retired slugs.
"""

from __future__ import annotations

import importlib.util
import json
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest

from evfinder.adapters.base import AdapterQuery
from evfinder.adapters.kia import KIA_MAX_REQUESTS_PER_SEARCH, KiaAdapter
from evfinder.adapters.registry import build_default_registry
from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from tests.conftest import REPO_ROOT, make_test_settings, schema_validator
from tests.e2e_fixture_server import FIXED_NOW, build_fixture_transport
from tests.support.catalog_overrides import with_model_disabled

RECORDER_PATH = REPO_ROOT / "scripts" / "record_cassette.py"
_HYUNDAI_SEARCH_HOST = "papp-bsi-api.hyundaiusa.com"
_KIA_HOST = "www.kia.com"
_GENESIS_HOST = "www.genesis.com"
_KIA_REFERER = "https://www.kia.com/"
_HYUNDAI_REFERER_PREFIX = "https://www.hyundaiusa.com/us/en/inventory-search/details?"

#: (make, model, zip, radius) -> (expected upstream calls, expected returned vehicles).
#: Hyundai pages once unless upstream reports more; Kia sends one request per supported year;
#: Genesis sends one request per upstream model code (``gv60`` + ``gv60-magma``).
_SEARCH_CASES: tuple[tuple[str, str, str, int, int, int], ...] = (
    ("hyundai", "ioniq-9", "90210", 50, 2, 14),
    ("hyundai", "ioniq-9", "10001", 50, 1, 4),
    ("hyundai", "ioniq-5n", "10001", 250, 1, 1),
    ("hyundai", "ioniq-6", "90210", 50, 1, 0),
    ("hyundai", "kona-ev", "90210", 50, 1, 0),
    ("kia", "ev6", "90210", 100, 3, 18),
    ("kia", "ev6", "60601", 100, 3, 9),
    ("kia", "ev6", "33101", 100, 3, 8),
    ("kia", "ev9", "90210", 100, 3, 8),
    ("kia", "niro-ev", "90210", 100, 2, 8),
    ("genesis", "gv60", "90210", 100, 2, 16),
    ("genesis", "gv60", "60601", 100, 2, 3),
    ("genesis", "gv60", "33101", 100, 2, 9),
    ("genesis", "electrified-gv70", "90210", 100, 1, 8),
)


def _settings(web_dir: Path | None = None) -> Settings:
    overrides: dict[str, Any] = {"web_dir": web_dir} if web_dir is not None else {}
    return make_test_settings(**overrides)


def _client(app: Any) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver")


async def _search(
    client: httpx2.AsyncClient, make: str, model: str, zip_code: str, radius: int
) -> httpx2.Response:
    return await client.get(f"/api/v1/inventory/{make}/{model}?zip={zip_code}&radius={radius}")


def _max_age(response: httpx2.Response) -> int:
    directive = next(
        p for p in response.headers["cache-control"].split(", ") if p.startswith("max-age")
    )
    return int(directive.split("=")[1])


def _body(request: Any) -> dict[str, Any]:
    return request.json_body or {}


#: A Cloudflare-style anti-bot page served with HTTP 200 (the "soft block" case).
_CHALLENGE_200_HTML = (
    b"<!DOCTYPE html><html lang='en'><head><title>Just a moment...</title></head>"
    b"<body><div id='cf-chl-widget'>Verifying you are human</div>"
    b"<script>window.cf_chl_opt = {};</script></body></html>"
)

_KIA_DEALER_CA320: dict[str, Any] = {
    "code": "CA320",
    "name": "Van Nuys Kia",
    "url": "http://VANNUYSKIA.COM",
    "distance": "5.0",
    "location": {
        "street1": "6115 Van Nuys Blvd",
        "city": "Van Nuys",
        "state": "CA",
        "zipCode": "91401",
        "latitude": "34.1818",
        "longitude": "-118.4488",
    },
}


def _kia_vehicle(vin: str, year: int) -> dict[str, Any]:
    return {
        "vin": vin,
        "year": str(year),
        "model": "Ev6",
        "trim": "GT-Line RWD",
        "edwTrim": "GTL RWD",
        "status": "DS",
        "msrp": "51090",
        "dealerPrice": "49890",
        "dealer": {"code": "CA320", "distance": "5.0"},
    }


def _kia_search_payload(
    vehicles: list[dict[str, Any]],
    *,
    year: int,
    page: int = 1,
    page_size: int = 210,
    vehicle_count: int | None = None,
    dealers: list[dict[str, Any]] | None = None,
) -> bytes:
    """Minimal Kia ``inventory/initial`` payload mirroring the recorded cassette shape."""
    return json.dumps(
        {
            "vehicleCount": len(vehicles) if vehicle_count is None else vehicle_count,
            "filterSet": {
                "series": "NAE",
                "year": str(year),
                "zipCode": "90210",
                "page": page,
                "pageSize": page_size,
                "dealers": [_KIA_DEALER_CA320] if dealers is None else dealers,
            },
            "inventoryVehicles": vehicles,
        }
    ).encode("utf-8")


def _register_kia_search(transport: Any, request: Any, payload: bytes) -> None:
    """Bind an exact Kia search response to the request the adapter will emit (beats handlers)."""
    transport.register_cassette(request, payload, make="kia")


@pytest.fixture
async def fixture_app() -> AsyncIterator[tuple[httpx2.AsyncClient, Any]]:
    transport = build_fixture_transport()
    # FIXED_NOW: the Genesis adapter derives availability from its clock, so pin the same instant
    # the E2E fixture server uses (or "today" drifts past the recorded planned dates).
    app = create_app(settings=_settings(), clock=FixedClock(FIXED_NOW), transport=transport)
    async with _client(app) as client:
        yield client, transport


def _hmg_app(catalog: Catalog) -> tuple[Any, Any]:
    transport = build_fixture_transport()
    # The explicit registry must share the app clock, otherwise the Genesis adapter falls back to
    # SystemClock and its In Stock/In Transit derivation is not deterministic.
    clock = FixedClock(FIXED_NOW)
    app = create_app(
        settings=_settings(),
        catalog=catalog,
        clock=clock,
        transport=transport,
        registry=build_default_registry(_settings(), clock=clock),
    )
    return app, transport


async def test_inventory_and_vin_routes_round_trip_every_model(
    catalog: Catalog, api_schema: dict[str, Any]
) -> None:
    inv_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    app, transport = _hmg_app(catalog)
    async with _client(app) as client:
        for make, model, zip_code, radius, calls, expected in _SEARCH_CASES + (
            ("kia", "ev3", "90210", 100, 1, 8),
        ):
            transport.reset_counts()
            res = await _search(client, make, model, zip_code, radius)
            assert res.status_code == 200, (make, model, res.text[:200])
            data = res.json()
            inv_validator.validate(data)
            assert data["meta"]["returned"] == expected, (make, model)
            assert data["meta"]["complete"] is True
            assert data["meta"]["source"] == make
            assert len(transport.calls) == calls, (make, model)
            if not data["vehicles"]:
                continue
            vehicle = data["vehicles"][0]
            assert (vehicle["makeSlug"], vehicle["modelSlug"]) == (make, model)

            transport.reset_counts()
            detail = await client.get(f"/api/v1/vin/{make}/{vehicle['vin']}")
            assert detail.status_code == 200, (make, model, detail.text[:200])
            payload = detail.json()
            vin_validator.validate(payload)
            assert payload["vin"] == vehicle["vin"]
            assert (payload["listing"]["makeSlug"], payload["listing"]["modelSlug"]) == (
                make,
                model,
            )
            assert payload["listing"]["modelYear"] == vehicle["modelYear"]
            assert len(transport.requests_for(make=make)) == 1


async def test_kia_budget_is_at_most_three_requests_per_year(fixture_app: Any) -> None:
    client, transport = fixture_app
    res = await _search(client, "kia", "ev6", "90210", 100)
    assert res.status_code == 200
    first = transport.requests_for(make="kia")
    assert sorted(int(_body(r)["year"]) for r in first) == [2025, 2026, 2027]
    # Page 1 omits the page parameter entirely.
    assert all("page" not in _body(r) for r in first)

    # ZIP 98101 serves the first year over two pages: the defensive follow-up stays within budget.
    transport.reset_counts()
    res = await _search(client, "kia", "ev6", "98101", 100)
    assert res.status_code == 200
    calls = transport.requests_for(make="kia")
    per_year = Counter(int(_body(r)["year"]) for r in calls)
    assert sorted(per_year) == [2025, 2026, 2027]
    assert max(per_year.values()) <= 3, per_year
    assert sorted(_body(r).get("page", 1) for r in calls) == [1, 1, 1, 2]


async def test_hyundai_and_genesis_request_sequences(fixture_app: Any) -> None:
    client, transport = fixture_app
    res = await _search(client, "hyundai", "ioniq-9", "90210", 50)
    assert res.status_code == 200
    assert res.json()["meta"]["returned"] == 14
    bodies = [_body(r) for r in transport.requests_for(make="hyundai")]
    assert [b["page"] for b in bodies] == [1, 2]
    assert {b["modelName"][0]["code"] for b in bodies} == {"7004"}
    assert {b["zipCode"] for b in bodies} == {"90210"}

    transport.reset_counts()
    res = await _search(client, "genesis", "gv60", "90210", 100)
    assert res.status_code == 200
    calls = transport.requests_for(make="genesis")
    assert sorted(str(c.params["model"]) for c in calls) == ["gv60", "gv60-magma"]
    assert {str(c.params["zip"]) for c in calls} == {"90210"}


@pytest.mark.parametrize(
    ("make", "model", "fault_host", "path_contains", "failed_request", "expected"),
    [
        # Page 2 fails -> page 1 is served with the partial notice.
        (
            "hyundai",
            "ioniq-9",
            _HYUNDAI_SEARCH_HOST,
            None,
            lambda r: int(_body(r).get("page") or 1) == 2,
            8,
        ),
        # One year's request fails -> the other years are served.
        (
            "kia",
            "ev6",
            _KIA_HOST,
            "/inventory/initial",
            lambda r: int(_body(r).get("year") or 0) == 2026,
            8,
        ),
        # The GV60 Magma request fails -> GV60 is served.
        (
            "genesis",
            "gv60",
            _GENESIS_HOST,
            "/inventory/search",
            lambda r: str((r.params or {}).get("model")) == "gv60-magma",
            10,
        ),
    ],
)
async def test_partial_failure_serves_partial_results_with_short_cache(
    fixture_app: Any,
    make: str,
    model: str,
    fault_host: str,
    path_contains: str | None,
    failed_request: Any,
    expected: int,
) -> None:
    client, transport = fixture_app
    transport.inject_fault(
        "status",
        host=fault_host,
        path_contains=path_contains,
        predicate=failed_request,
        status_code=503,
        detail="Injected partial failure",
    )
    res = await _search(client, make, model, "90210", 50 if make == "hyundai" else 100)
    assert res.status_code == 200, res.text[:300]
    data = res.json()
    assert data["meta"]["complete"] is False
    assert data["meta"]["returned"] == expected
    assert any(w["code"] == "PARTIAL_RESULTS" for w in data["meta"]["warnings"])
    assert _max_age(res) <= 300
    if make == "kia":
        # MY2026 is the failed year; the cassette's MY2025 units sit 1,789+ mi out, so only MY2027 remains.
        assert {v["modelYear"] for v in data["vehicles"]} == {2027}


async def test_outage_challenge_and_timeout_are_errors_never_empty_results(
    fixture_app: Any,
) -> None:
    client, transport = fixture_app
    for make, model in (("hyundai", "ioniq-9"), ("kia", "ev6"), ("genesis", "gv60")):
        transport.reset_counts()
        res = await _search(client, make, model, "99950", 100)
        assert res.status_code == 502, (make, res.status_code)
        assert res.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert res.headers["cache-control"] == "no-store"
        assert len(transport.calls) == 1

    # An anti-bot challenge page is a blocked error; it is never parsed as zero inventory.
    transport.clear_faults()
    transport.inject_fault("challenge_403", host=_KIA_HOST, detail="Injected challenge")
    res = await _search(client, "kia", "ev6", "90210", 100)
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "UPSTREAM_ERROR"
    assert res.headers["cache-control"] == "no-store"

    transport.clear_faults()
    transport.inject_fault("timeout", host=_KIA_HOST, detail="Injected timeout")
    res = await _search(client, "kia", "ev6", "90210", 100)
    assert res.status_code == 504
    assert res.json()["error"]["code"] == "UPSTREAM_TIMEOUT"


@pytest.mark.parametrize(
    ("make", "model", "phase", "matches"),
    [
        # Kia sends one request per year; the first (2025) and a later (2026) one are both initial
        # searches, so a 200 challenge on either must be an error, never a silent empty year.
        (
            "kia",
            "ev6",
            "initial",
            lambda req: int((req.json_body or {}).get("year") or 0) == 2025,
        ),
        (
            "kia",
            "ev6",
            "later-initial",
            lambda req: int((req.json_body or {}).get("year") or 0) == 2026,
        ),
        # Genesis sends one request per upstream model code; gv60 then gv60-magma.
        (
            "genesis",
            "gv60",
            "initial",
            lambda req: str((req.params or {}).get("model")) == "gv60",
        ),
        (
            "genesis",
            "gv60",
            "later-initial",
            lambda req: str((req.params or {}).get("model")) == "gv60-magma",
        ),
    ],
)
async def test_200_html_challenge_on_initial_and_later_initial_responses_is_upstream_error(
    fixture_app: Any, make: str, model: str, phase: str, matches: Any
) -> None:
    client, transport = fixture_app
    transport.clear_faults()
    transport.inject_fault(
        "non_json",
        host=_KIA_HOST if make == "kia" else _GENESIS_HOST,
        predicate=matches,
        body=_CHALLENGE_200_HTML,
        detail=f"Injected 200 HTML challenge on {make} {phase} response",
    )
    res = await _search(client, make, model, "90210", 100)
    assert res.status_code == 502, (make, phase, res.status_code, res.text[:200])
    assert res.json()["error"]["code"] == "UPSTREAM_ERROR"
    assert res.headers["cache-control"] == "no-store"


def _kia_pagination_app(catalog: Catalog, transport: Any) -> Any:
    return create_app(
        settings=_settings(),
        catalog=catalog,
        clock=FixedClock(FIXED_NOW),
        transport=transport,
    )


async def test_kia_paginates_a_later_year_when_the_first_year_is_single_page(
    catalog: Catalog,
) -> None:
    ev6 = catalog.model("kia", "ev6")
    assert ev6 is not None
    q = AdapterQuery(model=ev6, years=catalog.years_in_window(ev6), zip="90210", radius_mi=100)
    adapter = KiaAdapter()
    initial = adapter.build_requests(q)
    assert [b["year"] for b in (_body(r) for r in initial)] == [2025, 2026, 2027]

    transport = build_fixture_transport()
    vin_2025 = "5XYC44JA7SG010001"
    vin_2026_p1 = "5XYC44JA7TG015075"
    vin_2026_p2 = "5XYC44JA7TG015099"
    # 2025 is complete on one page, so any page-2 request can only belong to 2026.
    _register_kia_search(
        transport,
        initial[0],
        _kia_search_payload(
            [_kia_vehicle(vin_2025, 2025)], year=2025, page_size=1, vehicle_count=1
        ),
    )
    _register_kia_search(
        transport,
        initial[1],
        _kia_search_payload(
            [_kia_vehicle(vin_2026_p1, 2026)], year=2026, page_size=1, vehicle_count=2
        ),
    )
    page2_request = replace(initial[1], json_body={**_body(initial[1]), "page": 2})
    _register_kia_search(
        transport,
        page2_request,
        _kia_search_payload(
            [_kia_vehicle(vin_2026_p2, 2026)], year=2026, page=2, page_size=1, vehicle_count=2
        ),
    )
    _register_kia_search(
        transport,
        initial[2],
        _kia_search_payload([], year=2027, page_size=1, vehicle_count=0, dealers=[]),
    )

    app = _kia_pagination_app(catalog, transport)
    async with _client(app) as client:
        res = await _search(client, "kia", "ev6", "90210", 100)
    assert res.status_code == 200, res.text[:300]
    data = res.json()
    assert data["meta"]["complete"] is True
    # The second-page VIN only exists because the truncation was detected on MY2026, not MY2025.
    assert {v["vin"] for v in data["vehicles"]} == {vin_2025, vin_2026_p1, vin_2026_p2}
    bodies = [_body(r) for r in transport.requests_for(make="kia")]
    assert sorted((int(b["year"]), int(b.get("page", 1))) for b in bodies) == [
        (2025, 1),
        (2026, 1),
        (2026, 2),
        (2027, 1),
    ]


async def test_kia_search_wide_page_budget_spans_two_paginated_years(catalog: Catalog) -> None:
    ev6 = catalog.model("kia", "ev6")
    assert ev6 is not None
    q = AdapterQuery(model=ev6, years=catalog.years_in_window(ev6), zip="90210", radius_mi=100)
    adapter = KiaAdapter()
    initial = adapter.build_requests(q)

    transport = build_fixture_transport()
    # 2025 is empty and never paginates; 2026 and 2027 each report six one-vehicle pages.
    _register_kia_search(
        transport,
        initial[0],
        _kia_search_payload([], year=2025, page_size=1, vehicle_count=0, dealers=[]),
    )
    for year, base in ((2026, initial[1]), (2027, initial[2])):
        _register_kia_search(
            transport,
            base,
            _kia_search_payload(
                [_kia_vehicle(f"5XYC44JA7TG{year % 100:02d}0001", year)],
                year=year,
                page_size=1,
                vehicle_count=6,
            ),
        )
        for page in range(2, 7):
            request = replace(base, json_body={**_body(base), "page": page})
            _register_kia_search(
                transport,
                request,
                _kia_search_payload(
                    [_kia_vehicle(f"5XYC44JA7TG{year % 100:02d}{page:04d}", year)],
                    year=year,
                    page=page,
                    page_size=1,
                    vehicle_count=6,
                ),
            )

    app = _kia_pagination_app(catalog, transport)
    async with _client(app) as client:
        res = await _search(client, "kia", "ev6", "90210", 100)
    assert res.status_code == 200, res.text[:300]
    bodies = [_body(r) for r in transport.requests_for(make="kia")]
    pairs = sorted((int(b["year"]), int(b.get("page", 1))) for b in bodies)
    # The search-wide budget (3 initial + 6 follow-ups) is a global cap, not per-year.
    assert len(bodies) == KIA_MAX_REQUESTS_PER_SEARCH
    assert all(year != 2025 or page == 1 for year, page in pairs)
    assert (2026, 2) in pairs and (2027, 2) in pairs
    returned = {v["vin"] for v in res.json()["vehicles"]}
    assert {"5XYC44JA7TG260002", "5XYC44JA7TG270002"} <= returned


async def _assert_cache_expiry(
    client: httpx2.AsyncClient,
    transport: Any,
    make: str,
    model: str,
    zip_code: str,
    radius: int,
    calls: int,
    clock: FixedClock,
) -> None:
    """One hour of cache per make: a repeat is free, and expiry refetches the same sequence."""
    first = await _search(client, make, model, zip_code, radius)
    assert first.status_code == 200
    assert 3599 <= _max_age(first) <= 3600
    assert len(transport.calls) == calls

    transport.reset_counts()
    again = await _search(client, make, model, zip_code, radius)
    assert again.status_code == 200
    assert len(transport.calls) == 0
    assert again.json() == first.json()

    clock.set(clock.now() + timedelta(seconds=3601))
    transport.reset_counts()
    fresh = await _search(client, make, model, zip_code, radius)
    assert fresh.status_code == 200
    assert len(transport.calls) == calls
    assert 3599 <= _max_age(fresh) <= 3600


@pytest.mark.parametrize(
    ("make", "model", "zip_code", "radius", "calls"),
    [
        ("hyundai", "ioniq-9", "90210", 50, 2),
        ("kia", "ev6", "90210", 100, 3),
        ("genesis", "gv60", "90210", 100, 2),
    ],
)
async def test_inventory_cache_ttl_per_make(
    fixed_clock: FixedClock,
    make: str,
    model: str,
    zip_code: str,
    radius: int,
    calls: int,
) -> None:
    transport = build_fixture_transport()
    app = create_app(settings=_settings(), clock=fixed_clock, transport=transport)
    async with _client(app) as client:
        await _assert_cache_expiry(
            client, transport, make, model, zip_code, radius, calls, fixed_clock
        )


async def test_requests_carry_only_the_declared_header_exceptions(
    catalog: Catalog, api_schema: dict[str, Any]
) -> None:
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    app, transport = _hmg_app(catalog)
    async with _client(app) as client:
        for make, model, zip_code, radius, *_ in _SEARCH_CASES:
            transport.reset_counts()
            res = await _search(client, make, model, zip_code, radius)
            assert res.status_code == 200
            vehicles = res.json()["vehicles"]
            if not vehicles:
                continue
            requests = transport.requests_for(make=make)
            assert requests
            for req in requests:
                names = {k.lower() for k in req.headers}
                # Search never forges a browser identity: no Origin, Referer or User-Agent.
                assert not names & {"origin", "referer", "user-agent"}, (make, req.url)

            transport.reset_counts()
            vin = vehicles[0]["vin"]
            detail = await client.get(f"/api/v1/vin/{make}/{vin}")
            assert detail.status_code == 200, detail.text[:200]
            vin_validator.validate(detail.json())
            (request,) = transport.requests_for(make=make)
            names = {k.lower() for k in request.headers}
            # VIN detail sends only its declared header exception (plus a plain Accept).
            assert not names & {"origin", "user-agent"}
            if make == "genesis":
                assert names - {"accept"} == set()
                continue
            assert names - {"accept"} == {"referer"}
            referer = request.headers["Referer"]
            if make == "kia":
                assert referer == _KIA_REFERER
            else:
                assert referer.startswith(_HYUNDAI_REFERER_PREFIX)


@pytest.mark.parametrize(
    ("make", "vin"),
    [
        ("hyundai", "7YAKR4DA8VY000999"),
        ("kia", "5XYC3DJC6TG016899"),
        ("genesis", "KMUKB4SA8VU034899"),
    ],
)
async def test_unknown_vin_is_unresolvable_without_upstream_calls(
    fixture_app: Any, make: str, vin: str
) -> None:
    client, transport = fixture_app
    transport.reset_counts()
    res = await client.get(f"/api/v1/vin/{make}/{vin}")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "VIN_UNRESOLVABLE"
    assert res.headers["cache-control"] == "no-store"
    assert len(transport.calls) == 0


async def test_retired_slug_is_unknown_and_ev3_searches_recorded_inventory(
    catalog: Catalog,
) -> None:
    app, transport = _hmg_app(catalog)
    async with _client(app) as client:
        # CAT-006: a retired slug is unknown, with zero upstream calls.
        res = await _search(client, "genesis", "electrified-g80", "90210", 100)
        assert res.status_code == 404
        assert res.json()["error"]["code"] == "UNKNOWN_MODEL"
        assert len(transport.calls) == 0

        # EV3's showcase photography landed on v2: it now searches real recorded inventory.
        res = await _search(client, "kia", "ev3", "90210", 100)
        assert res.status_code == 200
        assert res.json()["meta"]["years"] == [2027]
        assert res.json()["meta"]["returned"] == 8
        assert len(transport.requests_for(make="kia")) == 1


async def test_disabled_model_is_503_and_never_reaches_upstream(catalog: Catalog) -> None:
    transport = build_fixture_transport()
    app = create_app(
        settings=_settings(),
        catalog=with_model_disabled(catalog, "kia", "ev3"),
        transport=transport,
    )
    async with _client(app) as client:
        res = await _search(client, "kia", "ev3", "90210", 100)

    assert res.status_code == 503
    assert res.json()["error"]["code"] == "MODEL_DISABLED"
    assert res.headers["cache-control"] == "no-store"
    assert len(transport.calls) == 0


async def test_csp_img_src_lists_exactly_the_registered_image_hosts(
    tmp_path: Path,
) -> None:
    web = tmp_path / "web_build"
    (web / "_app" / "immutable" / "entry").mkdir(parents=True)
    (web / "brand").mkdir()
    shell = "<html><head></head><body><div id='app'></div></body></html>"
    (web / "200.html").write_text(shell, encoding="utf-8")
    (web / "index.html").write_text(shell, encoding="utf-8")
    (web / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    (web / "theme-init.js").write_text("/* theme */", encoding="utf-8")
    (web / "brand" / "EVFinder-Logo.svg").write_text("<svg></svg>", encoding="utf-8")
    transport = build_fixture_transport()
    app = create_app(settings=_settings(web_dir=web), transport=transport)
    expected = set(build_default_registry(_settings()).image_hosts())
    assert {
        "https://s7d1.scene7.com",
        "https://www.hyundaiusa.com",
        "https://www.kia.com",
        "https://www.genesis.com",
    } <= expected

    async with _client(app) as client:
        res = await client.get("/")
    csp = res.headers["content-security-policy"]
    img = next(p for p in csp.split("; ") if p.startswith("img-src ")).split()[1:]
    carto = {t for t in img if "cartocdn" in t}
    assert {t for t in img if t.startswith("https://")} - carto == expected


def test_recorder_drops_dealer_staff_names() -> None:
    spec = importlib.util.spec_from_file_location("record_cassette_hmg", RECORDER_PATH)
    assert spec is not None and spec.loader is not None
    recorder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recorder)
    dealer = {
        "dealerCode": "MA069",
        "dealerName": "Maple Hyundai",
        "generalManager": "Sam Person",
        "principalNm": "Jo Person",
    }
    assert recorder.scrub_payload({"dealer": dealer}) == {
        "dealer": {"dealerCode": "MA069", "dealerName": "Maple Hyundai"}
    }
