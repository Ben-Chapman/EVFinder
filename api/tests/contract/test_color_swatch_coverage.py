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

"""Every named paint and upholstery color in the recorded cassettes resolves to a swatch.

The web draws a hatched "not listed" chip when a color has a name but no swatch hex, so a
named color without one ships as a broken chip. This sweep parses every recorded search and
VIN-detail cassette of every catalog make through its registered adapter, for every model of
that make, and runs each vehicle through ``normalize_vehicle_core`` (the code both the search
and VIN routes use). A new make is covered as soon as its cassettes land.

Search responses that need a companion response are also parsed together with it: GM
``*facets*.json`` after a page, and Subaru ``dealers_*.json`` before an inventory page.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from evfinder.adapters.base import Adapter, AdapterQuery, RawVehicle
from evfinder.adapters.registry import build_default_adapters
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_vehicle_core
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamResponse
from tests.support.cassettes import CASSETTES_ROOT

_REPO_ROOT = Path(__file__).resolve().parents[3]
_VIN_RE = re.compile(rb"\b[A-HJ-NPR-Z0-9]{17}\b")
_CONFIG_ID_RE = re.compile(rb'"configId"\s*:\s*"([0-9a-f]{32})"')


@dataclass(frozen=True, slots=True)
class _Color:
    field: str
    name: str
    swatch_hex: str | None
    cassette: str


def _response(path: Path) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=200,
        headers={"content-type": "application/json"},
        body=path.read_bytes(),
    )


def _search_bundles(make_dir: Path) -> Iterator[tuple[Path, ...]]:
    files = sorted(make_dir.glob("*.json"))
    facets = [f for f in files if "facets" in f.name]
    dealers = [f for f in files if f.name.startswith("dealers_")]
    for f in files:
        if "detail" in f.name or f in facets or f in dealers:
            continue
        yield (f,)
        for c in facets:
            yield (f, c)
        for d in dealers:
            yield (d, f)


def _parse_search(
    adapter: Adapter,
    model: CatalogModel,
    catalog: Catalog,
    geo: GeoResolver,
    bundle: tuple[Path, ...],
) -> tuple[RawVehicle, ...]:
    query = AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip="90210",
        radius_mi=100,
        geo=geo.lookup_zip("90210") if adapter.capabilities.needs_geo else None,
    )
    try:
        return adapter.parse([_response(p) for p in bundle], query).vehicles
    except Exception:  # noqa: BLE001 - error, empty and other-shape cassettes add no colors
        return ()


def _parse_detail(adapter: Adapter, model: CatalogModel, path: Path) -> RawVehicle | None:
    body = path.read_bytes()
    vin_match = _VIN_RE.search(body)
    if vin_match is not None:
        listing_id = vin_match.group().decode()
    elif (cfg_match := _CONFIG_ID_RE.search(body)) is not None:
        listing_id = cfg_match.group(1).decode()
    else:
        return None
    ref: dict[str, Any] = {"model_slug": model.slug}
    if model.supported_years:
        ref["model_year"] = model.supported_years[-1]
    try:
        detail = adapter.parse_detail(listing_id, _response(path), ref=ref, model=model)
    except Exception:  # noqa: BLE001 - not-found and error cassettes add no colors
        return None
    return detail.vehicle


def _colors(
    make: CatalogMake, adapter: Adapter, catalog: Catalog, geo: GeoResolver
) -> list[_Color]:
    make_dir = CASSETTES_ROOT / make.slug
    found: dict[tuple[str, str, str | None], _Color] = {}
    for model in make.models:
        sources: list[tuple[str, RawVehicle]] = []
        for bundle in _search_bundles(make_dir):
            label = " + ".join(p.name for p in bundle)
            sources += [(label, v) for v in _parse_search(adapter, model, catalog, geo, bundle)]
        for path in sorted(make_dir.glob("*detail*.json")):
            vehicle = _parse_detail(adapter, model, path)
            if vehicle is not None:
                sources.append((path.name, vehicle))
        for label, raw in sources:
            core = normalize_vehicle_core(raw=raw, make=make, model=model, dealer_code=None)
            for field, name, swatch in (
                ("exterior", core.exterior_color, core.exterior_swatch_hex),
                ("interior", core.interior_color, core.interior_swatch_hex),
            ):
                if name:
                    found.setdefault((field, name, swatch), _Color(field, name, swatch, label))
    return list(found.values())


_CATALOG = load_catalog(_REPO_ROOT / "catalog")
_ADAPTERS = {a.id: a for a in build_default_adapters(Settings(env="test", edge_auth_enabled=False))}
_MAKES = [m for m in _CATALOG.makes if m.adapter in _ADAPTERS]


@pytest.fixture(scope="module")
def geo() -> GeoResolver:
    return GeoResolver.from_dir(_REPO_ROOT / "data" / "geo")


def test_every_registered_adapter_has_a_catalog_make() -> None:
    covered = {m.adapter for m in _MAKES}
    assert covered == set(_ADAPTERS), f"adapters with no catalog make: {set(_ADAPTERS) - covered}"


@pytest.mark.parametrize("make", _MAKES, ids=lambda m: m.slug)
def test_every_named_color_has_a_swatch(make: CatalogMake, geo: GeoResolver) -> None:
    assert make.adapter is not None
    colors = _colors(make, _ADAPTERS[make.adapter], _CATALOG, geo)
    assert colors, f"{make.slug}: no colors parsed from api/tests/contract/cassettes/{make.slug}/"
    missing = sorted(
        {f"{c.field} {c.name!r} ({c.cassette})" for c in colors if c.swatch_hex is None}
    )
    assert not missing, (
        f"{make.slug}: named colors with no swatch (shown as a hatched chip):\n  "
        + "\n  ".join(missing)
    )
