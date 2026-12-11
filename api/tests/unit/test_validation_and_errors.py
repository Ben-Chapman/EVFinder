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

"""Unit tests for validation and error envelopes consuming shared TST-007 vectors ([SRCH-002], [SRCH-003], [API-002], [API-004], [API-005], [TST-007])."""

from __future__ import annotations

import json
from typing import Any

import pytest

from evfinder.core.errors import ApiError, make_error_response
from evfinder.core.validation import (
    is_valid_radius,
    is_valid_zip,
    normalize_vin,
    validate_radius,
    validate_vin,
    validate_zip,
)


def test_zip_vectors(validation_vectors: dict[str, Any]) -> None:
    for case in validation_vectors["zip"]:
        z = case["value"]
        if case["api"] == "valid":
            assert is_valid_zip(z), f"Expected valid ZIP: {z!r}"
            assert validate_zip(z) == z
        else:
            assert not is_valid_zip(z), f"Expected invalid ZIP: {z!r}"
            with pytest.raises(ApiError) as exc_info:
                validate_zip(z)
            assert exc_info.value.status_code == 422


def test_radius_vectors(validation_vectors: dict[str, Any]) -> None:
    for case in validation_vectors["radius"]:
        r = case["value"]
        if case["api"] == "valid":
            assert is_valid_radius(r), f"Expected valid radius: {r!r}"
            assert validate_radius(r) == case["parsed"]
        else:
            assert not is_valid_radius(r), f"Expected invalid radius: {r!r}"
            with pytest.raises(ApiError) as exc_info:
                validate_radius(r)
            assert exc_info.value.status_code == 422


def test_vin_vectors(validation_vectors: dict[str, Any]) -> None:
    for case in validation_vectors["vin"]:
        v = case["value"]
        if case["api"] == "valid":
            assert normalize_vin(v) == case["normalized"]
            assert validate_vin(v) == case["normalized"]
        else:
            assert normalize_vin(v) is None
            with pytest.raises(ApiError) as exc_info:
                validate_vin(v)
            assert exc_info.value.status_code == 422


def test_make_error_response_shape_and_no_store() -> None:
    resp = make_error_response(
        request_id="req-123",
        status_code=502,
        code="UPSTREAM_ERROR",
        message="Upstream failed.",
    )
    assert resp.status_code == 502
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["x-request-id"] == "req-123"
    body = json.loads(bytes(resp.body))
    assert body == {
        "error": {
            "code": "UPSTREAM_ERROR",
            "message": "Upstream failed.",
            "requestId": "req-123",
        }
    }
