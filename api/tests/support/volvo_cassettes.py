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

"""Offline cassette routing for the Volvo Car USA GraphQL adapter.

Shared by the ASGI integration tests and the offline Playwright E2E fixture server so both replay
the exact same scrubbed ``stockCars`` payloads with zero network I/O.
"""

from __future__ import annotations

import copy
import json
import math
from functools import lru_cache
from typing import Any

from evfinder.adapters.volvo import DEFAULT_VOLVO_PAGE_SIZE
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response, metro_zip_for

VOLVO_HOST = "www.volvocars.com"
VOLVO_DETAIL_VIN = "7JDDD3VK0TG060655"
_HOUSTON_77072 = (29.6996, -95.5819)

_VOLVO_SEARCH_CASSETTES: tuple[str, ...] = (
    "ex90_90210_p1.json",
    "ex30_90210_p1.json",
    "ex30_90210_p2.json",
    "ex40_77072_p1.json",
    "ex60_90210_p1.json",
)


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> None:
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _deep_merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)


def _extract_filter_value(req: UpstreamRequest) -> dict[str, Any]:
    variables = (req.json_body or {}).get("variables") or {}
    outer = variables.get("filter") or {}
    inner = outer.get("filter") or {}
    return inner.get("value") or {}


def _volvo_search_cassette(req: UpstreamRequest) -> str | None:
    variables = (req.json_body or {}).get("variables") or {}
    outer = variables.get("filter") or {}
    val = _extract_filter_value(req)

    model_key = (((val.get("modelKey") or {}).get("value") or {}).get("value") or "").lower()
    loc = ((val.get("dealerLocation") or {}).get("value") or {}).get("value") or {}
    lat = float(loc.get("lat", 0.0))
    lon = float(loc.get("lon", 0.0))
    zip_code = metro_zip_for(lat, lon)
    skip = int(outer.get("skip", 0))

    if (
        model_key == "ex40-bev"
        and skip == 0
        and math.isclose(lat, _HOUSTON_77072[0], abs_tol=0.05)
        and math.isclose(lon, _HOUSTON_77072[1], abs_tol=0.05)
    ):
        return "ex40_77072_p1.json"
    if zip_code != "90210":
        return None
    if model_key == "ex90-bev" and skip == 0:
        return "ex90_90210_p1.json"
    if model_key == "ex60-bev" and skip == 0:
        return "ex60_90210_p1.json"
    if model_key == "ex30-bev":
        page, rem = divmod(skip, DEFAULT_VOLVO_PAGE_SIZE)
        if rem == 0 and page in (0, 1):
            return f"ex30_90210_p{page + 1}.json"
    return None


@lru_cache(maxsize=1)
def _volvo_vehicles_by_vin() -> dict[str, dict[str, Any]]:
    by_vin: dict[str, dict[str, Any]] = {}
    for name in _VOLVO_SEARCH_CASSETTES:
        doc = json.loads(read_cassette("volvo", name))
        for hit in doc["data"]["stockCars"]["hits"]:
            veh = hit["vehicle"]
            vin = str(veh.get("vin") or "").upper()
            if vin:
                by_vin[vin] = veh
    return by_vin


def _synthesize_volvo_detail(vin: str) -> bytes | None:
    searched = _volvo_vehicles_by_vin().get(vin.upper())
    if searched is None:
        return None
    doc = json.loads(read_cassette("volvo", "vin_detail.json"))
    target = doc["data"]["stockCars"]["hits"][0]["vehicle"]
    _deep_merge(target, {k: v for k, v in searched.items() if v is not None})
    return json.dumps(doc).encode("utf-8")


def register_volvo_routes(transport: CassetteTransport, *, synthesize_detail: bool = False) -> None:
    """Route ``www.volvocars.com/api/graphql`` search and VIN-detail calls to scrubbed cassettes."""

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        val = _extract_filter_value(req)
        vin_filter = (((val.get("vin") or {}).get("value") or {}).get("value") or "").upper()
        if vin_filter:
            if vin_filter == VOLVO_DETAIL_VIN:
                return json_response(read_cassette("volvo", "vin_detail.json"))
            synthesized = _synthesize_volvo_detail(vin_filter) if synthesize_detail else None
            if synthesized is not None:
                return json_response(synthesized)
            return json_response(read_cassette("volvo", "vin_not_found.json"))

        cassette = _volvo_search_cassette(req)
        if cassette is not None:
            return json_response(read_cassette("volvo", cassette))
        return json_response(read_cassette("volvo", "ex90_99701_empty.json"))

    transport.register_handler(VOLVO_HOST, handler, make="volvo")


def register_volvo_e2e_routes(transport: CassetteTransport) -> None:
    """Register scrubbed offline Volvo search + synthesized VIN-detail routes for Playwright E2E."""
    register_volvo_routes(transport, synthesize_detail=True)
