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

"""Kia inventory and VIN-detail adapter (MFR-KIA, UPS-001, UPS-002, UPS-003, UPS-010)."""

from __future__ import annotations

import math
import re
from datetime import date
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from evfinder.adapters.base import (
    AdapterCapabilities,
    AdapterQuery,
    DriftObservation,
    HeaderException,
    ParsedDetail,
    ParsedInventory,
    RawDealer,
    RawVehicle,
    TermsPolicy,
)
from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import is_valid_zip, normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_phone_display,
    normalize_hex_color,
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
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

if TYPE_CHECKING:
    from evfinder.settings import Settings

KIA_WEB_ORIGIN = "https://www.kia.com"
KIA_REFERER_HEADER = "https://www.kia.com/"
KIA_SEARCH_URL = f"{KIA_WEB_ORIGIN}/us/services/en/inventory/initial"
KIA_VIN_INFO_BASE_URL = f"{KIA_WEB_ORIGIN}/us/services/en/inventory/vinInfo"

KIA_DEFAULT_PAGE_SIZE = 210
# Kia returns every matching vehicle for a year in one response; follow-up pages are a defensive
# path bounded by this search-wide request budget (<= 3 requests per supported year).
KIA_MAX_REQUESTS_PER_SEARCH = 9
_REFERER_REASON = (
    "Kia vinInfo returns HTTP 403 Forbidden (Apache origin rule, not an anti-bot challenge) "
    "without Referer: https://www.kia.com/; owner-approved server-side exception for "
    "manufacturer lookup (UPS-002). Not needed for inventory search."
)

_STATUS_MAP: dict[str, tuple[AvailabilityStatus, str]] = {
    "DS": ("IN_STOCK", "Available"),
    "IT": ("IN_TRANSIT", "Arriving Soon"),
}

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "AWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE (AWD)": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE (RWD)": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE (FWD)": ("FWD", "Front Wheel Drive"),
    "4WD": ("4WD", "Four Wheel Drive"),
    "FOUR WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
}

_EDW_DRIVETRAIN_RE = re.compile(r"\b(AWD|RWD|FWD|4WD)\b", re.IGNORECASE)
_SCHEME_PREFIX_RE = re.compile(r"^https?://", re.IGNORECASE)
_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})
_CHALLENGE_MARKERS = (
    "attention required",
    "just a moment",
    "cf_chl_opt",
    "cf-chl",
    "challenge-platform",
    "turnstile",
    "verify you are human",
    "captcha",
    "access denied",
)


def _positive_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except TypeError, ValueError:
        return None
    if math.isnan(num) or num <= 0:
        return None
    return num


def _float_or_none(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except TypeError, ValueError:
        return None
    return None if math.isnan(num) else num


def _int_or_none(val: Any) -> int | None:
    num = _float_or_none(val)
    return round(num) if num is not None else None


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _clean_zip5(val: Any) -> str | None:
    s = _clean_str(val)
    if not s or len(s) < 5:
        return None
    z = s[:5]
    return z if is_valid_zip(z) else None


def _normalize_kia_url(raw: Any) -> str | None:
    """Normalize Kia dealer/VDP URLs (including ``http://UPPERCASE.COM``) to ``https://`` (RES-008, MFR-KIA)."""
    s = _clean_str(raw)
    if not s:
        return None
    if s.startswith("/"):
        if s.startswith("//"):
            return normalize_https_url(s)
        return normalize_https_url(f"{KIA_WEB_ORIGIN}{s}")
    stripped = _SCHEME_PREFIX_RE.sub("", s)
    if not stripped or " " in stripped:
        return None
    candidate = f"https://{stripped}"
    parsed = urlsplit(candidate)
    if not parsed.hostname or "." not in parsed.hostname:
        return None
    netloc = parsed.hostname.lower()
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    rebuilt = urlunsplit(("https", netloc, parsed.path, parsed.query, ""))
    return normalize_https_url(rebuilt)


def _check_html_or_challenge(resp: UpstreamResponse) -> None:
    snippet = resp.body[:4096].decode("utf-8", errors="replace").lstrip().lower()
    if any(m in snippet for m in _CHALLENGE_MARKERS):
        raise UpstreamPayloadError("Kia upstream blocked request with anti-bot challenge HTML.")
    if snippet.startswith(("<!doctype html", "<html")):
        raise UpstreamPayloadError("Kia upstream returned unexpected HTML page instead of JSON.")


def _parse_kia_json_or_empty(resp: UpstreamResponse) -> dict[str, Any] | None:
    """Decode Kia search response; non-HTML plain-text 200 (unknown year/series) returns None (MFR-KIA)."""
    if resp.status_code != 200:
        raise UpstreamStatusError(resp.status_code)
    if not resp.body or not resp.body.strip():
        return None
    try:
        payload = resp.json()
    except UpstreamPayloadError:
        # Kia returns HTTP 200 with a plain-text Java error string for unsupported year/series.
        return None
    if not isinstance(payload, dict):
        raise UpstreamPayloadError("Kia inventory response must be a JSON object.")
    if not payload:
        return None
    if "filterSet" not in payload and "inventoryVehicles" not in payload:
        raise UpstreamPayloadError(
            "Kia inventory response missing 'filterSet' and 'inventoryVehicles'."
        )
    return payload


def _extract_swatch_lookup(filter_set: dict[str, Any]) -> dict[str, str]:
    swatches: dict[str, str] = {}
    groups = filter_set.get("criteriaGroups")
    if not isinstance(groups, list):
        return swatches
    for group in groups:
        if not isinstance(group, dict) or group.get("groupName") != "Colors":
            continue
        criteria = group.get("groupCriteria")
        if not isinstance(criteria, list):
            continue
        for crit in criteria:
            if not isinstance(crit, dict) or crit.get("name") != "Exterior":
                continue
            elements = crit.get("elements")
            if not isinstance(elements, list):
                continue
            for el in elements:
                if not isinstance(el, dict):
                    continue
                raw_hex = _clean_str(el.get("baseHex"))
                if not raw_hex:
                    continue
                hex_val = normalize_hex_color(raw_hex if raw_hex.startswith("#") else f"#{raw_hex}")
                if not hex_val:
                    continue
                for key_name in ("name", "value"):
                    label = _clean_str(el.get(key_name))
                    if label:
                        swatches[label.lower()] = hex_val
    return swatches


def _parse_kia_drivetrain(
    item: dict[str, Any], drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    """Derive drivetrain from ``edwTrim`` first (MFR-KIA), falling back to ``drivetrain`` field."""
    edw = _clean_str(item.get("edwTrim"))
    if edw:
        m = _EDW_DRIVETRAIN_RE.search(edw)
        if m:
            return _DRIVETRAIN_MAP[m.group(1).upper()]

    dt_obj = item.get("drivetrain")
    candidates: list[str | None] = []
    if isinstance(dt_obj, dict):
        candidates.extend(
            [_clean_str(dt_obj.get("description")), _clean_str(dt_obj.get("drivetrain"))]
        )
    elif isinstance(dt_obj, str):
        candidates.append(_clean_str(dt_obj))
    candidates.append(_clean_str(item.get("drivetrainDescription")))

    for cand in candidates:
        if not cand:
            continue
        upper = cand.upper()
        if upper in _DRIVETRAIN_MAP:
            return _DRIVETRAIN_MAP[upper]
        m = _EDW_DRIVETRAIN_RE.search(upper)
        if m:
            return _DRIVETRAIN_MAP[m.group(1).upper()]
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=cand))
        return "UNKNOWN", "Unknown"

    return "UNKNOWN", "Unknown"


def _parse_kia_status(
    raw_status: str | None, drift: list[DriftObservation]
) -> tuple[AvailabilityStatus, str]:
    if not raw_status:
        return "UNKNOWN", "Unknown"
    upper = raw_status.strip().upper()
    mapped = _STATUS_MAP.get(upper)
    if mapped is None:
        drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=upper))
        return "UNKNOWN", upper
    return mapped


def _extract_kia_media(item: dict[str, Any]) -> Media:
    ext_imgs = item.get("exteriorImages")
    if isinstance(ext_imgs, dict):
        url = _normalize_kia_url(ext_imgs.get("exteriorProfile"))
        if url:
            return Media(
                primary=MediaPrimary(url=url, kind="RENDER"),
                hotlink_only=True,
            )
    return Media(hotlink_only=True)


def _extract_raw_dealer(
    d_info: dict[str, Any], *, code_fallback: str | None = None
) -> tuple[RawDealer, str | None]:
    loc_raw = d_info.get("location")
    loc: dict[str, Any] = loc_raw if isinstance(loc_raw, dict) else {}
    street_parts = [
        p for p in (_clean_str(loc.get("street1")), _clean_str(loc.get("street2"))) if p
    ]
    dealer_zip = _clean_zip5(loc.get("zipCode"))
    raw_code = _clean_str(d_info.get("code")) or code_fallback
    phone_val: str | None = None
    phones = d_info.get("phones")
    if isinstance(phones, list):
        for p in phones:
            if isinstance(p, dict) and p.get("type") in (None, "business"):
                cand = _clean_str(p.get("number"))
                if cand:
                    phone_val = cand
                    break
    raw_dealer = RawDealer(
        raw_code=raw_code,
        name=_clean_str(d_info.get("name")) or "Kia Dealer",
        address=", ".join(street_parts) if street_parts else None,
        city=_clean_str(loc.get("city")),
        state=_clean_str(loc.get("state")),
        zip=dealer_zip,
        phone=phone_val,
        website_url=_normalize_kia_url(d_info.get("url")),
        lat=_float_or_none(loc.get("latitude")),
        lon=_float_or_none(loc.get("longitude")),
    )
    return raw_dealer, dealer_zip


class KiaAdapter:
    """Pure Kia inventory and vinInfo adapter implementing UPS-001."""

    id = "kia"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=True,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=False,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=(KIA_WEB_ORIGIN,),
    )

    # UPS-002, UPS-010: Kia publishes only general website Terms of Service
    # (https://www.kia.com/us/en/terms-of-service), with no inventory-API cache or rate ceiling.
    # Images are hotlinked from www.kia.com. Search (`inventory/initial`) works with the genuine
    # python-httpx2 User-Agent alone; only `vinInfo` detail requires the declared Referer.
    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=True,
        panel_allowed=True,
        max_requests_per_search=KIA_MAX_REQUESTS_PER_SEARCH,
        max_retries=1,
        required_disclaimers=(),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url="https://www.kia.com/us/en/terms-of-service",
        terms_reviewed_at=date(2026, 12, 8),
        extra_headers=(
            HeaderException(name="Referer", value=KIA_REFERER_HEADER, reason=_REFERER_REASON),
        ),
        notes=(
            "Search sends only the genuine python-httpx2 User-Agent (no Origin/Referer). "
            "VIN detail (vinInfo) sends the owner-approved Referer: https://www.kia.com/ "
            "(verified 403 without Referer vs 200 with Referer)."
        ),
    )

    def __init__(self, *, default_page_size: int = KIA_DEFAULT_PAGE_SIZE) -> None:
        if default_page_size < 1:
            raise ValueError("Kia default_page_size must be >= 1.")
        self._default_page_size = default_page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> KiaAdapter:
        """Build from application Settings (Stage 0 adapter registry extension point)."""
        return cls(default_page_size=cfg.page_size_for(cls.id, KIA_DEFAULT_PAGE_SIZE))

    def _search_request(self, q: AdapterQuery, *, year: int, page: int = 1) -> UpstreamRequest:
        series = q.model.upstream.get("series") or q.model.upstream.get("code")
        if not series:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Kia upstream series code.")
        capped_radius = min(q.radius_mi, self.capabilities.max_radius)
        body: dict[str, Any] = {
            "series": series,
            "year": int(year),
            "zipCode": q.zip,
            "status": ["DS", "IT"],
            "selectedRange": capped_radius,
            "currentRange": capped_radius,
        }
        if page > 1:
            body["page"] = page
        return UpstreamRequest(
            method="POST",
            url=KIA_SEARCH_URL,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            json_body=body,
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, year=yr, page=1) for yr in q.years]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        _check_html_or_challenge(first)
        payload = _parse_kia_json_or_empty(first)
        if payload is None:
            return []
        fs = payload.get("filterSet")
        if not isinstance(fs, dict):
            return []
        dealers = fs.get("dealers")
        if not isinstance(dealers, list) or not dealers:
            return []

        items = payload.get("inventoryVehicles")
        returned_count = len(items) if isinstance(items, list) else 0
        total_count = _int_or_none(payload.get("vehicleCount")) or 0
        page_size = _int_or_none(fs.get("pageSize")) or self._default_page_size

        # Live Kia initial responses return all matching vehicles in one payload even when
        # vehicleCount > filterSet.pageSize. Paginate only when the response is truncated.
        if total_count <= returned_count or returned_count == 0 or page_size <= 0:
            return []

        total_pages_for_year = math.ceil(total_count / page_size)
        budget = min(max_pages, self.policy.max_requests_per_search)
        initial_count = max(1, len(q.years))
        max_extra = max(0, budget - initial_count)
        if max_extra <= 0 or total_pages_for_year <= 1:
            return []

        year = _int_or_none(fs.get("year")) or (q.years[0] if q.years else 0)
        last_page = min(total_pages_for_year, 1 + max_extra)
        return [self._search_request(q, year=year, page=p) for p in range(2, last_page + 1)]

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        seen_vins: set[str] = set()
        vehicles: list[RawVehicle] = []
        had_out_of_radius = False
        year_totals: dict[int, int] = {}
        pages_unattributed = 0
        pages_fetched: dict[int, int] = {}
        pages_needed: dict[int, int] = {}

        for idx, resp in enumerate(responses):
            _check_html_or_challenge(resp)
            try:
                payload = _parse_kia_json_or_empty(resp)
            except UpstreamPayloadError, UpstreamStatusError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            fs = payload.get("filterSet") if payload is not None else None
            resp_year = _int_or_none(fs.get("year")) if isinstance(fs, dict) else None
            if resp_year is None:
                pages_unattributed += 1
            else:
                pages_fetched[resp_year] = pages_fetched.get(resp_year, 0) + 1
            if payload is None or not isinstance(fs, dict):
                continue

            dealers_raw = fs.get("dealers")
            # MFR-KIA: an empty dealer list indicates nationwide near-matches -> empty inventory.
            if not isinstance(dealers_raw, list) or not dealers_raw:
                continue

            items = payload.get("inventoryVehicles")
            if items is None:
                continue
            if not isinstance(items, list):
                if idx == 0:
                    raise UpstreamPayloadError("Kia 'inventoryVehicles' must be a list.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            resp_total = _int_or_none(payload.get("vehicleCount"))
            page_num = _int_or_none(fs.get("page")) or 1
            page_size = _int_or_none(fs.get("pageSize")) or self._default_page_size
            if resp_year is not None and resp_total is not None:
                year_totals[resp_year] = max(year_totals.get(resp_year, 0), resp_total)
            if (
                page_num == 1
                and resp_total is not None
                and resp_total > len(items) > 0
                and page_size > 0
            ):
                implied_pages = math.ceil(resp_total / page_size)
                if resp_year is None:
                    pages_unattributed += implied_pages - 1
                else:
                    pages_needed[resp_year] = max(pages_needed.get(resp_year, 0), implied_pages)

            dealers_by_code: dict[str, dict[str, Any]] = {}
            for d in dealers_raw:
                if isinstance(d, dict):
                    dc = _clean_str(d.get("code"))
                    if dc:
                        dealers_by_code[dc] = d

            swatch_lookup = _extract_swatch_lookup(fs)

            for item in items:
                if not isinstance(item, dict):
                    continue
                parsed_v, dropped_radius = self._parse_item(
                    item,
                    q,
                    dealers_by_code=dealers_by_code,
                    swatch_lookup=swatch_lookup,
                    drift=drift,
                )
                if dropped_radius:
                    had_out_of_radius = True
                    continue
                if parsed_v is not None and parsed_v.vin not in seen_vins:
                    seen_vins.add(parsed_v.vin)
                    vehicles.append(parsed_v)

        vehicles.sort(
            key=lambda v: (
                v.distance_miles is None,
                v.distance_miles if v.distance_miles is not None else 0.0,
            )
        )
        total_reported = (
            len(vehicles)
            if had_out_of_radius or not year_totals
            else max(len(vehicles), sum(year_totals.values()))
        )
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=max(
                1,
                pages_unattributed
                + sum(max(n, pages_needed.get(y, 0)) for y, n in pages_fetched.items()),
            ),
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_item(
        self,
        item: dict[str, Any],
        q: AdapterQuery,
        *,
        dealers_by_code: dict[str, dict[str, Any]],
        swatch_lookup: dict[str, str],
        drift: list[DriftObservation],
    ) -> tuple[RawVehicle | None, bool]:
        vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("vin"))))
            return None, False

        year = _int_or_none(item.get("year"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None, False

        item_dealer_raw = item.get("dealer")
        item_dealer: dict[str, Any] = item_dealer_raw if isinstance(item_dealer_raw, dict) else {}
        dealer_code = _clean_str(item.get("dealerCode")) or _clean_str(item_dealer.get("code"))
        d_info = dealers_by_code.get(dealer_code) if dealer_code else None

        raw_dist = _float_or_none(item_dealer.get("distance"))
        if raw_dist is None and d_info is not None:
            raw_dist = _float_or_none(d_info.get("distance"))
        distance = round(raw_dist, 2) if raw_dist is not None else None

        # UPS-008: drop silent upstream range-expansion fallbacks beyond the queried radius.
        if distance is not None and distance > q.radius_mi:
            return None, True

        raw_dealer: RawDealer | None = None
        dealer_zip: str | None = None
        if d_info is not None:
            raw_dealer, dealer_zip = _extract_raw_dealer(d_info, code_fallback=dealer_code)
        else:
            # MFR-KIA: keep vehicle with null dealer and emit drift warning rather than crashing.
            drift.append(DriftObservation(kind="MISSING_DEALER", value=dealer_code or vin))

        avail_status, avail_label = _parse_kia_status(_clean_str(item.get("status")), drift)
        dt_code, dt_label = _parse_kia_drivetrain(item, drift)

        ext_color = _clean_str(item.get("extColor"))
        ext_swatch = swatch_lookup.get(ext_color.lower()) if ext_color else None
        int_color = _clean_str(item.get("intColor"))

        # MFR-KIA: full trim name when available; edwTrim is fallback only when trim is absent.
        trim = _clean_str(item.get("trim")) or _clean_str(item.get("edwTrim"))

        vdp_url = _normalize_kia_url(item_dealer.get("vdp_URL") or item.get("vdp_URL"))
        detail_ref = encode_detail_ref(
            model_slug=q.model.slug,
            model_year=year,
            dealer_code=dealer_code if d_info is not None else None,
            dealer_zip=dealer_zip,
        )

        return (
            RawVehicle(
                vin=vin,
                model_year=year,
                model_variant=None,
                trim=trim,
                exterior_color=ext_color,
                exterior_generic_color=None,
                exterior_swatch_hex=ext_swatch,
                interior_color=int_color,
                drivetrain=dt_code,
                drivetrain_label=dt_label,
                msrp=_positive_float(item.get("msrp")),
                advertised_price=_positive_float(item.get("dealerPrice")),
                availability_status=avail_status,
                availability_label=avail_label,
                availability_date=None,
                seller_type="DEALER",
                dealer=raw_dealer,
                distance_miles=distance,
                upstream_days_on_lot=None,
                media=_extract_kia_media(item),
                links=Links(dealer_vehicle_page=vdp_url),
                detail_ref=detail_ref,
                attribution=None,
            ),
            False,
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del model
        if not ref:
            return None
        dealer_zip = _clean_zip5(ref.get("dealer_zip"))
        if not dealer_zip:
            return None
        return UpstreamRequest(
            method="GET",
            url=f"{KIA_VIN_INFO_BASE_URL}/{dealer_zip}/{vin}",
            headers={"Accept": "application/json", **self.policy.extra_header_map()},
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
        model_slug = (model.slug if model else None) or (ref.get("model_slug") if ref else None)
        if response.status_code == 404:
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )
        if response.status_code != 200:
            _check_html_or_challenge(response)
            raise UpstreamStatusError(response.status_code)

        _check_html_or_challenge(response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Kia detail response must be a JSON object.")

        vehicles_raw = payload.get("vehicles")
        if (
            not isinstance(vehicles_raw, list)
            or not vehicles_raw
            or not isinstance(vehicles_raw[0], dict)
        ):
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        v = vehicles_raw[0]
        returned_vin = normalize_vin(_clean_str(v.get("vin")))
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        dealers_raw = payload.get("dealers")
        d: dict[str, Any] = {}
        v_dealer_code = _clean_str(v.get("dealerCode"))
        if isinstance(dealers_raw, list) and dealers_raw:
            matched = next(
                (
                    cand
                    for cand in dealers_raw
                    if isinstance(cand, dict)
                    and v_dealer_code
                    and _clean_str(cand.get("code")) == v_dealer_code
                ),
                None,
            )
            if matched is not None:
                d = matched
            elif isinstance(dealers_raw[0], dict):
                d = dealers_raw[0]

        drift: list[DriftObservation] = []
        avail_status, avail_label = _parse_kia_status(_clean_str(v.get("status")), drift)
        dt_code, dt_label = _parse_kia_drivetrain(v, drift)

        year_obj = v.get("year")
        year_val = year_obj.get("year") if isinstance(year_obj, dict) else year_obj
        model_year = _int_or_none(year_val) or (ref.get("model_year") if ref else None) or 0

        trim_obj = v.get("trim")
        trim = (
            _clean_str(trim_obj.get("name") or trim_obj.get("longName") or trim_obj.get("desc"))
            if isinstance(trim_obj, dict)
            else _clean_str(trim_obj)
        ) or _clean_str(v.get("edwTrim"))

        ext_obj = v.get("exteriorColor")
        ext_dict: dict[str, Any] = ext_obj if isinstance(ext_obj, dict) else {}
        ext_color = _clean_str(ext_dict.get("name") or ext_dict.get("description"))
        raw_ext_hex = _clean_str(ext_dict.get("baseHex"))
        ext_swatch = (
            normalize_hex_color(raw_ext_hex if raw_ext_hex.startswith("#") else f"#{raw_ext_hex}")
            if raw_ext_hex
            else None
        )

        int_obj = v.get("interiorColor")
        int_dict: dict[str, Any] = int_obj if isinstance(int_obj, dict) else {}
        int_color = _clean_str(int_dict.get("description") or int_dict.get("name"))
        raw_int_hex = _clean_str(int_dict.get("baseHex"))
        int_swatch = (
            normalize_hex_color(raw_int_hex if raw_int_hex.startswith("#") else f"#{raw_int_hex}")
            if raw_int_hex
            else None
        )

        ext_images = ext_dict.get("images")
        img_url = (
            _normalize_kia_url(ext_images.get("exteriorProfile"))
            if isinstance(ext_images, dict)
            else None
        )
        media = (
            Media(primary=MediaPrimary(url=img_url, kind="RENDER"), hotlink_only=True)
            if img_url
            else Media(hotlink_only=True)
        )
        detail_media = (
            DetailMedia(primary=MediaPrimary(url=img_url, kind="RENDER"), hotlink_only=True)
            if img_url
            else None
        )

        raw_dealer: RawDealer | None = None
        dealer_zip: str | None = _clean_zip5(ref.get("dealer_zip")) if ref else None
        if d:
            raw_dealer, extracted_zip = _extract_raw_dealer(d, code_fallback=v_dealer_code)
            if extracted_zip:
                dealer_zip = extracted_zip
        elif v_dealer_code:
            raw_dealer = RawDealer(raw_code=v_dealer_code, name="Kia Dealer")

        dealer_code = (raw_dealer.raw_code if raw_dealer else None) or v_dealer_code
        vdp_url = _normalize_kia_url(v.get("vdp_URL"))
        links = Links(dealer_vehicle_page=vdp_url)

        raw_vehicle = RawVehicle(
            vin=vin,
            model_year=model_year,
            model_variant=None,
            trim=trim,
            exterior_color=ext_color,
            exterior_generic_color=None,
            exterior_swatch_hex=ext_swatch,
            interior_color=int_color,
            interior_swatch_hex=int_swatch,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=_positive_float(v.get("msrp")),
            advertised_price=_positive_float(v.get("dealerPrice")),
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=None,
            seller_type="DEALER",
            dealer=raw_dealer,
            distance_miles=None,
            upstream_days_on_lot=None,
            media=media,
            links=links,
            detail_ref=encode_detail_ref(
                model_slug=model_slug,
                model_year=model_year if model_year else None,
                dealer_code=dealer_code,
                dealer_zip=dealer_zip,
            )
            if model_slug
            else None,
            attribution=None,
        )

        items = self._build_detail_items(
            v,
            d,
            ext_dict=ext_dict,
            int_dict=int_dict,
            avail_label=avail_label,
            dt_label=dt_label,
        )
        return ParsedDetail(
            vin=vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=links,
            media=detail_media,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self,
        v: dict[str, Any],
        d: dict[str, Any],
        *,
        ext_dict: dict[str, Any],
        int_dict: dict[str, Any],
        avail_label: str,
        dt_label: str,
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order without empty or search-relative entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if value is None:
                return
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in _PLACEHOLDER_TOKENS:
                return
            items.append(DetailItem(section=section, label=label, value=cleaned))

        # 1. Pricing
        msrp = _positive_float(v.get("msrp"))
        if msrp is not None:
            add("Pricing", "MSRP", format_currency(msrp))
        dealer_price = _positive_float(v.get("dealerPrice"))
        if dealer_price is not None:
            add("Pricing", "Dealer Price", format_currency(dealer_price))

        # 2. Performance
        add("Performance", "Engine Displacement", _clean_str(v.get("engineDisplacement")))
        cyl_obj = v.get("engineCylinders")
        cyl_val = cyl_obj.get("engineCylinders") if isinstance(cyl_obj, dict) else cyl_obj
        add("Performance", "Engine Cylinders", _clean_str(cyl_val))
        trans_obj = v.get("transmission")
        trans_val = trans_obj.get("transmission") if isinstance(trans_obj, dict) else trans_obj
        add("Performance", "Transmission", _clean_str(trans_val))

        # 3. Drivetrain & range
        add("Drivetrain & range", "Drivetrain", dt_label)
        add("Drivetrain & range", "Mileage", _clean_str(v.get("mileage")))

        # 4. Options & packages
        add("Options & packages", "Option Package Code", _clean_str(v.get("optionPackageCode")))
        options_raw = v.get("options")
        if isinstance(options_raw, list):
            opt_parts = [c for c in (_clean_str(o) for o in options_raw) if c]
            if opt_parts:
                add("Options & packages", "Options", ", ".join(opt_parts))

        features_raw = v.get("features")
        if (
            isinstance(features_raw, list)
            and features_raw
            and isinstance(features_raw[0], dict)
            and isinstance(features_raw[0].get("options"), list)
        ):
            feat_parts = [c for c in (_clean_str(f) for f in features_raw[0]["options"]) if c]
            if feat_parts:
                add("Options & packages", "Top Features", ", ".join(feat_parts))

        # 5. Order & production
        add("Order & production", "Model Code", _clean_str(v.get("modelCode")))
        add("Order & production", "Series ID", _clean_str(v.get("seriesId")))
        add("Order & production", "Exterior Color Code", _clean_str(ext_dict.get("code")))
        add("Order & production", "Interior Color Code", _clean_str(int_dict.get("code")))
        add("Order & production", "Body Description", _clean_str(v.get("bodyDescription")))

        # 6. Logistics
        if avail_label != "Unknown":
            add("Logistics", "Inventory Status", avail_label)

        # 8. Dealer
        if d:
            add("Dealer", "Dealer Name", title_case(_clean_str(d.get("name"))))
            add(
                "Dealer",
                "Dealer Code",
                _clean_str(d.get("code")) or _clean_str(v.get("dealerCode")),
            )
            loc_raw = d.get("location")
            loc: dict[str, Any] = loc_raw if isinstance(loc_raw, dict) else {}
            street_parts = [
                title_case(p)
                for p in (_clean_str(loc.get("street1")), _clean_str(loc.get("street2")))
                if p
            ]
            street_line = ", ".join(p for p in street_parts if p)
            city = title_case(_clean_str(loc.get("city")))
            state = _clean_str(loc.get("state"))
            zip_cd = _clean_zip5(loc.get("zipCode"))
            city_state_zip = " ".join(
                part
                for part in (
                    f"{city}," if city else None,
                    state.upper() if state else None,
                    zip_cd,
                )
                if part
            )
            full_addr = ", ".join(part for part in (street_line, city_state_zip) if part)
            if full_addr:
                add("Dealer", "Address", full_addr)

            phones = d.get("phones")
            if isinstance(phones, list):
                for p in phones:
                    if isinstance(p, dict) and p.get("type") in (None, "business"):
                        formatted_phone = format_phone_display(_clean_str(p.get("number")))
                        if formatted_phone:
                            add("Dealer", "Phone", formatted_phone)
                            break
            add("Dealer", "Website", _normalize_kia_url(d.get("url")))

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
