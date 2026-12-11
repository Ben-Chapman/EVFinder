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

"""Offline Genesis upstream routes for the E2E fixture server and ASGI integration tests (MFR-GEN).

Replays scrubbed cassettes from ``api/tests/contract/cassettes/genesis/`` on a
``CassetteTransport`` with zero network I/O. Fidelity notes:

- ``vehicledetails.json`` answers the upstream's HTTP 500 HTML error page when ``zip`` is missing,
  so tests prove detail lookups pass the dealer ZIP and never the searcher's.
- One search request per upstream model code (``gv60`` and ``gv60-magma`` for GV60).
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

GENESIS_HOST = "www.genesis.com"

#: ZIP whose search returns a deterministic upstream 503 (E2E outage sentinel).
OUTAGE_ZIP = "99950"
#: VIN whose detail lookup returns a deterministic upstream 503.
DETAIL_OUTAGE_VIN = "KMUKB4SA8VU000503"

_ERROR_500_HTML = b'<html lang="ko"><head><title>Error 404</title></head><body>Error</body></html>'

# (model code, zip) -> cassette file
_SEARCH_CASSETTES: dict[tuple[str, str], str] = {
    ("gv60", "90210"): "gv60_90210.json",
    ("gv60", "10001"): "gv60_10001.json",
    ("gv60", "60601"): "gv60_60601.json",
    ("gv60", "33101"): "gv60_33101.json",
    ("gv60", "99701"): "gv60_99701_out_of_radius.json",
    ("gv60-magma", "90210"): "gv60_magma_90210.json",
    ("gv60-magma", "10001"): "gv60_magma_10001.json",
    ("gv60-magma", "60601"): "gv60_magma_60601_empty.json",
    ("gv60-magma", "33101"): "gv60_magma_33101_empty.json",
    ("electrified-gv70", "90210"): "electrified_gv70_90210.json",
    ("electrified-gv70", "10001"): "electrified_gv70_10001.json",
}
# model code -> recorded VIN detail template cassette
_DETAIL_TEMPLATES: dict[str, str] = {
    "gv60": "gv60_vin_detail.json",
    "gv60-magma": "gv60_magma_vin_detail.json",
    "electrified-gv70": "electrified_gv70_vin_detail.json",
}


def _json(body: bytes) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200, headers={"content-type": "application/json"}, body=body
    )


def _synthesize_detail(template: dict[str, Any], vin: str, item: dict[str, Any]) -> bytes:
    """Merge an inventory row into the scrubbed vehicledetails template (dealer coords dropped)."""
    doc = copy.deepcopy(template)
    entry = doc["data"][0]
    veh = entry["Vehicle"][0]
    veh["VIN"] = vin
    for key in (
        "Model",
        "ModelYear",
        "ModelGroupCd",
        "ModelTitle",
        "SAPModelCd",
        "TrimDesc",
        "ExtColorDesc",
        "ExtColorCd",
        "IntColor",
        "IntColorCd",
        "FormattedPrice",
        "PlannedDeliveryDate",
        "Drivetrain",
        "DrivetrainDesc",
        "DealerCd",
    ):
        if item.get(key) is not None:
            veh[key] = item[key]
    if item.get("SortablePrice"):
        veh["msrp"] = item["SortablePrice"]
    # Search rows carry no dealer VDP URL (only vehicledetails.json does): reuse the recorded
    # dealer's host and the upstream's opaque-token pattern so the UI link path is exercised.
    dealer_host = entry["dealer"][0].get("DealerUrl") or GENESIS_HOST
    vehicle_id = hashlib.sha256(vin.encode("ascii")).hexdigest()[:32]
    veh["DealerVDPUrl"] = f"https://{dealer_host}/catcher.esl?vehicleId={vehicle_id}"
    entry["dealer"] = [
        {
            "DealerCd": item.get("DealerCd"),
            "DlrName": item.get("DlrName"),
            "Address1": item.get("Address1"),
            "Address2": item.get("Address2"),
            "City": item.get("City"),
            "State": item.get("State"),
            "DlrZipCode": item.get("DlrZipCode"),
            "DealerUrl": None,
            "Latitude": None,
            "Longitude": None,
        }
    ]
    return json.dumps(doc).encode("utf-8")


def register_genesis_e2e_routes(transport: CassetteTransport) -> None:
    """Register scrubbed offline Genesis search and vehicledetails cassettes on ``transport``."""
    empty_raw = read_cassette("genesis", "gv60_empty.json")
    not_found_raw = read_cassette("genesis", "genesis_vin_not_found.json")
    templates = {
        code: json.loads(read_cassette("genesis", name)) for code, name in _DETAIL_TEMPLATES.items()
    }
    template_vins = {str(t["data"][0]["Vehicle"][0]["VIN"]).upper(): t for t in templates.values()}

    by_vin: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for (code, _), name in _SEARCH_CASSETTES.items():
        payload = json.loads(read_cassette("genesis", name))
        for item in payload.get("result", {}).get("vehicles", []):
            by_vin[str(item["VIN"]).upper()] = (item, templates[code])

    # Deterministic E2E outage sentinels (search ZIP 99950, detail VIN ...000503).
    transport.inject_fault(
        "status",
        host=GENESIS_HOST,
        path_contains="/inventory/search",
        status_code=503,
        predicate=lambda req: str((req.params or {}).get("zip") or "") == OUTAGE_ZIP,
        detail="Simulated Genesis upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host=GENESIS_HOST,
        path_contains="vehicledetails.json",
        status_code=503,
        predicate=lambda req: str((req.params or {}).get("vin") or "").upper() == DETAIL_OUTAGE_VIN,
        detail="Simulated Genesis VIN detail outage",
    )

    def _search(request: UpstreamRequest) -> UpstreamResponse:
        params = request.params or {}
        file_name = _SEARCH_CASSETTES.get((params.get("model", ""), params.get("zip", "")))
        return _json(read_cassette("genesis", file_name) if file_name else empty_raw)

    def _detail(request: UpstreamRequest) -> UpstreamResponse:
        params = request.params or {}
        if not params.get("zip"):
            return UpstreamResponse(
                status_code=500,
                headers={"content-type": "text/html;charset=utf-8"},
                body=_ERROR_500_HTML,
            )
        vin = str(params.get("vin") or "").upper()
        recorded = template_vins.get(vin)
        if recorded is not None:
            return _json(json.dumps(recorded).encode("utf-8"))
        entry = by_vin.get(vin)
        if entry is None:
            return _json(not_found_raw)
        item, template = entry
        return _json(_synthesize_detail(template, vin, item))

    def _genesis(request: UpstreamRequest) -> UpstreamResponse:
        if "vehicledetails.json" in request.url:
            return _detail(request)
        return _search(request)

    transport.register_handler(GENESIS_HOST, _genesis, make="genesis")
