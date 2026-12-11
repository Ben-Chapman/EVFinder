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

"""Unit tests for schemas and JSON Schema export ([RES-001], [API-003], [API-004], [API-005])."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evfinder.schemas import export, models


def test_committed_api_schema_is_up_to_date() -> None:
    assert export.main(["--check"]) == 0
    parsed = json.loads(export.SCHEMA_PATH.read_text(encoding="utf-8"))
    for root in (
        "CatalogResponse",
        "InventoryResponse",
        "VinDetailResponse",
        "ErrorEnvelope",
        "VersionResponse",
    ):
        assert root in parsed["$defs"]


def test_schema_export_write_and_stale_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "out" / "api.schema.json"
    monkeypatch.setattr(export, "SCHEMA_PATH", target)
    assert export.main(["--check"]) == 1
    assert export.main([]) == 0
    assert target.is_file()
    assert export.main(["--check"]) == 0
    target.write_text("{}\n", encoding="utf-8")
    assert export.main(["--check"]) == 1


def test_optional_fields_omitted_when_none_nullable_fields_kept() -> None:
    links = models.Links(dealer_vehicle_page="https://dealer.example.com/vdp/1")
    dumped = links.model_dump(by_alias=True)
    assert dumped == {"dealerVehiclePage": "https://dealer.example.com/vdp/1"}

    err = models.ErrorEnvelope(
        error=models.ErrorBody(code="NOT_FOUND", message="Missing", request_id="abc")
    ).model_dump(by_alias=True)
    assert err == {"error": {"code": "NOT_FOUND", "message": "Missing", "requestId": "abc"}}

    geo = models.Geo(lat=None, lon=None, precision="NONE").model_dump(by_alias=True)
    assert geo == {"lat": None, "lon": None, "precision": "NONE"}
