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

"""Shared GM AEC route scenarios per brand over offline cassettes ([MFR-CHE], [MFR-GMC], [MFR-CAD], [UPS-002], [UPS-003], [UPS-004], [UPS-008], [UPS-011], [RES-009], [CAT-005], [CAT-006], [NFR-003])."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from evfinder.adapters.gm_aec import CADILLAC_CONFIG, CHEVROLET_CONFIG, GMC_CONFIG, GmBrandConfig
from evfinder.normalize.geo import GeoResolver
from evfinder.upstream.types import UpstreamRequest
from tests.conftest import REPO_ROOT, schema_validator
from tests.support.cassettes import FaultKind, read_cassette
from tests.support.gm_cassettes import (
    CADILLAC_CASSETTES,
    CHEVROLET_CASSETTES,
    GMC_CASSETTES,
    GmMakeCassettes,
)
from tests.support.gm_harness import (
    FIXED_NOW,
    assert_aec_request_contract,
    assert_inventory_wire,
    body_of,
    gm_harness,
    make_web_dir,
)

GEO = GeoResolver.from_dir(REPO_ROOT / "data" / "geo")
METRO_ZIPS = (("10001", 25), ("60601", 25), ("33101", 25), ("98101", 25), ("59001", 250))


@dataclass(frozen=True, slots=True)
class GmCase:
    """Per-brand recorded scenario parameters for the shared route tests."""

    make: str
    bundle: GmMakeCassettes
    config: GmBrandConfig
    program_id: str
    # Multi-page 90210 sequence (page 1 cassette holds the cursor used for page 2).
    multi_slug: str
    multi_radius: int
    multi_filters: dict[str, Any]
    multi_first_page: str
    multi_count: int
    multi_pages: int
    multi_vehicle_years: frozenset[int]
    multi_years: tuple[str, ...]  # the model's catalog window, sent as one year-list filter
    # Metro / rural coverage model.
    metro_slug: str
    # VIN with both an inventory row (90210) and a detail cassette.
    detail_vin: str
    detail_slug: str
    detail_inventory_slug: str
    # (model slug, HTTP status, error code) with zero upstream calls (CAT-005/006).
    no_call_models: tuple[tuple[str, int, str], ...] = field(default=())

    @property
    def host(self) -> str:
        return self.bundle.host

    @property
    def facets_filters(self) -> dict[str, Any]:
        return {k: v for k, v in self.multi_filters.items() if k != "vehicleCategory"}


CHEVROLET_CASE = GmCase(
    make="chevrolet",
    bundle=CHEVROLET_CASSETTES,
    config=CHEVROLET_CONFIG,
    program_id="CHEVROLET",
    multi_slug="silverado-ev",
    multi_radius=100,
    multi_filters={"model": {"values": ["silverado ev"]}},
    multi_first_page="silverado_ev_90210_p1.json",
    multi_count=25,
    multi_pages=2,
    multi_vehicle_years=frozenset({2026, 2027}),
    multi_years=("2025", "2026", "2027"),
    metro_slug="equinox-ev",
    detail_vin="3GN7DMRP0TS193541",
    detail_slug="equinox-ev",
    detail_inventory_slug="equinox-ev",
    no_call_models=(
        ("brightdrop-400", 503, "MODEL_DISABLED"),
        ("brightdrop-600", 503, "MODEL_DISABLED"),
        ("bolt-ev", 404, "UNKNOWN_MODEL"),
        ("bolt-euv", 404, "UNKNOWN_MODEL"),
    ),
)

GMC_CASE = GmCase(
    make="gmc",
    bundle=GMC_CASSETTES,
    config=GMC_CONFIG,
    program_id="GMC",
    multi_slug="hummer-ev-pickup",
    multi_radius=100,
    multi_filters={"model": {"values": ["hummer ev pickup"]}},
    multi_first_page="hummer_ev_pickup_90210_p1.json",
    multi_count=57,
    multi_pages=3,
    multi_vehicle_years=frozenset({2026}),
    multi_years=("2025", "2026", "2027"),
    metro_slug="sierra-ev",
    detail_vin="1GT4EBDD5TU601848",
    detail_slug="hummer-ev-pickup",
    detail_inventory_slug="hummer-ev-pickup",
)

CADILLAC_CASE = GmCase(
    make="cadillac",
    bundle=CADILLAC_CASSETTES,
    config=CADILLAC_CONFIG,
    program_id="CADILLAC",
    multi_slug="lyriq-v",
    multi_radius=250,
    multi_filters={
        "model": {"values": ["lyriq"]},
        "series": {"values": ["V-Series"]},
        "vehicleCategory": {"values": ["EV"]},
    },
    multi_first_page="lyriq_v_90210_p1.json",
    multi_count=27,
    multi_pages=2,
    multi_vehicle_years=frozenset({2026, 2027}),
    multi_years=("2026", "2027"),
    metro_slug="lyriq",
    detail_vin="1GYKPURK5VZ305779",
    detail_slug="lyriq",
    detail_inventory_slug="lyriq",
)

GM_CASES: tuple[GmCase, ...] = (CHEVROLET_CASE, GMC_CASE, CADILLAC_CASE)


def _inventory_url(case: GmCase, slug: str, zip_code: str = "90210", radius: int = 25) -> str:
    return f"/api/v1/inventory/{case.make}/{slug}?zip={zip_code}&radius={radius}"


def _p1_cursor(case: GmCase) -> str:
    page = json.loads(read_cassette(case.make, case.multi_first_page).decode("utf-8"))
    return page["data"]["pagination"]["nextPageToken"]


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_multi_page_sequence_budget_request_contract_and_geo_precision(
    case: GmCase, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(case.bundle) as h:
        res = await h.client.get(_inventory_url(case, case.multi_slug, radius=case.multi_radius))
        assert res.status_code == 200
        data = res.json()
        assert_inventory_wire(data, validator, image_hosts=case.config.image_hosts, geo=GEO)

        meta = data["meta"]
        # RES-009: every reported vehicle is returned exactly once (len == count, no duplicate VINs).
        assert (
            meta["totalReported"] == case.multi_count == meta["returned"] == len(data["vehicles"])
        )
        assert meta["complete"] is True and meta["warnings"] == []
        assert meta["source"] == case.make and meta["disclaimers"] == []
        assert "scopeLabel" not in meta
        assert res.headers["cache-control"] == "public, max-age=3600"
        assert {v["modelYear"] for v in data["vehicles"]} == case.multi_vehicle_years

        # Request budget: N search pages + one year-less facets call, each exactly once.
        searches, facets = h.searches(case.make), h.facets(case.make)
        assert len(searches) == case.multi_pages and len(facets) == 1
        assert h.transport.call_count(make=case.make) == h.transport.call_count(host=case.host)
        assert h.transport.call_count(make=case.make) == case.multi_pages + 1

        # Page 1 has no cursor, page 2 the cursor from page 1, pages 3..N the `from` offset.
        expected_pagination = [{"size": 20}, {"size": 20, "nextPageToken": _p1_cursor(case)}]
        expected_pagination += [
            {"size": 20, "from": (n - 1) * 20} for n in range(3, case.multi_pages + 1)
        ]
        recorded = [body_of(r)["pagination"] for r in searches]
        assert sorted(map(_canonical, recorded)) == sorted(map(_canonical, expected_pagination))

        for req in searches:
            assert_aec_request_contract(req, program_id=case.program_id, client="T1_VSR")
            body = body_of(req)
            filters = body["filters"]
            assert filters["geo"] == {"zipCode": "90210", "radius": case.multi_radius}
            assert {k: v for k, v in filters.items() if k not in {"year", "geo"}} == (
                case.multi_filters
            )
            assert filters["year"] == {"values": list(case.multi_years)}
            assert "stockType" not in filters  # UPS-008: in-transit vehicles stay included
            assert body["sort"] == {"name": "distance", "order": "ASC"}  # distanceOrdered
        [facets_req] = facets
        assert_aec_request_contract(facets_req, program_id=case.program_id, client="T1_VSR")
        facets_filters = body_of(facets_req)["filters"]
        assert set(body_of(facets_req)) == {"filters"} and "year" not in facets_filters
        assert {k: v for k, v in facets_filters.items() if k != "geo"} == case.facets_filters


def _is_last_page(req: UpstreamRequest, pages: int) -> bool:
    """Last search page: the cursor page for 2-page sets, else the final `from` offset page."""
    pagination = body_of(req).get("pagination", {})
    if pages == 2:
        return bool(pagination.get("nextPageToken"))
    return pagination.get("from") == (pages - 1) * 20


def _canonical(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True)


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_metros_and_rural_zip_each_cost_one_search_plus_facets(
    case: GmCase, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(case.bundle) as h:
        for zip_code, radius in METRO_ZIPS:
            h.transport.reset_counts()
            res = await h.client.get(_inventory_url(case, case.metro_slug, zip_code, radius))
            assert res.status_code == 200, zip_code
            data = res.json()
            assert_inventory_wire(data, validator, image_hosts=case.config.image_hosts, geo=GEO)
            assert len(data["vehicles"]) >= 1 and len(data["dealers"]) >= 1, zip_code
            assert h.transport.call_count(make=case.make) == 2, zip_code  # facets always fetched


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_partial_failure_of_a_later_page_or_facets_is_flagged_not_fatal(
    case: GmCase, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    url = _inventory_url(case, case.multi_slug, radius=case.multi_radius)

    async with gm_harness(case.bundle) as h:
        h.transport.inject_fault(
            "status",
            host=case.host,
            status_code=500,
            predicate=lambda r: _is_last_page(r, case.multi_pages),
        )
        res = await h.client.get(url)
        assert res.status_code == 200
        data = res.json()
        validator.validate(data)
        assert data["meta"]["returned"] == len(data["vehicles"]) == 20 * (case.multi_pages - 1)
        assert data["meta"]["complete"] is False
        [warning] = data["meta"]["warnings"]
        assert warning["code"] == "PARTIAL_RESULTS" and warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"

    # Facets fail: every vehicle is still served with base colors and a partial-results notice.
    async with gm_harness(case.bundle) as h:
        h.transport.inject_fault("timeout", host=case.host, path_contains="/facets")
        res = await h.client.get(url)
        assert res.status_code == 200
        data = res.json()
        validator.validate(data)
        assert data["meta"]["returned"] == case.multi_count and data["meta"]["complete"] is False
        assert data["meta"]["warnings"][0]["code"] == "PARTIAL_RESULTS"
        assert all(v["exteriorColor"] for v in data["vehicles"])


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_cache_ttl_is_capped_by_the_make_policy_and_expires(case: GmCase) -> None:
    async with gm_harness(case.bundle, cache_ttl_seconds=86_400) as h:
        url = _inventory_url(case, case.metro_slug)
        first = await h.client.get(url)
        assert first.headers["cache-control"] == "public, max-age=3600"  # policy cap, not 86400
        calls = h.transport.call_count(make=case.make)
        assert calls >= 2

        h.clock.set(FIXED_NOW + timedelta(seconds=3599))
        assert (await h.client.get(url)).status_code == 200
        assert h.transport.call_count(make=case.make) == calls  # still fresh

        h.clock.set(FIXED_NOW + timedelta(seconds=3601))
        assert (await h.client.get(url)).status_code == 200
        assert h.transport.call_count(make=case.make) == 2 * calls  # expired -> one fresh sequence


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_disabled_retired_and_unknown_models_make_zero_upstream_calls(case: GmCase) -> None:
    async with gm_harness(case.bundle) as h:
        for slug, status, code in (*case.no_call_models, ("not-a-model", 404, "UNKNOWN_MODEL")):
            res = await h.client.get(_inventory_url(case, slug))
            assert res.status_code == status, slug
            assert res.json()["error"]["code"] == code, slug
            assert res.headers["cache-control"] == "no-store"
        assert h.transport.calls == ()


#: Models whose showcase photography landed on v2: their CAT-005 gate lifted, so they now search
#: the recorded 90210 inventory (one search + one facets call) instead of returning 503.
SHOWCASE_ENABLED_CASES = (
    pytest.param(CHEVROLET_CASE, "bolt", 20, id="chevrolet-bolt"),
    pytest.param(CADILLAC_CASE, "optiq-v", 20, id="cadillac-optiq-v"),
)


@pytest.mark.parametrize(("case", "slug", "returned"), SHOWCASE_ENABLED_CASES)
async def test_showcase_enabled_models_search_recorded_inventory(
    case: GmCase, slug: str, returned: int, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(case.bundle) as h:
        # radius 250 covers every recorded 90210 hit (the furthest is 234 mi out).
        res = await h.client.get(_inventory_url(case, slug, radius=250))
        assert res.status_code == 200
        data = res.json()
        assert_inventory_wire(data, validator, image_hosts=case.config.image_hosts, geo=GEO)
        assert data["meta"]["totalReported"] == data["meta"]["returned"] == returned
        assert len(data["vehicles"]) == returned
        assert {v["modelSlug"] for v in data["vehicles"]} == {slug}
        assert h.transport.call_count(make=case.make) == 2  # one search + one facets call


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_empty_search_upstream_errors_and_challenge_pages_map_to_safe_errors(
    case: GmCase, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    error_validator = schema_validator(api_schema, "ErrorEnvelope")
    async with gm_harness(case.bundle) as h:
        empty = await h.client.get(_inventory_url(case, case.metro_slug, "99701", 10))
        assert empty.status_code == 200
        validator.validate(empty.json())
        assert empty.json()["vehicles"] == [] and empty.json()["dealers"] == {}
        assert h.transport.call_count(make=case.make) == 1  # no wasted facets call

        upstream_400 = await h.client.get(_inventory_url(case, case.metro_slug, "99950"))
        assert upstream_400.status_code == 502
        error_validator.validate(upstream_400.json())
        assert upstream_400.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert upstream_400.headers["cache-control"] == "no-store"
        assert case.host not in upstream_400.text

    faults: list[tuple[FaultKind, int, str]] = [
        ("challenge_403", 502, "UPSTREAM_ERROR"),
        ("non_json", 502, "UPSTREAM_ERROR"),
        ("timeout", 504, "UPSTREAM_TIMEOUT"),
    ]
    for kind, status, code in faults:
        async with gm_harness(case.bundle) as h:
            h.transport.inject_fault(kind, host=case.host)
            res = await h.client.get(_inventory_url(case, case.metro_slug))
            assert res.status_code == status, kind
            body = res.json()
            error_validator.validate(body)
            assert body["error"]["code"] == code
            assert "<html" not in res.text.lower() and case.host not in res.text
            assert res.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_vin_detail_agrees_with_inventory_costs_one_call_and_hides_challenges(
    case: GmCase, api_schema: dict[str, Any]
) -> None:
    inventory_validator = schema_validator(api_schema, "InventoryResponse")
    vin_validator = schema_validator(api_schema, "VinDetailResponse")
    vin = case.detail_vin
    async with gm_harness(case.bundle) as h:
        inv = await h.client.get(_inventory_url(case, case.detail_inventory_slug, radius=100))
        inv_data = inv.json()
        inventory_validator.validate(inv_data)
        vehicle = next(v for v in inv_data["vehicles"] if v["vin"] == vin)
        h.transport.reset_counts()

        # Window-sticker drawer path: detail with the inventory-issued ref.
        det = await h.client.get(
            f"/api/v1/vin/{case.make}/{vin}", params={"ref": vehicle["detailRef"]}
        )
        assert det.status_code == 200
        detail = det.json()
        vin_validator.validate(detail)
        assert h.transport.call_count(make=case.make) == 1
        [request] = h.details(case.make)
        assert_aec_request_contract(request, program_id=case.program_id, client="UI")
        assert body_of(request) == {"vin": vin, "pricing": {"paymentTypes": ["CASH"]}}
        assert request.url == f"{case.config.base_url}/aec-cp-ims-apigateway/p/v1/vehicles/detail"

        # Inventory and detail describe the same vehicle (colors, family, trim, dealer, year).
        listing = detail["listing"]
        for key in (
            "modelSlug",
            "modelYear",
            "trim",
            "exteriorColor",
            "exteriorColorFamily",
            "interiorColor",
            "drivetrain",
            "msrp",
            "dealerCode",
        ):
            assert listing[key] == vehicle[key], key

        # Second hit is served from cache; an unlisted VIN is a no-store 404.
        again = await h.client.get(f"/api/v1/vin/{case.make}/{vin}")
        assert again.status_code == 200 and again.json() == detail
        assert h.transport.call_count(make=case.make) == 1
        missing = await h.client.get(f"/api/v1/vin/{case.make}/{vin[:-6]}000000")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert missing.headers["cache-control"] == "no-store"

    # Standalone lookup (no ref, no prior inventory) resolves the catalog model from the payload,
    # and a malformed ref is ignored rather than rejected (API-004).
    for ref in (None, "!!!", "not-base64-json"):
        async with gm_harness(case.bundle) as h:
            standalone = await h.client.get(
                f"/api/v1/vin/{case.make}/{vin}", params={"ref": ref} if ref else None
            )
            assert standalone.status_code == 200
            vin_validator.validate(standalone.json())
            assert standalone.json()["listing"]["modelSlug"] == case.detail_slug
            assert h.transport.call_count(make=case.make) == 1

    # A challenge page on detail is a safe 502, never a leaked body.
    async with gm_harness(case.bundle) as h:
        h.transport.inject_fault("challenge_403", host=case.host, path_contains="/detail")
        blocked = await h.client.get(f"/api/v1/vin/{case.make}/{vin}")
        assert blocked.status_code == 502
        assert "<html" not in blocked.text.lower()


@pytest.mark.parametrize("case", GM_CASES, ids=lambda c: c.make)
async def test_csp_img_src_lists_exactly_the_registered_image_hosts(
    case: GmCase, tmp_path: Path
) -> None:
    async with gm_harness(case.bundle, web_dir=make_web_dir(tmp_path)) as h:
        res = await h.client.get("/")
        assert res.status_code == 200
        csp = res.headers["content-security-policy"]
        img_src = next(d for d in csp.split("; ") if d.startswith("img-src ")).split()[1:]
        manufacturer_hosts = {
            t for t in img_src if t.startswith("https://") and "cartocdn" not in t
        }
        assert manufacturer_hosts == set(h.app.state.container.registry.image_hosts())
        assert set(case.config.image_hosts) <= manufacturer_hosts
        assert "*" not in " ".join(img_src)
