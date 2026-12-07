"""Deterministic, vehicle-intrinsic detailRef codec (RES-001, API-004, URL-008)."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

from evfinder.catalog.models import CatalogMake
from evfinder.core.validation import is_valid_zip

_MAX_REF_LEN = 256
_ALLOWED_KEYS = frozenset({"m", "y", "dc", "dz"})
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
    """Encode strictly vehicle/dealer-intrinsic lookup data as compact unpadded base64url.

    Never accepts searcher ZIP, radius, or any search-derived field so the output is identical
    for the same vehicle across all searches (RES-001, API-004).
    """
    payload: dict[str, Any] = {"m": model_slug}
    if model_year is not None and _YEAR_MIN <= model_year <= _YEAR_MAX:
        payload["y"] = int(model_year)
    if dealer_code and _DEALER_CODE_RE.fullmatch(dealer_code):
        payload["dc"] = dealer_code
    if dealer_zip and is_valid_zip(dealer_zip):
        payload["dz"] = dealer_zip
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_detail_ref(ref: str | None, *, make: CatalogMake) -> dict[str, Any] | None:
    """Validate and decode ``ref`` against ``make``'s catalog.

    Returns ``None`` on any structural, encoding, key, or catalog validation failure so the
    caller treats invalid refs as absent (API-004).
    """
    if not ref or not isinstance(ref, str) or len(ref) > _MAX_REF_LEN:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]+", ref):
        return None
    padded = ref + "=" * (-len(ref) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except ValueError, UnicodeDecodeError:
        return None

    if not isinstance(data, dict):
        return None
    if not set(data.keys()).issubset(_ALLOWED_KEYS):
        return None

    model_slug = data.get("m")
    if not isinstance(model_slug, str):
        return None
    catalog_model = make.model(model_slug)
    if catalog_model is None or catalog_model.lifecycle == "retired":
        return None

    result: dict[str, Any] = {"model_slug": catalog_model.slug}

    if "y" in data:
        year = data["y"]
        if type(year) is not int or not (_YEAR_MIN <= year <= _YEAR_MAX):
            return None
        result["model_year"] = year

    if "dc" in data:
        dc = data["dc"]
        if not isinstance(dc, str) or not _DEALER_CODE_RE.fullmatch(dc):
            return None
        result["dealer_code"] = dc

    if "dz" in data:
        dz = data["dz"]
        if not isinstance(dz, str) or not is_valid_zip(dz):
            return None
        result["dealer_zip"] = dz

    return result
