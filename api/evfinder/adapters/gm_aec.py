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

"""Shared GM AEC inventory and VIN-detail adapter for Chevrolet, GMC, and Cadillac (MFR-CHE, MFR-GMC, MFR-CAD, UPS-001, UPS-010)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from evfinder.adapters.base import (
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
from evfinder.adapters.gm_colors import (
    GmBrandSlug,
    GmColorFacets,
    clean_color_name,
    resolve_gm_colors,
)
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    normalize_https_url,
    parse_iso_date,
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

MAX_GM_PAGE_SIZE = 20
MAX_GM_RADIUS_MILES = 250
GM_TERMS_URL = "https://www.gm.com/terms-of-use"
# §9 Q41: header the relay Worker (relay/gm-relay) checks; it never forwards it to GM.
GM_RELAY_KEY_HEADER = "X-EVF-Relay-Key"

_SEARCH_PATH = "/aec-cp-discovery-api/p/v1/vehicles/search"
_FACETS_PATH = "/aec-cp-discovery-api/p/v1/vehicles/facets"
_DETAIL_PATH = "/aec-cp-ims-apigateway/p/v1/vehicles/detail"

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})
_HTML_TAG_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_NON_BEV_FUEL_TOKENS = ("gasoline", "diesel", "flex fuel", "hybrid", "plug-in", "phev")
# Filter out bogus placeholder BEV MPGe figures (e.g. Equinox EV upstream `10` MPG placeholder).
MIN_PLAUSIBLE_BEV_MPGE = 25

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "AWD": ("AWD", "All Wheel Drive"),
    "EAWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "4WD": ("4WD", "Four Wheel Drive"),
    "4X4": ("4WD", "Four Wheel Drive"),
    "FOUR WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
    "FOUR-WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
}

_STATUS_MAP: dict[str, AvailabilityStatus] = {
    "AVAILABLE NOW": "IN_STOCK",
    "AVAILABLE": "IN_STOCK",
    "IN STOCK": "IN_STOCK",
    "DEALER STOCK": "IN_STOCK",
    "IN TRANSIT": "IN_TRANSIT",
    "READY TO SHIP TO DEALER": "IN_TRANSIT",
    "SHIPPED": "IN_TRANSIT",
    "AT PORT": "IN_TRANSIT",
    "ARRIVING SOON": "IN_TRANSIT",
    "IN PRODUCTION": "IN_PRODUCTION",
    "PRODUCED": "IN_PRODUCTION",
    "ORDER RECEIVED": "IN_PRODUCTION",
}


@dataclass(frozen=True, slots=True)
class GmBrandConfig:
    """Per-brand GM AEC endpoint and catalog configuration."""

    make_slug: GmBrandSlug
    make_name: str
    program_id: str
    base_url: str
    image_hosts: tuple[str, ...]
    include_ev_category_filter: bool = False
    model_name_to_slug: tuple[tuple[str, str], ...] = ()


CHEVROLET_CONFIG = GmBrandConfig(
    make_slug="chevrolet",
    make_name="Chevrolet",
    program_id="CHEVROLET",
    base_url="https://www.chevrolet.com/chevrolet/shopping/api",
    image_hosts=(
        "https://cgi.chevrolet.com",
        "https://cgi.gm.com",
        "https://www.chevrolet.com",
    ),
    include_ev_category_filter=False,
    model_name_to_slug=(
        ("blazer ev", "blazer-ev"),
        ("bolt", "bolt"),
        ("equinox ev", "equinox-ev"),
        ("silverado ev", "silverado-ev"),
    ),
)

GMC_CONFIG = GmBrandConfig(
    make_slug="gmc",
    make_name="GMC",
    program_id="GMC",
    base_url="https://www.gmc.com/gmc/shopping/api",
    image_hosts=(
        "https://cgi.gmc.com",
        "https://cgi.gm.com",
        "https://www.gmc.com",
    ),
    include_ev_category_filter=False,
    model_name_to_slug=(
        ("hummer ev pickup", "hummer-ev-pickup"),
        ("hummer ev suv", "hummer-ev-suv"),
        ("sierra ev", "sierra-ev"),
    ),
)

CADILLAC_CONFIG = GmBrandConfig(
    make_slug="cadillac",
    make_name="Cadillac",
    program_id="CADILLAC",
    base_url="https://www.cadillac.com/cadillac/shopping/api",
    image_hosts=(
        "https://cgi.cadillac.com",
        "https://cgi.gm.com",
        "https://www.cadillac.com",
    ),
    include_ev_category_filter=True,
    model_name_to_slug=(
        ("escalade iql", "escalade-iql"),
        ("escalade iq", "escalade-iq"),
        ("lyriq", "lyriq"),
        ("optiq", "optiq"),
        ("vistiq", "vistiq"),
    ),
)


@dataclass(frozen=True, slots=True)
class GmRelay:
    """Our Cloudflare Worker that forwards GM AEC calls GM refuses from Google Cloud (§9 Q41)."""

    url: str
    key: str = field(repr=False)

    @classmethod
    def from_settings(cls, cfg: Settings) -> GmRelay | None:
        if cfg.gm_relay_url is None or cfg.gm_relay_key is None:
            return None
        return cls(url=cfg.gm_relay_url.rstrip("/"), key=cfg.gm_relay_key.get_secret_value())


GM_BRAND_CONFIGS: dict[GmBrandSlug, GmBrandConfig] = {
    "chevrolet": CHEVROLET_CONFIG,
    "gmc": GMC_CONFIG,
    "cadillac": CADILLAC_CONFIG,
}


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _named(val: Any) -> Any:
    """Detail payloads wrap base colors as ``{"name": ...}``; search hits carry plain strings."""
    return val.get("name") if isinstance(val, dict) else val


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


def _parse_gm_date(raw: Any) -> date | None:
    """Parse GM ISO or English month date strings (e.g. ``'December 16, 2026'``) without TZ shift."""
    if not isinstance(raw, str):
        return None
    s = " ".join(raw.strip().split())
    if not s:
        return None
    iso = parse_iso_date(s)
    if iso is not None:
        return iso
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _is_bev(item: dict[str, Any]) -> bool:
    """Exclude any non-BEV vehicle returned by an upstream search (CAT-001)."""
    raw_fuel = item.get("fuelType")
    if isinstance(raw_fuel, str) and raw_fuel.strip():
        low = raw_fuel.strip().lower()
        if any(tok in low for tok in _NON_BEV_FUEL_TOKENS):
            return False
    return True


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
        raise UpstreamPayloadError("GM AEC returned unexpected HTML body instead of JSON.")


def _is_not_found_payload(payload: dict[str, Any]) -> bool:
    err = payload.get("errorDetails")
    if isinstance(err, dict):
        key = str(err.get("key") or "")
        code = str(err.get("errorCode") or "")
        if "notfound" in key.lower() or "null-inventory" in code.lower():
            return True
    return False


def _is_facets_payload(resp: UpstreamResponse, payload: dict[str, Any]) -> bool:
    if resp.url.endswith(_FACETS_PATH):
        return True
    data = payload.get("data")
    return bool(
        isinstance(data, dict)
        and "hits" not in data
        and ("exteriorColor" in data or "interiorColor" in data or "model" in data)
    )


def _parse_drivetrain(raw_drive: Any, drift: list[DriftObservation]) -> tuple[Drivetrain, str]:
    cleaned = _clean_str(raw_drive)
    if not cleaned:
        return "UNKNOWN", "Unknown"
    mapped = _DRIVETRAIN_MAP.get(cleaned.upper())
    if mapped is not None:
        return mapped
    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=cleaned))
    return "UNKNOWN", title_case(cleaned) or "Unknown"


def _parse_availability(
    status_obj: Any,
    stock_details: Any,
    drift: list[DriftObservation],
) -> tuple[AvailabilityStatus, str, date | None]:
    """Normalize GM status & delivery date while keeping recalled vehicles unlabelled (UPS-008)."""
    sd = stock_details if isinstance(stock_details, dict) else {}
    est_date = _parse_gm_date(sd.get("estimatedDeliveryDate"))
    stock_type = (_clean_str(sd.get("type")) or "").lower()

    st = status_obj if isinstance(status_obj, dict) else {}
    raw_status = _clean_str(st.get("value"))

    if raw_status:
        mapped = _STATUS_MAP.get(raw_status.upper())
        if mapped is not None:
            return mapped, raw_status, est_date
        drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=raw_status))
        return "UNKNOWN", raw_status, est_date

    if stock_type in {"centralstock", "intransit"}:
        return "IN_TRANSIT", "In Transit", est_date

    return "UNKNOWN", "Check With Dealer", est_date


def _parse_dealer(
    dealer_obj: Any, *, default_name: str
) -> tuple[RawDealer | None, str | None, str | None, float | None]:
    if not isinstance(dealer_obj, dict):
        return None, None, None, None
    bac = _clean_str(dealer_obj.get("bac"))
    name = _clean_str(dealer_obj.get("name"))
    raw_postal = _clean_str(dealer_obj.get("postalCode"))
    dealer_zip: str | None = None
    if raw_postal:
        digits = "".join(ch for ch in raw_postal if ch.isdigit())
        if len(digits) >= 5:
            dealer_zip = digits[:5]

    dist_obj = dealer_obj.get("distance")
    raw_dist = dist_obj.get("value") if isinstance(dist_obj, dict) else None
    dist = _float_or_none(raw_dist)
    if dist is not None:
        dist = round(max(0.0, dist), 1)

    if not name and not bac:
        return None, None, dealer_zip, dist

    raw_dealer = RawDealer(
        raw_code=bac,
        name=name or default_name,
        address=_clean_str(dealer_obj.get("address")),
        city=_clean_str(dealer_obj.get("city")),
        state=_clean_str(dealer_obj.get("state")),
        zip=dealer_zip,
        phone=_clean_str(dealer_obj.get("phone")),
        website_url=normalize_https_url(dealer_obj.get("websiteUrl") or dealer_obj.get("url")),
        lat=_float_or_none(dealer_obj.get("latitude")),
        lon=_float_or_none(dealer_obj.get("longitude")),
    )
    return raw_dealer, bac, dealer_zip, dist


def _extract_primary_image_url(item: dict[str, Any]) -> str | None:
    images = item.get("images")
    if isinstance(images, list):
        for entry in images:
            if isinstance(entry, dict):
                url = normalize_https_url(entry.get("url"))
                if url:
                    return url
    return None


def _extract_cash_price(pricing: Any, key: str) -> float | None:
    if not isinstance(pricing, dict):
        return None
    cash = pricing.get("cash")
    if not isinstance(cash, dict):
        return None
    field = cash.get(key)
    if isinstance(field, dict):
        return _positive_float(field.get("value"))
    return _positive_float(field)


class GmAecAdapter:
    """Pure shared GM AEC adapter configured per brand (Chevrolet, GMC, Cadillac)."""

    version = "1.0.0"

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=True,
        panel_allowed=True,
        max_requests_per_search=51,
        max_retries=1,
        required_disclaimers=(),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=GM_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 8),
    )

    def __init__(
        self,
        config: GmBrandConfig,
        *,
        page_size: int = MAX_GM_PAGE_SIZE,
        relay: GmRelay | None = None,
    ) -> None:
        if not 1 <= page_size <= MAX_GM_PAGE_SIZE:
            raise ValueError(f"GM AEC page_size must be between 1 and {MAX_GM_PAGE_SIZE}.")
        self._config = config
        self._page_size = page_size
        self._relay = relay
        # The relay keeps GM's path (/<brand>/shopping/api/...) and swaps only the origin.
        self._base_url = (
            config.base_url if relay is None else f"{relay.url}{urlsplit(config.base_url).path}"
        )
        self.id = config.make_slug
        self.capabilities = AdapterCapabilities(
            needs_geo=False,
            has_detail=True,
            has_window_sticker=False,
            max_radius=MAX_GM_RADIUS_MILES,
            result_window_cap=None,
            national_query=False,
            provides_in_transit=True,
            provides_advertised_price=True,
            provides_days_on_lot=False,
            accepts_year_list=True,
            provides_dealer_coordinates=False,
            distance_ordered=True,
            supports_vin_only_detail=True,
            unreported_fields=("upstreamDaysOnLot",),
            allowed_transports=("server",),
            image_hosts=config.image_hosts,
        )

    def _headers(self, *, client_id: str = "T1_VSR") -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "oemId": "GM",
            "programId": self._config.program_id,
            "tenantId": "0",
            "dealerId": "0",
            "client": client_id,
        }
        if self._relay is not None:
            headers[GM_RELAY_KEY_HEADER] = self._relay.key
        return headers

    def _build_filters(self, q: AdapterQuery, *, include_years: bool) -> dict[str, Any]:
        model_code = q.model.upstream.get("model") or q.model.upstream.get("code")
        if not model_code:
            raise ValueError(
                f"Catalog model {self.id}/{q.model.slug!r} has no GM AEC upstream model mapping."
            )
        radius = min(max(1, q.radius_mi), MAX_GM_RADIUS_MILES)
        filters: dict[str, Any] = {}
        if self._config.include_ev_category_filter and include_years:
            filters["vehicleCategory"] = {"values": ["EV"]}
        if include_years and q.years:
            filters["year"] = {"values": [str(y) for y in q.years]}
        filters["model"] = {"values": [model_code]}
        for extra_key in ("series", "vehicleType"):
            extra_val = q.model.upstream.get(extra_key)
            if extra_val:
                filters[extra_key] = {"values": [extra_val]}
        filters["geo"] = {"zipCode": q.zip, "radius": radius}
        return filters

    def _search_request(self, q: AdapterQuery, *, pagination: dict[str, Any]) -> UpstreamRequest:
        return UpstreamRequest(
            method="POST",
            url=f"{self._base_url}{_SEARCH_PATH}",
            headers=self._headers(client_id="T1_VSR"),
            json_body={
                "filters": self._build_filters(q, include_years=True),
                "sort": {"name": "distance", "order": "ASC"},
                "paymentTypes": ["CASH"],
                "pagination": pagination,
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def _facets_request(self, q: AdapterQuery) -> UpstreamRequest:
        return UpstreamRequest(
            method="POST",
            url=f"{self._base_url}{_FACETS_PATH}",
            headers=self._headers(client_id="T1_VSR"),
            json_body={
                "filters": self._build_filters(q, include_years=False),
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, pagination={"size": self._page_size})]

    def next_requests(
        self,
        first: UpstreamResponse,
        q: AdapterQuery,
        *,
        max_pages: int,
        seen_tokens: set[str] | None = None,
    ) -> list[UpstreamRequest]:
        _check_not_challenge(first)
        if first.status_code == 404:
            return []
        if first.status_code != 200:
            raise UpstreamStatusError(first.status_code)

        payload = first.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("GM AEC search response must be a JSON object.")
        if _is_not_found_payload(payload):
            return []

        data = payload.get("data")
        if not isinstance(data, dict):
            raise UpstreamPayloadError("GM AEC search response missing 'data' object.")

        hits = data.get("hits")
        if not isinstance(hits, list):
            raise UpstreamPayloadError("GM AEC 'data.hits' must be a list.")
        count = _int_or_none(data.get("count"))
        if not hits or (count is not None and count <= 0):
            return []

        # Always fetch year-less color facets whenever >= 1 vehicle exists (fixes MFR-CAD <= 20 defect).
        follow_ups: list[UpstreamRequest] = [self._facets_request(q)]

        pag = data.get("pagination")
        raw_token = pag.get("nextPageToken") if isinstance(pag, dict) else None
        token = raw_token.strip() if isinstance(raw_token, str) and raw_token.strip() else None
        if token is None:
            return follow_ups
        if seen_tokens is not None and token in seen_tokens:
            return follow_ups

        total_pages = max(1, math.ceil(count / self._page_size)) if count is not None else 2
        max_search_pages = min(
            total_pages,
            max_pages,
            max(1, self.policy.max_requests_per_search - 1),
        )
        if max_search_pages <= 1:
            return follow_ups

        # Page 2 uses nextPageToken directly; pages 3..N use GM AEC's Elasticsearch `from` offset
        # so InventoryService can fan out all pages concurrently within UPS-003 limits.
        follow_ups.append(
            self._search_request(q, pagination={"size": self._page_size, "nextPageToken": token})
        )
        for page_num in range(3, max_search_pages + 1):
            follow_ups.append(
                self._search_request(
                    q,
                    pagination={
                        "size": self._page_size,
                        "from": (page_num - 1) * self._page_size,
                    },
                )
            )
        return follow_ups

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        facets = GmColorFacets()
        search_payloads: list[tuple[int, dict[str, Any]]] = []

        for idx, resp in enumerate(responses):
            _check_not_challenge(resp)
            if resp.status_code == 404:
                if idx == 0:
                    return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)
                continue
            if resp.status_code != 200:
                if idx == 0:
                    raise UpstreamStatusError(resp.status_code)
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            try:
                payload = resp.json()
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            if not isinstance(payload, dict):
                if idx == 0:
                    raise UpstreamPayloadError("GM AEC response must be a JSON object.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            if _is_facets_payload(resp, payload):
                facets = GmColorFacets.from_payload(payload)
                continue

            if _is_not_found_payload(payload):
                if idx == 0:
                    return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)
                continue

            search_payloads.append((idx, payload))

        if not search_payloads:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1

        for s_idx, (orig_idx, payload) in enumerate(search_payloads):
            data = payload.get("data")
            if not isinstance(data, dict):
                if orig_idx == 0 or s_idx == 0:
                    raise UpstreamPayloadError(
                        "GM AEC search page 1 response has unexpected shape."
                    )
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(orig_idx + 1)))
                continue

            if s_idx == 0:
                total_reported = _int_or_none(data.get("count"))
                if total_reported is not None and total_reported > 0:
                    total_pages = max(1, math.ceil(total_reported / self._page_size))

            hits = data.get("hits")
            if hits is None:
                continue
            if not isinstance(hits, list):
                if orig_idx == 0 or s_idx == 0:
                    raise UpstreamPayloadError("GM AEC 'data.hits' is not a list.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(orig_idx + 1)))
                continue

            for item in hits:
                if not isinstance(item, dict):
                    continue
                parsed_v = self._parse_search_hit(item, q=q, facets=facets, drift=drift)
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=total_pages,
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_search_hit(
        self,
        item: dict[str, Any],
        *,
        q: AdapterQuery,
        facets: GmColorFacets,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        if not _is_bev(item):
            return None

        raw_vin = item.get("id") if isinstance(item.get("id"), str) else item.get("vin")
        vin = normalize_vin(raw_vin if isinstance(raw_vin, str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(raw_vin)))
            return None

        year = _int_or_none(item.get("year") or item.get("modelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        variant = item.get("variant")
        trim = _clean_str(variant.get("name")) if isinstance(variant, dict) else None

        image_url = _extract_primary_image_url(item)
        pkg_raw = item.get("packageOemCodes")
        pkg_codes = (
            tuple(c for c in pkg_raw if isinstance(c, str)) if isinstance(pkg_raw, list) else ()
        )
        ext_color, int_color = resolve_gm_colors(
            brand=self._config.make_slug,
            image_url=image_url,
            facets=facets,
            package_codes=pkg_codes,
            trim=trim,
            base_exterior=_clean_str(item.get("baseExteriorColor")),
            base_interior=_clean_str(item.get("interiorColor") or item.get("baseInteriorColor")),
            drift=drift,
        )

        avail_status, avail_label, avail_date = _parse_availability(
            item.get("status"), item.get("stockDetails"), drift
        )
        dt_code, dt_label = _parse_drivetrain(item.get("driveType"), drift)

        dealer, dealer_code, dealer_zip, distance = _parse_dealer(
            item.get("dealer"), default_name=f"{self._config.make_name} Dealer"
        )

        msrp = _extract_cash_price(item.get("pricing"), "msrp")
        advertised = _extract_cash_price(item.get("pricing"), "netPrice") or _extract_cash_price(
            item.get("pricing"), "dealerFeaturedPrice"
        )

        media = (
            Media(
                primary=MediaPrimary(url=image_url, kind="RENDER"),
                hotlink_only=True,
            )
            if image_url
            else Media(hotlink_only=True)
        )

        detail_ref = encode_detail_ref(
            model_slug=q.model.slug,
            model_year=year,
            dealer_code=dealer_code,
            dealer_zip=dealer_zip,
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=trim,
            exterior_color=ext_color,
            exterior_generic_color=clean_color_name(
                item.get("baseExteriorColor"), is_interior=False
            ),
            exterior_swatch_hex=None,
            interior_color=int_color,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=advertised,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=media,
            links=Links(),
            detail_ref=detail_ref,
            attribution=None,
        )

    def build_detail_request(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        model: CatalogModel | None = None,
    ) -> UpstreamRequest | None:
        del ref, model
        clean_vin = normalize_vin(vin)
        if clean_vin is None:
            return None
        return UpstreamRequest(
            method="POST",
            url=f"{self._base_url}{_DETAIL_PATH}",
            headers=self._headers(client_id="UI"),
            json_body={
                "vin": clean_vin,
                "pricing": {"paymentTypes": ["CASH"]},
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def _resolve_detail_model_slug(
        self,
        data: dict[str, Any],
        *,
        ref: dict[str, Any] | None,
        model: CatalogModel | None,
    ) -> str | None:
        if model is not None:
            return model.slug
        if ref and isinstance(ref.get("model_slug"), str):
            return ref["model_slug"]

        raw_model = (_clean_str(data.get("model")) or "").lower()
        if not raw_model:
            return None

        # Cadillac V-Series standalone resolution: AEC returns model="LYRIQ"/"OPTIQ" with
        # category.vehicleType="Performance" and variant.name="V-Series" / "V-Series Premium".
        if self._config.make_slug == "cadillac" and raw_model in {"lyriq", "optiq"}:
            cat = data.get("category")
            veh_type = (
                (_clean_str(cat.get("vehicleType")) or "").lower() if isinstance(cat, dict) else ""
            )
            var = data.get("variant")
            var_name = (_clean_str(var.get("name")) or "").lower() if isinstance(var, dict) else ""
            if veh_type == "performance" or "v-series" in var_name:
                return f"{raw_model}-v"

        for name_key, slug in self._config.model_name_to_slug:
            if raw_model == name_key:
                return slug
        return None

    def _extract_detail_media(self, data: dict[str, Any]) -> tuple[Media, DetailMedia | None]:
        media_obj = data.get("media")
        images_obj = media_obj.get("images") if isinstance(media_obj, dict) else None
        ext_list = images_obj.get("exterior") if isinstance(images_obj, dict) else None

        angles: list[str] = []
        seen: set[str] = set()
        if isinstance(ext_list, list):
            for entry in ext_list:
                if isinstance(entry, dict):
                    url = normalize_https_url(entry.get("url"))
                    if url and url not in seen:
                        seen.add(url)
                        angles.append(url)

        fallback_url = _extract_primary_image_url(data)
        if not angles and fallback_url:
            angles.append(fallback_url)

        if not angles:
            return Media(hotlink_only=True), None

        primary = MediaPrimary(url=angles[0], kind="RENDER")
        return (
            Media(primary=primary, hotlink_only=True),
            DetailMedia(primary=primary, angles=angles, hotlink_only=True),
        )

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        _check_not_challenge(response)
        fallback_slug = model.slug if model else (ref.get("model_slug") if ref else None)

        if response.status_code == 404:
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("GM AEC detail response must be a JSON object.")

        if _is_not_found_payload(payload):
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        data = payload.get("data")
        if not isinstance(data, dict) or not data:
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        if not _is_bev(data):
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        returned_vin = normalize_vin(
            data.get("id") if isinstance(data.get("id"), str) else data.get("vin")
        )
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        drift: list[DriftObservation] = []
        model_slug = self._resolve_detail_model_slug(data, ref=ref, model=model)
        model_year = (
            _int_or_none(data.get("year") or data.get("modelYear"))
            or (ref.get("model_year") if ref else None)
            or 0
        )

        variant = data.get("variant")
        trim = _clean_str(variant.get("name")) if isinstance(variant, dict) else None

        ext_obj = data.get("extColor")
        ext_color = (
            clean_color_name(ext_obj.get("name"), is_interior=False)
            if isinstance(ext_obj, dict)
            else None
        ) or clean_color_name(
            _named(data.get("exteriorColorBase")) or data.get("baseExteriorColor"),
            is_interior=False,
        )

        int_obj = data.get("intColor")
        int_color = (
            clean_color_name(int_obj.get("name"), is_interior=True)
            if isinstance(int_obj, dict)
            else None
        ) or clean_color_name(
            _named(data.get("interiorColorBase")) or data.get("baseInteriorColor"),
            is_interior=True,
        )

        avail_status, avail_label, avail_date = _parse_availability(
            data.get("status"), data.get("stockDetails"), drift
        )
        dt_code, dt_label = _parse_drivetrain(data.get("driveType"), drift)

        dealer, dealer_code, dealer_zip, _ = _parse_dealer(
            data.get("dealer"), default_name=f"{self._config.make_name} Dealer"
        )

        msrp = _extract_cash_price(data.get("pricing"), "msrp") or _positive_float(data.get("msrp"))
        advertised = _extract_cash_price(data.get("pricing"), "netPrice")

        veh_media, det_media = self._extract_detail_media(data)
        links = Links()

        raw_vehicle = RawVehicle(
            vin=vin,
            model_year=model_year,
            model_variant=None,
            trim=trim,
            exterior_color=ext_color,
            exterior_generic_color=clean_color_name(
                _named(data.get("exteriorColorBase")) or data.get("baseExteriorColor"),
                is_interior=False,
            ),
            exterior_swatch_hex=None,
            interior_color=int_color,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=advertised,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=None,
            upstream_days_on_lot=None,
            media=veh_media,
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
            data,
            avail_status=avail_status,
            avail_label=avail_label,
            avail_date=avail_date,
            dt_code=dt_code,
            dt_label=dt_label,
            dealer_code=dealer_code,
            dealer_zip=dealer_zip,
        )

        return ParsedDetail(
            vin=vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=links,
            media=det_media,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self,
        data: dict[str, Any],
        *,
        avail_status: AvailabilityStatus,
        avail_label: str,
        avail_date: date | None,
        dt_code: Drivetrain,
        dt_label: str,
        dealer_code: str | None,
        dealer_zip: str | None,
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order without empty or placeholder entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if value is None:
                return
            cleaned = " ".join(value.strip().split())
            if not cleaned or cleaned.lower() in _PLACEHOLDER_TOKENS:
                return
            items.append(DetailItem(section=section, label=label, value=cleaned))

        # 1. Pricing
        msrp = _extract_cash_price(data.get("pricing"), "msrp") or _positive_float(data.get("msrp"))
        if msrp is not None:
            add("Pricing", "MSRP", format_currency(msrp))

        dest = _extract_cash_price(data.get("pricing"), "destinationCharge") or _positive_float(
            data.get("destinationCharge")
        )
        if dest is not None:
            add("Pricing", "Destination Charge", format_currency(dest))

        net_price = _extract_cash_price(data.get("pricing"), "netPrice")
        if net_price is not None:
            add("Pricing", "Net Price", format_currency(net_price))

        # 2. Performance
        tech = _as_dict(data.get("techSpecs"))
        eng = _as_dict(tech.get("engine"))
        hp_obj = _as_dict(eng.get("horsePower"))
        hp = _int_or_none(hp_obj.get("value"))
        if hp is not None and hp > 0:
            add("Performance", "Horsepower", f"{hp} hp")

        # 3. Drivetrain & range
        if dt_code != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", dt_label)

        fuel = _as_dict(tech.get("fuel"))
        perf = _as_dict(fuel.get("performance"))
        bat = _as_dict(perf.get("batteryRange"))
        r_min = _int_or_none(bat.get("min"))
        r_max = _int_or_none(bat.get("max"))
        emitted_range = False
        if r_min is not None and r_max is not None and r_max > 0:
            if r_min > 0 and r_min != r_max:
                add("Drivetrain & range", "EPA Est. Range", f"{r_min}–{r_max} miles")
            else:
                add("Drivetrain & range", "EPA Est. Range", f"{r_max} miles")
            emitted_range = True

        econ = _as_dict(perf.get("economy"))
        for econ_key, econ_label in (
            ("combined", "EPA Est. Combined"),
            ("city", "City Efficiency"),
            ("highway", "Highway Efficiency"),
        ):
            e_obj = econ.get(econ_key)
            if not isinstance(e_obj, dict):
                continue
            low = _int_or_none(e_obj.get("low"))
            high = _int_or_none(e_obj.get("high"))
            if low is not None and low >= MIN_PLAUSIBLE_BEV_MPGE:
                if high is not None and high >= MIN_PLAUSIBLE_BEV_MPGE and high != low:
                    add("Drivetrain & range", econ_label, f"{low}–{high} MPGe")
                else:
                    add("Drivetrain & range", econ_label, f"{low} MPGe")

        ft_obj = _as_dict(fuel.get("fuelType"))
        fuel_desc = _clean_str(ft_obj.get("description"))
        if fuel_desc:
            add("Drivetrain & range", "Fuel", title_case(fuel_desc))

        # 4. Options & packages
        installed = data.get("installedOptions")
        if isinstance(installed, list):
            for opt in installed:
                if not isinstance(opt, dict):
                    continue
                name = _clean_str(opt.get("displayName"))
                if not name:
                    continue
                opt_pricing = opt.get("pricing")
                price = (
                    _positive_float(opt_pricing.get("value"))
                    if isinstance(opt_pricing, dict)
                    else None
                )
                formatted = f"{name}: {format_currency(price)}" if price is not None else name
                add("Options & packages", "Option", formatted)

        key_features = data.get("keyFeatures")
        if isinstance(key_features, list):
            for feat in key_features:
                if not isinstance(feat, dict):
                    continue
                f_label = _clean_str(feat.get("label") or feat.get("name"))
                f_val = _clean_str(feat.get("value"))
                if not f_val:
                    continue
                low_val = f_val.lower()
                if "engine, none" in low_val or "transmission, none" in low_val:
                    continue
                icon_key = (_clean_str(feat.get("iconKey") or feat.get("name")) or "").upper()
                if icon_key == "BATTERY_RANGE" and emitted_range:
                    continue
                display = f"{f_label}: {f_val}" if f_label else f_val
                add("Options & packages", "Key Feature", display)

        # 5. Order & production
        variant = _as_dict(data.get("variant"))
        add("Order & production", "Variant Code", _clean_str(variant.get("code")))
        add(
            "Order & production",
            "Merchandising Model Code",
            _clean_str(variant.get("merchandisingModelCode")),
        )
        ext_obj = _as_dict(data.get("extColor"))
        int_obj = _as_dict(data.get("intColor"))
        add("Order & production", "Exterior Color Code", _clean_str(ext_obj.get("optionCode")))
        add("Order & production", "Interior Color Code", _clean_str(int_obj.get("optionCode")))
        cat = _as_dict(data.get("category"))
        add("Order & production", "Body Style", _clean_str(cat.get("bodyStyle")))

        pkg_codes = data.get("packageOemCodes")
        if isinstance(pkg_codes, list):
            clean_pkgs = [_clean_str(c) for c in pkg_codes]
            valid_pkgs = [c for c in clean_pkgs if c]
            if valid_pkgs:
                add("Order & production", "Package OEM Codes", ", ".join(valid_pkgs))

        # 6. Logistics
        if avail_status != "UNKNOWN" or avail_label:
            add("Logistics", "Inventory Status", avail_label)
        if avail_date is not None:
            add("Logistics", "Estimated Delivery Date", format_date(avail_date))
        sd = _as_dict(data.get("stockDetails"))
        add("Logistics", "Stock Type", _clean_str(sd.get("type")))
        add(
            "Logistics",
            "Stock Number",
            _clean_str(sd.get("number") or sd.get("stockNumber")),
        )
        add("Logistics", "Condition", title_case(_clean_str(sd.get("condition"))))
        mileage = _int_or_none(data.get("mileage"))
        if mileage is not None and mileage > 0:
            add("Logistics", "Mileage", f"{mileage:,} mi")

        # 7. Specs & warranty
        seats = _int_or_none(data.get("seatingCapacity"))
        if seats is not None and seats > 0:
            add("Specs & warranty", "Seating Capacity", f"{seats} passengers")

        warranties = data.get("warranty")
        if isinstance(warranties, list):
            for w in warranties:
                if not isinstance(w, dict):
                    continue
                w_label = _clean_str(w.get("label"))
                w_vals = w.get("values")
                if w_label and isinstance(w_vals, list):
                    clean_vals = [v for v in (_clean_str(x) for x in w_vals) if v and len(v) <= 80]
                    if clean_vals:
                        add("Specs & warranty", f"{w_label} Warranty", ", ".join(clean_vals))

        # 8. Dealer
        d_obj = _as_dict(data.get("dealer"))
        add("Dealer", "Dealer Name", title_case(_clean_str(d_obj.get("name"))))
        add("Dealer", "Dealer Code", dealer_code)
        add("Dealer", "Dealer ZIP", dealer_zip)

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


class ChevroletAdapter(GmAecAdapter):
    """Chevrolet GM AEC adapter configuration (MFR-CHE)."""

    def __init__(self, *, page_size: int = MAX_GM_PAGE_SIZE, relay: GmRelay | None = None) -> None:
        super().__init__(CHEVROLET_CONFIG, page_size=page_size, relay=relay)

    @classmethod
    def from_settings(cls, cfg: Settings) -> ChevroletAdapter:
        return cls(
            page_size=cfg.page_size_for(CHEVROLET_CONFIG.make_slug, MAX_GM_PAGE_SIZE),
            relay=GmRelay.from_settings(cfg),
        )


class GmcAdapter(GmAecAdapter):
    """GMC GM AEC adapter configuration (MFR-GMC)."""

    def __init__(self, *, page_size: int = MAX_GM_PAGE_SIZE, relay: GmRelay | None = None) -> None:
        super().__init__(GMC_CONFIG, page_size=page_size, relay=relay)

    @classmethod
    def from_settings(cls, cfg: Settings) -> GmcAdapter:
        return cls(
            page_size=cfg.page_size_for(GMC_CONFIG.make_slug, MAX_GM_PAGE_SIZE),
            relay=GmRelay.from_settings(cfg),
        )


class CadillacAdapter(GmAecAdapter):
    """Cadillac GM AEC adapter configuration (MFR-CAD)."""

    def __init__(self, *, page_size: int = MAX_GM_PAGE_SIZE, relay: GmRelay | None = None) -> None:
        super().__init__(CADILLAC_CONFIG, page_size=page_size, relay=relay)

    @classmethod
    def from_settings(cls, cfg: Settings) -> CadillacAdapter:
        return cls(
            page_size=cfg.page_size_for(CADILLAC_CONFIG.make_slug, MAX_GM_PAGE_SIZE),
            relay=GmRelay.from_settings(cfg),
        )
