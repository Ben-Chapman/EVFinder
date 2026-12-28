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

"""Offline cassette routing for Rivian Shop (``rivian.com/configurations/api/v1``)."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response

RIVIAN_HOST = "rivian.com"
RIVIAN_DETAIL_ID = "945da45599a047cbd4a0c7144fa2b497"
RIVIAN_UNLISTED_ID = "00000000000000000000000000000000"
RIVIAN_OUTAGE_ZIP = "99929"
RIVIAN_DETAIL_OUTAGE_ID = "deadbeefdeadbeefdeadbeefdead0503"


@lru_cache(maxsize=2)
def _recorded_items(filename: str) -> tuple[dict[str, Any], ...]:
    doc = json.loads(read_cassette("rivian", filename))
    return tuple(doc.get("shopSearch", {}).get("results") or [])


@lru_cache(maxsize=1)
def _items_by_id() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for fn in ("r1s_90210.json", "r1t_90210.json"):
        for item in _recorded_items(fn):
            cid = str(item.get("configId") or "").lower()
            if cid:
                out[cid] = item
    return out


def _synthesize_detail(config_id: str) -> bytes | None:
    item = _items_by_id().get(config_id.lower())
    if item is None:
        return None
    listing_price = item.get("listingPrice")
    disc = item.get("vehicleDiscountAmount") or 0
    return json.dumps(
        {
            "shopVehicle": {
                "region": item.get("region", "US"),
                "configId": item["configId"],
                "marketingOptions": item.get("marketingOptions", []),
                "model": item.get("model"),
                "modelYear": item.get("modelYear"),
                "ruleset": item.get("ruleset"),
                "shopType": item.get("shopType", "NEW_VEHICLE_CONFIG"),
                "shopRange": "Standard",
                "shopState": "CA",
                "postalCode": "10001",
                "tags": item.get("tags", []),
                "range": item.get("range"),
                "upgradeEligibility": {"performance": False, "autonomy": True},
                "canLease": True,
                "basePrice": 76990,
                "listingPrice": listing_price,
                "listingPriceWithoutDiscounts": listing_price,
                "vehicleDiscountAmount": disc,
                "vehicleDiscountTitle": "Price reduction" if disc else None,
                "deliveryTiming": item.get("deliveryTiming"),
                "transferFee": item.get("transferFee"),
                "optionsPricing": [],
            },
            "priceAdjustment": {},
        }
    ).encode("utf-8")


def register_rivian_routes(
    transport: CassetteTransport,
    *,
    synthesize_detail: bool = False,
) -> None:
    """Route Rivian Shop search, detail, and ruleset calls to offline cassettes."""

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        if req.url.endswith("/shop/search"):
            inp = body.get("input") or {}
            postal = str(inp.get("postalCode") or "")
            models = [str(m).upper() for m in (inp.get("models") or [])]
            if postal == "99701":
                return UpstreamResponse(
                    status_code=400,
                    headers={"content-type": "application/json"},
                    body=read_cassette("rivian", "r1s_99701_no_dc.json"),
                )
            if "R1T" in models:
                return json_response(read_cassette("rivian", "r1t_90210.json"))
            return json_response(read_cassette("rivian", "r1s_90210.json"))

        if req.url.endswith("/shop/vehicle"):
            cid = str(body.get("configId") or "").lower()
            if cid == RIVIAN_DETAIL_ID:
                return json_response(read_cassette("rivian", "r1s_detail.json"))
            synthesized = _synthesize_detail(cid) if synthesize_detail else None
            if synthesized is not None:
                return json_response(synthesized)
            return UpstreamResponse(
                status_code=400,
                headers={"content-type": "application/json"},
                body=read_cassette("rivian", "r1s_detail_not_found.json"),
            )

        if req.url.endswith("/vehicle-ruleset"):
            sku = str(body.get("sku") or "R1S").upper()
            fn = "ruleset_r1t.json" if sku == "R1T" else "ruleset_r1s.json"
            return json_response(read_cassette("rivian", fn))

        return UpstreamResponse(status_code=404, headers={}, body=b"{}")

    transport.register_handler(RIVIAN_HOST, handler, make="rivian")


def _is_rivian_search_outage(req: UpstreamRequest) -> bool:
    if not req.url.endswith("/shop/search"):
        return False
    inp = (req.json_body or {}).get("input") or {}
    return str(inp.get("postalCode") or "") == RIVIAN_OUTAGE_ZIP


def _is_rivian_detail_outage(req: UpstreamRequest) -> bool:
    if not req.url.endswith("/shop/vehicle"):
        return False
    return str((req.json_body or {}).get("configId") or "").lower() == RIVIAN_DETAIL_OUTAGE_ID


def register_rivian_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Rivian (see ``E2E_ROUTE_REGISTRARS``)."""
    transport.inject_fault(
        "status",
        host=RIVIAN_HOST,
        status_code=503,
        predicate=_is_rivian_search_outage,
        detail="Simulated Rivian upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host=RIVIAN_HOST,
        status_code=500,
        predicate=_is_rivian_detail_outage,
        detail="Simulated Rivian detail outage",
    )
    register_rivian_routes(transport, synthesize_detail=True)
