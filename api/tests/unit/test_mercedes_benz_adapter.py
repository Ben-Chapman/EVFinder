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

"""Unit tests for the Mercedes-Benz USA NAFTA adapter (CAT-007, UPS-001, UPS-010)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest

from evfinder.adapters.base import MALFORMED_PAGE, Adapter, AdapterQuery, CursorPaginated
from evfinder.adapters.mercedes_benz import (
    MBUSA_DETAIL_URL,
    MBUSA_SEARCH_URL,
    MBUSA_TERMS_URL,
    MercedesBenzAdapter,
    _build_vdp_url,
    _derive_mb_drivetrain,
    _extract_mb_trim,
    _infer_mb_model_slug,
)
from evfinder.catalog.models import Catalog, CatalogModel
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import json_upstream_response
from tests.support.adapter_contract import (
    assert_adapter_headers_compliant,
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
)
from tests.support.cassettes import CHALLENGE_403_HTML, read_cassette


def _mb_model(catalog: Catalog, slug: str) -> CatalogModel:
    make = catalog.make("mercedes-benz")
    assert make is not None
    model = make.model(slug)
    assert model is not None
    return model


def _query(
    catalog: Catalog, slug: str = "cla-electric", *, zip_code: str = "90210", radius: int = 50
) -> AdapterQuery:
    model = _mb_model(catalog, slug)
    return AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip=zip_code,
        radius_mi=radius,
    )


def _make_record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "vin": "W1KFJ1DB4VJ094870",
        "year": "2027",
        "type": "NEW",
        "classId": "CLA",
        "className": "CLA",
        "bodyStyleId": "SDN",
        "bodyStyleName": "Sedans",
        "modelId": "CLA250E",
        "modelName": "CLA 250+ ELECTRIC Sedan",
        "brands": [],
        "fuelType": {"id": "E", "name": "Electric"},
        "driveTrain": {"id": "A", "name": "Two-speed"},
        "engine": "Rear-mounted Permanently Excited Synchronous (PSM)",
        "msrp": 53705.0,
        "inventoryPrice": 53705.0,
        "contactDealerForPrice": False,
        "available": True,
        "vehicleCurrentlyReserved": False,
        "vehicleReservationStatus": "RESERVABLE",
        "stockId": "N002297",
        "paint": {"id": "Night Black", "metaCode": "BLK", "name": "Night Black"},
        "upholstery": {"id": "Black MB-Tex", "metaCode": "BLK", "name": "Black MB-Tex"},
        "exteriorBaseImage": {
            "desktop": {
                "url": "https://media.oneweb.mercedes-benz.com/images/dynamic/nafta/US/174313/807_057/iris.jpg?BKGND=15"
            }
        },
        "interiorBaseImage": {
            "desktop": {
                "url": "https://media.oneweb.mercedes-benz.com/images/dynamic/nafta/US/174313/807_057/iris.jpg?POV=Bi1"
            }
        },
        "dealer": {
            "id": "05421",
            "name": "Mercedes-Benz of Beverly Hills",
            "url": "https://www.bhbenz.com",
            "address": [
                {
                    "line1": "8825 Wilshire Blvd",
                    "line2": "",
                    "city": "Beverly Hills",
                    "state": "CA",
                    "zip": "90211-3310",
                    "location": {
                        "lat": "34.0674044",
                        "lng": "-118.3870344",
                        "dist": "4.02897",
                    },
                }
            ],
            "contact": [{"type": "phone", "value": "(424) 553-1200"}],
        },
    }
    base.update(overrides)
    return base


def _wrap_search(
    records: list[dict[str, Any]],
    *,
    total_count: int | None = None,
    next_page_token: str | None = None,
) -> UpstreamResponse:
    return json_upstream_response(
        {
            "success": True,
            "status": {"code": 200, "ok": True},
            "result": {
                "pagedVehicles": {
                    "records": records,
                    "paging": {
                        "totalCount": len(records) if total_count is None else total_count,
                        "currentCount": len(records),
                        "currentOffset": 0,
                        "nextPageToken": next_page_token,
                    },
                }
            },
        }
    )


def test_protocol_capabilities_policy_and_settings_validation() -> None:
    adapter = MercedesBenzAdapter()
    assert isinstance(adapter, Adapter)
    assert isinstance(adapter, CursorPaginated)
    assert_adapter_protocol_and_metadata(adapter)

    assert adapter.id == "mercedes-benz"
    assert adapter.capabilities.needs_geo is False
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.has_window_sticker is False
    assert adapter.capabilities.supports_vin_only_detail is True
    assert adapter.capabilities.provides_dealer_coordinates is True
    assert adapter.capabilities.provides_advertised_price is False
    assert adapter.capabilities.provides_days_on_lot is False
    assert adapter.capabilities.distance_ordered is True
    assert adapter.capabilities.image_hosts == ("https://media.oneweb.mercedes-benz.com",)

    assert adapter.policy.max_cache_ttl == 900
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.totals_allowed is False
    assert adapter.policy.max_requests_per_search == 5
    assert adapter.policy.max_retries == 1
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.link_policy == "unchanged"
    assert adapter.policy.geo_registry_allowed is False
    assert adapter.policy.terms_url == MBUSA_TERMS_URL
    assert adapter.policy.terms_reviewed_at == date(2026, 12, 10)
    expected_disclaimer = (
        "All prices shown are based upon U.S. Manufacturer's Suggested Retail Price ('MSRP') "
        "in U.S. dollars and do not include extra costs, including, but not limited to, taxes, "
        "title fees, dealer charges, options, and destination. Dealers are independent and are "
        "free to set their own prices. For specific pricing, product availability, and program "
        "information, please contact your local dealer."
    )
    assert adapter.policy.required_disclaimers == (expected_disclaimer,)

    tuned = MercedesBenzAdapter.from_settings(
        Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"mercedes-benz": 25})
    )
    assert tuned._page_size == 25

    with pytest.raises(ValueError, match="between 1 and 100"):
        MercedesBenzAdapter(page_size=0)
    with pytest.raises(ValueError, match="between 1 and 100"):
        MercedesBenzAdapter(page_size=101)


def test_build_requests_for_all_11_models_and_missing_class_error(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    make = catalog.make("mercedes-benz")
    assert make is not None
    assert [m.slug for m in make.models] == [
        "cla-electric",
        "eqb-suv",
        "glb-electric",
        "glc-electric",
        "eqe-sedan",
        "eqe-suv",
        "eqs-sedan",
        "eqs-suv",
        "maybach-eqs-suv",
        "g-580-eq",
        "amg-gt-4-door-electric",
    ]
    assert make.model("esprinter") is None

    for model in make.models:
        q = _query(catalog, model.slug, zip_code="2138", radius=500)
        reqs = adapter.build_requests(q)
        assert len(reqs) == 1
        assert_adapter_headers_compliant(adapter, reqs)
        req = reqs[0]
        assert req.method == "GET"
        assert req.url == MBUSA_SEARCH_URL
        assert req.headers == {"Accept": "application/json"}
        assert req.params is not None
        assert req.params["zip"] == "02138"
        assert req.params["distance"] == "250"
        assert req.params["fuelType"] == "E"
        assert req.params["stockCategory"] == "new"
        assert req.params["withFilters"] == "true"
        assert req.params["sortBy"] == "distance-asc"
        assert req.params["class"] == model.upstream["class"]
        assert req.params["bodyStyle"] == model.upstream["bodyStyle"]
        if model.slug == "maybach-eqs-suv":
            assert req.params["brands"] == "MAYBACH"
        else:
            assert "brands" not in req.params

    # Missing upstream `class` raises ValueError.
    broken_model = CatalogModel(
        make_slug="mercedes-benz",
        slug="broken",
        display_name="Broken",
        body_style="SUV",
        lifecycle="active",
        commercial=False,
        supported_years=(2027,),
        upstream={},
    )
    with pytest.raises(ValueError, match="no Mercedes-Benz upstream 'class'"):
        adapter.build_requests(
            AdapterQuery(model=broken_model, years=(2027,), zip="90210", radius_mi=25)
        )


def test_strict_bev_and_new_only_filtering_rejects_phev_ice_and_cpo(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    q = _query(catalog, "glc-electric")
    glc_bev = _make_record(
        vin="W1NKM4HB1VA000001",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC400E4",
        modelName="GLC 400 4MATIC Electric SUV",
        engine="Dual Permanently Excited Synchronous (PSM)",
    )
    glc_phev = _make_record(
        vin="W1NKM4HB1VA000002",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC350E4",
        modelName="GLC 350e 4MATIC SUV",
        fuelType={"id": "PH", "name": "Plug-In Hybrid"},
    )
    glc_amg_phev = _make_record(
        vin="W1NKM4HB1VA000003",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC63W4E",
        modelName="AMG GLC 63 S E PERFORMANCE SUV",
        fuelType={"id": "PPH", "name": "Performance Plug-In Hybrid"},
    )
    glc_gas = _make_record(
        vin="W1NKM4HB1VA000004",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC300W4",
        modelName="GLC 300 4MATIC SUV",
        fuelType={"id": "G", "name": "Gasoline"},
    )
    glc_cpo = _make_record(
        vin="W1NKM4HB1VA000005",
        type="CPO",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC400E4",
        modelName="GLC 400 4MATIC Electric SUV",
    )
    glc_missing_fuel = _make_record(
        vin="W1NKM4HB1VA000006",
        classId="GLC",
        bodyStyleId="SUV",
        modelId="GLC400E4",
        fuelType=None,
    )

    parsed = adapter.parse(
        [_wrap_search([glc_bev, glc_phev, glc_amg_phev, glc_gas, glc_cpo, glc_missing_fuel])],
        q,
    )
    assert [v.vin for v in parsed.vehicles] == ["W1NKM4HB1VA000001"]
    assert parsed.vehicles[0].drivetrain == "AWD"
    assert parsed.vehicles[0].drivetrain_label == "4MATIC All Wheel Drive"
    assert parsed.vehicles[0].trim == "GLC 400 4MATIC"


def test_eqs_suv_and_maybach_eqs_suv_strict_mutual_exclusion(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    eqs_suv = _make_record(
        vin="4JGDM2EB4VA042292",
        year="2027",
        classId="EQS",
        bodyStyleId="SUV",
        modelId="EQS400X4",
        modelName="EQS 400 4MATIC SUV",
        brands=[],
        engine="Dual Permanently Excited Synchronous (PSM)",
    )
    maybach = _make_record(
        vin="4JGDX5FBXSA036466",
        year="2025",
        classId="EQS",
        bodyStyleId="SUV",
        modelId="EQS680Z4",
        modelName="Mercedes-Maybach EQS 680 SUV",
        brands=["MAYBACH"],
        engine="Dual Permanently Excited Synchronous (PSM)",
    )
    maybach_null_brands = _make_record(
        vin="4JGDX5FBXSA036467",
        year="2026",
        classId="EQS",
        bodyStyleId="SUV",
        modelId="EQS680Z4",
        modelName="Mercedes-Maybach EQS 680 SUV",
        brands=None,
    )
    eqs_sedan = _make_record(
        vin="W1KCG2DB0TA000001",
        year="2026",
        classId="EQS",
        bodyStyleId="SDN",
        modelId="EQS450V4",
        modelName="EQS 450 4MATIC Sedan",
    )
    resp = _wrap_search([eqs_suv, maybach, maybach_null_brands, eqs_sedan])

    parsed_eqs_suv = adapter.parse([resp], _query(catalog, "eqs-suv"))
    assert [v.vin for v in parsed_eqs_suv.vehicles] == ["4JGDM2EB4VA042292"]

    parsed_maybach = adapter.parse([resp], _query(catalog, "maybach-eqs-suv"))
    assert [v.vin for v in parsed_maybach.vehicles] == ["4JGDX5FBXSA036466", "4JGDX5FBXSA036467"]
    assert parsed_maybach.vehicles[0].trim == "EQS 680"

    parsed_eqs_sedan = adapter.parse([resp], _query(catalog, "eqs-sedan"))
    assert [v.vin for v in parsed_eqs_sedan.vehicles] == ["W1KCG2DB0TA000001"]


@pytest.mark.parametrize(
    ("rec", "expected_slug"),
    [
        ({"classId": "CLA", "bodyStyleId": "SDN", "modelId": "CLA250E"}, "cla-electric"),
        ({"classId": "EQB", "bodyStyleId": "SUV", "modelId": "EQB250W"}, "eqb-suv"),
        ({"classId": "GLB", "bodyStyleId": "SUV", "modelId": "GLB250E"}, "glb-electric"),
        ({"classId": "GLC", "bodyStyleId": "SUV", "modelId": "GLC400E4"}, "glc-electric"),
        ({"classId": "EQE", "bodyStyleId": "SDN", "modelId": "EQE500V4"}, "eqe-sedan"),
        ({"classId": "EQE", "bodyStyleId": "SUV", "modelId": "AMGEQEX4"}, "eqe-suv"),
        ({"classId": "EQS", "bodyStyleId": "SDN", "modelId": "EQS450V"}, "eqs-sedan"),
        ({"classId": "EQS", "bodyStyleId": "SUV", "modelId": "EQS400X4"}, "eqs-suv"),
        (
            {
                "classId": "EQS",
                "bodyStyleId": "SUV",
                "modelId": "EQS680Z4",
                "brands": ["MAYBACH"],
            },
            "maybach-eqs-suv",
        ),
        ({"classId": "G", "bodyStyleId": "SUV", "modelId": "G580W4E"}, "g-580-eq"),
        ({"classId": "AMGGT", "bodyStyleId": "CPE", "modelId": "GT55C4"}, "amg-gt-4-door-electric"),
        ({"classId": "GT", "bodyStyleId": "CPE", "modelId": "GT55C4"}, "amg-gt-4-door-electric"),
        # modelId fallback when classId/bodyStyleId are missing:
        ({"modelId": "CLA350E4"}, "cla-electric"),
        ({"modelId": "EQB300W4"}, "eqb-suv"),
        ({"modelId": "GLB350E4"}, "glb-electric"),
        ({"modelId": "GLC400E4"}, "glc-electric"),
        ({"modelId": "AMGEQEX4"}, "eqe-suv"),
        ({"modelId": "EQE320V"}, "eqe-sedan"),
        ({"modelId": "EQS550X4"}, "eqs-suv"),
        ({"modelId": "EQS580V4"}, "eqs-sedan"),
        ({"modelId": "EQS680Z4"}, "maybach-eqs-suv"),
        ({"modelId": "G580W4E"}, "g-580-eq"),
        ({"modelId": "GT55C4"}, "amg-gt-4-door-electric"),
        ({"classId": "S", "bodyStyleId": "SDN", "modelId": "S580E4"}, None),
    ],
)
def test_infer_all_11_model_slugs_and_fallbacks(
    rec: dict[str, Any], expected_slug: str | None
) -> None:
    assert _infer_mb_model_slug(rec) == expected_slug


@pytest.mark.parametrize(
    ("model_id", "model_name", "engine", "expected_code", "expected_label"),
    [
        ("EQB250W", "EQB 250+ SUV", "Single front motor", "FWD", "Front Wheel Drive"),
        (
            "CLA250E",
            "CLA 250+ ELECTRIC Sedan",
            "Rear-mounted Permanently Excited Synchronous (PSM)",
            "RWD",
            "Rear Wheel Drive",
        ),
        (
            "EQS450V",
            "EQS 450+ Sedan",
            "Permanently Excited Synchronous (PSM)",
            "RWD",
            "Rear Wheel Drive",
        ),
        (
            "CLA350E4",
            "CLA 350 4MATIC ELECTRIC Sedan",
            "Dual Permanently Excited Synchronous (PSM)",
            "AWD",
            "4MATIC All Wheel Drive",
        ),
        (
            "AMGEQEX4",
            "AMG EQE 4MATIC+ SUV",
            "Dual Permanently Excited Synchronous (PSM)",
            "AWD",
            "4MATIC+ All Wheel Drive",
        ),
        (
            "G580W4E",
            "G 580 Electric SUV",
            "Four Permanently Excited Synchronous (PSM)",
            "AWD",
            "All Wheel Drive",
        ),
        (
            "GT55C4",
            "AMG GT 55 4-door Coupe",
            "Three Axial Flux permanently synchronous electric motors (1 front/2 rear)",
            "AWD",
            "All Wheel Drive",
        ),
        ("CUSTOM1", "Custom EV", "Dual electric motors", "AWD", "All Wheel Drive"),
        ("MYSTERY", "Mystery EV", "Exotic turbine", "UNKNOWN", "Unknown"),
    ],
)
def test_drivetrain_derivation_never_uses_transmission_field(
    model_id: str,
    model_name: str,
    engine: str,
    expected_code: str,
    expected_label: str,
) -> None:
    drift = []
    code, label = _derive_mb_drivetrain(
        model_id=model_id,
        model_name=model_name,
        engine=engine,
        drift=drift,
    )
    assert (code, label) == (expected_code, expected_label)
    if expected_code == "UNKNOWN":
        assert any(obs.kind == "UNMAPPED_DRIVETRAIN" for obs in drift)
    else:
        assert drift == []


@pytest.mark.parametrize(
    ("model_name", "expected_trim"),
    [
        ("CLA 250+ ELECTRIC Sedan", "CLA 250+"),
        ("CLA 350 4MATIC ELECTRIC Sedan", "CLA 350 4MATIC"),
        ("GLC 400 4MATIC Electric SUV", "GLC 400 4MATIC"),
        ("G 580 Electric SUV", "G 580"),
        ("G 580 with EQ Technology SUV", "G 580"),
        ("EQS 450+ Sedan", "EQS 450+"),
        ("EQS 400 4MATIC SUV", "EQS 400 4MATIC"),
        ("Mercedes-Maybach EQS 680 SUV", "EQS 680"),
        ("AMG GT 55 4-door Coupe", "AMG GT 55"),
        ("AMG EQE SUV", "AMG EQE"),
        (None, None),
    ],
)
def test_extract_mb_trim(model_name: str | None, expected_trim: str | None) -> None:
    assert _extract_mb_trim(model_name) == expected_trim


def test_pricing_availability_media_dealer_and_vdp_edge_cases(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    q = _query(catalog, "g-580-eq")

    # 1. msrp=0 + inventoryPrice>0 (contactDealerForPrice), reserved status, media host guard, punctuation dealer slug
    rec_reserved = _make_record(
        vin="W1NWM0BB6VX112953",
        year="2027",
        classId="G",
        bodyStyleId="SUV",
        modelId="G580W4E",
        modelName="G 580 Electric SUV",
        engine="Four Permanently Excited Synchronous (PSM)",
        msrp=0.0,
        inventoryPrice=174200.0,
        contactDealerForPrice=True,
        available=True,
        vehicleCurrentlyReserved=True,
        vehicleReservationStatus="RESERVED",
        paint={"id": "N/A", "metaCode": "OTR", "name": "N/A"},
        upholstery={"id": "N/A", "metaCode": "OTR", "name": "N/A"},
        exteriorBaseImage={"desktop": {"url": "https://evil.example.com/spoof.jpg"}},
        images=["https://media.oneweb.mercedes-benz.com/images/dynamic/nafta/US/465601/iris.jpg"],
        dealer={
            "id": "05400",
            "name": "Keyes European, LLC",
            "url": "http://www.keyeseuropean.com",
            "address": [
                {
                    "line1": "5400 Van Nuys Blvd",
                    "line2": "Suite 100",
                    "city": "Van Nuys",
                    "state": "CA",
                    "zip": "91401",
                    "location": {"lat": "34.169", "lng": "-118.448", "dist": "8.456"},
                }
            ],
            "contact": [
                {"type": "fax", "value": "(818) 555-0199"},
                {"type": "phone", "value": "[REDACTED_PHONE]"},
            ],
        },
    )
    rec_unavail = _make_record(
        vin="W1NWM0BB6VX112954",
        year="2026",
        classId="G",
        bodyStyleId="SUV",
        modelId="G580W4E",
        modelName="G 580 with EQ Technology SUV",
        engine="Four Permanently Excited Synchronous (PSM)",
        available=False,
        vehicleCurrentlyReserved=False,
        vehicleReservationStatus="NOT_RESERVABLE",
        exteriorBaseImage=None,
        images=None,
        dealer=None,
        dealerId=None,
    )
    rec_bad_vin = _make_record(vin="BAD", classId="G", bodyStyleId="SUV", modelId="G580W4E")
    rec_missing_year = _make_record(
        vin="W1NWM0BB6VX112955", year=None, classId="G", bodyStyleId="SUV", modelId="G580W4E"
    )

    parsed = adapter.parse(
        [_wrap_search([rec_reserved, rec_unavail, rec_bad_vin, rec_missing_year])], q
    )
    assert len(parsed.vehicles) == 2
    assert {obs.kind for obs in parsed.drift} == {"INVALID_VIN", "MISSING_MODEL_YEAR"}

    v0 = parsed.vehicles[0]
    assert v0.msrp == 174200.0
    assert v0.advertised_price is None
    assert v0.availability_status == "IN_STOCK"
    assert v0.availability_label == "Reserved"
    assert v0.exterior_color is None
    assert v0.interior_color is None
    assert v0.media.primary is not None
    assert v0.media.primary.url.startswith("https://media.oneweb.mercedes-benz.com/")
    assert v0.links.dealer_vehicle_page == (
        "https://www.mbusa.com/en/inventory/keyes-european-llc/05400/G/SUV/G580W4E/W1NWM0BB6VX112953"
    )
    assert v0.detail_ref == "g-580-eq~2027~05400"
    assert v0.dealer is not None
    assert v0.dealer.address == "5400 Van Nuys Blvd, Suite 100"
    assert v0.dealer.phone is None  # [REDACTED_PHONE] placeholder ignored
    assert v0.dealer.website_url is None  # non-https http:// ignored
    # Exact coords present -> distance_miles deferred to shared Haversine pipeline (not MBUSA road dist).
    assert v0.distance_miles is None
    assert v0.dealer.lat == pytest.approx(34.169)
    assert v0.dealer.lon == pytest.approx(-118.448)

    # When exact coords are absent, fall back to MBUSA's reported `location.dist`.
    no_coords = _make_record(
        vin="W1NWM0BB6VX112956",
        year="2027",
        classId="G",
        bodyStyleId="SUV",
        modelId="G580W4E",
        modelName="G 580 Electric SUV",
        dealer={
            "id": "05401",
            "name": "Fallback Dealer",
            "address": {"city": "Los Angeles", "state": "CA", "location": {"dist": "12.345"}},
        },
    )
    parsed_fallback = adapter.parse([_wrap_search([no_coords])], q)
    assert parsed_fallback.vehicles[0].distance_miles == 12.35

    v1 = parsed.vehicles[1]
    assert v1.availability_status == "UNKNOWN"
    assert v1.availability_label == "Check With Dealer"
    assert v1.media.primary is None
    assert v1.dealer is None
    assert v1.links.dealer_vehicle_page is None

    # Invalid path token guard on VDP builder
    assert (
        _build_vdp_url(
            dealer_name="Dealer",
            dealer_id="../bad",
            class_id="CLA",
            body_style_id="SDN",
            model_id="CLA250E",
            vin="W1KFJ1DB4VJ094870",
        )
        is None
    )


def test_cursor_pagination_next_page_request_and_recorded_cassettes(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    q = _query(catalog, "cla-electric")

    p1 = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "cla_electric_90210_p1.json"),
    )
    p2 = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "cla_electric_90210_p2.json"),
    )
    empty = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "cla_electric_99701_empty.json"),
    )

    req2 = adapter.next_page_request(p1, q, page_index=2)
    assert req2 is not None
    assert req2.params is not None and req2.params.get("nextPageToken")
    assert adapter.next_requests(p1, q, max_pages=5) == [req2]
    assert adapter.next_requests(p1, q, max_pages=1) == []
    assert adapter.next_page_request(p1, q, page_index=6) is None
    assert adapter.next_page_request(empty, q, page_index=2) is None

    parsed = adapter.parse([p1, p2], q)
    assert len(parsed.vehicles) == 28
    assert len({v.vin for v in parsed.vehicles}) == 28
    assert parsed.total_reported == 286
    assert parsed.total_pages == 6  # ceil(286 / 50)

    # Empty search + malformed follow-up page handling
    assert adapter.parse([], q).vehicles == ()
    assert adapter.parse([empty], q).vehicles == ()

    bad_p2 = UpstreamResponse(
        status_code=200, headers={"content-type": "application/json"}, body=b"{}"
    )
    partial = adapter.parse([p1, bad_p2], q)
    assert len(partial.vehicles) == 14
    assert any(obs.kind == MALFORMED_PAGE and obs.value == "2" for obs in partial.drift)


def test_parse_rejects_challenge_html_and_malformed_page1(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    q = _query(catalog, "cla-electric")
    assert_adapter_rejects_challenge_html(adapter, q)

    html_200 = UpstreamResponse(
        status_code=200,
        headers={"content-type": "text/html"},
        body=b"<!doctype html><html><body>Wait</body></html>",
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([html_200], q)

    err_500 = UpstreamResponse(
        status_code=500,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "upstream_error.json"),
    )
    with pytest.raises(UpstreamStatusError) as exc_info:
        adapter.parse([err_500], q)
    assert exc_info.value.status_code == 500

    success_false_200 = json_upstream_response({"success": False, "result": None})
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([success_false_200], q)

    bad_records = json_upstream_response(
        {"success": True, "result": {"pagedVehicles": {"records": "oops", "paging": {}}}}
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([bad_records], q)


async def test_vin_detail_recorded_cassette_unlisted_and_errors(catalog: Catalog) -> None:
    adapter = MercedesBenzAdapter()
    vin = "W1KFJ1DB4VJ094870"

    assert adapter.build_detail_request("BAD", None) is None
    req = adapter.build_detail_request(vin, None)
    assert req is not None
    assert req.method == "GET"
    assert req.url == MBUSA_DETAIL_URL
    assert req.params == {"vin": vin}
    assert_adapter_headers_compliant(adapter, [req])

    detail_resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "vin_detail.json"),
    )
    parsed = adapter.parse_detail(vin, detail_resp)
    assert not parsed.not_listed
    assert parsed.vin == vin
    assert parsed.model_slug == "cla-electric"
    assert parsed.vehicle is not None
    assert parsed.vehicle.trim == "CLA 250+"
    assert parsed.vehicle.drivetrain == "RWD"
    assert parsed.vehicle.msrp == 53705.0
    assert parsed.vehicle.exterior_color == "Night Black"
    assert parsed.vehicle.interior_color == "Black MB-Tex"
    assert parsed.media is not None and parsed.media.primary is not None
    # Transparent PNG cutout preferred as detail primary; exterior studio & interior in angles.
    assert "IMGT=P27" in parsed.media.primary.url
    assert parsed.media.angles is not None and len(parsed.media.angles) == 2

    items_by_section_label = {(it.section, it.label): it.value for it in parsed.items}
    assert items_by_section_label[("Pricing", "MSRP")] == "$53,705"
    assert items_by_section_label[("Performance", "Horsepower")] == "268 hp"
    assert items_by_section_label[("Performance", "Torque")] == "247 lb-ft"
    assert items_by_section_label[("Performance", "0-60 mph")] == "6.6 sec"
    assert items_by_section_label[("Drivetrain & range", "Drivetrain")] == "Rear Wheel Drive"
    assert items_by_section_label[("Drivetrain & range", "Transmission")] == "Two-speed"
    assert (
        "Gloss black exterior accents"
        in items_by_section_label[("Options & packages", "Night Package")]
    )
    assert "\n" in items_by_section_label[("Options & packages", "Exclusive Trim")]
    assert (
        items_by_section_label[("Options & packages", "Wheels")]
        == "18-inch 5-spoke w/black accents"
    )
    assert (
        items_by_section_label[("Options & packages", "Interior Trim")]
        == "Anthracite anodized-look"
    )
    assert "\n" in items_by_section_label[("Options & packages", "Installed Equipment")]
    assert items_by_section_label[("Order & production", "Stock Number")] == "N002297"
    assert items_by_section_label[("Order & production", "Paint Code")] == "2-696"
    assert items_by_section_label[("Order & production", "Upholstery Code")] == "4-101"
    assert items_by_section_label[("Specs & warranty", "Passenger Capacity")] == "5"
    assert items_by_section_label[("Dealer", "Dealer Name")] == "Mercedes-Benz Of Beverly Hills"

    # Detail items edge cases: priced package without includedOptions, positive dealer fee,
    # battery/range properties, features fallback when options empty, and detail_media None when empty.
    custom_detail = json.loads(read_cassette("mercedes-benz", "vin_detail.json"))
    custom_veh = custom_detail["result"]["vehicle"]
    custom_veh["dealerFees"] = [{"name": "Destination Charge", "price": 1450.0}]
    custom_veh["properties"] = [
        {"name": "ELECTRIC_RANGE", "header": "Electric range", "value": "374 mi"},
        {"name": "CURB_WEIGHT", "header": "Curb weight", "value": "4,530 lbs"},
    ]
    custom_veh["packages"] = [
        {"id": "9-P1", "name": "AMG Line", "price": 1200.0, "includedOptions": []}
    ]
    custom_veh["options"] = []
    custom_veh["features"] = ["Heated front seats", "Panorama roof"]
    custom_veh["exteriorTransparentImage"] = None
    custom_veh["exteriorBaseImage"] = None
    custom_veh["interiorBaseImage"] = None
    custom_parsed = adapter.parse_detail(vin, json_upstream_response(custom_detail))
    assert custom_parsed.media is None
    custom_map = {(it.section, it.label): it.value for it in custom_parsed.items}
    assert custom_map[("Pricing", "Destination Charge")] == "$1,450"
    assert custom_map[("Drivetrain & range", "Electric Range")] == "374 mi"
    assert custom_map[("Specs & warranty", "Curb Weight")] == "4,530 lbs"
    assert custom_map[("Options & packages", "Packages")] == "AMG Line ($1,200)"
    assert (
        custom_map[("Options & packages", "Installed Equipment")]
        == "Heated front seats\nPanorama roof"
    )

    # Detail success=false unlisted vs error, non-dict JSON, and empty vehicle payload
    assert adapter.parse_detail(
        vin, json_upstream_response({"success": True, "result": {}})
    ).not_listed
    assert adapter.parse_detail(
        vin,
        json_upstream_response(
            {
                "success": False,
                "result": None,
                "status": {"code": 500, "ok": False, "message": "Server error", "error": {}},
            }
        ),
    ).not_listed
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(vin, json_upstream_response(["not-a-dict"]))
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            vin,
            json_upstream_response(
                {
                    "success": False,
                    "result": None,
                    "status": {"code": 400, "ok": False, "message": "Bad"},
                }
            ),
        )

    # Unlisted VIN HTTP 500 JSON envelope -> not_listed=True
    unlisted_500 = UpstreamResponse(
        status_code=500,
        headers={"content-type": "application/json"},
        body=read_cassette("mercedes-benz", "vin_not_found.json"),
    )
    not_found = adapter.parse_detail("W1KFJ1DBXVJ999999", unlisted_500)
    assert not_found.not_listed is True and not_found.vehicle is None

    # HTTP 404 (JSON or HTML body) -> not_listed=True (never treated as challenge error)
    not_found_404 = adapter.parse_detail(
        "W1KFJ1DBXVJ999999", UpstreamResponse(status_code=404, headers={}, body=b"{}")
    )
    assert not_found_404.not_listed is True
    not_found_html_404 = adapter.parse_detail(
        "W1KFJ1DBXVJ999999",
        UpstreamResponse(
            status_code=404,
            headers={"content-type": "text/html; charset=utf-8"},
            body=b"<!doctype html><html><body><h1>404 Not Found</h1></body></html>",
        ),
    )
    assert not_found_html_404.not_listed is True and not_found_html_404.vehicle is None

    # Non-BEV PHEV VIN detail -> not_listed=True (never admit PHEV)
    phev_detail = json.loads(read_cassette("mercedes-benz", "vin_detail.json"))
    phev_detail["result"]["vehicle"]["fuelType"] = {"id": "PH", "name": "Plug-In Hybrid"}
    phev_parsed = adapter.parse_detail(vin, json_upstream_response(phev_detail))
    assert phev_parsed.not_listed is True

    # Mismatched VIN -> not_listed=True
    mismatch_parsed = adapter.parse_detail("W1KFJ1DBXVJ999999", detail_resp)
    assert mismatch_parsed.not_listed is True

    # Genuine upstream errors (503, HTML 500, 403 challenge, non-empty error 500) -> UpstreamStatusError
    for bad_resp in (
        UpstreamResponse(status_code=503, headers={}, body=b"unavailable"),
        UpstreamResponse(
            status_code=403, headers={"content-type": "text/html"}, body=CHALLENGE_403_HTML
        ),
        UpstreamResponse(
            status_code=500, headers={"content-type": "text/html"}, body=b"<html>500</html>"
        ),
        UpstreamResponse(
            status_code=500,
            headers={"content-type": "application/json"},
            body=json.dumps(
                {
                    "success": False,
                    "result": None,
                    "status": {
                        "code": 500,
                        "ok": False,
                        "message": "Downstream timeout",
                        "error": {"upstream": "timeout"},
                    },
                }
            ).encode("utf-8"),
        ),
    ):
        with pytest.raises(UpstreamStatusError):
            adapter.parse_detail(vin, bad_resp)

    # Async detail() helper round-trip
    class _StubTransport:
        async def send(
            self, request: UpstreamRequest, *, read_timeout: float | None = None
        ) -> UpstreamResponse:
            del request, read_timeout
            return detail_resp

        async def close(self) -> None:
            return None

        def is_ready(self) -> bool:
            return True

    async_res = await adapter.detail(
        vin,
        None,
        transport=_StubTransport(),
        clock=FixedClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC)),
    )
    assert async_res is not None and async_res.vin == vin and not async_res.not_listed
    assert (
        await adapter.detail(
            "BAD",
            None,
            transport=_StubTransport(),
            clock=FixedClock(datetime(2026, 12, 10, 12, 0, tzinfo=UTC)),
        )
        is None
    )
