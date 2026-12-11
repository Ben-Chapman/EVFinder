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

"""Offline GM AEC cassette routing shared by integration tests and the E2E fixture server.

One :class:`GmMakeCassettes` bundle per brand (Chevrolet, GMC, Cadillac) maps recorded AEC search,
facets and detail cassettes to requests by model/series filter, ZIP and pagination mode, so the same
replay serves `CassetteTransport` call-budget assertions and Playwright journeys (MFR-CHE/GMC/CAD).

Pagination replay mirrors the adapter contract: page 1 has no cursor, page 2 carries
``pagination.nextPageToken`` and pages 3..N carry ``pagination.from`` (``(page - 1) * size``).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from functools import cache
from typing import Any

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette

# ZIPs used by offline sentinels: every GM brand answers these deterministically.
ERROR_ZIP = "99950"
EMPTY_ZIPS = frozenset({"99701", "00501"})
RECORDED_ZIP = "90210"

_JSON_HEADERS = {"content-type": "application/json"}


@dataclass(frozen=True, slots=True)
class GmModelCassettes:
    """Recorded 90210 sequence for one upstream (model, series) partition."""

    model: str
    series: str | None
    search_pages: tuple[str, ...]
    facets: str


@dataclass(frozen=True, slots=True)
class GmMakeCassettes:
    """Recorded cassette bundle for one GM brand host."""

    make: str
    host: str
    models: tuple[GmModelCassettes, ...]
    # Single-page metro cassettes `<metro_prefix>_<zip>_p1.json` recorded for `metro_model`.
    metro_model: str
    metro_prefix: str
    metro_zips: tuple[str, ...]
    error_cassette: str
    empty_cassette: str
    not_found_cassette: str
    # VIN -> detail cassette; the first entry is the synthesis template for permissive (E2E) mode.
    details: tuple[tuple[str, str], ...]


CHEVROLET_CASSETTES = GmMakeCassettes(
    make="chevrolet",
    host="www.chevrolet.com",
    models=(
        GmModelCassettes("bolt", None, ("bolt_90210_p1.json",), "bolt_90210_facets.json"),
        GmModelCassettes(
            "equinox ev",
            None,
            ("equinox_ev_90210_p1.json", "equinox_ev_90210_p2.json"),
            "equinox_ev_90210_facets.json",
        ),
        GmModelCassettes(
            "silverado ev",
            None,
            ("silverado_ev_90210_p1.json", "silverado_ev_90210_p2.json"),
            "silverado_ev_90210_facets.json",
        ),
    ),
    metro_model="equinox ev",
    metro_prefix="equinox_ev",
    metro_zips=("10001", "33101", "59001", "60601", "98101"),
    error_cassette="upstream_error_400.json",
    empty_cassette="equinox_ev_empty_99701.json",
    not_found_cassette="vin_not_found.json",
    details=(("3GN7DMRP0TS193541", "equinox_ev_vin_detail.json"),),
)


GMC_CASSETTES = GmMakeCassettes(
    make="gmc",
    host="www.gmc.com",
    models=(
        GmModelCassettes(
            "hummer ev pickup",
            None,
            (
                "hummer_ev_pickup_90210_p1.json",
                "hummer_ev_pickup_90210_p2.json",
                "hummer_ev_pickup_90210_p3.json",
            ),
            "hummer_ev_pickup_90210_facets.json",
        ),
        GmModelCassettes(
            "sierra ev", None, ("sierra_ev_90210_p1.json",), "sierra_ev_90210_facets.json"
        ),
    ),
    metro_model="sierra ev",
    metro_prefix="sierra_ev",
    metro_zips=("10001", "33101", "59001", "60601", "98101"),
    error_cassette="upstream_error_400.json",
    empty_cassette="sierra_ev_empty_99701.json",
    not_found_cassette="vin_not_found.json",
    details=(("1GT4EBDD5TU601848", "hummer_ev_pickup_vin_detail.json"),),
)

CADILLAC_CASSETTES = GmMakeCassettes(
    make="cadillac",
    host="www.cadillac.com",
    models=(
        GmModelCassettes(
            "escalade iql",
            None,
            ("escalade_iql_90210_p1.json",),
            "escalade_iql_90210_facets.json",
        ),
        GmModelCassettes("lyriq", None, ("lyriq_90210_p1.json",), "lyriq_90210_facets.json"),
        GmModelCassettes(
            "lyriq",
            "V-Series",
            ("lyriq_v_90210_p1.json", "lyriq_v_90210_p2.json"),
            "lyriq_v_90210_facets.json",
        ),
        GmModelCassettes(
            "optiq", "V-Series", ("optiq_v_90210_p1.json",), "optiq_v_90210_facets.json"
        ),
    ),
    metro_model="lyriq",
    metro_prefix="lyriq",
    metro_zips=("10001", "33101", "59001", "60601", "98101"),
    error_cassette="upstream_error_400.json",
    empty_cassette="lyriq_empty_99701.json",
    not_found_cassette="vin_not_found.json",
    details=(
        ("1GYKPURK5VZ305779", "lyriq_vin_detail.json"),
        ("1GYXPZRL0VZ600297", "lyriq_v_vin_detail.json"),
    ),
)


@cache
def _load(make: str, filename: str) -> dict[str, Any]:
    return json.loads(read_cassette(make, filename).decode("utf-8"))


def _dump(doc: Any) -> bytes:
    return json.dumps(doc).encode("utf-8")


def _consistent_sequence(make: str, files: tuple[str, ...]) -> list[dict[str, Any]]:
    """Return deep-copied page docs whose ``count`` equals the hits actually recorded.

    Real cassettes record only the leading pages of large result sets; patching ``count`` to the
    recorded total and dropping the last page's cursor yields a self-consistent offline sequence
    (``len(vehicles) == count``) without inventing any vehicle.
    """
    pages = [copy.deepcopy(_load(make, name)) for name in files]
    total = sum(len(p["data"]["hits"]) for p in pages)
    for idx, page in enumerate(pages):
        data = page["data"]
        data["count"] = total
        if idx == len(pages) - 1:
            data["pagination"] = {"size": len(data["hits"])}
    return pages


def page_index(pagination: dict[str, Any]) -> int:
    if pagination.get("nextPageToken"):
        return 1
    offset = pagination.get("from")
    size = int(pagination.get("size") or 20)
    if isinstance(offset, int) and offset > 0:
        return offset // size
    return 0


def _ok(doc: Any) -> UpstreamResponse:
    return UpstreamResponse(status_code=200, headers=dict(_JSON_HEADERS), body=_dump(doc))


def _raw(status: int, make: str, filename: str) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status, headers=dict(_JSON_HEADERS), body=read_cassette(make, filename)
    )


class _GmRoutes:
    """Dispatches one brand's recorded AEC cassettes by request shape."""

    def __init__(self, bundle: GmMakeCassettes, *, permissive: bool) -> None:
        self._b = bundle
        self._permissive = permissive
        self._by_vin: dict[str, dict[str, Any]] | None = None

    # -- helpers -------------------------------------------------------------------------------
    def _model_entry(self, body: dict[str, Any]) -> GmModelCassettes | None:
        filters = body.get("filters") or {}
        models = (filters.get("model") or {}).get("values") or []
        series_vals = (filters.get("series") or {}).get("values") or []
        model = models[0] if models else None
        series = series_vals[0] if series_vals else None
        for entry in self._b.models:
            if entry.model == model and entry.series == series:
                return entry
        return None

    def _miss(self, req: UpstreamRequest) -> UpstreamResponse:
        if self._permissive:
            return _raw(200, self._b.make, self._b.empty_cassette)
        raise AssertionError(
            f"Unmapped {self._b.make} AEC cassette request: {req.url} {req.json_body}"
        )

    def _inventory_by_vin(self) -> dict[str, dict[str, Any]]:
        if self._by_vin is None:
            by_vin: dict[str, dict[str, Any]] = {}
            files = [f for m in self._b.models for f in m.search_pages]
            files += [f"{self._b.metro_prefix}_{z}_p1.json" for z in self._b.metro_zips]
            for name in files:
                for hit in _load(self._b.make, name)["data"]["hits"]:
                    by_vin[str(hit["id"]).upper()] = hit
            self._by_vin = by_vin
        return self._by_vin

    # -- request kinds -------------------------------------------------------------------------
    def _search(self, req: UpstreamRequest, body: dict[str, Any]) -> UpstreamResponse:
        zip_code = str(((body.get("filters") or {}).get("geo") or {}).get("zipCode") or "")
        if zip_code == ERROR_ZIP:
            return _raw(400, self._b.make, self._b.error_cassette)
        if zip_code in EMPTY_ZIPS:
            return _raw(200, self._b.make, self._b.empty_cassette)
        entry = self._model_entry(body)
        if entry is None:
            return self._miss(req)
        if zip_code == RECORDED_ZIP:
            pages = _consistent_sequence(self._b.make, entry.search_pages)
            idx = page_index(body.get("pagination") or {})
            if idx >= len(pages):
                return self._miss(req)
            return _ok(pages[idx])
        if entry.model == self._b.metro_model and zip_code in self._b.metro_zips:
            page = _consistent_sequence(
                self._b.make, (f"{self._b.metro_prefix}_{zip_code}_p1.json",)
            )[0]
            return _ok(page)
        return self._miss(req)

    def _facets(self, req: UpstreamRequest, body: dict[str, Any]) -> UpstreamResponse:
        entry = self._model_entry(body)
        if entry is None:
            return self._miss(req)
        return _ok(_load(self._b.make, entry.facets))

    def _detail(self, body: dict[str, Any]) -> UpstreamResponse:
        vin = str(body.get("vin") or "").upper()
        for known_vin, cassette in self._b.details:
            if vin == known_vin:
                return _raw(200, self._b.make, cassette)
        inv = self._inventory_by_vin().get(vin)
        if self._permissive and inv is not None:
            return _ok(self._synthesize_detail(vin, inv))
        return _raw(404, self._b.make, self._b.not_found_cassette)

    def _synthesize_detail(self, vin: str, inv: dict[str, Any]) -> dict[str, Any]:
        doc = copy.deepcopy(_load(self._b.make, self._b.details[0][1]))
        data = doc["data"]
        data["id"] = vin
        for key in ("year", "dealer", "pricing", "status", "stockDetails", "variant", "driveType"):
            if key in inv:
                data[key] = copy.deepcopy(inv[key])
        return doc

    def __call__(self, req: UpstreamRequest) -> UpstreamResponse:
        body = req.json_body or {}
        if req.url.endswith("/vehicles/search"):
            return self._search(req, body)
        if req.url.endswith("/vehicles/facets"):
            return self._facets(req, body)
        if req.url.endswith("/vehicles/detail"):
            return self._detail(body)
        raise AssertionError(f"Unexpected {self._b.make} upstream request: {req.method} {req.url}")


def register_gm_make_routes(
    transport: CassetteTransport, bundle: GmMakeCassettes, *, permissive: bool = False
) -> None:
    """Attach ``bundle``'s offline AEC replay to ``transport`` with make attribution.

    ``permissive`` (E2E) answers unmapped model/ZIP searches with an empty result and synthesizes
    VIN detail for any recorded inventory VIN; strict mode (integration) fails on unmapped requests.
    """
    transport.register_handler(
        bundle.host, _GmRoutes(bundle, permissive=permissive), make=bundle.make
    )


def register_cadillac_e2e_routes(transport: CassetteTransport) -> None:
    """Playwright fixture-server registrar for Cadillac (permissive replay)."""
    register_gm_make_routes(transport, CADILLAC_CASSETTES, permissive=True)


def register_chevrolet_e2e_routes(transport: CassetteTransport) -> None:
    """Playwright fixture-server registrar for Chevrolet (permissive replay)."""
    register_gm_make_routes(transport, CHEVROLET_CASSETTES, permissive=True)


def register_gmc_e2e_routes(transport: CassetteTransport) -> None:
    """Playwright fixture-server registrar for GMC (permissive replay)."""
    register_gm_make_routes(transport, GMC_CASSETTES, permissive=True)
