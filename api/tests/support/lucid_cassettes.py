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

"""Offline cassette routing for Lucid Motors Buy Now (``buynow.lucidmotors.com``)."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response

LUCID_HOST = "buynow.lucidmotors.com"

LUCID_AIR_DETAIL_VIN = "50EA1PGA7VA027833"
LUCID_AIR_DETAIL_UUID = "6ab6ac265c6347150a72b2dc"
LUCID_AIR_DETAIL_SHORT_CODE = "IFBRGT"
LUCID_AIR_DETAIL_BATCH = "0000078559"
LUCID_AIR_DETAIL_REF = f"air~2027~{LUCID_AIR_DETAIL_UUID}.{LUCID_AIR_DETAIL_SHORT_CODE}"

LUCID_GRAVITY_DETAIL_VIN = "7UUG1TJK0VA009201"
LUCID_GRAVITY_DETAIL_UUID = "69c9275ac2cd6e8f4b38a5ad"
LUCID_GRAVITY_DETAIL_SHORT_CODE = "2VEYS1"
LUCID_GRAVITY_DETAIL_BATCH = "0000071987"
LUCID_GRAVITY_DETAIL_REF = (
    f"gravity~2027~{LUCID_GRAVITY_DETAIL_UUID}.{LUCID_GRAVITY_DETAIL_SHORT_CODE}"
)

LUCID_UNLISTED_VIN = "50EA1PGA0VA999999"
LUCID_UNLISTED_UUID = "000000000000000000000000"
LUCID_UNLISTED_REF = f"air~2027~{LUCID_UNLISTED_UUID}.ZZZZZZ"

# Coordinates for synthetic E2E fault triggers (99929 Wrangell AK centroid ~56.47, -132.38).
LUCID_OUTAGE_LAT_PREFIX = "56.4"
LUCID_DETAIL_OUTAGE_UUID = "deadbeefdeadbeefdead0503"


@lru_cache(maxsize=4)
def _recorded_items(filename: str) -> tuple[dict[str, Any], ...]:
    doc = json.loads(read_cassette("lucid", filename))
    return tuple(doc.get("data") or [])


@lru_cache(maxsize=1)
def _items_by_uuid() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for fn in ("air_90210.json", "gravity_90210.json", "air_99701_ak.json"):
        for item in _recorded_items(fn):
            uid = str(item.get("uuid") or "").lower()
            if uid:
                out[uid] = item
    return out


def _synthesize_detail(uuid: str) -> bytes | None:
    item = _items_by_uuid().get(uuid.lower())
    if item is None:
        return None
    price_obj = item.get("price") or {}
    msrp = price_obj.get("value") or 0
    model_code = ((item.get("model") or {}).get("sapCode") or "AIR").lower()
    variant = item.get("modelVariant") or {}
    return json.dumps(
        {
            "vehicleDetailsData": item,
            "checkoutData": {
                "vin": item.get("VIN"),
                "model": model_code,
                "modelYear": str(item.get("modelYear") or ""),
                "trim": variant.get("technicalName")
                or (item.get("bundle") or {}).get("technicalName"),
                "shortcode": item.get("shortCode"),
                "type": "New",
                "availability": item.get("availability"),
                "pricing": {
                    "currencyCode": "USD",
                    "addOns": {"name": "Add-on", "value": 0},
                    "subtotal": {"name": "Subtotal", "value": max(0, msrp - 1500)},
                    "fees": [{"name": "Destination Fee", "value": 1500, "code": "DEST_FEE"}],
                    "total": {"name": "Total", "value": msrp},
                },
                "vehicleInfo": [
                    {
                        "label": "variant",
                        "type": "LUCID_MODEL_VARIANT",
                        "code": variant.get("sapCode"),
                        "name": variant.get("technicalName")
                        or (item.get("bundle") or {}).get("technicalName"),
                        "value": max(0, msrp - 1500),
                    },
                    {
                        "label": "color",
                        "type": "LUCID_EXT_COLOR",
                        "code": (item.get("color") or {}).get("sapCode"),
                        "name": (item.get("color") or {}).get("technicalName"),
                        "value": 0,
                    },
                    {
                        "label": "interior",
                        "type": "LUCID_INT_THEME",
                        "code": (item.get("interior") or {}).get("sapCode"),
                        "name": (item.get("interior") or {}).get("technicalName"),
                        "value": 0,
                    },
                ],
                "images": {"exterior": [], "interior": []},
            },
            "isExpiredShortCode": False,
        }
    ).encode("utf-8")


def register_lucid_routes(
    transport: CassetteTransport,
    *,
    synthesize_detail: bool = False,
) -> None:
    """Route Lucid Buy Now search and checkoutDetail calls to offline cassettes."""

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        if req.url.endswith("/vehicle/checkoutDetail"):
            body = req.json_body or {}
            uid = str(body.get("uuid") or "").lower()
            if uid == LUCID_AIR_DETAIL_UUID:
                return UpstreamResponse(
                    status_code=201,
                    headers={"content-type": "application/json"},
                    body=read_cassette("lucid", "air_detail.json"),
                )
            if uid == LUCID_GRAVITY_DETAIL_UUID:
                return UpstreamResponse(
                    status_code=201,
                    headers={"content-type": "application/json"},
                    body=read_cassette("lucid", "gravity_detail.json"),
                )
            if synthesize_detail and (synth := _synthesize_detail(uid)) is not None:
                return UpstreamResponse(
                    status_code=201,
                    headers={"content-type": "application/json"},
                    body=synth,
                )
            return UpstreamResponse(
                status_code=201,
                headers={"content-type": "application/json"},
                body=read_cassette("lucid", "detail_not_found.json"),
            )

        params = req.params or {}
        try:
            lat = float(params.get("lat", 0.0))
        except TypeError, ValueError:
            lat = 0.0

        if req.url.endswith("/vehicles/gravity"):
            if lat < 23.0:
                return json_response(read_cassette("lucid", "air_empty.json"))
            return json_response(read_cassette("lucid", "gravity_90210.json"))

        if req.url.endswith("/vehicles"):
            if lat >= 60.0:
                return json_response(read_cassette("lucid", "air_99701_ak.json"))
            if lat < 23.0:
                return json_response(read_cassette("lucid", "air_empty.json"))
            return json_response(read_cassette("lucid", "air_90210.json"))

        return UpstreamResponse(status_code=404, headers={}, body=b"{}")

    transport.register_handler(LUCID_HOST, handler, make="lucid")


def _is_lucid_search_outage(req: UpstreamRequest) -> bool:
    if not (req.url.endswith("/vehicles") or req.url.endswith("/vehicles/gravity")):
        return False
    lat_str = str((req.params or {}).get("lat") or "")
    return lat_str.startswith(LUCID_OUTAGE_LAT_PREFIX)


def _is_lucid_detail_outage(req: UpstreamRequest) -> bool:
    if not req.url.endswith("/vehicle/checkoutDetail"):
        return False
    return str((req.json_body or {}).get("uuid") or "").lower() == LUCID_DETAIL_OUTAGE_UUID


def register_lucid_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Lucid (ready for ``E2E_ROUTE_REGISTRARS``)."""
    transport.inject_fault(
        "status",
        host=LUCID_HOST,
        status_code=503,
        predicate=_is_lucid_search_outage,
        detail="Simulated Lucid upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host=LUCID_HOST,
        status_code=500,
        predicate=_is_lucid_detail_outage,
        detail="Simulated Lucid detail outage",
    )
    register_lucid_routes(transport, synthesize_detail=True)
