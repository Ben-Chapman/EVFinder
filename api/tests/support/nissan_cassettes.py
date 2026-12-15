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

"""Offline cassette routing for Nissan USA (``graphql.nissanusa.com``).

Shared by Nissan integration tests and the offline E2E fixture server:
- LEAF 90210 replays two recorded 12-vehicle pages (24 real 2026 LEAFs; ``totalMatches`` capped to
  the recorded 24 rows so offline searches stay complete without fabricating pages 3–6).
- ARIYA 90210 replays the recorded 3-vehicle 2025 ARIYA response (FWD + e-4ORCE AWD).
- Any other ZIP replays the recorded Fairbanks 99701 widened-radius response (``searchRadius=0``),
  verifying the adapter drops out-of-radius rows and stops paginating cleanly.
- ``getInventoryVehiclesById`` answers ``NISSAN_DETAIL_VIN`` directly from ``vin_detail.json``,
  optionally synthesizes detail for other recorded VINs in E2E mode, and returns ``vin_not_found.json``
  for unlisted VINs.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response

NISSAN_HOST = "graphql.nissanusa.com"
NISSAN_DETAIL_VIN = "JN1AZ2CA8TM302856"
NISSAN_UNLISTED_VIN = "JN1AZ2CA0TM000000"
#: ZIP whose GraphQL getInventory POST returns a deterministic upstream 503 (E2E outage sentinel).
#: 99929 (Wrangell, AK) is known to data/geo (unlike 99950) and unused by happy/empty journeys.
NISSAN_OUTAGE_ZIP = "99929"
#: VIN whose GraphQL getInventoryVehiclesById POST returns a deterministic upstream 500 -> API 502.
NISSAN_DETAIL_OUTAGE_VIN = "JN1AZ2CA0TM000503"
_LEAF_PAGES = ("leaf_90210_p1.json", "leaf_90210_p2.json")
_ARIYA_PAGE = "ariya_90210_p1.json"
_WIDENED = "leaf_99701_widened.json"


def _load_models(name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    doc = json.loads(read_cassette("nissan", name))
    inv = doc["data"]["Inventory"]["getInventory"]
    return inv, list(inv.get("models") or [])


@lru_cache(maxsize=4)
def _recorded_leaf_rows() -> tuple[dict[str, Any], ...]:
    rows: list[dict[str, Any]] = []
    for page in _LEAF_PAGES:
        _, models = _load_models(page)
        rows.extend(models)
    return tuple(rows)


@lru_cache(maxsize=2)
def _recorded_ariya_rows() -> tuple[dict[str, Any], ...]:
    _, models = _load_models(_ARIYA_PAGE)
    return tuple(models)


@lru_cache(maxsize=1)
def _stock_by_vin() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in (*_recorded_leaf_rows(), *_recorded_ariya_rows()):
        vin = str(row.get("vin") or "").upper()
        if vin:
            out[vin] = row
    return out


def _search_response(variables: dict[str, Any], *, leaf_total_override: int | None = None) -> bytes:
    loc = variables.get("location") or {}
    postal = str(loc.get("postalCode") or "")
    radius = int(variables.get("radius") or 25)
    paging = variables.get("pagination") or {}
    offset = max(0, int(paging.get("offset") or 0))
    limit = max(1, int(paging.get("limit") or 12))
    model_names = [str(n).lower() for n in (variables.get("modelNames") or [])]

    if postal != "90210":
        return read_cassette("nissan", _WIDENED)

    if any("ariya" in n for n in model_names):
        all_rows = list(_recorded_ariya_rows())
        in_radius = [
            r
            for r in all_rows
            if float((r.get("dealer") or {}).get("distance", {}).get("miles", 0)) <= radius
        ]
        if not in_radius:
            return read_cassette("nissan", _WIDENED)
        window = in_radius[offset : offset + limit]
        total = len(in_radius)
    elif any("leaf" in n for n in model_names):
        all_rows = list(_recorded_leaf_rows())
        window = all_rows[offset : offset + limit]
        total = leaf_total_override if leaf_total_override is not None else len(all_rows)
    else:
        return read_cassette("nissan", _WIDENED)

    return json.dumps(
        {
            "data": {
                "Inventory": {
                    "getInventory": {
                        "searchRadius": radius,
                        "totalMatches": total,
                        "exactMatches": 0,
                        "closeMatches": total,
                        "offset": offset + len(window) if offset + len(window) < total else None,
                        "models": window,
                    }
                }
            }
        }
    ).encode("utf-8")


def _synthesize_detail(vin: str) -> bytes | None:
    row = _stock_by_vin().get(vin.upper())
    if row is None:
        return None
    return json.dumps(
        {
            "data": {
                "Inventory": {
                    "getInventoryVehiclesById": {
                        "totalMatches": 1,
                        "models": [row],
                    }
                }
            }
        }
    ).encode("utf-8")


def register_nissan_routes(
    transport: CassetteTransport,
    *,
    synthesize_detail: bool = False,
    leaf_total_override: int | None = None,
) -> None:
    """Route Nissan GraphQL search and VIN detail to the scrubbed Nissan cassettes."""

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        variables = body.get("variables") or {}
        if body.get("operationName") == "getInventoryVehiclesById":
            ids = variables.get("inventoryIds") or []
            vin = str(ids[0]).upper() if ids else ""
            if vin == NISSAN_DETAIL_VIN:
                return json_response(read_cassette("nissan", "vin_detail.json"))
            synthesized = _synthesize_detail(vin) if synthesize_detail else None
            return json_response(synthesized or read_cassette("nissan", "vin_not_found.json"))
        return json_response(_search_response(variables, leaf_total_override=leaf_total_override))

    transport.register_handler(NISSAN_HOST, handler, make="nissan")


def _is_nissan_search_outage(req: UpstreamRequest) -> bool:
    body = req.json_body or {}
    if body.get("operationName") != "getInventory":
        return False
    variables = body.get("variables") or {}
    loc = variables.get("location") or {}
    return str(loc.get("postalCode") or "") == NISSAN_OUTAGE_ZIP


def _is_nissan_detail_outage(req: UpstreamRequest) -> bool:
    body = req.json_body or {}
    if body.get("operationName") != "getInventoryVehiclesById":
        return False
    variables = body.get("variables") or {}
    ids = variables.get("inventoryIds") or []
    return any(str(v).upper() == NISSAN_DETAIL_OUTAGE_VIN for v in ids)


def register_nissan_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Nissan (see ``E2E_ROUTE_REGISTRARS``)."""
    # Deterministic E2E outage sentinels (search ZIP 99929 503, detail VIN ...000503 500 -> API 502).
    transport.inject_fault(
        "status",
        host=NISSAN_HOST,
        status_code=503,
        predicate=_is_nissan_search_outage,
        detail="Simulated Nissan upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host=NISSAN_HOST,
        status_code=500,
        predicate=_is_nissan_detail_outage,
        detail="Simulated Nissan VIN detail outage",
    )
    register_nissan_routes(transport, synthesize_detail=True)
