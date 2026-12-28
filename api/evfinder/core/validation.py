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

"""Input validators for US ZIP codes, search radii, and 17-character VINs."""

from __future__ import annotations

import re
from typing import Literal

from evfinder.core.errors import ApiError

ListingIdFormat = Literal["vin", "hex32"]

_ZIP_RE = re.compile(r"^\d{5}$")
_RADIUS_RE = re.compile(r"^\d+$")
_VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")

ZIP_MIN = 501
ZIP_MAX = 99950
RADIUS_MIN = 1
RADIUS_MAX = 250


def is_valid_zip(value: str | None) -> bool:
    if not isinstance(value, str) or not _ZIP_RE.fullmatch(value):
        return False
    num = int(value)
    return ZIP_MIN <= num <= ZIP_MAX


def validate_zip(value: str | None) -> str:
    if not is_valid_zip(value):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Please enter a valid US ZIP Code.",
            detail={"fields": [{"field": "query.zip", "message": "Invalid US ZIP code."}]},
        )
    assert value is not None
    return value


def is_valid_radius(value: str | None, *, max_radius: int = RADIUS_MAX) -> bool:
    if not isinstance(value, str) or not _RADIUS_RE.fullmatch(value):
        return False
    num = int(value)
    return RADIUS_MIN <= num <= max_radius


def validate_radius(value: str | None, *, max_radius: int = RADIUS_MAX) -> int:
    if not is_valid_radius(value, max_radius=max_radius):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Choose a search radius.",
            detail={
                "fields": [
                    {
                        "field": "query.radius",
                        "message": f"Radius must be a whole number from {RADIUS_MIN} to {max_radius}.",
                    }
                ]
            },
        )
    assert value is not None
    return int(value)


def normalize_vin(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    upper = value.upper()
    return upper if _VIN_RE.fullmatch(upper) else None


def validate_vin(value: str | None) -> str:
    normalized = normalize_vin(value)
    if normalized is None:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Please provide a valid 17-character VIN.",
            detail={"fields": [{"field": "path.vin", "message": "Invalid VIN format."}]},
        )
    return normalized


def normalize_listing_id(value: str | None, *, fmt: ListingIdFormat = "vin") -> str | None:
    """Normalize a vehicle listing identifier according to the adapter's declared format."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if fmt == "vin":
        return normalize_vin(stripped)
    vin = normalize_vin(stripped)
    if vin is not None:
        return vin
    lowered = stripped.lower()
    return lowered if _HEX32_RE.fullmatch(lowered) else None


def validate_listing_id(value: str | None, *, fmt: ListingIdFormat = "vin") -> str:
    """Validate a vehicle listing identifier or raise HTTP 422 ``VALIDATION_ERROR``."""
    if fmt == "vin":
        return validate_vin(value)
    normalized = normalize_listing_id(value, fmt=fmt)
    if normalized is None:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Please provide a valid vehicle listing ID.",
            detail={"fields": [{"field": "path.vin", "message": "Invalid listing ID format."}]},
        )
    return normalized
