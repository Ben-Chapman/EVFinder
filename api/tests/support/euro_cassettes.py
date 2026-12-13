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

"""Offline cassette routing for the Audi, BMW, Mercedes-Benz, Subaru and Volkswagen adapters.

One fake upstream per make, built on ``CassetteTransport`` and the scrubbed cassettes under
``api/tests/contract/cassettes/<make>/``. Shared by the integration tests and the offline E2E fixture
server so both replay exactly the same upstream behaviour with zero network I/O.
"""

from __future__ import annotations

import copy
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from evfinder.normalize.geo import GeoResolver
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

_REPO_ROOT = Path(__file__).resolve().parents[3]

# ZIPs with recorded cassettes; the geo-searching makes identify the searched ZIP by its centroid.
METRO_ZIPS: tuple[str, ...] = ("90210", "10001", "60601", "33101", "98101", "85711")
_CENTROID_TOLERANCE_DEG = 0.02

JSON_HEADERS = {"content-type": "application/json"}


AEM_UNKNOWN_VIN_HTML = (
    b'<!DOCTYPE html><html><head><link href="https://errors.adobeaemcloud.com/src.status.css">'
    b"</head><body><noscript>AEM Cloud Service.</noscript>"
    b'<div id="root" status="500" healthy="1"></div></body></html>'
)


def json_response(body: bytes, *, status_code: int = 200) -> UpstreamResponse:
    return UpstreamResponse(status_code=status_code, headers=dict(JSON_HEADERS), body=body)


@lru_cache(maxsize=1)
def _metro_centroids() -> dict[str, tuple[float, float]]:
    resolver = GeoResolver.from_dir(_REPO_ROOT / "data" / "geo")
    out: dict[str, tuple[float, float]] = {}
    for zip_code in METRO_ZIPS:
        geo = resolver.lookup_zip(zip_code)
        assert geo is not None and geo.lat is not None and geo.lon is not None
        out[zip_code] = (geo.lat, geo.lon)
    return out


def metro_zip_for(lat: float, lon: float) -> str | None:
    """Return the cassette metro ZIP whose centroid matches ``(lat, lon)``, else ``None``."""
    for zip_code, (c_lat, c_lon) in _metro_centroids().items():
        if math.isclose(lat, c_lat, abs_tol=_CENTROID_TOLERANCE_DEG) and math.isclose(
            lon, c_lon, abs_tol=_CENTROID_TOLERANCE_DEG
        ):
            return zip_code
    return None


def _deep_merge(dst: dict[str, Any], src: dict[str, Any]) -> None:
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            _deep_merge(dst[key], value)
        else:
            dst[key] = copy.deepcopy(value)


# --------------------------------------------------------------------------------------------------
# Audi (omnigraph StockCarSearch)
# --------------------------------------------------------------------------------------------------

AUDI_HOST = "omnigraph.audi.com"
AUDI_DETAIL_VIN = "WA1D4BGF1VA002329"
AUDI_PAGE_SIZE = 48  # page size the 90210 multi-page cassettes were recorded with
_AUDI_SEARCH_CASSETTES = (
    "q6etron_90210_p1.json",
    "q6etron_90210_p2.json",
    "q6etron_90210_p3.json",
    "q6etron_10001_p1.json",
    "q6etron_60601_p1.json",
    "q6etron_33101_p1.json",
    "q6etron_98101_p1.json",
    "rsetrongt_90210_multiyear.json",
)


def _audi_search_cassette(
    criteria: dict[str, list[str]], geo: dict[str, Any], offset: int
) -> str | None:
    """Pick the cassette for one Audi search, or ``None`` when the fake upstream has no stock."""
    key = (criteria.get("carline") or criteria.get("model-range") or [""])[0]
    if key == "rsetrongt":
        return "rsetrongt_90210_multiyear.json"
    if key != "q6etron":
        return None
    zip_code = metro_zip_for(float(geo.get("latitude", 0.0)), float(geo.get("longitude", 0.0)))
    if zip_code == "90210":
        page, rem = divmod(offset, AUDI_PAGE_SIZE)
        return f"q6etron_90210_p{page + 1}.json" if rem == 0 and page < 3 else None
    if zip_code in {"10001", "60601", "33101", "98101"} and offset == 0:
        return f"q6etron_{zip_code}_p1.json"
    return None


@lru_cache(maxsize=1)
def _audi_stock_cars_by_vin() -> dict[str, dict[str, Any]]:
    cars: dict[str, dict[str, Any]] = {}
    for name in _AUDI_SEARCH_CASSETTES:
        doc = json.loads(read_cassette("audi", name))
        for entry in doc["data"]["stockCarSearch"]["results"]["cars"]:
            cars[entry["stockCar"]["vin"]] = entry["stockCar"]
    return cars


def _synthesize_audi_detail(vin: str) -> bytes | None:
    """Overlay one searched vehicle onto the scrubbed detail template (E2E only)."""
    searched = _audi_stock_cars_by_vin().get(vin)
    if searched is None:
        return None
    doc = json.loads(read_cassette("audi", "vin_detail.json"))
    car = doc["data"]["stockCarSearch"]["results"]["cars"][0]["stockCar"]
    _deep_merge(car, {k: v for k, v in searched.items() if v is not None})
    return json.dumps(doc).encode("utf-8")


def register_audi_routes(transport: CassetteTransport, *, synthesize_detail: bool = False) -> None:
    """Route ``omnigraph.audi.com`` search and VIN-detail requests to the scrubbed Audi cassettes.

    ``synthesize_detail`` (E2E only) answers VIN detail for any searched vehicle, not just the one
    recorded detail cassette.
    """

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        variables = (req.json_body or {}).get("variables") or {}
        sp = variables.get("searchParameter") or {}
        criteria = {c["id"]: c["items"] for c in (sp.get("criteria") or [])}

        if "t_vin" in criteria:
            vin = criteria["t_vin"][0]
            if vin == AUDI_DETAIL_VIN:
                return json_response(read_cassette("audi", "vin_detail.json"))
            synthesized = _synthesize_audi_detail(vin) if synthesize_detail else None
            return json_response(synthesized or read_cassette("audi", "vin_not_found.json"))

        name = _audi_search_cassette(
            criteria, sp.get("geo") or {}, int((sp.get("paging") or {}).get("offset", 0))
        )
        return json_response(read_cassette("audi", name or "q6etron_99701_empty.json"))

    transport.register_handler(AUDI_HOST, handler, make="audi")


def register_audi_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Audi (see ``E2E_ROUTE_REGISTRARS``)."""
    register_audi_routes(transport, synthesize_detail=True)


# --------------------------------------------------------------------------------------------------
# BMW (www.bmwusa.com GraphQL: GetInventory / GetInventoryByIdentifier)
# --------------------------------------------------------------------------------------------------

BMW_HOST = "www.bmwusa.com"
BMW_DETAIL_VIN = "WBY63HG07VCY49603"
_BMW_METRO_ZIPS = ("90210", "10001", "60601", "33101", "98101")
# Cassette sources per upstream series code; the 90210 i5 stock was recorded as three 24-row pages.
_BMW_SERIES_CASSETTES: dict[str, tuple[str, ...]] = {
    "i3": ("i3_90210_p1.json",),
    "iX3": ("ix3_90210_p1.json",),
}


def _bmw_series_sources(series: str, zip_code: str) -> tuple[str, ...]:
    if series in _BMW_SERIES_CASSETTES:
        return _BMW_SERIES_CASSETTES[series]
    if series != "i5":
        return ()
    if zip_code == "90210":
        return ("i5_90210_p1.json", "i5_90210_p2.json", "i5_90210_p3.json")
    if zip_code in _BMW_METRO_ZIPS:
        return (f"i5_{zip_code}_p1.json",)
    return ()


def _bmw_inventory(name: str) -> dict[str, Any]:
    doc = json.loads(read_cassette("bmw", name))
    return doc["data"]["getInventory"]


def _bmw_full_inventory(
    series: str, zip_code: str
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return every recorded vehicle row for ``series``/``zip`` plus dealerInfo keyed by centerID."""
    rows: list[dict[str, Any]] = []
    dealers: dict[str, dict[str, Any]] = {}
    for name in _bmw_series_sources(series, zip_code):
        inventory = _bmw_inventory(name)
        rows.extend(inventory["result"])
        for dealer in inventory["dealerInfo"]:
            dealers[str(dealer["centerID"])] = dealer
    return rows, dealers


def _bmw_search_response(variables: dict[str, Any]) -> bytes:
    """Serve one GetInventory page, re-paginating the recorded stock to the requested page size."""
    filt = variables.get("filter") or {}
    paging = variables.get("pagination") or {}
    page_size = max(1, int(paging.get("pageSize", 24)))
    page_index = max(1, int(paging.get("pageIndex", 1)))
    rows, dealers = _bmw_full_inventory(str(filt.get("series", "")), str(variables.get("zip", "")))
    if not rows:
        return read_cassette("bmw", "i5_99701_empty.json")

    total_pages = math.ceil(len(rows) / page_size)
    window = rows[(page_index - 1) * page_size : page_index * page_size]
    used = {str(row["dealerId"]) for row in window}
    inventory = {
        "dealerInfo": [d for code, d in dealers.items() if code in used],
        "numberOfFilteredVehicles": len(rows),
        "pageNumber": page_index,
        "result": window,
        "totalPages": total_pages,
    }
    return json.dumps({"data": {"getInventory": inventory}}).encode("utf-8")


@lru_cache(maxsize=1)
def _bmw_stock_rows_by_vin() -> dict[str, tuple[dict[str, Any], dict[str, Any] | None]]:
    out: dict[str, tuple[dict[str, Any], dict[str, Any] | None]] = {}
    sources = {n for names in _BMW_SERIES_CASSETTES.values() for n in names}
    sources |= {f"i5_{z}_p1.json" for z in _BMW_METRO_ZIPS}
    sources |= {f"i5_90210_p{n}.json" for n in (1, 2, 3)}
    for name in sorted(sources):
        inventory = _bmw_inventory(name)
        dealers = {str(d["centerID"]): d for d in inventory["dealerInfo"]}
        for row in inventory["result"]:
            out[row["vin"]] = (row, dealers.get(str(row["dealerId"])))
    return out


def _synthesize_bmw_detail(vin: str) -> bytes | None:
    """Overlay one searched vehicle (and its dealer) onto the scrubbed detail template (E2E only)."""
    found = _bmw_stock_rows_by_vin().get(vin)
    if found is None:
        return None
    row, dealer = found
    doc = json.loads(read_cassette("bmw", "vin_detail.json"))
    inventory = doc["data"]["getInventoryByIdentifier"]
    _deep_merge(inventory["result"][0], {k: v for k, v in row.items() if v is not None})
    if dealer is not None:
        inventory["dealerInfo"] = [dealer]
    return json.dumps(doc).encode("utf-8")


def register_bmw_routes(transport: CassetteTransport, *, synthesize_detail: bool = False) -> None:
    """Route ``www.bmwusa.com`` GraphQL search and VIN detail to the scrubbed BMW cassettes.

    ``synthesize_detail`` (E2E only) answers VIN detail for any searched vehicle, not just the one
    recorded detail cassette.
    """

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        variables = body.get("variables") or {}
        if body.get("operationName") == "GetInventoryByIdentifier":
            vin = str(variables.get("identifier", ""))
            if vin == BMW_DETAIL_VIN:
                return json_response(read_cassette("bmw", "vin_detail.json"))
            synthesized = _synthesize_bmw_detail(vin) if synthesize_detail else None
            return json_response(synthesized or read_cassette("bmw", "vin_not_found.json"))
        return json_response(_bmw_search_response(variables))

    transport.register_handler(BMW_HOST, handler, make="bmw")


def register_bmw_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for BMW (see ``E2E_ROUTE_REGISTRARS``)."""
    register_bmw_routes(transport, synthesize_detail=True)


# Volkswagen (GSL discovery and onehub BFF search/detail)
VW_DISCOVERY_HOST = "www.vw.com"
VW_BFF_HOST = "v3-128-1.gsl.feature-app.io"
VW_DETAIL_KEY = "VVNBMjI1MDdWVzI2MDA5MA="
_VW_PAGE_COUNTS = {"90210": 5, "10001": 1, "60601": 1, "33101": 3, "98101": 2}


def _vw_search_cassette(model: str, zip_code: str | None, page: int) -> str:
    if model == "BQII" and zip_code == "85711" and page == 1:
        return "idbuzz_85711_p1.json"
    if (
        model == "BQIE"
        and zip_code is not None
        and zip_code in _VW_PAGE_COUNTS
        and 1 <= page <= _VW_PAGE_COUNTS[zip_code]
    ):
        return f"id4_{zip_code}_p{page}.json"
    return "id4_99701_empty.json"


@lru_cache(maxsize=1)
def _vw_stock_by_key() -> dict[str, dict[str, Any]]:
    names = [
        f"id4_{zip_code}_p{page}.json"
        for zip_code, count in _VW_PAGE_COUNTS.items()
        for page in range(1, count + 1)
    ]
    names.append("idbuzz_85711_p1.json")
    cars: dict[str, dict[str, Any]] = {}
    for name in names:
        for car in json.loads(read_cassette("volkswagen", name))["cars"]:
            cars[car["key"]] = car
    return cars


def register_volkswagen_routes(
    transport: CassetteTransport, *, synthesize_detail: bool = False
) -> None:
    """Replay scrubbed VW discovery, search, and vehicle detail responses."""

    def discovery(_req: UpstreamRequest) -> UpstreamResponse:
        return UpstreamResponse(
            200,
            {"content-type": "text/html; charset=utf-8"},
            read_cassette("volkswagen", "discovery_inventory.html"),
        )

    def bff(req: UpstreamRequest) -> UpstreamResponse:
        parsed = urlsplit(req.url)
        params = parse_qs(parsed.query)
        if parsed.path == "/bff/car/get":
            key = params.get("key", [""])[0]
            if key == VW_DETAIL_KEY:
                return json_response(read_cassette("volkswagen", "vin_detail.json"))
            car = _vw_stock_by_key().get(key) if synthesize_detail else None
            if car is not None:
                detail = json.loads(read_cassette("volkswagen", "vin_detail.json"))
                _deep_merge(detail, car)
                return json_response(json.dumps(detail).encode("utf-8"))
            return json_response(read_cassette("volkswagen", "vin_not_found.json"), status_code=500)

        if parsed.path == "/bff/car/search":
            lat, lon, _radius = params["t_geo"][0].split(",")
            name = _vw_search_cassette(
                params["t_model"][0], metro_zip_for(float(lat), float(lon)), int(params["page"][0])
            )
            return json_response(read_cassette("volkswagen", name))
        raise ValueError(f"Unexpected Volkswagen BFF route: {parsed.path}")

    transport.register_handler(VW_DISCOVERY_HOST, discovery, make="volkswagen")
    transport.register_handler(VW_BFF_HOST, bff, make="volkswagen")


def register_volkswagen_e2e_routes(transport: CassetteTransport) -> None:
    """Replay detail for all recorded search results on the offline E2E server."""
    register_volkswagen_routes(transport, synthesize_detail=True)


# --------------------------------------------------------------------------------------------------
# Mercedes-Benz (nafta-service.mbusa.com combined/vehicles/search & new/vehicles/lookup/vin)
# --------------------------------------------------------------------------------------------------

MERCEDES_BENZ_HOST = "nafta-service.mbusa.com"
MERCEDES_BENZ_DETAIL_VIN = "W1KFJ1DB4VJ094870"

_MB_SEARCH_CASSETTES: tuple[str, ...] = (
    "cla_electric_90210_p1.json",
    "cla_electric_90210_p2.json",
    "glc_electric_90210_p1.json",
    "g_580_eq_90210_p1.json",
    "eqs_sedan_90210_p1.json",
)


@lru_cache(maxsize=1)
def _mb_cla_p1_token() -> str:
    doc = json.loads(read_cassette("mercedes-benz", "cla_electric_90210_p1.json"))
    token = doc["result"]["pagedVehicles"]["paging"].get("nextPageToken")
    assert isinstance(token, str) and token
    return token


@lru_cache(maxsize=1)
def _mb_stock_by_vin() -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for name in _MB_SEARCH_CASSETTES:
        doc = json.loads(read_cassette("mercedes-benz", name))
        for rec in doc["result"]["pagedVehicles"]["records"]:
            vin = str(rec.get("vin") or "").upper()
            if vin:
                records[vin] = rec
    return records


def _mb_search_cassette_bytes(params: dict[str, str]) -> bytes:
    """Serve one scrubbed MBUSA search cassette, clearing `nextPageToken` past recorded pages."""
    zip_code = params.get("zip", "")
    mb_class = params.get("class", "").upper()
    body_style = params.get("bodyStyle", "").upper()
    token = params.get("nextPageToken", "")

    if zip_code != "90210":
        return read_cassette("mercedes-benz", "cla_electric_99701_empty.json")

    if mb_class == "CLA" and body_style in ("", "SDN"):
        if not token:
            return read_cassette("mercedes-benz", "cla_electric_90210_p1.json")
        if token == _mb_cla_p1_token():
            # Page 2 cassette is the last recorded CLA page; clear nextPageToken so finite
            # sequential pagination terminates cleanly at 2 pages without needing page 3.
            doc = json.loads(read_cassette("mercedes-benz", "cla_electric_90210_p2.json"))
            doc["result"]["pagedVehicles"]["paging"]["nextPageToken"] = None
            return json.dumps(doc).encode("utf-8")
        return read_cassette("mercedes-benz", "cla_electric_99701_empty.json")

    single_page_map: dict[tuple[str, str], str] = {
        ("GLC", "SUV"): "glc_electric_90210_p1.json",
        ("G", "SUV"): "g_580_eq_90210_p1.json",
        ("EQS", "SDN"): "eqs_sedan_90210_p1.json",
    }
    cassette = single_page_map.get((mb_class, body_style))
    if cassette is not None and not token:
        doc = json.loads(read_cassette("mercedes-benz", cassette))
        doc["result"]["pagedVehicles"]["paging"]["nextPageToken"] = None
        return json.dumps(doc).encode("utf-8")

    return read_cassette("mercedes-benz", "cla_electric_99701_empty.json")


def _synthesize_mb_detail(vin: str) -> bytes | None:
    """Overlay one searched MBUSA record onto the scrubbed VIN-detail template (E2E only)."""
    searched = _mb_stock_by_vin().get(vin)
    if searched is None:
        return None
    doc = json.loads(read_cassette("mercedes-benz", "vin_detail.json"))
    veh = doc["result"]["vehicle"]
    _deep_merge(veh, {k: v for k, v in searched.items() if v is not None})
    return json.dumps(doc).encode("utf-8")


def register_mercedes_benz_routes(
    transport: CassetteTransport,
    *,
    synthesize_detail: bool = False,
    preserve_p2_token: bool = False,
) -> None:
    """Route ``nafta-service.mbusa.com`` search and VIN-detail requests to scrubbed MBUSA cassettes.

    ``synthesize_detail`` (E2E only) answers VIN detail for any searched vehicle, not just the one
    recorded detail cassette. ``preserve_p2_token`` keeps the raw p2 cursor for cap-overflow tests.
    """

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        parsed = urlsplit(req.url)
        params = dict(req.params or {})
        if parsed.query:
            for k, vals in parse_qs(parsed.query).items():
                if vals and k not in params:
                    params[k] = vals[0]

        if parsed.path.endswith("/new/vehicles/lookup/vin"):
            vin = params.get("vin", "").upper()
            if vin == MERCEDES_BENZ_DETAIL_VIN:
                return json_response(read_cassette("mercedes-benz", "vin_detail.json"))
            synthesized = _synthesize_mb_detail(vin) if synthesize_detail else None
            if synthesized is not None:
                return json_response(synthesized)
            return json_response(
                read_cassette("mercedes-benz", "vin_not_found.json"), status_code=500
            )

        if parsed.path.endswith("/combined/vehicles/search"):
            if (
                preserve_p2_token
                and params.get("class", "").upper() == "CLA"
                and params.get("nextPageToken") == _mb_cla_p1_token()
            ):
                return json_response(read_cassette("mercedes-benz", "cla_electric_90210_p2.json"))
            return json_response(_mb_search_cassette_bytes(params))

        raise ValueError(f"Unexpected Mercedes-Benz route: {parsed.path}")

    transport.register_handler(MERCEDES_BENZ_HOST, handler, make="mercedes-benz")


def register_mercedes_benz_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Mercedes-Benz (see ``E2E_ROUTE_REGISTRARS``)."""
    register_mercedes_benz_routes(transport, synthesize_detail=True)


# --------------------------------------------------------------------------------------------------
# Subaru (www.subaru.com dealer distance lookup, retailerinventory/v2 and vehiclebyvin detail)
# --------------------------------------------------------------------------------------------------

SUBARU_HOST = "www.subaru.com"
SUBARU_DETAIL_VIN = "JTMBEAGC6VA001543"

_SUBARU_INVENTORY_CASSETTES: dict[str, str] = {
    "SOL": "solterra_90210_r50_inventory.json",
    "TSK": "trailseeker_90210_r50_inventory.json",
    "UNC": "uncharted_90210_r50_inventory.json",
}


@lru_cache(maxsize=1)
def _subaru_stock_by_vin() -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for name in _SUBARU_INVENTORY_CASSETTES.values():
        doc = json.loads(read_cassette("subaru", name))
        for rec in doc["pagedListWrapper"]["items"]:
            vin = str(rec.get("vinNumber") or "").upper()
            if vin:
                records[vin] = rec
    return records


def _subaru_inventory_bytes(body: dict[str, Any]) -> bytes:
    """Serve a recorded model page narrowed to the requested ``dealerCode`` list (like upstream)."""
    cassette = _SUBARU_INVENTORY_CASSETTES.get(str(body.get("models") or "").upper())
    if cassette is None:
        raise ValueError(f"Unexpected Subaru model code: {body.get('models')!r}")
    requested = {c.strip() for c in str(body.get("dealerCode") or "").split(",") if c.strip()}
    doc = json.loads(read_cassette("subaru", cassette))
    wrapper = doc["pagedListWrapper"]
    wrapper["items"] = [i for i in wrapper["items"] if i.get("dealerCode") in requested]
    wrapper["pager"]["totalItems"] = len(wrapper["items"])
    wrapper["pager"]["totalPages"] = 1
    return json.dumps(doc).encode("utf-8")


def _synthesize_subaru_detail(vin: str) -> bytes | None:
    """Overlay one searched Subaru record onto the scrubbed VIN-detail template (E2E only)."""
    searched = _subaru_stock_by_vin().get(vin)
    if searched is None:
        return None
    doc = json.loads(read_cassette("subaru", "vin_detail.json"))
    doc.update({k: v for k, v in searched.items() if v is not None and k != "options"})
    return json.dumps(doc).encode("utf-8")


def register_subaru_routes(
    transport: CassetteTransport, *, synthesize_detail: bool = False
) -> None:
    """Route ``www.subaru.com`` dealer lookup, inventory POST and VIN detail to scrubbed cassettes.

    ``synthesize_detail`` (E2E only) answers VIN detail for any searched vehicle, not just the one
    recorded detail cassette.
    """

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        path = urlsplit(req.url).path
        if path.endswith("/services/dealers/distances/by/zipcode"):
            zip_code = (req.params or {}).get("zipcode", "")
            name = (
                "dealers_90210_r50.json" if zip_code == "90210" else "dealers_99950_r25_empty.json"
            )
            return json_response(read_cassette("subaru", name))

        if path.endswith("/services/graphql/retailerinventory/v2"):
            return json_response(_subaru_inventory_bytes(req.json_body or {}))

        if "/services/graphql/vehiclebyvin/details/" in path:
            vin = path.rsplit("/", 1)[-1].upper()
            if vin == SUBARU_DETAIL_VIN:
                return json_response(read_cassette("subaru", "vin_detail.json"))
            synthesized = _synthesize_subaru_detail(vin) if synthesize_detail else None
            if synthesized is not None:
                return json_response(synthesized)
            return UpstreamResponse(
                status_code=500,
                headers={"content-type": "text/html; charset=utf-8"},
                body=AEM_UNKNOWN_VIN_HTML,
            )

        raise ValueError(f"Unexpected Subaru route: {path}")

    transport.register_handler(SUBARU_HOST, handler, make="subaru")


def register_subaru_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Subaru (see ``E2E_ROUTE_REGISTRARS``)."""
    register_subaru_routes(transport, synthesize_detail=True)
