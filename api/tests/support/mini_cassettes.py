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

"""Offline cassette routing for MINI USA (``www.miniusa.com`` BMW Group GraphQL gateway).

Shared by the integration tests and the offline E2E fixture server. The 90210 Countryman SE ALL4
stock (10 mi) was recorded as four 24-row pages; the handler re-paginates the recorded rows to
whatever page size the adapter asks for, so production's single 2000-row page replays too.

Any other ZIP replays the recorded 99701 (Fairbanks, 50 mi) answer: with no dealer inside the
radius MINI ignores ``locatorRange`` and returns the nearest dealer's stock (MINI of Anchorage,
259 mi), which the shared pipeline must drop by distance.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response

MINI_HOST = "www.miniusa.com"
MINI_DETAIL_VIN = "WMZ53GA09S7R64823"
MINI_UNLISTED_VIN = "WMZ53GA00S7R00000"
MINI_PAGE_SIZE = 24  # page size the 90210 multi-page cassettes were recorded with
MINI_90210_PAGES: tuple[str, ...] = tuple(
    f"countryman_se_all4_90210_p{n}.json" for n in (1, 2, 3, 4)
)
_ZIP_SOURCES: dict[str, tuple[str, ...]] = {"90210": MINI_90210_PAGES}
_NEAREST_DEALER = "countryman_se_all4_99701_nearest_dealer.json"
_NO_MATCH = "no_match_empty.json"
#: Model codes the recorded stock answers (``filter.models`` carries ``<yy>MP``).
_RECORDED_MODEL_SUFFIX = "MP"


def _inventory(name: str) -> dict[str, Any]:
    return json.loads(read_cassette("mini", name))["data"]["getInventory"]


@lru_cache(maxsize=4)
def _recorded_stock(zip_code: str) -> tuple[tuple[dict[str, Any], ...], dict[str, dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    dealers: dict[str, dict[str, Any]] = {}
    for name in _ZIP_SOURCES.get(zip_code, ()):
        inventory = _inventory(name)
        rows.extend(inventory["result"])
        for dealer in inventory["dealerInfo"]:
            dealers[str(dealer["centerID"])] = dealer
    return tuple(rows), dealers


def _search_response(variables: dict[str, Any]) -> bytes:
    filt = variables.get("filter") or {}
    models = filt.get("models") or []
    if not any(str(m).endswith(_RECORDED_MODEL_SUFFIX) for m in models):
        return read_cassette("mini", _NO_MATCH)
    paging = variables.get("pagination")
    if not isinstance(paging, dict):
        return read_cassette("mini", "upstream_error.json")  # MINI rejects unpaginated searches
    rows, dealers = _recorded_stock(str(variables.get("zip", "")))
    if not rows:
        return read_cassette("mini", _NEAREST_DEALER)

    page_size = max(1, int(paging.get("pageSize", MINI_PAGE_SIZE)))
    page_index = max(1, int(paging.get("pageIndex", 1)))
    window = list(rows[(page_index - 1) * page_size : page_index * page_size])
    used = {str(row["dealerId"]) for row in window}
    inventory = {
        "numberOfFilteredVehicles": len(rows),
        "pageNumber": page_index,
        "totalPages": math.ceil(len(rows) / page_size),
        "errorCode": None,
        "dealerInfo": [d for code, d in dealers.items() if code in used],
        "result": window,
    }
    return json.dumps({"data": {"getInventory": inventory}}).encode("utf-8")


@lru_cache(maxsize=1)
def _stock_by_vin() -> dict[str, tuple[dict[str, Any], dict[str, Any] | None]]:
    out: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = {}
    for zip_code in _ZIP_SOURCES:
        rows, dealers = _recorded_stock(zip_code)
        for row in rows:
            out[row["vin"]] = (row, dealers.get(str(row["dealerId"])))
    return out


def _synthesize_detail(vin: str) -> bytes | None:
    """Overlay one searched vehicle (and its dealer) onto the scrubbed detail template (E2E only)."""
    found = _stock_by_vin().get(vin)
    if found is None:
        return None
    row, dealer = found
    doc = json.loads(read_cassette("mini", "vin_detail.json"))
    inventory = doc["data"]["getInventoryByIdentifier"]
    inventory["result"][0].update({k: v for k, v in row.items() if v is not None})
    if dealer is not None:
        inventory["dealerInfo"] = [dealer]
    return json.dumps(doc).encode("utf-8")


def register_mini_routes(transport: CassetteTransport, *, synthesize_detail: bool = False) -> None:
    """Route MINI GraphQL search and VIN detail to the scrubbed MINI cassettes.

    ``synthesize_detail`` (E2E only) answers VIN detail for any searched vehicle, not just the one
    recorded detail cassette.
    """

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        variables = body.get("variables") or {}
        if body.get("operationName") == "GetInventoryByIdentifier":
            vin = str(variables.get("identifier", ""))
            if vin == MINI_DETAIL_VIN:
                return json_response(read_cassette("mini", "vin_detail.json"))
            synthesized = _synthesize_detail(vin) if synthesize_detail else None
            return json_response(synthesized or read_cassette("mini", "vin_not_found.json"))
        return json_response(_search_response(variables))

    transport.register_handler(MINI_HOST, handler, make="mini")


def register_mini_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for MINI (see ``E2E_ROUTE_REGISTRARS``)."""
    register_mini_routes(transport, synthesize_detail=True)
