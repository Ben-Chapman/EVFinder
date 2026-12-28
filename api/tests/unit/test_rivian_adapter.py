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

"""Unit tests for RivianAdapter, rivian_options, and listing-ID core helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from evfinder.adapters.base import AdapterQuery, BackgroundRefreshable
from evfinder.adapters.rivian import (
    MAX_RIVIAN_RESULTS,
    RIVIAN_DETAIL_HUB_ZIPS,
    RIVIAN_IMAGE_HOST,
    RIVIAN_RULESET_URL,
    RIVIAN_SEARCH_URL,
    RivianAdapter,
)
from evfinder.adapters.rivian_options import build_compositor_url, parse_ruleset_labels
from evfinder.catalog.loader import load_catalog
from evfinder.clock import FixedClock
from evfinder.core.cache import VinIndex, VinIndexEntry
from evfinder.core.errors import ApiError
from evfinder.core.validation import normalize_listing_id, validate_listing_id
from evfinder.schemas.models import (
    Availability,
    Links,
    Media,
    Pricing,
    Seller,
    VehicleCore,
    VinDetailResponse,
)
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.conftest import CATALOG_DIR
from tests.support.cassettes import CHALLENGE_403_HTML, CassetteTransport, read_cassette
from tests.support.rivian_cassettes import RIVIAN_DETAIL_ID, RIVIAN_UNLISTED_ID


def _query(model_slug: str = "r1s", zip_code: str = "90210", radius: int = 25) -> AdapterQuery:
    catalog = load_catalog(CATALOG_DIR)
    make = catalog.make("rivian")
    assert make is not None
    model = make.model(model_slug)
    assert model is not None
    return AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip=zip_code,
        radius_mi=radius,
        geo=None,
    )


def test_protocol_capabilities_and_policy() -> None:
    adapter = RivianAdapter()
    assert isinstance(adapter, BackgroundRefreshable)
    assert adapter.id == "rivian"
    assert adapter.capabilities.listing_id_format == "hex32"
    assert adapter.capabilities.radius_independent is True
    assert adapter.capabilities.accepted_non_200_statuses == (400,)
    assert adapter.capabilities.result_window_cap == MAX_RIVIAN_RESULTS
    assert adapter.capabilities.distance_ordered is False
    assert adapter.capabilities.supports_vin_only_detail is True
    assert adapter.capabilities.image_hosts == (RIVIAN_IMAGE_HOST,)
    assert adapter.policy.max_requests_per_search == 1
    assert adapter.policy.max_cache_ttl == 900
    assert adapter.policy.history_allowed is False
    assert adapter.policy.panel_allowed is False
    assert adapter.policy.totals_allowed is True
    assert adapter.policy.image_policy == "hotlink_only"
    assert adapter.policy.scope_label == "Direct delivery to your ZIP"


def test_build_requests_and_parse_r1s_and_r1t_cassettes() -> None:
    adapter = RivianAdapter()
    for slug, sku, filename in (
        ("r1s", "R1S", "r1s_90210.json"),
        ("r1t", "R1T", "r1t_90210.json"),
    ):
        q = _query(slug)
        reqs = adapter.build_requests(q)
        assert len(reqs) == 1
        assert reqs[0].method == "POST"
        assert reqs[0].url == RIVIAN_SEARCH_URL
        assert reqs[0].json_body is not None
        assert reqs[0].json_body["input"]["models"] == [sku]
        assert reqs[0].json_body["input"]["postalCode"] == "90210"

        resp = UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=read_cassette("rivian", filename),
        )
        assert adapter.next_requests(resp, q, max_pages=1) == []
        parsed = adapter.parse([resp], q)
        assert len(parsed.vehicles) == 30
        assert parsed.window_capped is True
        assert parsed.total_reported is None

        first = parsed.vehicles[0]
        assert first.vin is None
        assert first.listing_id is not None and len(first.listing_id) == 32
        assert first.seller_type == "MANUFACTURER_DIRECT"
        assert first.dealer is None
        assert first.distance_miles is None
        assert first.exterior_color is not None
        assert first.exterior_swatch_hex is not None
        assert first.interior_color is not None
        assert first.interior_swatch_hex is not None
        assert first.media.primary is not None
        assert first.media.primary.url.startswith(f"{RIVIAN_IMAGE_HOST}/")
        assert first.links.online_sales == (
            f"https://rivian.com/configurations/inventory/new/{first.listing_id}/build"
        )


def test_pricing_discount_and_delivery_timing_mapping() -> None:
    adapter = RivianAdapter()
    q = _query("r1s")
    payload = {
        "shopSearch": {
            "postalCode": "90210",
            "cursor": None,
            "results": [
                {
                    "region": "US",
                    "configId": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "model": "R1S",
                    "modelYear": 2026,
                    "shopType": "NEW_VEHICLE_CONFIG",
                    "listingPrice": 127490,
                    "finalPrice": 119490,
                    "vehicleDiscountAmount": 8000,
                    "deliveryTiming": {
                        "lowerBoundary": 1,
                        "upperBoundary": 2,
                        "unit": "WEEKS",
                        "isInventory": True,
                    },
                    "marketingOptions": [
                        {"groupId": "V_GEN", "optionId": "GEN-2"},
                        {"groupId": "BLD", "optionId": "BLD-QR1S"},
                        {"groupId": "MOT", "optionId": "MOT-401"},
                        {"groupId": "BAT", "optionId": "BAT-A01"},
                        {"groupId": "EXP", "optionId": "EXP-SBL"},
                        {"groupId": "INT", "optionId": "INT-OCDW"},
                        {"groupId": "WHL", "optionId": "WHL-2SP"},
                    ],
                },
                {
                    "region": "US",
                    "configId": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                    "model": "R1S",
                    "modelYear": 2027,
                    "shopType": "NEW_VEHICLE_CONFIG",
                    "listingPrice": 92990,
                    "finalPrice": 92990,
                    "deliveryTiming": {
                        "lowerBoundary": 3,
                        "upperBoundary": 4,
                        "unit": "WEEKS",
                        "isInventory": False,
                    },
                    "marketingOptions": [
                        {"groupId": "V_GEN", "optionId": "GEN-2"},
                        {"groupId": "BLD", "optionId": "BLD-DR1S"},
                        {"groupId": "MOT", "optionId": "MOT-201"},
                        {"groupId": "BAT", "optionId": "BAT-B01"},
                        {"groupId": "EXP", "optionId": "EXP-LST"},
                        {"groupId": "INT", "optionId": "INT-BMP"},
                    ],
                },
            ],
        }
    }
    resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )
    parsed = adapter.parse([resp], q)
    assert parsed.window_capped is False
    assert parsed.total_reported == 2
    assert len(parsed.vehicles) == 2

    v1, v2 = parsed.vehicles
    assert v1.msrp == 127490.0
    assert v1.advertised_price == 119490.0
    assert v1.availability_status == "IN_STOCK"
    assert v1.availability_label == "Ready in 1\u20132 weeks"
    assert v1.trim == "Quad Max"
    assert v1.exterior_color == "Storm Blue"
    assert v1.interior_color == "Ocean Coast Signature"

    assert v2.msrp == 92990.0
    assert v2.advertised_price is None
    assert v2.availability_status == "IN_TRANSIT"
    assert v2.availability_label == "Est. delivery 3\u20134 weeks"
    assert v2.trim == "Dual Large"
    assert v2.exterior_color == "Limestone"
    assert v2.exterior_swatch_hex == "#9da8a6"


def test_no_dc_http_400_returns_empty_while_other_400_and_html_raise() -> None:
    adapter = RivianAdapter()
    q = _query("r1s", zip_code="99701")

    no_dc = UpstreamResponse(
        status_code=400,
        headers={"content-type": "application/json"},
        body=read_cassette("rivian", "r1s_99701_no_dc.json"),
    )
    assert adapter.next_requests(no_dc, q, max_pages=1) == []
    parsed = adapter.parse([no_dc], q)
    assert parsed.vehicles == ()
    assert parsed.total_reported == 0
    assert parsed.window_capped is False

    bad_400 = UpstreamResponse(
        status_code=400,
        headers={"content-type": "application/json"},
        body=b'{"error":"Invalid request","code":"INVALID_REQUEST"}',
    )
    with pytest.raises(UpstreamStatusError):
        adapter.next_requests(bad_400, q, max_pages=1)
    with pytest.raises(UpstreamStatusError):
        adapter.parse([bad_400], q)

    challenge = UpstreamResponse(
        status_code=403,
        headers={"content-type": "text/html"},
        body=CHALLENGE_403_HTML,
    )
    with pytest.raises(UpstreamStatusError):
        adapter.parse([challenge], q)

    html_200 = UpstreamResponse(
        status_code=200,
        headers={"content-type": "text/html"},
        body=b"<html><body>Blocked</body></html>",
    )
    with pytest.raises(UpstreamPayloadError):
        adapter.parse([html_200], q)


async def test_detail_two_hub_fallback_and_unknown_option_drift() -> None:
    adapter = RivianAdapter()
    transport = CassetteTransport()
    seen_zips: list[str] = []

    def _detail_handler(req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        z = str(body.get("postalCode") or "")
        seen_zips.append(z)
        if z == RIVIAN_DETAIL_HUB_ZIPS[0]:
            return UpstreamResponse(
                status_code=400,
                headers={"content-type": "application/json"},
                body=read_cassette("rivian", "r1s_detail_not_found.json"),
            )
        detail_doc = json.loads(read_cassette("rivian", "r1s_detail.json"))
        detail_doc["shopVehicle"]["marketingOptions"].append(
            {"groupId": "ACC", "optionId": "ACC-UNKNOWN-XYZ"}
        )
        return UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=json.dumps(detail_doc).encode("utf-8"),
        )

    transport.register_handler("rivian.com", _detail_handler, make="rivian")
    clock = FixedClock(datetime(2026, 12, 27, 15, 0, tzinfo=UTC))
    parsed = await adapter.detail(
        RIVIAN_DETAIL_ID,
        {"model_slug": "r1s", "model_year": 2026},
        transport=transport,
        clock=clock,
    )
    assert parsed is not None
    assert seen_zips == list(RIVIAN_DETAIL_HUB_ZIPS)
    assert not parsed.not_listed
    assert parsed.vin is None
    assert parsed.listing_id == RIVIAN_DETAIL_ID
    assert parsed.vehicle is not None
    assert parsed.media is not None and parsed.media.angles is not None
    assert len(parsed.media.angles) == 5
    assert any(
        obs.kind == "UNKNOWN_OPTION_CODE" and obs.value == "ACC-UNKNOWN-XYZ" for obs in parsed.drift
    )
    # Hub-state-relative lease eligibility is omitted from ZIP-independent detail cache.
    assert not any(it.label == "Lease eligible" for it in parsed.items)

    # Mismatched configId in upstream payload is rejected as not_listed.
    mismatched_doc = json.loads(read_cassette("rivian", "r1s_detail.json"))
    mismatched_doc["shopVehicle"]["configId"] = "cccccccccccccccccccccccccccccccc"
    mismatched_resp = UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=json.dumps(mismatched_doc).encode("utf-8"),
    )
    assert adapter.parse_detail(RIVIAN_DETAIL_ID, mismatched_resp).not_listed is True

    # Both hubs returning VEHICLE_NOT_FOUND through detail() tries both hubs and yields not_listed.
    miss_transport = CassetteTransport()
    miss_zips: list[str] = []

    def _miss_handler(req: UpstreamRequest) -> UpstreamResponse:
        miss_zips.append(str((req.json_body or {}).get("postalCode") or ""))
        return UpstreamResponse(
            status_code=400,
            headers={"content-type": "application/json"},
            body=read_cassette("rivian", "r1s_detail_not_found.json"),
        )

    miss_transport.register_handler("rivian.com", _miss_handler, make="rivian")
    nf_parsed = await adapter.detail(
        RIVIAN_UNLISTED_ID, None, transport=miss_transport, clock=clock
    )
    assert nf_parsed is not None and nf_parsed.not_listed is True
    assert miss_zips == list(RIVIAN_DETAIL_HUB_ZIPS)


async def test_refresh_background_overlays_live_ruleset_and_surfaces_failures() -> None:
    adapter = RivianAdapter()
    transport = CassetteTransport()

    def _ruleset_handler(req: UpstreamRequest) -> UpstreamResponse:
        assert req.url == RIVIAN_RULESET_URL
        sku = (req.json_body or {}).get("sku")
        if sku == "R1S":
            doc: dict[str, Any] = json.loads(read_cassette("rivian", "ruleset_r1s.json"))
            doc["vehicleProduct"]["ruleset"]["options"]["ACC-NEW01"] = {
                "fullName": {"en-US": "Rivian Camp Speaker"}
            }
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=json.dumps(doc).encode("utf-8"),
            )
        return UpstreamResponse(status_code=503, headers={}, body=b"error")

    transport.register_handler("rivian.com", _ruleset_handler, make="rivian")
    with pytest.raises(UpstreamStatusError):
        await adapter.refresh_background(transport=transport)
    drift: list[Any] = []
    # R1S live labels still loaded and static fallback stays intact despite R1T failure.
    assert adapter._option_label("ACC-NEW01", drift) == "Rivian Camp Speaker"
    assert adapter._option_label("EXP-LSV", drift) == "LA Silver paint"
    assert drift == []


def test_compositor_and_ruleset_helpers() -> None:
    url = build_compositor_url(
        sku="R1S",
        option_ids=["GEN-2", "EXP-SBL", "WHL-2SP", "INT-OCDW", "EXP-BAD/INJECT?x=1"],
        angle="front",
    )
    assert url is not None
    assert url.startswith(f"{RIVIAN_IMAGE_HOST}/")
    assert "compositor/r1s/front/" in url
    assert "int-ocdw" not in url  # interior token excluded from exterior angle
    assert "inject" not in url  # unsafe path/query characters filtered out

    interior_url = build_compositor_url(
        sku="R1S",
        option_ids=["GEN-2", "EXP-SBL", "WHL-2SP", "INT-OCDW"],
        angle="driver",
    )
    assert interior_url is not None
    assert "int-ocdw" in interior_url
    assert "whl-2sp" not in interior_url

    parsed_labels = parse_ruleset_labels(json.loads(read_cassette("rivian", "ruleset_r1s.json")))
    assert parsed_labels["EXP-SBL"] == "Storm Blue paint"
    assert parse_ruleset_labels({}) == {}


def test_listing_id_validation_vin_index_case_and_l2_backfill() -> None:
    assert normalize_listing_id("945DA45599A047CBD4A0C7144FA2B497", fmt="hex32") == (
        "945da45599a047cbd4a0c7144fa2b497"
    )
    assert normalize_listing_id("7yakr4da8vy083865", fmt="hex32") == "7YAKR4DA8VY083865"
    assert normalize_listing_id("945da45599a047cbd4a0c7144fa2b497", fmt="vin") is None
    with pytest.raises(ApiError) as exc:
        validate_listing_id("945da45599a047cbd4a0c7144fa2b497", fmt="vin")
    assert exc.value.status_code == 422
    with pytest.raises(ApiError) as exc2:
        validate_listing_id("SHORT", fmt="hex32")
    assert exc2.value.status_code == 422

    # L2 cache backward-compat: old VehicleCore/VinDetailResponse without "id" backfills from "vin".
    legacy_core_payload = {
        "vin": "7YAKR4DA8VY083865",
        "make": "Hyundai",
        "makeSlug": "hyundai",
        "model": "IONIQ 5",
        "modelSlug": "ioniq-5",
        "modelVariant": None,
        "modelYear": 2027,
        "trim": "SEL",
        "exteriorColor": "Atlas White",
        "exteriorColorFamily": "WHITE",
        "exteriorSwatchHex": "#ffffff",
        "interiorColor": "Black",
        "interiorSwatchHex": "#111111",
        "drivetrain": "AWD",
        "drivetrainLabel": "AWD",
        "msrp": 50000.0,
        "pricing": {"advertised": None},
        "availability": {"status": "IN_STOCK", "label": "On lot", "date": None},
        "seller": {"type": "DEALER"},
        "dealerCode": None,
        "upstreamDaysOnLot": None,
        "media": {"hotlinkOnly": True},
        "links": {},
        "attribution": None,
    }
    core = VehicleCore.model_validate(legacy_core_payload)
    assert core.id == "7YAKR4DA8VY083865"
    assert core.vin == "7YAKR4DA8VY083865"

    legacy_detail = VinDetailResponse.model_validate(
        {
            "vin": "7YAKR4DA8VY083865",
            "listing": {
                **legacy_core_payload,
                "dealer": None,
                "retrievedAt": "2026-12-27T15:00:00Z",
            },
            "items": [],
            "links": {},
        }
    )
    assert legacy_detail.id == "7YAKR4DA8VY083865"

    # VinIndex preserves lowercase hex32 keys while keeping 17-char VIN lookups case-insensitive.
    clock = FixedClock(datetime(2026, 12, 27, 15, 0, tzinfo=UTC))
    idx = VinIndex(clock=clock)
    entry = VinIndexEntry(
        vehicle=VehicleCore(
            id=RIVIAN_DETAIL_ID,
            vin=None,
            make="Rivian",
            make_slug="rivian",
            model="R1S",
            model_slug="r1s",
            model_variant=None,
            model_year=2026,
            trim="Quad Max",
            exterior_color="Storm Blue",
            exterior_color_family="BLUE",
            exterior_swatch_hex="#586b7a",
            interior_color="Ocean Coast Signature",
            interior_swatch_hex="#d6d2c9",
            drivetrain="AWD",
            drivetrain_label="Quad-Motor AWD",
            msrp=127490.0,
            pricing=Pricing(advertised=119490.0),
            availability=Availability(status="IN_STOCK", label="Ready in 1–2 weeks", date=None),
            seller=Seller(type="MANUFACTURER_DIRECT"),
            dealer_code=None,
            upstream_days_on_lot=None,
            media=Media(hotlink_only=True),
            links=Links(),
            attribution=None,
        ),
        dealer=None,
        detail_ref="r1s~2026",
        fetched_at=clock.now(),
        expires_at=clock.now() + timedelta(minutes=15),
    )
    idx.put("rivian", RIVIAN_DETAIL_ID, entry)
    assert idx.get("rivian", RIVIAN_DETAIL_ID) is entry
    assert idx.get("rivian", RIVIAN_DETAIL_ID.upper()) is None
    assert len(idx) == 1
