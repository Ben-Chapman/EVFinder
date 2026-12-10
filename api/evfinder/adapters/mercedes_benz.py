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

"""Mercedes-Benz USA NAFTA inventory and VIN-detail adapter (CAT-007, UPS-001, UPS-010)."""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from evfinder.adapters.base import (
    MALFORMED_PAGE,
    AdapterCapabilities,
    AdapterQuery,
    DriftObservation,
    ParsedDetail,
    ParsedInventory,
    RawDealer,
    RawVehicle,
    TermsPolicy,
)
from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_phone_display,
    normalize_https_url,
    title_case,
)
from evfinder.schemas.models import (
    AvailabilityStatus,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Links,
    Media,
    MediaPrimary,
)
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

MBUSA_SEARCH_URL = "https://nafta-service.mbusa.com/api/inv/v1/en_us/combined/vehicles/search"
MBUSA_DETAIL_URL = "https://nafta-service.mbusa.com/api/inv/v1/en_us/new/vehicles/lookup/vin"
MBUSA_VDP_BASE_URL = "https://www.mbusa.com/en/inventory"
MBUSA_TERMS_URL = "https://www.mbusa.com/en/legal-notices/terms-of-use"

MAX_MB_PAGE_SIZE = 100
DEFAULT_MB_PAGE_SIZE = 50

_MB_MEDIA_HOST = "media.oneweb.mercedes-benz.com"
_MB_MSRP_DISCLAIMER = (
    "All prices shown are based upon U.S. Manufacturer's Suggested Retail Price ('MSRP') "
    "in U.S. dollars and do not include extra costs, including, but not limited to, taxes, "
    "title fees, dealer charges, options, and destination. Dealers are independent and are "
    "free to set their own prices. For specific pricing, product availability, and program "
    "information, please contact your local dealer."
)

_PLACEHOLDER_TOKENS = frozenset(
    {
        "null",
        "none",
        "undefined",
        "n/a",
        "tbd",
        "—",
        "-",
        "--",
        "$nan",
        "[redacted_phone]",
        "[redacted_email]",
    }
)
_HTML_TAG_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_PATH_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")

_TRIM_PREFIX_RE = re.compile(r"^(?:Mercedes-Maybach|Mercedes-Benz)\s+", re.IGNORECASE)
_TRIM_NOISE_RE = re.compile(r"\b(?:with\s+EQ\s+Technology|ELECTRIC)\b", re.IGNORECASE)
_TRIM_BODY_SUFFIX_RE = re.compile(r"\s+(?:4-door\s+Coupe|Sedan|SUV|Coupe)\s*$", re.IGNORECASE)

_PAINT_META_TO_GENERIC: dict[str, str] = {
    "BLK": "Black",
    "BLU": "Blue",
    "BWN": "Brown",
    "GRN": "Green",
    "GRY": "Gray",
    "RED": "Red",
    "SLV": "Silver",
    "WHT": "White",
    "YLW": "Yellow",
}

_RWD_MODEL_IDS: frozenset[str] = frozenset({"CLA250E", "EQE320V", "EQE320X", "EQS450V"})
_AWD_ENGINE_TOKENS: tuple[str, ...] = (
    "dual",
    "four",
    "three",
    "tri-",
    "quad",
    "all-wheel",
    "1 front/2 rear",
    "front and rear",
)

# Property keys already surfaced in dedicated card/header fields or handled explicitly below.
_SKIPPED_PROPERTY_KEYS: frozenset[str] = frozenset(
    {
        "EXTERIOR_COLOR",
        "INTERIOR_COLOR",
        "MODEL",
        "WHEELS",
        "TRIM",
        "YEAR",
        "VIN",
    }
)


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except TypeError, ValueError:
        return None
    return None if math.isnan(num) or math.isinf(num) else num


def _positive_float(val: Any) -> float | None:
    num = _float_or_none(val)
    return num if num is not None and num > 0 else None


def _int_or_none(val: Any) -> int | None:
    num = _float_or_none(val)
    return round(num) if num is not None else None


def _check_not_challenge(resp: UpstreamResponse) -> None:
    ct = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ct = v.lower()
            break
    head = resp.body[:4096].decode("utf-8", errors="ignore")
    if "text/html" in ct or _HTML_TAG_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Mercedes-Benz returned unexpected HTML body instead of JSON.")


def _slugify_dealer_name(name: str | None) -> str | None:
    cleaned = _clean_str(name)
    if not cleaned:
        return None
    slug = _SLUG_NON_ALNUM_RE.sub("-", cleaned.lower()).strip("-")
    return slug or None


def _build_vdp_url(
    *,
    dealer_name: str | None,
    dealer_id: str | None,
    class_id: str | None,
    body_style_id: str | None,
    model_id: str | None,
    vin: str,
) -> str | None:
    slug = _slugify_dealer_name(dealer_name)
    if not (slug and dealer_id and class_id and body_style_id and model_id):
        return None
    for token in (dealer_id, class_id, body_style_id, model_id):
        if not _PATH_TOKEN_RE.fullmatch(token):
            return None
    return normalize_https_url(
        f"{MBUSA_VDP_BASE_URL}/{slug}/{dealer_id}/{class_id}/{body_style_id}/{model_id}/{vin}"
    )


def _is_new_bev(rec: dict[str, Any]) -> bool:
    """Strictly require NEW inventory and pure Electric (`fuelType.id == 'E'`)."""
    rec_type = (_clean_str(rec.get("type")) or "").upper()
    if rec_type != "NEW":
        return False
    fuel_obj = _as_dict(rec.get("fuelType"))
    fuel_id = (_clean_str(fuel_obj.get("id")) or "").upper()
    return fuel_id == "E"


def _is_maybach_eqs_suv(rec: dict[str, Any]) -> bool:
    model_id = (_clean_str(rec.get("modelId")) or "").upper()
    if model_id == "EQS680Z4":
        return True
    brands_raw = rec.get("brands")
    if isinstance(brands_raw, list):
        for b in brands_raw:
            if isinstance(b, str) and b.strip().upper() == "MAYBACH":
                return True
    model_name = (_clean_str(rec.get("modelName")) or "").lower()
    return "maybach" in model_name


def _infer_mb_model_slug(rec: dict[str, Any]) -> str | None:
    """Map one MBUSA BEV record to one of the 11 catalog passenger/Maybach model slugs."""
    class_id = (_clean_str(rec.get("classId")) or "").upper()
    body_id = (_clean_str(rec.get("bodyStyleId")) or "").upper()
    model_id = (_clean_str(rec.get("modelId")) or "").upper()

    if class_id == "CLA" and body_id in ("", "SDN"):
        return "cla-electric"
    if class_id == "EQB" and body_id in ("", "SUV"):
        return "eqb-suv"
    if class_id == "GLB" and body_id in ("", "SUV"):
        return "glb-electric"
    if class_id == "GLC" and body_id in ("", "SUV"):
        return "glc-electric"
    if class_id == "EQE":
        if body_id == "SDN":
            return "eqe-sedan"
        if body_id == "SUV":
            return "eqe-suv"
    if class_id == "EQS":
        if body_id == "SDN":
            return "eqs-sedan"
        if body_id == "SUV":
            return "maybach-eqs-suv" if _is_maybach_eqs_suv(rec) else "eqs-suv"
    if class_id == "G" and body_id in ("", "SUV"):
        return "g-580-eq"
    if class_id in ("AMGGT", "GT") and body_id in ("", "CPE"):
        return "amg-gt-4-door-electric"

    # Fallback by modelId prefix if classId/bodyStyleId is absent on standalone detail payloads.
    if model_id == "EQS680Z4" or (model_id.startswith("EQS") and _is_maybach_eqs_suv(rec)):
        return "maybach-eqs-suv"
    if model_id.startswith("CLA"):
        return "cla-electric"
    if model_id.startswith("EQB"):
        return "eqb-suv"
    if model_id.startswith("GLB"):
        return "glb-electric"
    if model_id.startswith("GLC"):
        return "glc-electric"
    if model_id.startswith(("EQE", "AMGEQE")):
        if "X" in model_id[3:]:
            return "eqe-suv"
        if "V" in model_id[3:]:
            return "eqe-sedan"
    if model_id.startswith(("EQS", "AMGEQS")):
        if "X" in model_id[3:]:
            return "eqs-suv"
        if "V" in model_id[3:]:
            return "eqs-sedan"
    if model_id.startswith("G580"):
        return "g-580-eq"
    if model_id.startswith("GT") and "C" in model_id[2:]:
        return "amg-gt-4-door-electric"
    return None


def _derive_mb_drivetrain(
    *,
    model_id: str | None,
    model_name: str | None,
    engine: str | None,
    drift: list[DriftObservation],
) -> tuple[Drivetrain, str]:
    """Derive drivetrain from modelName/modelId/engine; never trust MBUSA's transmission `driveTrain`."""
    mid = (model_id or "").upper()
    mname = model_name or ""
    mname_upper = mname.upper()
    eng_lower = (engine or "").lower()

    # EQB 250+ (EQB250W) is single front-motor FWD.
    if mid == "EQB250W" or (mid.startswith("EQB250") and not mid.endswith(("4", "4E"))):
        return "FWD", "Front Wheel Drive"

    if "4MATIC+" in mname_upper:
        return "AWD", "4MATIC+ All Wheel Drive"
    if "4MATIC" in mname_upper:
        return "AWD", "4MATIC All Wheel Drive"
    if mid.endswith(("4", "4E")):
        return "AWD", "All Wheel Drive"
    if any(tok in eng_lower for tok in _AWD_ENGINE_TOKENS):
        return "AWD", "All Wheel Drive"

    if (
        "rear" in eng_lower
        or "permanently excited synchronous" in eng_lower
        or "+" in mname
        or mid in _RWD_MODEL_IDS
    ):
        return "RWD", "Rear Wheel Drive"

    signal = model_id or model_name or engine
    if signal:
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=signal))
    return "UNKNOWN", "Unknown"


def _extract_mb_trim(model_name: str | None) -> str | None:
    """Derive clean vehicle trim from `modelName` (never from interior dash `trim`)."""
    cleaned = _clean_str(model_name)
    if not cleaned:
        return None
    s = _TRIM_PREFIX_RE.sub("", cleaned)
    s = _TRIM_NOISE_RE.sub("", s)
    s = _TRIM_BODY_SUFFIX_RE.sub("", s)
    return _clean_str(s) or cleaned


def _parse_mb_availability(rec: dict[str, Any]) -> tuple[AvailabilityStatus, str]:
    reserved = rec.get("vehicleCurrentlyReserved") is True or (
        (_clean_str(rec.get("vehicleReservationStatus")) or "").upper() == "RESERVED"
    )
    if reserved:
        return "IN_STOCK", "Reserved"
    available = rec.get("available")
    if available is True:
        return "IN_STOCK", "Available"
    if available is False:
        return "UNKNOWN", "Check With Dealer"
    return "UNKNOWN", "Unknown"


def _mb_media_url(raw: Any) -> str | None:
    """Admit only HTTPS URLs hosted on MBUSA's OneWeb IRIS CDN."""
    url = normalize_https_url(_clean_str(raw))
    if not url:
        return None
    host = (urlsplit(url).hostname or "").lower()
    if host != _MB_MEDIA_HOST:
        return None
    return url


def _extract_image_block_url(block: Any) -> str | None:
    if not isinstance(block, dict):
        return None
    for variant in ("desktop", "mobile"):
        slot = block.get(variant)
        if isinstance(slot, dict):
            url = _mb_media_url(slot.get("url"))
            if url:
                return url
    return _mb_media_url(block.get("url"))


def _extract_mb_media(rec: dict[str, Any]) -> Media:
    hero = _extract_image_block_url(rec.get("exteriorBaseImage"))
    if hero is None:
        images = rec.get("images")
        if isinstance(images, list):
            for entry in images:
                cand = (
                    _mb_media_url(entry)
                    if isinstance(entry, str)
                    else _extract_image_block_url(entry)
                )
                if cand:
                    hero = cand
                    break
    if hero:
        return Media(
            primary=MediaPrimary(url=hero, kind="RENDER"),
            hotlink_only=True,
        )
    return Media(hotlink_only=True)


def _extract_mb_detail_media(rec: dict[str, Any]) -> DetailMedia | None:
    transparent = _extract_image_block_url(rec.get("exteriorTransparentImage"))
    exterior = _extract_image_block_url(rec.get("exteriorBaseImage"))
    interior = _extract_image_block_url(rec.get("interiorBaseImage"))
    primary_url = transparent or exterior
    if not primary_url:
        return None
    seen: set[str] = {primary_url}
    angles: list[str] = []
    for cand in (exterior, interior):
        if cand and cand not in seen:
            seen.add(cand)
            angles.append(cand)
    return DetailMedia(
        primary=MediaPrimary(url=primary_url, kind="RENDER"),
        angles=angles or None,
        hotlink_only=True,
    )


def _extract_dealer_phone(contacts: Any) -> str | None:
    if not isinstance(contacts, list):
        return None
    for entry in contacts:
        if not isinstance(entry, dict):
            continue
        if (_clean_str(entry.get("type")) or "").lower() == "phone":
            val = _clean_str(entry.get("value"))
            if val:
                return val
    return None


def _parse_mb_dealer(rec: dict[str, Any]) -> tuple[RawDealer | None, str | None, float | None]:
    dealer_obj = _as_dict(rec.get("dealer"))
    if not dealer_obj:
        attrs = _as_dict(rec.get("vehicleAttributes"))
        dealer_obj = _as_dict(attrs.get("dealer"))

    dealer_id = _clean_str(dealer_obj.get("id")) or _clean_str(rec.get("dealerId"))
    dealer_name = _clean_str(dealer_obj.get("name"))

    addr_raw = dealer_obj.get("address")
    if isinstance(addr_raw, list) and addr_raw and isinstance(addr_raw[0], dict):
        addr = addr_raw[0]
    elif isinstance(addr_raw, dict):
        addr = addr_raw
    else:
        addr = {}

    addr_parts = [p for p in (_clean_str(addr.get("line1")), _clean_str(addr.get("line2"))) if p]
    loc = _as_dict(addr.get("location"))
    lat = _float_or_none(loc.get("lat"))
    lon = _float_or_none(loc.get("lng"))
    raw_dist = _float_or_none(loc.get("dist"))
    # MBUSA's `location.dist` reports road/driving distance (observed up to 2.15x straight-line in
    # LA), which triggers false DEALER_GEO_MISMATCH demotions against Haversine tolerance. When
    # exact coordinates are present, leave `distance_miles=None` so the shared pipeline computes
    # consistent great-circle miles from exact coordinates; fall back to `dist` only if coords lack.
    distance = (
        round(raw_dist, 2)
        if (lat is None or lon is None) and raw_dist is not None and raw_dist >= 0
        else None
    )

    raw_zip = _clean_str(addr.get("zip"))
    dealer_zip: str | None = None
    if raw_zip:
        digits = "".join(ch for ch in raw_zip if ch.isdigit())
        if len(digits) >= 5:
            dealer_zip = digits[:5]

    if not dealer_id and not dealer_name:
        return None, None, distance

    raw_dealer = RawDealer(
        raw_code=dealer_id,
        name=dealer_name or "Mercedes-Benz Dealer",
        address=", ".join(addr_parts) if addr_parts else None,
        city=_clean_str(addr.get("city")),
        state=_clean_str(addr.get("state")),
        zip=dealer_zip,
        phone=_extract_dealer_phone(dealer_obj.get("contact")),
        website_url=normalize_https_url(_clean_str(dealer_obj.get("url"))),
        lat=lat,
        lon=lon,
    )
    return raw_dealer, dealer_id, distance


def _is_unlisted_vin_error(payload: Any) -> bool:
    """Detect MBUSA's live HTTP 500 JSON envelope for an unlisted VIN on `lookup/vin`."""
    if not isinstance(payload, dict):
        return False
    if payload.get("success") is not False or payload.get("result") is not None:
        return False
    status = payload.get("status")
    if not isinstance(status, dict):
        return False
    if status.get("code") != 500 or status.get("ok") is not False:
        return False
    msg = (_clean_str(status.get("message")) or "").lower()
    err = status.get("error")
    return msg == "server error" and isinstance(err, dict) and not err


class MercedesBenzAdapter:
    """Pure Mercedes-Benz USA NAFTA adapter implementing UPS-001 and CursorPaginated."""

    id = "mercedes-benz"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=False,
        provides_advertised_price=False,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("pricing.advertised", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=(f"https://{_MB_MEDIA_HOST}",),
    )

    policy = TermsPolicy(
        max_cache_ttl=900,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=5,
        max_retries=1,
        required_disclaimers=(_MB_MSRP_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=False,
        totals_allowed=False,
        terms_url=MBUSA_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 10),
    )

    def __init__(self, *, page_size: int = DEFAULT_MB_PAGE_SIZE) -> None:
        if not 1 <= page_size <= MAX_MB_PAGE_SIZE:
            raise ValueError(
                f"Mercedes-Benz search page_size must be between 1 and {MAX_MB_PAGE_SIZE} (UPS-001)."
            )
        self._page_size = page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> MercedesBenzAdapter:
        """Build from application Settings (per-adapter page size override)."""
        return cls(page_size=cfg.page_size_for(cls.id, DEFAULT_MB_PAGE_SIZE))

    def _search_request(
        self, q: AdapterQuery, *, next_page_token: str | None = None
    ) -> UpstreamRequest:
        mb_class = q.model.upstream.get("class")
        if not mb_class:
            raise ValueError(
                f"Catalog model {q.model.slug!r} has no Mercedes-Benz upstream 'class' mapping."
            )
        zip5 = q.zip.strip().zfill(5)
        radius = min(max(1, q.radius_mi), self.capabilities.max_radius)
        params: dict[str, str] = {
            "zip": zip5,
            "distance": str(radius),
            "fuelType": "E",
            "stockCategory": "new",
            "withFilters": "true",
            "limit": str(self._page_size),
            "sortBy": "distance-asc",
            "currentDealerOnly": "false",
            "reservable": "false",
            "class": mb_class,
        }
        body_style = q.model.upstream.get("bodyStyle")
        if body_style:
            params["bodyStyle"] = body_style
        brands = q.model.upstream.get("brands")
        if brands:
            params["brands"] = brands
        if next_page_token:
            params["nextPageToken"] = next_page_token

        return UpstreamRequest(
            method="GET",
            url=MBUSA_SEARCH_URL,
            headers={"Accept": "application/json"},
            params=params,
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q)]

    @staticmethod
    def _extract_paged_vehicles(resp: UpstreamResponse) -> dict[str, Any]:
        _check_not_challenge(resp)
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code)
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Mercedes-Benz search response must be a JSON object.")
        if payload.get("success") is False:
            raise UpstreamPayloadError("Mercedes-Benz search response reported success=false.")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise UpstreamPayloadError("Mercedes-Benz search response missing 'result' object.")
        paged = result.get("pagedVehicles")
        if not isinstance(paged, dict):
            raise UpstreamPayloadError(
                "Mercedes-Benz search response missing 'result.pagedVehicles'."
            )
        return paged

    def next_page_request(
        self,
        response: UpstreamResponse,
        q: AdapterQuery,
        *,
        page_index: int,
    ) -> UpstreamRequest | None:
        """Return the next cursor-paginated search request from ``paging.nextPageToken``."""
        if page_index > self.policy.max_requests_per_search:
            return None
        paged = self._extract_paged_vehicles(response)
        paging = _as_dict(paged.get("paging"))
        token = _clean_str(paging.get("nextPageToken"))
        if not token:
            return None
        return self._search_request(q, next_page_token=token)

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        cap = min(max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        req = self.next_page_request(first, q, page_index=2)
        return [req] if req is not None else []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1
        last_has_more = False

        for idx, resp in enumerate(responses):
            try:
                paged = self._extract_paged_vehicles(resp)
            except UpstreamPayloadError, UpstreamStatusError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            paging = _as_dict(paged.get("paging"))
            if idx == 0:
                total_reported = _int_or_none(paging.get("totalCount"))
                if total_reported is not None and total_reported > 0:
                    total_pages = max(1, math.ceil(total_reported / self._page_size))

            last_has_more = _clean_str(paging.get("nextPageToken")) is not None

            records = paged.get("records")
            if records is None:
                continue
            if not isinstance(records, list):
                if idx == 0:
                    raise UpstreamPayloadError(
                        "Mercedes-Benz 'pagedVehicles.records' is not a list."
                    )
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            for rec in records:
                if not isinstance(rec, dict):
                    continue
                parsed_v = self._parse_vehicle_record(
                    rec,
                    expected_slug=q.model.slug,
                    drift=drift,
                )
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        if last_has_more:
            total_pages = max(total_pages, len(responses) + 1)

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=total_pages,
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_vehicle_record(
        self,
        rec: dict[str, Any],
        *,
        expected_slug: str | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        if not _is_new_bev(rec):
            return None

        inferred_slug = _infer_mb_model_slug(rec)
        if expected_slug is not None and inferred_slug != expected_slug:
            return None

        vin = normalize_vin(rec.get("vin") if isinstance(rec.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(rec.get("vin"))))
            return None

        year = _int_or_none(rec.get("year"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        model_id = _clean_str(rec.get("modelId"))
        model_name = _clean_str(rec.get("modelName"))
        engine = _clean_str(rec.get("engine"))
        dt_code, dt_label = _derive_mb_drivetrain(
            model_id=model_id,
            model_name=model_name,
            engine=engine,
            drift=drift,
        )

        # When contactDealerForPrice=true, MBUSA zeroes `msrp` (0.0) while keeping MSRP in `inventoryPrice`.
        msrp = _positive_float(rec.get("msrp")) or _positive_float(rec.get("inventoryPrice"))

        paint = _as_dict(rec.get("paint"))
        paint_meta = (
            _clean_str(paint.get("metaCode")) or _clean_str(rec.get("exteriorMetaColor")) or ""
        ).upper()
        upholstery = _as_dict(rec.get("upholstery"))

        avail_status, avail_label = _parse_mb_availability(rec)
        dealer, dealer_id, distance = _parse_mb_dealer(rec)

        vdp_url = _build_vdp_url(
            dealer_name=dealer.name if dealer else None,
            dealer_id=dealer_id,
            class_id=_clean_str(rec.get("classId")),
            body_style_id=_clean_str(rec.get("bodyStyleId")),
            model_id=model_id,
            vin=vin,
        )
        effective_slug = expected_slug or inferred_slug
        detail_ref = (
            encode_detail_ref(
                model_slug=effective_slug,
                model_year=year,
                dealer_code=dealer_id,
            )
            if effective_slug
            else None
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=_extract_mb_trim(model_name),
            exterior_color=_clean_str(paint.get("name")),
            exterior_generic_color=_PAINT_META_TO_GENERIC.get(paint_meta),
            exterior_swatch_hex=None,
            interior_color=_clean_str(upholstery.get("name")),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=None,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=_extract_mb_media(rec),
            links=Links(dealer_vehicle_page=vdp_url),
            detail_ref=detail_ref,
            attribution=None,
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        norm_vin = normalize_vin(vin)
        if norm_vin is None:
            return None
        return UpstreamRequest(
            method="GET",
            url=MBUSA_DETAIL_URL,
            headers={"Accept": "application/json"},
            params={"vin": norm_vin},
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        norm_vin = normalize_vin(vin) or vin
        fallback_slug = (model.slug if model else None) or (
            ref.get("model_slug") if isinstance(ref, dict) else None
        )

        if response.status_code == 404:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )
        _check_not_challenge(response)
        if response.status_code == 500:
            try:
                err_payload = response.json()
            except UpstreamPayloadError:
                err_payload = None
            if _is_unlisted_vin_error(err_payload):
                return ParsedDetail(
                    vin=norm_vin,
                    model_slug=fallback_slug,
                    vehicle=None,
                    items=(),
                    links=Links(),
                    not_listed=True,
                )
            raise UpstreamStatusError(response.status_code)
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Mercedes-Benz VIN detail response must be a JSON object.")
        if payload.get("success") is False:
            if _is_unlisted_vin_error(payload):
                return ParsedDetail(
                    vin=norm_vin,
                    model_slug=fallback_slug,
                    vehicle=None,
                    items=(),
                    links=Links(),
                    not_listed=True,
                )
            raise UpstreamPayloadError("Mercedes-Benz VIN detail response reported success=false.")

        result = payload.get("result")
        veh = result.get("vehicle") if isinstance(result, dict) else None
        if not isinstance(veh, dict):
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        returned_vin = normalize_vin(veh.get("vin") if isinstance(veh.get("vin"), str) else None)
        if returned_vin and returned_vin != norm_vin:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        model_slug = fallback_slug or _infer_mb_model_slug(veh)
        drift: list[DriftObservation] = []
        raw_vehicle = self._parse_vehicle_record(
            veh,
            expected_slug=None,
            drift=drift,
        )
        if raw_vehicle is None:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )

        detail_media = _extract_mb_detail_media(veh)
        items = self._build_detail_items(veh, raw_vehicle)
        return ParsedDetail(
            vin=norm_vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=raw_vehicle.links,
            media=detail_media,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(self, veh: dict[str, Any], raw_vehicle: RawVehicle) -> list[DetailItem]:
        """Build DET-003 items in closed section order with newline-separated package/option lists."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cleaned_label = _clean_str(label)
            cleaned_val = _clean_str(value)
            if not cleaned_label or not cleaned_val:
                return
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

        def add_lines(section: Any, label: str, lines: list[str]) -> None:
            cleaned_label = _clean_str(label)
            if not cleaned_label:
                return
            kept: list[str] = []
            seen_lower: set[str] = set()
            for line in lines:
                cleaned = _clean_str(line)
                if cleaned and cleaned.lower() not in seen_lower:
                    seen_lower.add(cleaned.lower())
                    kept.append(cleaned)
            if kept:
                items.append(
                    DetailItem(section=section, label=cleaned_label, value="\n".join(kept))
                )

        # 1. Pricing
        if raw_vehicle.msrp is not None:
            add("Pricing", "MSRP", format_currency(raw_vehicle.msrp))
        fees_raw = veh.get("dealerFees")
        if isinstance(fees_raw, list):
            for fee in fees_raw:
                if not isinstance(fee, dict):
                    continue
                fee_amt = _positive_float(fee.get("price") or fee.get("amount"))
                fee_name = _clean_str(fee.get("name") or fee.get("description") or fee.get("type"))
                if fee_amt is not None and fee_name:
                    add("Pricing", title_case(fee_name) or fee_name, format_currency(fee_amt))

        # Partition `properties[]` into Performance, Drivetrain & range, and Specs & warranty.
        props_by_key: dict[str, tuple[str, str]] = {}
        extra_specs: list[tuple[str, str]] = []
        range_specs: list[tuple[str, str]] = []
        props_raw = veh.get("properties")
        if isinstance(props_raw, list):
            for prop in props_raw:
                if not isinstance(prop, dict):
                    continue
                key = (_clean_str(prop.get("name")) or "").upper()
                val = _clean_str(prop.get("value"))
                hdr = _clean_str(prop.get("header"))
                if not key or not val or key in _SKIPPED_PROPERTY_KEYS:
                    continue
                props_by_key[key] = (hdr or key, val)
                if key in {
                    "NET_POWER",
                    "NET_TORQUE",
                    "ACCELERATION",
                    "ENGINE",
                    "AUTOMATIC_TRANSMISSION",
                }:
                    continue
                if any(kw in key for kw in ("RANGE", "BATTERY", "CHARG", "MPGE", "EFFICIENCY")):
                    range_specs.append((title_case(hdr) or hdr or key, val))
                elif key == "CARGO_CAPACITY":
                    extra_specs.append(("Cargo Capacity", val))
                elif key == "PASSENGER_CAPACITY":
                    extra_specs.append(("Passenger Capacity", val))
                else:
                    extra_specs.append((title_case(hdr) or hdr or key, val))

        # 2. Performance
        if "NET_POWER" in props_by_key:
            add("Performance", "Horsepower", props_by_key["NET_POWER"][1])
        if "NET_TORQUE" in props_by_key:
            add("Performance", "Torque", props_by_key["NET_TORQUE"][1])
        if "ACCELERATION" in props_by_key:
            add("Performance", "0-60 mph", props_by_key["ACCELERATION"][1])
        motor_val = (
            props_by_key["ENGINE"][1] if "ENGINE" in props_by_key else _clean_str(veh.get("engine"))
        )
        add("Performance", "Motor", motor_val)

        # 3. Drivetrain & range
        if raw_vehicle.drivetrain != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
        fuel_name = _clean_str(_as_dict(veh.get("fuelType")).get("name")) or "Electric"
        add("Drivetrain & range", "Fuel", fuel_name)
        trans_val = (
            props_by_key["AUTOMATIC_TRANSMISSION"][1]
            if "AUTOMATIC_TRANSMISSION" in props_by_key
            else _clean_str(_as_dict(veh.get("driveTrain")).get("name"))
        )
        add("Drivetrain & range", "Transmission", trans_val)
        for lbl, val in range_specs:
            add("Drivetrain & range", lbl, val)

        # 4. Options & packages
        covered_option_names: set[str] = set()
        standalone_packages: list[str] = []
        packages_raw = veh.get("packages")
        if isinstance(packages_raw, list):
            for pkg in packages_raw:
                if not isinstance(pkg, dict):
                    continue
                pkg_name = _clean_str(pkg.get("name"))
                if not pkg_name:
                    continue
                pkg_price = _positive_float(pkg.get("price"))
                pkg_label = (
                    f"{pkg_name} ({format_currency(pkg_price)})"
                    if pkg_price is not None
                    else pkg_name
                )
                included_raw = pkg.get("includedOptions")
                inc_lines: list[str] = []
                if isinstance(included_raw, list):
                    for inc in included_raw:
                        if not isinstance(inc, dict):
                            continue
                        inc_name = _clean_str(inc.get("name"))
                        if inc_name:
                            inc_lines.append(inc_name)
                            covered_option_names.add(inc_name.lower())
                if inc_lines:
                    add_lines("Options & packages", pkg_label, inc_lines)
                else:
                    standalone_packages.append(pkg_label)
        if standalone_packages:
            add_lines("Options & packages", "Packages", standalone_packages)

        wheels_name = _clean_str(_as_dict(veh.get("wheels")).get("name"))
        if wheels_name:
            add("Options & packages", "Wheels", wheels_name)
            covered_option_names.add(wheels_name.lower())

        interior_trim_name = _clean_str(_as_dict(veh.get("trim")).get("name"))
        if interior_trim_name:
            add("Options & packages", "Interior Trim", interior_trim_name)
            covered_option_names.add(interior_trim_name.lower())

        for color_val in (raw_vehicle.exterior_color, raw_vehicle.interior_color):
            if color_val:
                covered_option_names.add(color_val.lower())

        option_lines: list[str] = []
        options_raw = veh.get("options")
        if isinstance(options_raw, list):
            for opt in options_raw:
                if not isinstance(opt, dict):
                    continue
                opt_name = _clean_str(opt.get("name"))
                if not opt_name or opt_name.lower() in covered_option_names:
                    continue
                opt_price = _positive_float(opt.get("price"))
                formatted = (
                    f"{opt_name} ({format_currency(opt_price)})"
                    if opt_price is not None
                    else opt_name
                )
                option_lines.append(formatted)
        if not option_lines:
            features_raw = veh.get("features")
            if isinstance(features_raw, list):
                for feat in features_raw:
                    feat_name = _clean_str(feat)
                    if feat_name and feat_name.lower() not in covered_option_names:
                        option_lines.append(feat_name)
        if option_lines:
            add_lines("Options & packages", "Installed Equipment", option_lines)

        # 5. Order & production
        add("Order & production", "Stock Number", _clean_str(veh.get("stockId")))
        add("Order & production", "Model Code", _clean_str(veh.get("modelId")))
        paint = _as_dict(veh.get("paint"))
        paint_id = _clean_str(paint.get("id"))
        paint_name = _clean_str(paint.get("name"))
        if paint_id and paint_id != paint_name:
            add("Order & production", "Paint Code", paint_id)
        upholstery = _as_dict(veh.get("upholstery"))
        uph_id = _clean_str(upholstery.get("id"))
        uph_name = _clean_str(upholstery.get("name"))
        if uph_id and uph_id != uph_name:
            add("Order & production", "Upholstery Code", uph_id)

        # 6. Logistics
        if raw_vehicle.availability_status != "UNKNOWN":
            add("Logistics", "Inventory Status", raw_vehicle.availability_label)

        # 7. Specs & warranty
        for lbl, val in extra_specs:
            add("Specs & warranty", lbl, val)

        # 8. Dealer
        dealer = raw_vehicle.dealer
        if dealer is not None:
            add("Dealer", "Dealer Name", title_case(dealer.name))
            add("Dealer", "Dealer Code", dealer.raw_code)
            city_state = ", ".join(p for p in (dealer.city, dealer.state) if p)
            city_state_zip = " ".join(p for p in (city_state, dealer.zip) if p)
            full_addr = ", ".join(p for p in (dealer.address, city_state_zip) if p)
            add("Dealer", "Address", full_addr or None)
            add("Dealer", "Phone", format_phone_display(dealer.phone))
            add("Dealer", "Website", dealer.website_url)

        return items

    async def detail(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        model: CatalogModel | None = None,
        read_timeout: float | None = None,
    ) -> ParsedDetail | None:
        del clock
        req = self.build_detail_request(vin, ref, model=model)
        if req is None:
            return None
        resp = await transport.send(req, read_timeout=read_timeout)
        return self.parse_detail(vin, resp, ref=ref, model=model)
