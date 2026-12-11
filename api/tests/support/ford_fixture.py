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

"""Offline Ford agent-API routes for the Playwright fixture server and ASGI integration tests.

Replays the scrubbed ``cassettes/ford`` recordings the way Ford's agent API behaves live (MFR-FRD):
nearest-50 ``/vehicles`` windows per nameplate and ZIP, ``/colors`` and ``/nameplates`` for the
background caches, ``/vehicles/{vin}`` details for Mach-E, and the E-Transit quirk where
``/vehicles/{vin}`` answers 404 for vehicles that ``/vehicles`` still lists.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

from evfinder.adapters.ford import FORD_PRICING_DISCLAIMER
from evfinder.catalog.models import Catalog
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

FORD_HOST = "www.ford.com"
FORD_API_PATH = "/inventory/api/agents/v1/ford/en_us"
# ZIP whose /vehicles request the offline server answers with an upstream 503 (E2E error states).
FORD_OUTAGE_ZIP = "99950"

_MACHE_SEARCH_BY_ZIP = {
    "90210": "mache_90210_r50.json",
    "10001": "mache_10001_r50.json",
    "60601": "mache_60601_r50.json",
    "33101": "mache_33101_r50.json",
    "98101": "mache_98101_r50.json",
    "59001": "mache_59001_r250.json",
}
_ETRANSIT_SEARCH_BY_ZIP = {
    "90210": "etransit_90210_r250.json",
    "48124": "etransit_48124_r250.json",
}
_DETAIL_TEMPLATE_VIN = "3FMTK3R77TMA11633"
_SEARCH_ROW_FIELDS = (
    "vin",
    "year",
    "trim",
    "displayName",
    "drivetrain",
    "availability",
    "pricing",
    "vdpUrl",
    "images",
    "nameplate",
    "powertrain",
    "bodyStyle",
)


def _json_response(body: bytes, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code, headers={"content-type": "application/json"}, body=body
    )


def synthesize_ford_detail(template: dict[str, Any], item: dict[str, Any]) -> bytes:
    """Merge a Ford search row into the scrubbed Mach-E detail template (a different dealer drops
    the template's street address and website so the detail never mixes two dealers)."""
    doc = copy.deepcopy(template)
    for key in _SEARCH_ROW_FIELDS:
        if key in item:
            doc[key] = copy.deepcopy(item[key])
    doc.pop("exteriorColor", None)
    row_dealer = item.get("dealer") or {}
    dealer = doc.get("dealer") or {}
    if row_dealer.get("name") and row_dealer["name"] != dealer.get("name"):
        dealer = {"name": row_dealer["name"], "distanceMiles": 0}
    for key in ("city", "state"):
        if row_dealer.get(key):
            dealer[key] = row_dealer[key]
    doc["dealer"] = dealer
    return json.dumps(doc).encode("utf-8")


def register_ford_e2e_routes(transport: CassetteTransport) -> None:
    """Register offline Ford search, detail, ``/colors`` and ``/nameplates`` routes on ``transport``."""
    mache_by_zip = {z: read_cassette("ford", n) for z, n in _MACHE_SEARCH_BY_ZIP.items()}
    etransit_by_zip = {z: read_cassette("ford", n) for z, n in _ETRANSIT_SEARCH_BY_ZIP.items()}
    mache_empty = read_cassette("ford", "mache_empty.json")
    colors = {
        "mach-e": read_cassette("ford", "colors_mache.json"),
        "e-transit": read_cassette("ford", "colors_etransit.json"),
    }
    nameplates = read_cassette("ford", "nameplates.json")
    not_found = read_cassette("ford", "vin_not_found.json")
    detail_template: dict[str, Any] = json.loads(read_cassette("ford", "mache_vin_detail.json"))
    detail_ny = read_cassette("ford", "mache_vin_detail_ny.json")

    mache_rows: dict[str, dict[str, Any]] = {}
    for raw in mache_by_zip.values():
        for row in json.loads(raw)["vehicles"]:
            mache_rows[str(row["vin"]).upper()] = row

    transport.inject_fault(
        "status",
        host=FORD_HOST,
        path_contains="/vehicles",
        status_code=503,
        predicate=lambda req: (req.params or {}).get("postalCode") == FORD_OUTAGE_ZIP,
        detail="Simulated Ford upstream outage for E2E",
    )

    def _search(params: dict[str, str]) -> UpstreamResponse:
        zip_code = params.get("postalCode", "")
        if params.get("nameplate") == "e-transit":
            return _json_response(etransit_by_zip.get(zip_code, etransit_by_zip["90210"]))
        return _json_response(mache_by_zip.get(zip_code, mache_empty))

    def _detail(vin: str) -> UpstreamResponse:
        if vin == _DETAIL_TEMPLATE_VIN:
            return _json_response(json.dumps(detail_template).encode("utf-8"))
        if vin == "3FMTK3SU0TMA01882":
            return _json_response(detail_ny)
        row = mache_rows.get(vin)
        if row is not None:
            return _json_response(synthesize_ford_detail(detail_template, row))
        # E-Transit VINs (and anything else unknown) 404 exactly like Ford's live API.
        return _json_response(not_found, status_code=404)

    def _ford(request: UpstreamRequest) -> UpstreamResponse:
        path = urlsplit(request.url).path.removeprefix(FORD_API_PATH)
        params = request.params or {}
        if path == "/vehicles":
            return _search(params)
        if path.startswith("/vehicles/"):
            return _detail(path.rsplit("/", 1)[-1].upper())
        if path == "/colors":
            return _json_response(colors.get(params.get("nameplate", ""), colors["mach-e"]))
        if path == "/nameplates":
            return _json_response(nameplates)
        return _json_response(not_found, status_code=404)

    transport.register_handler(
        lambda req: (
            urlsplit(req.url).hostname == FORD_HOST
            and urlsplit(req.url).path.startswith(FORD_API_PATH)
        ),
        _ford,
        make="ford",
    )


def enable_ford_catalog(catalog: Catalog) -> Catalog:
    """Return ``catalog`` with the Ford make and every non-retired model enabled.

    The retired F-150 Lightning is left untouched so its CAT-006 unknown-slug path stays covered.
    """
    makes = tuple(
        replace(
            make,
            enabled=True,
            models=tuple(
                replace(model, enabled=True) if model.lifecycle != "retired" else model
                for model in make.models
            ),
        )
        if make.slug == "ford"
        else make
        for make in catalog.makes
    )
    return replace(catalog, makes=makes)


def make_ford_search_vehicle(**overrides: Any) -> dict[str, Any]:
    """A minimal valid Ford ``/vehicles`` search row (Mach-E Premium, Santa Monica Ford)."""
    base: dict[str, Any] = {
        "vin": "3FMTK3R77TMA11633",
        "nameplate": "mach-e",
        "displayName": "2026 Ford Mustang Mach-E Premium",
        "year": 2026,
        "trim": "Premium",
        "bodyStyle": "suv",
        "powertrain": "ev",
        "drivetrain": "rwd",
        "pricing": {
            "msrp": 49975,
            "netPriceAfterIncentives": 45475,
            "currency": "USD",
            "disclaimer": FORD_PRICING_DISCLAIMER,
        },
        "availability": {
            "status": "in_stock",
            "asOf": "2026-12-08T20:00:00.000Z",
        },
        "dealer": {
            "name": "Santa Monica Ford",
            "city": "Santa Monica",
            "state": "California",
            "distanceMiles": 5.94,
        },
        "images": [
            {
                "url": "https://build.ford.com/dig/Ford/Mache/2026/HD-TILE[INTBCK]/Image[%7CFord%7CMache%7C2026%7C1%7C1.%7C~000SJ.~D2VCM.~DR--B.~EN-EH.~PN4LH.~VS-LE.~YZBCA]/EXT/1/vehicle.png",
                "role": "primary",
                "width": 768,
            }
        ],
        "vdpUrl": "https://www.ford.com/inventory/details/mach-e/vin/3FMTK3R77TMA11633/USA%7C00969%7CF71026%7CF/90404",
    }
    base.update(overrides)
    return base
