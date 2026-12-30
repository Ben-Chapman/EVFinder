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

"""Unit tests for LucidAdapter and lucid_options."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any

import pytest

from evfinder.adapters.base import AdapterQuery
from evfinder.adapters.detail_ref import decode_detail_ref
from evfinder.adapters.lucid import (
    LUCID_AIR_SEARCH_URL,
    LUCID_DETAIL_URL,
    LUCID_GRAVITY_SEARCH_URL,
    LUCID_LOCATIONS_URL,
    MAX_LUCID_RESULTS,
    LucidAdapter,
)
from evfinder.adapters.lucid_options import (
    LUCID_IMAGE_HOST,
    build_renderchain_url,
    normalize_appearance_code,
    resolve_drivetrain,
    resolve_exterior_paint,
    resolve_interior_theme,
)
from evfinder.catalog.loader import load_catalog
from evfinder.clock import FixedClock
from evfinder.schemas.models import Geo
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import CATALOG_DIR
from tests.support.cassettes import CHALLENGE_403_HTML, CassetteTransport, read_cassette
from tests.support.lucid_cassettes import (
    LUCID_AIR_DETAIL_BATCH,
    LUCID_AIR_DETAIL_REF,
    LUCID_AIR_DETAIL_SHORT_CODE,
    LUCID_AIR_DETAIL_UUID,
    LUCID_AIR_DETAIL_VIN,
    LUCID_GRAVITY_DETAIL_REF,
    LUCID_GRAVITY_DETAIL_VIN,
    LUCID_UNLISTED_REF,
    LUCID_UNLISTED_VIN,
    register_lucid_routes,
)

_FIXED_NOW = datetime(2026, 12, 29, 15, 0, tzinfo=UTC)
_GEO_90210 = Geo(lat=34.10052, lon=-118.41463, precision="ZIP")


def _query(
    model_slug: str = "air",
    zip_code: str = "90210",
    radius: int = 25,
    geo: Geo | None = _GEO_90210,
) -> AdapterQuery:
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("lucid")
    assert make is not None
    model = make.model(model_slug)
    assert model is not None
    return AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip=zip_code,
        radius_mi=radius,
        geo=geo,
    )


def _adapter() -> LucidAdapter:
    return LucidAdapter(clock=FixedClock(_FIXED_NOW))


def test_protocol_capabilities_and_policy() -> None:
    adapter = _adapter()
    assert adapter.id == "lucid"
    assert adapter.version == "1"
    assert adapter.capabilities.needs_geo is True
    assert adapter.capabilities.has_detail is True
    assert adapter.capabilities.has_window_sticker is False
    assert adapter.capabilities.max_radius == 250
    assert adapter.capabilities.result_window_cap == MAX_LUCID_RESULTS
    assert adapter.capabilities.accepts_year_list is True
    assert adapter.capabilities.provides_advertised_price is True
    assert adapter.capabilities.provides_in_transit is True
    assert adapter.capabilities.provides_dealer_coordinates is False
    assert adapter.capabilities.distance_ordered is False
    assert adapter.capabilities.supports_vin_only_detail is False
    assert adapter.capabilities.listing_id_format == "vin"
    assert adapter.capabilities.radius_independent is True
    assert adapter.capabilities.image_hosts == (LUCID_IMAGE_HOST,)
    assert adapter.policy.max_cache_ttl == 900
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.max_requests_per_search == 1
    assert adapter.policy.max_retries == 1
    assert adapter.policy.geo_registry_allowed is True
    assert adapter.policy.totals_allowed is True
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.link_policy == "unchanged"
    assert adapter.policy.scope_label == "Direct delivery to your ZIP"
    assert adapter.policy.extra_headers == ()


def test_build_requests_air_and_gravity_and_requires_geo() -> None:
    adapter = _adapter()

    air_reqs = adapter.build_requests(_query("air"))
    assert len(air_reqs) == 1
    air_req = air_reqs[0]
    assert air_req.method == "GET"
    assert air_req.url == LUCID_AIR_SEARCH_URL
    assert air_req.headers == {"Accept": "application/json"}
    assert air_req.params is not None
    assert air_req.params["sortType"] == "price"
    assert air_req.params["sortOrder"] == "asc"
    assert air_req.params["type"] == "new"
    assert air_req.params["modelVariant"] == "PURE,AT,GT,TRIMO"
    assert air_req.params["modelYear"] == "2025,2026,2027"
    assert air_req.params["distance"] == "250"
    assert air_req.params["zipCountry"] == "USA"
    assert air_req.params["requestedVehiclesNum"] == "200"

    grav_reqs = adapter.build_requests(_query("gravity"))
    assert len(grav_reqs) == 1
    grav_req = grav_reqs[0]
    assert grav_req.method == "GET"
    assert grav_req.url == LUCID_GRAVITY_SEARCH_URL
    assert grav_req.headers == {"Accept": "application/json"}
    assert grav_req.params is not None
    assert "modelVariant" not in grav_req.params
    assert grav_req.params["modelYear"] == "2026,2027"
    assert grav_req.params["sortType"] == "price"

    with pytest.raises(ValueError, match="lat/lon"):
        adapter.build_requests(_query("air", geo=None))


def test_parse_air_and_gravity_cassettes_pricing_availability_and_locations() -> None:
    adapter = _adapter()
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("lucid")
    assert make is not None

    air_resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("lucid", "air_90210.json"),
    )
    air_q = _query("air")
    assert adapter.next_requests(air_resp, air_q, max_pages=1) == []
    air_parsed = adapter.parse([air_resp], air_q)
    assert len(air_parsed.vehicles) == 12
    assert air_parsed.window_capped is False
    assert air_parsed.total_reported == 12
    assert air_parsed.drift == ()

    # First Air vehicle: Torrance public Delivery Center, AVAILABLE NOW, undiscounted (afterDiscount == msrp).
    v0 = air_parsed.vehicles[0]
    assert v0.vin == LUCID_AIR_DETAIL_VIN
    assert v0.model_year == 2027
    assert v0.trim == "Pure"
    assert v0.drivetrain == "RWD"
    assert v0.drivetrain_label == "Single Motor RWD"
    assert v0.msrp == 77900.0
    assert v0.advertised_price is None
    assert v0.availability_status == "IN_STOCK"
    assert v0.availability_label == "Available now"
    assert v0.availability_date is None
    assert v0.seller_type == "MANUFACTURER_DIRECT"
    assert v0.dealer is not None
    assert v0.dealer.kind == "DELIVERY_CENTER"
    assert v0.dealer.name == "Lucid Torrance"
    assert v0.dealer.website_url == LUCID_LOCATIONS_URL
    assert v0.distance_miles == 19.6
    assert v0.detail_ref == LUCID_AIR_DETAIL_REF
    assert decode_detail_ref(v0.detail_ref, make=make) == {
        "model_slug": "air",
        "model_year": 2027,
        "dealer_code": f"{LUCID_AIR_DETAIL_UUID}.{LUCID_AIR_DETAIL_SHORT_CODE}",
    }
    assert v0.links.online_sales == (
        f"https://lucidmotors.com/inventory-vehicle?UUID={LUCID_AIR_DETAIL_UUID}"
        f"&shortCode={LUCID_AIR_DETAIL_SHORT_CODE}&id={LUCID_AIR_DETAIL_BATCH}"
    )
    assert v0.media.primary is not None
    assert v0.media.primary.url.startswith(f"{LUCID_IMAGE_HOST}/1280x960/")
    assert "/CAM_EXT_08/alpha/" in v0.media.primary.url
    assert v0.media.primary.profile_url is not None
    assert "/CAM_EXT_07/studio/" in v0.media.primary.profile_url

    # Discounted + AVAILABLE IN 2 WEEKS + Storage Yard -> HUB with yard name & street stripped.
    v_anza = next(v for v in air_parsed.vehicles if v.vin == "50EA1PGAXTA041738")
    assert v_anza.msrp == 74900.0
    assert v_anza.advertised_price == 64900.0
    assert v_anza.availability_status == "IN_TRANSIT"
    assert v_anza.availability_label == "Available in 2 weeks"
    assert v_anza.availability_date == date(2027, 1, 12)
    assert v_anza.distance_miles == 326.7
    assert v_anza.dealer is not None
    assert v_anza.dealer.kind == "HUB"
    assert v_anza.dealer.name == "Lucid Delivery Hub"
    assert v_anza.dealer.raw_code == "hub-ca-burlingame"
    assert v_anza.dealer.address is None
    assert v_anza.dealer.phone is None
    assert v_anza.dealer.website_url is None
    assert v_anza.dealer.city == "Burlingame"
    assert v_anza.dealer.state == "CA"
    assert v_anza.dealer.zip == "94010"

    # Gravity cassette: includes STUDIO, DELIVERY_CENTER, HUB, and null address -> dealer=None.
    grav_resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=read_cassette("lucid", "gravity_90210.json"),
    )
    grav_parsed = adapter.parse([grav_resp], _query("gravity"))
    assert len(grav_parsed.vehicles) == 12
    assert grav_parsed.drift == ()

    v_studio = next(v for v in grav_parsed.vehicles if v.vin == "7UUG1TJK6VA029680")
    assert v_studio.dealer is not None
    assert v_studio.dealer.kind == "STUDIO"
    assert v_studio.dealer.name == "Lucid Village at Corte Madera"

    v_null_addr = next(v for v in grav_parsed.vehicles if v.vin == "7UUG1GHJ6TA009043")
    assert v_null_addr.dealer is None
    assert v_null_addr.distance_miles is None

    v_gts = next(v for v in grav_parsed.vehicles if v.vin == "7UUG1GKJ6VA047688")
    assert v_gts.trim == "GT-S"
    assert v_gts.media.primary is not None
    assert "/gravity/2026/grand_touring_s/" in v_gts.media.primary.url


def test_location_classification_fail_closed_and_drift() -> None:
    adapter = _adapter()
    base_row = json.loads(read_cassette("lucid", "air_90210.json"))["data"][0]

    def _parse_with_addr(addr: dict[str, Any] | None) -> tuple[Any, tuple[Any, ...]]:
        row = dict(base_row)
        row["address"] = addr
        resp = UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=json.dumps({"data": [row]}).encode(),
        )
        parsed = adapter.parse([resp], _query("air"))
        return parsed.vehicles[0], parsed.drift

    # 1. Hub-only Phoenix PDI Center -> HUB, no drift, yard name & street stripped.
    v_pdi, drift_pdi = _parse_with_addr(
        {
            "locationReferenceId": "a0gHp00001XgEjFIAV",
            "locationName": "Phoenix PDI Center",
            "locationType": "Hub",
            "addressLine1": "4141 East Broadway Road",
            "city": "Phoenix",
            "state": "AZ",
            "zipcode": "85040",
            "distanceinMeters": 16093.44,
        }
    )
    assert v_pdi.dealer.kind == "HUB"
    assert v_pdi.dealer.name == "Lucid Delivery Hub"
    assert v_pdi.dealer.address is None
    assert v_pdi.distance_miles == 10.0
    assert drift_pdi == ()

    # 2. Satellite yard -> HUB, no drift.
    v_sat, drift_sat = _parse_with_addr(
        {
            "locationReferenceId": "a0gHp00001T4nkGIAR",
            "locationName": "NA-US-CA-Hayward Satellite",
            "locationType": "Satellite",
            "addressLine1": "24101 Whitesell St",
            "city": "Hayward",
            "state": "CA",
            "zipcode": "94545",
        }
    )
    assert v_sat.dealer.kind == "HUB"
    assert v_sat.dealer.name == "Lucid Delivery Hub"
    assert drift_sat == ()

    # 3. Unrecognized locationType -> fail closed to HUB + UNKNOWN_LOCATION_TYPE drift.
    v_unk, drift_unk = _parse_with_addr(
        {
            "locationReferenceId": "a0gTEST0000000001",
            "locationName": "Mystery Lot",
            "locationType": "Studio;Distribution Depot",
            "addressLine1": "999 Secret Way",
            "city": "Fremont",
            "state": "CA",
            "zipcode": "94538",
        }
    )
    assert v_unk.dealer.kind == "HUB"
    assert v_unk.dealer.name == "Lucid Delivery Hub"
    assert v_unk.dealer.address is None
    assert len(drift_unk) == 1
    assert drift_unk[0].kind == "UNKNOWN_LOCATION_TYPE"
    assert drift_unk[0].value == "Studio;Distribution Depot"

    # 4. Name starting with "Lucid" avoids double "Lucid Lucid".
    v_hq, drift_hq = _parse_with_addr(
        {
            "locationReferenceId": "a0g1Q00000mjYZOQA2",
            "locationName": "Lucid Headquarters",
            "locationType": "Studio;Hub",
            "addressLine1": "7373 Gateway Blvd",
            "city": "Newark",
            "state": "CA",
            "zipcode": "94560",
        }
    )
    assert v_hq.dealer.kind == "STUDIO"
    assert v_hq.dealer.name == "Lucid Headquarters"
    assert drift_hq == ()

    # 5. Service;Hub -> SERVICE_CENTER.
    v_svc, drift_svc = _parse_with_addr(
        {
            "locationReferenceId": "a0g1Q000019tgBUQAY",
            "locationName": "Beverly Hills",
            "locationType": "Service;Hub",
            "addressLine1": "9022 Wilshire Blvd",
            "city": "Beverly Hills",
            "state": "CA",
            "zipcode": "90211",
        }
    )
    assert v_svc.dealer.kind == "SERVICE_CENTER"
    assert v_svc.dealer.name == "Lucid Beverly Hills"
    assert drift_svc == ()


def test_renderchain_and_option_helpers() -> None:
    assert normalize_appearance_code("PURE", "EXT03M") == "EXT01"
    assert normalize_appearance_code("AT", "EXT03G") == "EXT02"
    assert normalize_appearance_code("AT", "EXT07M") == "EXT05"
    assert normalize_appearance_code("GT", "EXT07G") == "EXT07"
    assert normalize_appearance_code("AT", "EXT12") == "EXT12"

    # Sapphire uses L929 accent and sapphire trim_dir.
    sapphire_url = build_renderchain_url(
        {
            "model": {"sapCode": "AIR"},
            "modelVariant": {"sapCode": "TRIMO", "technicalName": "Sapphire"},
            "modelYear": "2026",
            "edition": {"sapCode": "STD"},
            "color": {"sapCode": "L801"},
            "roof": {"sapCode": "RF00"},
            "appearance": {"sapCode": "EXT07M"},
            "wheels": {"sapCode": "WH99"},
            "interior": {"sapCode": "INT02"},
            "driverAssistance": {"sapCode": "AD02"},
            "region": {"sapCode": "RENA"},
        },
        cam="CAM_EXT_08",
        env="alpha",
        width=960,
        height=720,
    )
    assert sapphire_url == (
        f"{LUCID_IMAGE_HOST}/960x720/filters:format(.webp)/filters:sharpen(1,0,false)/"
        "filters:quality(90)/renderchain/air/2025/sapphire/CAM_EXT_08/alpha/3840-2880/"
        "AIR-TRIMO-STD-L801-L929-RF00-EXT07-WH99-INT02-AD02-RENA.png"
    )

    # Path traversal token is rejected.
    assert (
        build_renderchain_url(
            {
                "model": {"sapCode": "AIR"},
                "modelVariant": {"sapCode": "PURE", "technicalName": "Pure"},
                "color": {"sapCode": "../etc"},
                "wheels": {"sapCode": "WH00"},
                "interior": {"sapCode": "INT18"},
            }
        )
        is None
    )

    assert resolve_exterior_paint("L701", "Aurora Green Metallic") == (
        "Aurora Green Metallic",
        "Green",
        "#2e463a",
    )
    assert resolve_interior_theme("INT25", "Ojai Leather") == ("Ojai Leather", "#8b7e72")
    assert resolve_interior_theme("INT99", "Yosemite Custom") == ("Yosemite Custom", "#dfd8cb")
    assert resolve_drivetrain("DV2W", "SM-RWD") == ("RWD", "Single Motor RWD")
    assert resolve_drivetrain("DV4W", "DM-AWD") == ("AWD", "Dual Motor AWD")
    assert resolve_drivetrain(None, None, variant_code="TRIMO") == ("AWD", "Tri-Motor AWD")


async def test_detail_http_201_success_not_found_expired_and_errors() -> None:
    adapter = _adapter()
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("lucid")
    assert make is not None
    air_model = make.model("air")
    grav_model = make.model("gravity")
    assert air_model is not None and grav_model is not None

    # No ref or missing keys -> build_detail_request returns None (supports_vin_only_detail=False).
    assert adapter.build_detail_request(LUCID_AIR_DETAIL_VIN, None, model=air_model) is None
    assert (
        adapter.build_detail_request(
            LUCID_AIR_DETAIL_VIN, {"model_slug": "air", "model_year": 2027}, model=air_model
        )
        is None
    )

    # Accepts both decoded dealer_code ref and explicit uuid/short_code/batch_number dict.
    decoded_air = decode_detail_ref(LUCID_AIR_DETAIL_REF, make=make)
    req_from_ref = adapter.build_detail_request(LUCID_AIR_DETAIL_VIN, decoded_air, model=air_model)
    assert req_from_ref is not None
    assert req_from_ref.method == "POST"
    assert req_from_ref.url == LUCID_DETAIL_URL
    assert req_from_ref.json_body is not None
    assert req_from_ref.json_body["uuid"] == LUCID_AIR_DETAIL_UUID
    assert req_from_ref.json_body["shortCode"] == LUCID_AIR_DETAIL_SHORT_CODE

    req_explicit = adapter.build_detail_request(
        LUCID_AIR_DETAIL_VIN,
        {
            "uuid": LUCID_AIR_DETAIL_UUID,
            "short_code": LUCID_AIR_DETAIL_SHORT_CODE,
            "batch_number": LUCID_AIR_DETAIL_BATCH,
        },
        model=air_model,
    )
    assert req_explicit is not None and req_explicit.json_body is not None
    assert req_explicit.json_body["batchNumber"] == LUCID_AIR_DETAIL_BATCH

    # Live-recorded Air & Gravity HTTP 201 details via CassetteTransport.
    transport = CassetteTransport()
    register_lucid_routes(transport)

    air_detail = await adapter.detail(
        LUCID_AIR_DETAIL_VIN,
        decoded_air,
        transport=transport,
        clock=FixedClock(_FIXED_NOW),
        model=air_model,
    )
    assert air_detail is not None
    assert air_detail.not_listed is False
    assert air_detail.vin == LUCID_AIR_DETAIL_VIN
    assert air_detail.model_slug == "air"
    assert air_detail.vehicle is not None
    assert len(air_detail.items) >= 8
    assert any(it.section == "Pricing" and it.label == "Destination Fee" for it in air_detail.items)
    assert air_detail.media is not None and air_detail.media.angles is not None
    assert len(air_detail.media.angles) >= 5
    assert all(u.startswith(LUCID_IMAGE_HOST) for u in air_detail.media.angles)

    decoded_grav = decode_detail_ref(LUCID_GRAVITY_DETAIL_REF, make=make)
    grav_detail = await adapter.detail(
        LUCID_GRAVITY_DETAIL_VIN,
        decoded_grav,
        transport=transport,
        clock=FixedClock(_FIXED_NOW),
        model=grav_model,
    )
    assert grav_detail is not None
    assert grav_detail.not_listed is False
    assert grav_detail.vin == LUCID_GRAVITY_DETAIL_VIN
    assert grav_detail.model_slug == "gravity"
    assert any(it.section == "Pricing" and it.label == "Direct price" for it in grav_detail.items)
    assert grav_detail.media is not None and grav_detail.media.angles is not None
    assert len(grav_detail.media.angles) >= 5

    # HTTP 201 VEHICLE_NOT_FOUND -> not_listed=True.
    decoded_nf = decode_detail_ref(LUCID_UNLISTED_REF, make=make)
    nf_detail = await adapter.detail(
        LUCID_UNLISTED_VIN,
        decoded_nf,
        transport=transport,
        clock=FixedClock(_FIXED_NOW),
        model=air_model,
    )
    assert nf_detail is not None
    assert nf_detail.not_listed is True

    # isExpiredShortCode=True -> not_listed=True.
    expired_body = json.loads(read_cassette("lucid", "air_detail.json"))
    expired_body["isExpiredShortCode"] = True
    expired = adapter.parse_detail(
        LUCID_AIR_DETAIL_VIN,
        UpstreamResponse(
            status_code=201,
            headers={"content-type": "application/json"},
            body=json.dumps(expired_body).encode(),
        ),
        ref=decoded_air,
        model=air_model,
    )
    assert expired.not_listed is True

    # VIN mismatch -> not_listed=True.
    mismatch = adapter.parse_detail(
        LUCID_UNLISTED_VIN,
        UpstreamResponse(
            status_code=201,
            headers={"content-type": "application/json"},
            body=read_cassette("lucid", "air_detail.json"),
        ),
        ref=decoded_air,
        model=air_model,
    )
    assert mismatch.not_listed is True

    # HTTP 403 HTML challenge raises UpstreamStatusError; HTTP 200 HTML raises UpstreamPayloadError.
    with pytest.raises(UpstreamStatusError):
        adapter.parse(
            [
                UpstreamResponse(
                    status_code=403,
                    headers={"content-type": "text/html"},
                    body=CHALLENGE_403_HTML,
                )
            ],
            _query("air"),
        )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse(
            [
                UpstreamResponse(
                    status_code=200,
                    headers={"content-type": "text/html"},
                    body=b"<!doctype html><html><body>blocked</body></html>",
                )
            ],
            _query("air"),
        )
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(
            LUCID_AIR_DETAIL_VIN,
            UpstreamResponse(
                status_code=503,
                headers={"content-type": "application/json"},
                body=read_cassette("lucid", "upstream_error.json"),
            ),
            ref=decoded_air,
            model=air_model,
        )
    # HTTP 201 with embedded 5xx statusCode raises UpstreamStatusError (not 404).
    with pytest.raises(UpstreamStatusError):
        adapter.parse_detail(
            LUCID_AIR_DETAIL_VIN,
            UpstreamResponse(
                status_code=201,
                headers={"content-type": "application/json"},
                body=b'{"statusCode": 500, "message": "Internal error"}',
            ),
            ref=decoded_air,
            model=air_model,
        )
    # HTTP 201 missing vehicleDetailsData without 404/expired signal raises UpstreamPayloadError.
    with pytest.raises(UpstreamPayloadError):
        adapter.parse_detail(
            LUCID_AIR_DETAIL_VIN,
            UpstreamResponse(
                status_code=201,
                headers={"content-type": "application/json"},
                body=b'{"ok": true}',
            ),
            ref=decoded_air,
            model=air_model,
        )


def test_location_edge_cases_and_lowercase_variant_trim() -> None:
    adapter = _adapter()
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("lucid")
    assert make is not None
    air_model = make.model("air")
    assert air_model is not None

    air_data = json.loads(read_cassette("lucid", "air_90210.json"))
    base_item = air_data["data"][0]

    # Empty locationType -> fail closed to HUB and emit UNKNOWN_LOCATION_TYPE drift.
    empty_loc = json.loads(json.dumps(base_item))
    empty_loc["VIN"] = "50EA1PGA7VA990001"
    empty_loc["address"]["locationType"] = ""
    # Mixed public + storage yard token -> fail closed to HUB with no unknown drift.
    mixed_loc = json.loads(json.dumps(base_item))
    mixed_loc["VIN"] = "50EA1PGA7VA990002"
    mixed_loc["address"]["locationType"] = "Studio;Storage Yards"
    mixed_loc["address"]["locationName"] = "Hidden Studio Yard"

    parsed = adapter.parse(
        [
            UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=json.dumps({"data": [empty_loc, mixed_loc]}).encode(),
            )
        ],
        _query("air"),
    )
    assert len(parsed.vehicles) == 2
    assert parsed.vehicles[0].dealer is not None
    assert parsed.vehicles[0].dealer.kind == "HUB"
    assert parsed.vehicles[0].dealer.address is None
    assert any(d.kind == "UNKNOWN_LOCATION_TYPE" and d.value == "<empty>" for d in parsed.drift)

    assert parsed.vehicles[1].dealer is not None
    assert parsed.vehicles[1].dealer.kind == "HUB"
    assert parsed.vehicles[1].dealer.name == "Lucid Delivery Hub"
    assert parsed.vehicles[1].dealer.address is None

    # Lowercase/slug variant.name in checkoutData.vehicleInfo normalizes to display trim.
    detail_payload = json.loads(read_cassette("lucid", "air_detail.json"))
    for info in detail_payload["checkoutData"]["vehicleInfo"]:
        if info.get("label") == "variant":
            info["name"] = "grand_touring"
    detail_payload["vehicleDetailsData"]["modelVariant"]["technicalName"] = "Grand Touring"
    decoded_air = decode_detail_ref(LUCID_AIR_DETAIL_REF, make=make)
    detail = adapter.parse_detail(
        LUCID_AIR_DETAIL_VIN,
        UpstreamResponse(
            status_code=201,
            headers={"content-type": "application/json"},
            body=json.dumps(detail_payload).encode(),
        ),
        ref=decoded_air,
        model=air_model,
    )
    trim_items = [it for it in detail.items if it.label == "Trim"]
    assert len(trim_items) == 1
    assert trim_items[0].value == "Grand Touring"
