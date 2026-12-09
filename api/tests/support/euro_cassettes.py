"""Offline cassette routing for the European makes (Audi, BMW, Volkswagen).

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

from evfinder.normalize.geo import GeoResolver
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

_REPO_ROOT = Path(__file__).resolve().parents[3]

# ZIPs with recorded cassettes; the geo-searching makes identify the searched ZIP by its centroid.
METRO_ZIPS: tuple[str, ...] = ("90210", "10001", "60601", "33101", "98101", "85711")
_CENTROID_TOLERANCE_DEG = 0.02

JSON_HEADERS = {"content-type": "application/json"}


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
