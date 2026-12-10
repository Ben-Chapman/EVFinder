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

"""Offline GM AEC cassette contract tests, one recorded brand at a time.

Every cassette recorded for a brand replays through the real app and validates against
``api.schema.json`` ([TST-003], [MFR-CHE], [MFR-GMC], [MFR-CAD], [RES-001], [RES-009], [API-003],
[API-004], [UPS-011]).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from evfinder.catalog.models import Catalog
from tests.conftest import schema_validator
from tests.support.gm_cassettes import (
    CADILLAC_CASSETTES,
    CHEVROLET_CASSETTES,
    GMC_CASSETTES,
    GmMakeCassettes,
    GmModelCassettes,
    _load,
)
from tests.support.gm_harness import gm_harness

UNLISTED_VIN = "1G000000000000000"
GM_BUNDLES = (CHEVROLET_CASSETTES, GMC_CASSETTES, CADILLAC_CASSETTES)

pytestmark = pytest.mark.parametrize("bundle", GM_BUNDLES, ids=lambda b: b.make)


def _with_every_model_enabled(catalog: Catalog, make_slug: str) -> Catalog:
    """Replay all recorded model partitions independently of catalog availability."""
    make = catalog.make(make_slug)
    assert make is not None
    models = tuple(replace(m, enabled=True, notice=None) for m in make.models)
    return replace(
        catalog, makes=tuple(replace(m, models=models) if m is make else m for m in catalog.makes)
    )


def _slug_for(catalog: Catalog, bundle: GmMakeCassettes, entry: GmModelCassettes) -> str:
    """The catalog model whose ``upstream`` block selects this recorded (model, series) partition."""
    make = catalog.make(bundle.make)
    assert make is not None
    [model] = [
        m
        for m in make.models
        if m.upstream.get("model") == entry.model and m.upstream.get("series") == entry.series
    ]
    return model.slug


def _entry_for_vin(bundle: GmMakeCassettes, vin: str) -> GmModelCassettes:
    """The recorded partition whose 90210 pages list ``vin`` (so a slug can be resolved for it)."""
    [entry] = [
        e for e in bundle.models if any(vin in _vins(bundle, name) for name in e.search_pages)
    ]
    return entry


def _vins(bundle: GmMakeCassettes, filename: str) -> set[str]:
    return {str(h["id"]).upper() for h in _load(bundle.make, filename)["data"]["hits"]}


def _recorded_hits(bundle: GmMakeCassettes, filenames: tuple[str, ...]) -> int:
    return sum(len(_vins(bundle, name)) for name in filenames)


async def test_recorded_search_sequences_validate_and_return_every_reported_vehicle(
    bundle: GmMakeCassettes, catalog: Catalog, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(bundle, catalog=_with_every_model_enabled(catalog, bundle.make)) as h:
        for entry in bundle.models:
            slug = _slug_for(catalog, bundle, entry)
            h.transport.reset_counts()
            res = await h.client.get(f"/api/v1/inventory/{bundle.make}/{slug}?zip=90210&radius=250")
            assert res.status_code == 200, slug
            data = res.json()
            validator.validate(data)
            assert data["meta"]["complete"] is True and data["meta"]["warnings"] == [], slug
            assert (
                data["meta"]["returned"] == data["meta"]["totalReported"] == len(data["vehicles"])
            )
            assert len(data["vehicles"]) == _recorded_hits(bundle, entry.search_pages), slug
            assert len(h.searches(bundle.make)) == len(entry.search_pages), slug


async def test_recorded_metro_and_rural_cassettes_validate(
    bundle: GmMakeCassettes, catalog: Catalog, api_schema: dict[str, Any]
) -> None:
    """UPS-011: each recorded metro and the rural ZIP replay into a schema-valid non-empty result.

    The rural dealers sit up to 143 mi from the 59001 centroid, so the widest radius is replayed.
    """
    validator = schema_validator(api_schema, "InventoryResponse")
    metro = next(e for e in bundle.models if e.model == bundle.metro_model)
    slug = _slug_for(catalog, bundle, metro)
    async with gm_harness(bundle) as h:
        for zip_code in bundle.metro_zips:
            res = await h.client.get(
                f"/api/v1/inventory/{bundle.make}/{slug}?zip={zip_code}&radius=250"
            )
            assert res.status_code == 200, zip_code
            data = res.json()
            validator.validate(data)
            assert len(data["vehicles"]) >= 1 and data["dealers"], zip_code


async def test_empty_upstream_error_detail_and_not_found_cassettes(
    bundle: GmMakeCassettes, catalog: Catalog, api_schema: dict[str, Any]
) -> None:
    validator = schema_validator(api_schema, "InventoryResponse")
    error_validator = schema_validator(api_schema, "ErrorEnvelope")
    detail_validator = schema_validator(api_schema, "VinDetailResponse")
    async with gm_harness(bundle, catalog=_with_every_model_enabled(catalog, bundle.make)) as h:
        empty = await h.client.get(
            f"/api/v1/inventory/{bundle.make}/{_slug_for(catalog, bundle, bundle.models[0])}"
            "?zip=99701&radius=10"
        )
        assert empty.status_code == 200
        validator.validate(empty.json())
        assert empty.json()["vehicles"] == []

        upstream_error = await h.client.get(
            f"/api/v1/inventory/{bundle.make}/{_slug_for(catalog, bundle, bundle.models[0])}"
            "?zip=99950&radius=10"
        )
        assert upstream_error.status_code == 502
        error_validator.validate(upstream_error.json())

        for vin, _ in bundle.details:
            det = await h.client.get(f"/api/v1/vin/{bundle.make}/{vin}")
            assert det.status_code == 200, vin
            detail = det.json()
            detail_validator.validate(detail)
            listing = detail["listing"]
            assert listing["vin"] == vin
            assert listing["modelSlug"] == _slug_for(catalog, bundle, _entry_for_vin(bundle, vin))
            assert ("Drivetrain & range", "EPA Est. Range") in {
                (i["section"], i["label"]) for i in detail["items"]
            }

        missing = await h.client.get(f"/api/v1/vin/{bundle.make}/{UNLISTED_VIN}")
        assert missing.status_code == 404
        error_validator.validate(missing.json())
        assert missing.json()["error"]["code"] == "VIN_NOT_LISTED"
