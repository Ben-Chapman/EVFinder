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

"""Deterministic, vehicle-intrinsic detailRef codec (RES-001, API-004, URL-008)."""

from __future__ import annotations

import re
from typing import Any

from evfinder.catalog.models import CatalogMake
from evfinder.core.validation import is_valid_zip

_MAX_REF_LEN = 128
_REF_RE = re.compile(r"^[A-Za-z0-9._~-]+$")
_YEAR_RE = re.compile(r"^[0-9]{4}$")
_DEALER_CODE_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_YEAR_MIN = 2020
_YEAR_MAX = 2100


def encode_detail_ref(
    *,
    model_slug: str,
    model_year: int | None = None,
    dealer_code: str | None = None,
    dealer_zip: str | None = None,
) -> str:
    """Encode strictly vehicle/dealer-intrinsic lookup data as compact ``~``-delimited text.

    Positional format: ``model_slug[~year[~dealer_code[~dealer_zip]]]`` with trailing empty
    segments trimmed (RFC 3986 unreserved charset).

    Never accepts searcher ZIP, radius, or any search-derived field so the output is identical
    for the same vehicle across all searches (RES-001, API-004).
    """
    year_str = (
        str(int(model_year))
        if model_year is not None
        and not isinstance(model_year, bool)
        and _YEAR_MIN <= model_year <= _YEAR_MAX
        else ""
    )
    code_str = dealer_code if dealer_code and _DEALER_CODE_RE.fullmatch(dealer_code) else ""
    zip_str = dealer_zip if dealer_zip and is_valid_zip(dealer_zip) else ""

    parts = [model_slug, year_str, code_str, zip_str]
    while len(parts) > 1 and not parts[-1]:
        parts.pop()
    return "~".join(parts)


def decode_detail_ref(ref: str | None, *, make: CatalogMake) -> dict[str, Any] | None:
    """Validate and decode ``ref`` against ``make``'s catalog.

    Expects canonical ``model_slug[~year[~dealer_code[~dealer_zip]]]`` with no trailing ``~``.
    Returns ``None`` on any structural, encoding, field, or catalog validation failure so the
    caller treats invalid refs as absent (API-004).
    """
    if not ref or not isinstance(ref, str) or len(ref) > _MAX_REF_LEN:
        return None
    if not _REF_RE.fullmatch(ref):
        return None

    parts = ref.split("~")
    if len(parts) > 4 or not parts[-1]:
        return None

    catalog_model = make.model(parts[0])
    if catalog_model is None or catalog_model.lifecycle == "retired":
        return None

    result: dict[str, Any] = {"model_slug": catalog_model.slug}

    if len(parts) >= 2 and parts[1]:
        if not _YEAR_RE.fullmatch(parts[1]):
            return None
        year = int(parts[1])
        if not (_YEAR_MIN <= year <= _YEAR_MAX):
            return None
        result["model_year"] = year

    if len(parts) >= 3 and parts[2]:
        if not _DEALER_CODE_RE.fullmatch(parts[2]):
            return None
        result["dealer_code"] = parts[2]

    if len(parts) == 4:
        if not is_valid_zip(parts[3]):
            return None
        result["dealer_zip"] = parts[3]

    return result
