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

"""Offline Kia upstream routes for the E2E fixture server and ASGI integration tests (MFR-KIA).

Replays scrubbed cassettes from ``api/tests/contract/cassettes/kia/`` on a ``CassetteTransport``
with zero network I/O. Fidelity notes:

- ``inventory/initial`` accepts requests with or without ``Referer`` (verified live).
- ``inventory/vinInfo`` answers the upstream's Apache ``403 Forbidden`` HTML when the declared
  ``Referer: https://www.kia.com/`` is missing, so tests prove the exception is actually sent.
- ``ev6_90210_multipage_p{1,2}.json`` are real scrubbed EV6 records re-split into two pages
  (``vehicleCount`` 10, ``pageSize`` 6) because the live upstream never paginates; they exercise
  the adapter's defensive ``page`` follow-up path.
"""

from __future__ import annotations

import copy
import json
from typing import Any
from urllib.parse import urlsplit

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

KIA_HOST = "www.kia.com"
KIA_REFERER = "https://www.kia.com/"

#: ZIP whose search returns a deterministic upstream 503 (E2E outage sentinel).
OUTAGE_ZIP = "99950"
#: VIN whose ``vinInfo`` lookup returns a deterministic upstream 503.
DETAIL_OUTAGE_VIN = "5XYC3DJC6TG000503"
#: ZIP + EV6 whose first year is served as a two-page (6 + 4) response.
MULTIPAGE_ZIP = "98101"
TEMPLATE_VIN = "5XYC3DJC6TG016805"

_APACHE_403_HTML = (
    b'<!DOCTYPE HTML PUBLIC "-//IETF//DTD HTML 2.0//EN">\n<html><head><title>403 Forbidden'
    b"</title></head>\n<body><h1>Forbidden</h1><p>You don't have permission to access this "
    b"resource.</p></body></html>\n"
)

# (series, zip) -> {year: cassette file}
_SEARCH_CASSETTES: dict[tuple[str, str], dict[int, str]] = {
    ("9AE", "90210"): {2027: "ev3_90210_2027.json"},
    ("NAE", "90210"): {y: f"ev6_90210_{y}.json" for y in (2025, 2026, 2027)},
    ("NAE", "60601"): {y: f"ev6_60601_{y}.json" for y in (2025, 2026, 2027)},
    ("NAE", "10001"): {2026: "ev6_10001_2026.json"},
    ("NAE", "33101"): {2026: "ev6_33101_2026.json"},
    ("NAE", "99701"): {2026: "ev6_99701_2026.json"},
    ("PAE", "90210"): {2027: "ev9_90210_2027.json"},
    ("GAE", "90210"): {2025: "niro_ev_90210_2025.json", 2026: "niro_ev_90210_2026.json"},
}
_RECORDED_ZIPS = frozenset(zip_code for _, zip_code in _SEARCH_CASSETTES)


def _json(body: bytes, *, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code, headers={"content-type": "application/json"}, body=body
    )


def _synthesize_detail(
    template: dict[str, Any], vin: str, item: dict[str, Any], dealer: dict[str, Any] | None
) -> bytes:
    """Merge an inventory record and its dealer into the scrubbed vinInfo template."""
    doc = copy.deepcopy(template)
    veh = doc["vehicles"][0]
    veh["vin"] = vin
    for key in ("msrp", "dealerPrice", "modelCode", "seriesId", "edwTrim", "status", "drivetrain"):
        if item.get(key) is not None:
            veh[key] = item[key]
    if item.get("year"):
        veh["year"] = {**veh["year"], "year": str(item["year"])}
    if item.get("model"):
        veh["model"] = {**veh["model"], "model": item["model"]}
    if item.get("trim"):
        veh["trim"] = {
            **veh["trim"],
            "name": item["trim"],
            "longName": item["trim"],
            "desc": item["trim"],
        }
    if item.get("extColor"):
        veh["exteriorColor"] = {
            **veh["exteriorColor"],
            "name": item["extColor"],
            "description": item["extColor"],
            "images": item.get("exteriorImages") or veh["exteriorColor"].get("images"),
        }
    if item.get("intColor"):
        veh["interiorColor"] = {
            **veh["interiorColor"],
            "name": item["intColor"],
            "description": item["intColor"],
        }
    if dealer is not None:
        veh["dealerCode"] = dealer["code"]
        doc["dealers"] = [dealer]
    return json.dumps(doc).encode("utf-8")


def register_kia_e2e_routes(transport: CassetteTransport) -> None:
    """Register scrubbed offline Kia search and vinInfo cassettes on ``transport``."""
    non_json_raw = read_cassette("kia", "kia_non_json_200.txt")
    empty_raw = read_cassette("kia", "kia_empty_no_dealers.json")
    not_found_raw = read_cassette("kia", "kia_vin_not_found.json")
    multipage = (
        read_cassette("kia", "ev6_90210_multipage_p1.json"),
        read_cassette("kia", "ev6_90210_multipage_p2.json"),
    )
    template: dict[str, Any] = json.loads(read_cassette("kia", "ev6_vin_detail.json"))

    by_vin: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = {}
    inventory_files = [f for years in _SEARCH_CASSETTES.values() for f in years.values()]
    for name in (*inventory_files, "ev6_90210_multipage_p1.json", "ev6_90210_multipage_p2.json"):
        payload = json.loads(read_cassette("kia", name))
        dealers = {d["code"]: d for d in payload["filterSet"]["dealers"]}
        for item in payload["inventoryVehicles"]:
            dealer_code = (item.get("dealer") or {}).get("code") or item.get("dealerCode")
            by_vin[str(item["vin"]).upper()] = (item, dealers.get(dealer_code))

    # Deterministic E2E outage sentinels (search ZIP 99950, vinInfo VIN ...000503).
    transport.inject_fault(
        "status",
        host=KIA_HOST,
        path_contains="/inventory/initial",
        status_code=503,
        predicate=lambda req: str((req.json_body or {}).get("zipCode") or "") == OUTAGE_ZIP,
        detail="Simulated Kia upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host=KIA_HOST,
        path_contains="/inventory/vinInfo/",
        status_code=503,
        predicate=lambda req: req.url.upper().endswith(DETAIL_OUTAGE_VIN),
        detail="Simulated Kia VIN detail outage",
    )

    def _search(request: UpstreamRequest) -> UpstreamResponse:
        body = request.json_body or {}
        series = str(body.get("series") or "")
        zip_code = str(body.get("zipCode") or "")
        year = int(body.get("year") or 0)
        page = int(body.get("page") or 1)

        if zip_code == MULTIPAGE_ZIP and series == "NAE":
            if page > 1:
                return _json(multipage[1])
            return _json(multipage[0]) if year == 2025 else _json(non_json_raw)
        if zip_code not in _RECORDED_ZIPS:
            return _json(empty_raw)
        file_name = _SEARCH_CASSETTES.get((series, zip_code), {}).get(year)
        # Unsupported series/year combinations answer HTTP 200 with a plain-text Java error.
        return _json(read_cassette("kia", file_name) if file_name else non_json_raw)

    def _vin_info(request: UpstreamRequest) -> UpstreamResponse:
        if request.headers.get("Referer") != KIA_REFERER:
            return UpstreamResponse(
                status_code=403,
                headers={"content-type": "text/html; charset=iso-8859-1"},
                body=_APACHE_403_HTML,
            )
        vin = urlsplit(request.url).path.rsplit("/", 1)[-1].upper()
        if vin == TEMPLATE_VIN:
            return _json(json.dumps(template).encode("utf-8"))
        entry = by_vin.get(vin)
        if entry is None:
            return _json(not_found_raw)
        item, dealer = entry
        return _json(_synthesize_detail(template, vin, item, dealer))

    def _kia(request: UpstreamRequest) -> UpstreamResponse:
        if "/inventory/vinInfo/" in request.url:
            return _vin_info(request)
        return _search(request)

    transport.register_handler(KIA_HOST, _kia, make="kia")
