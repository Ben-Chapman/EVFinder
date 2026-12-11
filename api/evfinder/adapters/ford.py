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

"""Ford official agent inventory and VIN-detail adapter (MFR-FRD, UPS-001, UPS-002, UPS-010)."""

from __future__ import annotations

import asyncio
import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import unquote, urlsplit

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
from evfinder.catalog.models import CatalogMake, CatalogModel
from evfinder.clock import Clock, SystemClock
from evfinder.core.validation import is_valid_zip, normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_phone_display,
    normalize_https_url,
    title_case,
)
from evfinder.schemas.models import (
    Attribution,
    AvailabilityStatus,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Links,
    Media,
    MediaPrimary,
    MediaVariant,
)
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

FORD_AGENT_BASE_URL = "https://www.ford.com/inventory/api/agents/v1/ford/en_us"
FORD_TERMS_URL = "https://www.ford.com/inventory/docs/agents.md"
FORD_WINDOW_STICKER_BASE_URL = "https://www.windowsticker.forddirect.com/windowsticker.pdf"
FORD_RESULT_WINDOW_CAP = 50
FORD_COLORS_TTL_SECONDS = 3600
# Fixed neutral Dearborn, MI reference ZIP required by OpenAPI on GET /colors (never user search ZIP).
FORD_COLORS_REFERENCE_ZIP = "48124"
FORD_SCOPE_LABEL = "participating Ford dealers"
FORD_IMAGE_ATTRIBUTION = "Image: ford.com"
FORD_PRICING_DISCLAIMER = (
    "MSRP excludes destination/delivery charge, taxes, title, license, and dealer fees. "
    "Dealer sets actual price. See dealer for details."
)

_BEV_NAMEPLATES: dict[str, str] = {
    "mach-e": "mustang-mach-e",
    "e-transit": "e-transit",
}
_BEV_POWERTRAINS: frozenset[str] = frozenset({"ev", "bev", "electric"})
_PLACEHOLDER_TOKENS: frozenset[str] = frozenset(
    {"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"}
)

_STATUS_MAP: dict[str, tuple[AvailabilityStatus, str]] = {
    "IN_STOCK": ("IN_STOCK", "In Stock"),
    "IN_TRANSIT": ("IN_TRANSIT", "In Transit"),
    "IN_PRODUCTION": ("IN_PRODUCTION", "In Production"),
}

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "AWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "EAWD": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "4WD": ("4WD", "Four Wheel Drive"),
    "4X4": ("4WD", "Four Wheel Drive"),
    "FOUR WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
}

_US_STATES_BY_NAME: dict[str, str] = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "district of columbia": "DC",
    "florida": "FL",
    "georgia": "GA",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "puerto rico": "PR",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virgin islands": "VI",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}
_US_STATE_CODES: frozenset[str] = frozenset(_US_STATES_BY_NAME.values())

# Matches both passenger `.../vin/{VIN}/USA|{5-digit}|{paCode}|F/{zip5}` (escaped or unescaped pipes)
# and commercial `.../vin/{VIN}/{5-digit}/{zip5}` VDP URL paths.
_VDP_DEALER_RE = re.compile(
    r"/vin/[A-HJ-NPR-Z0-9]{17}/(?:USA(?:\||%7C))?(\d{5})(?:(?:\||%7C)[^/?#]+)?/(\d{5})(?:$|[/?#])",
    re.IGNORECASE,
)

# Mach-E image URLs embed 5-char `~PNxxx` codes inside `Image[...]`; E-Transit embeds 2-char order-guide codes as `.Pxx.`.
_IMAGE_SPEC_RE = re.compile(r"Image\[([^\]]+)\]", re.IGNORECASE)
_MACHE_PAINT_RE = re.compile(r"~(PN[A-Z0-9]{3})(?=[.\]|$])", re.IGNORECASE)
_ETRANSIT_PAINT_RE = re.compile(r"(?:^|[.|])P([A-Z0-9]{2})(?=\.)", re.IGNORECASE)

_ADDR_STATE_ZIP_RE = re.compile(r"^([A-Za-z]{2})\s+(\d{5})(?:-?(\d{4}))?$")
_ADDR_CITY_STATE_ZIP_RE = re.compile(r"^(.+?)\s+([A-Za-z]{2})\s+(\d{5})(?:-?(\d{4}))?$")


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


def _normalize_us_state(raw: Any) -> str | None:
    cleaned = _clean_str(raw)
    if not cleaned:
        return None
    upper = cleaned.upper().removeprefix("US-")
    if upper in _US_STATE_CODES:
        return upper
    return _US_STATES_BY_NAME.get(cleaned.lower())


def _preserve_unchanged_https_url(raw: Any) -> str | None:
    """Validate an https URL while keeping its exact characters untouched (UPS-010)."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    parsed = urlsplit(s)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return s


def extract_vdp_dealer_info(vdp_url: str | None) -> tuple[str | None, str | None]:
    """Extract ``(dealer_code_5digit, dealer_zip5)`` from a Ford ``vdpUrl`` (MFR-FRD)."""
    if not vdp_url:
        return None, None
    m = _VDP_DEALER_RE.search(vdp_url)
    if not m:
        return None, None
    code = m.group(1)
    raw_zip = m.group(2)
    dealer_zip = raw_zip if is_valid_zip(raw_zip) else None
    return code, dealer_zip


def extract_paint_code_from_image_url(image_url: str | None) -> str | None:
    """Extract a Ford paint code (``PN4LH`` or 2-char ``YZ``) from a ``build.ford.com`` render URL."""
    if not image_url:
        return None
    unquoted = unquote(image_url)
    spec_match = _IMAGE_SPEC_RE.search(unquoted)
    spec = spec_match.group(1) if spec_match else unquoted
    m_mache = _MACHE_PAINT_RE.search(spec)
    if m_mache:
        return m_mache.group(1).upper()
    if spec_match is not None:
        m_et = _ETRANSIT_PAINT_RE.search(spec)
        if m_et:
            return m_et.group(1).upper()
    return None


@dataclass(frozen=True, slots=True)
class FordNameplateEntry:
    """Entry from Ford's ``GET /nameplates`` directory (MFR-FRD, CAT-001, TST-004)."""

    slug: str
    display_name: str
    body_style: str | None
    years: tuple[int, ...]
    trims: tuple[str, ...]


class FordColorsCache:
    """In-memory 1-hour background-refreshed paint-code palette per nameplate (MFR-FRD).

    Never queries upstream on the user search path; cache misses return ``(None, drift_kind)``.
    """

    def __init__(
        self,
        *,
        clock: Clock | None = None,
        ttl_seconds: int = FORD_COLORS_TTL_SECONDS,
    ) -> None:
        self._clock: Clock = clock or SystemClock()
        self._ttl_seconds = ttl_seconds
        self._entries: dict[str, tuple[dict[str, str], float]] = {}

    def put(self, nameplate: str, colors: dict[str, str]) -> None:
        normalized = {
            k.strip().upper(): v.strip() for k, v in colors.items() if k.strip() and v.strip()
        }
        expires_at = self._clock.now().timestamp() + self._ttl_seconds
        self._entries[nameplate.strip().lower()] = (normalized, expires_at)

    def lookup(self, nameplate: str, paint_code: str) -> tuple[str | None, str | None]:
        """Return ``(color_name, drift_kind)`` where ``drift_kind`` is None on hit."""
        key = nameplate.strip().lower()
        entry = self._entries.get(key)
        if entry is None:
            return None, "COLORS_CACHE_MISS"
        palette, expires_at = entry
        if self._clock.now().timestamp() >= expires_at:
            self._entries.pop(key, None)
            return None, "COLORS_CACHE_MISS"
        code_upper = paint_code.strip().upper()
        name = palette.get(code_upper)
        if name is None:
            return None, "UNMAPPED_COLOR_CODE"
        return name, None


def _clean_trim(raw_trim: Any) -> str | None:
    trim = _clean_str(raw_trim)
    if not trim:
        return None
    for prefix in ("Mustang Mach-E® ", "Mustang Mach-E ", "E-Transit™ ", "E-Transit "):
        if trim.lower().startswith(prefix.lower()):
            stripped = trim[len(prefix) :].strip()
            if stripped:
                return stripped
    return trim


def _parse_status(
    raw_status: str | None, drift: list[DriftObservation]
) -> tuple[AvailabilityStatus, str]:
    if not raw_status:
        return "UNKNOWN", "Unknown"
    mapped = _STATUS_MAP.get(raw_status.strip().upper())
    if mapped is not None:
        return mapped
    drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=raw_status))
    return "UNKNOWN", raw_status


def _parse_drivetrain(raw_dt: str | None, drift: list[DriftObservation]) -> tuple[Drivetrain, str]:
    if not raw_dt:
        return "UNKNOWN", "Unknown"
    mapped = _DRIVETRAIN_MAP.get(raw_dt.strip().upper())
    if mapped is not None:
        return mapped
    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=raw_dt))
    return "UNKNOWN", raw_dt


def _is_bev_record(item: dict[str, Any]) -> bool:
    """Exclude non-BEV nameplates or combustion/hybrid powertrains (CAT-001, §9 Q13)."""
    nameplate = _clean_str(item.get("nameplate"))
    if nameplate and nameplate.lower() not in _BEV_NAMEPLATES:
        return False
    powertrain = _clean_str(item.get("powertrain"))
    return not (powertrain and powertrain.lower() not in _BEV_POWERTRAINS)


def _extract_search_media(images: Any) -> Media:
    if not isinstance(images, list):
        return Media(hotlink_only=True)
    primary_url: str | None = None
    fallback_url: str | None = None
    for entry in images:
        if not isinstance(entry, dict):
            continue
        url = normalize_https_url(entry.get("url") if isinstance(entry.get("url"), str) else None)
        if not url:
            continue
        if fallback_url is None:
            fallback_url = url
        if str(entry.get("role") or "").strip().lower() == "primary":
            primary_url = url
            break
    chosen = primary_url or fallback_url
    if chosen:
        return Media(
            primary=MediaPrimary(url=chosen, kind="RENDER"),
            hotlink_only=True,
            attribution=FORD_IMAGE_ATTRIBUTION,
        )
    return Media(hotlink_only=True)


def _window_sticker_url(vin: str) -> str:
    return f"{FORD_WINDOW_STICKER_BASE_URL}?vin={vin}"


def _parse_ford_detail_address(
    raw_address: str | None,
    *,
    fallback_city: str | None,
    fallback_state: str | None,
    fallback_zip: str | None,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """Split Ford's ``"32222 Plymouth Rd, Livonia, MI 481501925"`` into structured & formatted parts.

    Returns ``(street, city, state_code, zip5, formatted_full_address)``.
    """
    street: str | None = None
    addr_city: str | None = None
    addr_state: str | None = None
    zip5: str | None = None
    zip_display: str | None = None

    if raw_address:
        parts = [p.strip() for p in raw_address.split(",") if p.strip()]
        if len(parts) >= 3:
            m = _ADDR_STATE_ZIP_RE.match(parts[-1])
            if m and m.group(1).upper() in _US_STATE_CODES:
                addr_state = m.group(1).upper()
                z5, plus4 = m.group(2), m.group(3)
                if is_valid_zip(z5):
                    zip5 = z5
                    zip_display = f"{z5}-{plus4}" if plus4 else z5
                addr_city = parts[-2]
                street = ", ".join(parts[:-2])
        if street is None and len(parts) >= 2:
            m2 = _ADDR_CITY_STATE_ZIP_RE.match(parts[-1])
            if m2 and m2.group(2).upper() in _US_STATE_CODES:
                addr_city = m2.group(1).strip()
                addr_state = m2.group(2).upper()
                z5, plus4 = m2.group(3), m2.group(4)
                if is_valid_zip(z5):
                    zip5 = z5
                    zip_display = f"{z5}-{plus4}" if plus4 else z5
                street = ", ".join(parts[:-1])
        if street is None:
            street = raw_address

    final_city = fallback_city or addr_city
    final_state = fallback_state or addr_state
    final_zip5 = zip5 or (fallback_zip if fallback_zip and is_valid_zip(fallback_zip) else None)
    final_zip_disp = zip_display or final_zip5

    city_state_zip = " ".join(
        part
        for part in (
            f"{title_case(final_city)}," if final_city else None,
            final_state,
            final_zip_disp,
        )
        if part
    )
    formatted_full = (
        ", ".join(part for part in (title_case(street), city_state_zip) if part) or None
    )
    return street, final_city, final_state, final_zip5, formatted_full


def _extract_detail_media(images: Any) -> tuple[Media, DetailMedia | None, str | None]:
    """Extract canonical ``(record_media, detail_media, primary_paint_code)`` from detail ``images[]``."""
    if not isinstance(images, list):
        return Media(hotlink_only=True), None, None

    hero_variants: list[tuple[int, str]] = []
    hero_fallback: str | None = None
    angle_urls: list[str] = []
    paint_code: str | None = None

    for entry in images:
        if not isinstance(entry, dict):
            continue
        url = normalize_https_url(entry.get("url") if isinstance(entry.get("url"), str) else None)
        if not url:
            continue
        if paint_code is None:
            paint_code = extract_paint_code_from_image_url(url)
        role = str(entry.get("role") or "").strip().lower()
        width = _int_or_none(entry.get("width"))
        is_hero_angle = role == "primary" or (role == "exterior" and "/EXT/1/" in url)
        if is_hero_angle:
            if hero_fallback is None:
                hero_fallback = url
            if width is not None and width > 0:
                hero_variants.append((width, url))
            elif role == "exterior":
                hero_fallback = url
        else:
            if url not in angle_urls:
                angle_urls.append(url)

    dedup_by_width: dict[int, str] = {}
    for w, u in sorted(hero_variants, key=lambda pair: pair[0]):
        dedup_by_width[w] = u
    variants_list = (
        [MediaVariant(width=w, url=u) for w, u in sorted(dedup_by_width.items())]
        if len(dedup_by_width) >= 2
        else None
    )
    best_hero = (
        max(dedup_by_width.items(), key=lambda pair: pair[0])[1]
        if dedup_by_width
        else (hero_fallback or (angle_urls[0] if angle_urls else None))
    )
    if best_hero is None:
        return Media(hotlink_only=True), None, paint_code

    remaining_angles = [u for u in angle_urls if u != best_hero]
    primary_obj = MediaPrimary(url=best_hero, kind="RENDER", variants=variants_list)
    record_media = Media(
        primary=primary_obj,
        hotlink_only=True,
        attribution=FORD_IMAGE_ATTRIBUTION,
    )
    detail_media = DetailMedia(
        primary=primary_obj,
        angles=remaining_angles or None,
        hotlink_only=True,
    )
    return record_media, detail_media, paint_code


class FordAdapter:
    """Pure Ford agent inventory and VIN-detail adapter implementing UPS-001."""

    id = "ford"
    version = "1.0.0"
    # Refresh palettes at half the 1 h cache TTL so lookups never see an expired entry.
    refresh_interval_seconds: float = FORD_COLORS_TTL_SECONDS / 2

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=True,
        max_radius=250,
        result_window_cap=FORD_RESULT_WINDOW_CAP,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=False,
        provides_days_on_lot=False,
        accepts_year_list=True,
        provides_dealer_coordinates=False,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("interiorColor", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=("https://build.ford.com",),
        detail_404_snapshot_models=("e-transit",),
    )

    policy = TermsPolicy(
        max_cache_ttl=900,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=5,
        max_retries=1,
        required_disclaimers=(FORD_PRICING_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=False,
        terms_url=FORD_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 8),
        scope_label=FORD_SCOPE_LABEL,
        notes=(
            "Official anonymous agent API (https://www.ford.com/inventory/docs/agents.md). Sends only "
            "the genuine python-httpx2 User-Agent and declares no header exceptions; the descriptive "
            "EVFinder UA is a 403 fallback only. Results are capped to "
            "the nearest 50 vehicles; responses are never cached longer than 15 minutes (L1, GCS L2 "
            "and HTTP); no history or panel; vdpUrl and the window-sticker PDF link are passed "
            "through unchanged and never fetched server-side; the Overture dealer registry is the "
            "only geo source (never derived from Ford API data)."
        ),
    )

    def __init__(
        self,
        *,
        page_size: int = FORD_RESULT_WINDOW_CAP,
        app_version: str = "2.0.0",
        colors_cache: FordColorsCache | None = None,
    ) -> None:
        if not 1 <= page_size <= FORD_RESULT_WINDOW_CAP:
            raise ValueError("Ford page_size must be between 1 and 50 (MFR-FRD).")
        self._page_size = page_size
        self._fallback_ua = f"EVFinder/{app_version} (+https://theevfinder.com)"
        self._colors_cache = colors_cache if colors_cache is not None else FordColorsCache()

    @classmethod
    def from_settings(cls, cfg: Settings) -> FordAdapter:
        """Build from application Settings (adapter registry extension point)."""
        return cls(
            page_size=cfg.page_size_for(cls.id, FORD_RESULT_WINDOW_CAP),
            app_version=cfg.version,
        )

    @property
    def colors_cache(self) -> FordColorsCache:
        return self._colors_cache

    def build_colors_request(
        self, nameplate: str, *, postal_code: str = FORD_COLORS_REFERENCE_ZIP
    ) -> UpstreamRequest:
        """Build a background probe-priority ``GET /colors`` request (never on user request path)."""
        return UpstreamRequest(
            method="GET",
            url=f"{FORD_AGENT_BASE_URL}/colors",
            headers={"Accept": "application/json"},
            params={
                "nameplate": nameplate.strip().lower(),
                "postalCode": postal_code.strip().zfill(5),
            },
            idempotent=True,
            fallback_user_agent=self._fallback_ua,
            max_retries=self.policy.max_retries,
            priority="probe",
        )

    def parse_colors_response(self, response: UpstreamResponse) -> dict[str, str]:
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("colors"), list):
            raise UpstreamPayloadError("Ford /colors response missing 'colors' list.")
        palette: dict[str, str] = {}
        for entry in payload["colors"]:
            if not isinstance(entry, dict):
                continue
            code = _clean_str(entry.get("code"))
            name = _clean_str(entry.get("name"))
            if code and name:
                palette[code.upper()] = name
        return palette

    async def refresh_colors(
        self,
        *,
        transport: UpstreamTransport,
        nameplates: tuple[str, ...] = tuple(_BEV_NAMEPLATES),
        read_timeout: float | None = None,
    ) -> dict[str, dict[str, str]]:
        """Refresh the 1-hour ``/colors`` cache out-of-band (background job, MFR-FRD).

        One nameplate failing never skips the others: every palette is attempted, and the first
        upstream failure is re-raised afterwards so the caller logs it and retries soon.
        """

        async def _fetch(nameplate: str) -> dict[str, str]:
            req = self.build_colors_request(nameplate)
            resp = await transport.send(req, read_timeout=read_timeout)
            return self.parse_colors_response(resp)

        results = await asyncio.gather(*(_fetch(n) for n in nameplates), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, Exception):
                raise result  # e.g. CancelledError: never swallow.
        refreshed: dict[str, dict[str, str]] = {}
        first_upstream: UpstreamError | None = None
        first_unexpected: Exception | None = None
        for nameplate, result in zip(nameplates, results, strict=True):
            if isinstance(result, UpstreamError):
                first_upstream = first_upstream or result
            elif isinstance(result, Exception):
                first_unexpected = first_unexpected or result
            elif not isinstance(result, BaseException):
                self._colors_cache.put(nameplate, result)
                refreshed[nameplate] = result
        if first_unexpected is not None:
            raise first_unexpected
        if first_upstream is not None:
            raise first_upstream
        return refreshed

    async def refresh_background(
        self, *, transport: UpstreamTransport, read_timeout: float | None = None
    ) -> None:
        """``BackgroundRefreshable`` hook: warm the ``/colors`` palettes outside any user request."""
        await self.refresh_colors(transport=transport, read_timeout=read_timeout)

    def build_nameplates_request(self) -> UpstreamRequest:
        """Build a probe-priority ``GET /nameplates`` directory request (CAT-001, TST-004)."""
        return UpstreamRequest(
            method="GET",
            url=f"{FORD_AGENT_BASE_URL}/nameplates",
            headers={"Accept": "application/json"},
            idempotent=True,
            fallback_user_agent=self._fallback_ua,
            max_retries=self.policy.max_retries,
            priority="probe",
        )

    def parse_nameplates_response(
        self, response: UpstreamResponse
    ) -> dict[str, FordNameplateEntry]:
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)
        payload = response.json()
        raw_list = payload.get("nameplates") if isinstance(payload, dict) else None
        if not isinstance(raw_list, list):
            raise UpstreamPayloadError("Ford /nameplates response missing 'nameplates' list.")
        directory: dict[str, FordNameplateEntry] = {}
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            slug = _clean_str(item.get("slug") or item.get("nameplate"))
            if not slug:
                continue
            raw_years = item.get("years")
            years: list[int] = []
            if isinstance(raw_years, list):
                for y in raw_years:
                    yi = _int_or_none(y)
                    if yi is not None:
                        years.append(yi)
            raw_trims = item.get("trims")
            trims = (
                tuple(t for t in (_clean_str(x) for x in raw_trims) if t)
                if isinstance(raw_trims, list)
                else ()
            )
            key = slug.lower()
            directory[key] = FordNameplateEntry(
                slug=key,
                display_name=_clean_str(item.get("displayName")) or key,
                body_style=_clean_str(item.get("bodyStyle")),
                years=tuple(sorted(set(years))),
                trims=trims,
            )
        return directory

    def check_nameplate_drift(
        self,
        directory: dict[str, FordNameplateEntry],
        ford_make: CatalogMake,
    ) -> tuple[DriftObservation, ...]:
        """Compare Ford's ``/nameplates`` directory against active catalog models (CAT-001, TST-004)."""
        drift: list[DriftObservation] = []
        for model in ford_make.models:
            if model.lifecycle == "retired":
                continue
            code = (model.upstream.get("code") or model.slug).strip().lower()
            entry = directory.get(code)
            if entry is None:
                drift.append(
                    DriftObservation(
                        kind="NAMEPLATE_MISSING",
                        value=model.slug,
                        detail=f"Ford /nameplates omitted {code!r} for catalog model {model.slug!r}.",
                    )
                )
                continue
            if entry.years and tuple(sorted(model.supported_years)) != entry.years:
                drift.append(
                    DriftObservation(
                        kind="SUPPORTED_YEARS_DRIFT",
                        value=model.slug,
                        detail=(
                            f"Catalog supportedYears={list(model.supported_years)} != "
                            f"Ford /nameplates years={list(entry.years)}."
                        ),
                    )
                )
        return tuple(drift)

    def _search_request(self, q: AdapterQuery, *, cursor: str | None = None) -> UpstreamRequest:
        if q.model.lifecycle == "retired":
            raise ValueError(f"Catalog model {q.model.slug!r} is retired (CAT-006).")
        code = q.model.upstream.get("code")
        if not code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Ford upstream nameplate code.")
        zip5 = q.zip.strip().zfill(5)
        radius = min(max(1, q.radius_mi), self.capabilities.max_radius)
        params: dict[str, str] = {
            "nameplate": code,
            "postalCode": zip5,
            "radius": str(radius),
            "pageSize": str(self._page_size),
        }
        if cursor:
            params["cursor"] = cursor
        return UpstreamRequest(
            method="GET",
            url=f"{FORD_AGENT_BASE_URL}/vehicles",
            headers={"Accept": "application/json"},
            params=params,
            idempotent=True,
            fallback_user_agent=self._fallback_ua,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q)]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        if first.status_code != 200:
            raise UpstreamStatusError(first.status_code)
        payload = first.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Ford inventory response must be a JSON object.")
        pagination = payload.get("pagination")
        if not isinstance(pagination, dict):
            raise UpstreamPayloadError("Ford inventory response missing 'pagination' object.")
        cap = min(max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        next_cursor = _clean_str(pagination.get("nextCursor"))
        if not next_cursor:
            return []
        return [self._search_request(q, cursor=next_cursor)]

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        window_capped = False
        more_pages_unfetched = False

        for idx, resp in enumerate(responses):
            if resp.status_code != 200:
                if idx == 0:
                    raise UpstreamStatusError(resp.status_code)
                drift.append(
                    DriftObservation(kind="UPSTREAM_PAGE_STATUS", value=str(resp.status_code))
                )
                continue

            payload = resp.json()
            if not isinstance(payload, dict):
                if idx == 0:
                    raise UpstreamPayloadError("Ford inventory response must be a JSON object.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            items = payload.get("vehicles")
            pagination = payload.get("pagination")
            if not isinstance(items, list) or not isinstance(pagination, dict):
                if idx == 0:
                    raise UpstreamPayloadError(
                        "Ford inventory response missing 'vehicles' or 'pagination'."
                    )
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            if idx == 0:
                total_reported = _int_or_none(pagination.get("totalResults"))
                window_capped = (
                    total_reported is not None and total_reported >= FORD_RESULT_WINDOW_CAP
                )

            # Cursors are sequential and the service follows only one: any cursor left on the last
            # parsed page means the rest of the nearest-first window was not fetched.
            more_pages_unfetched = _clean_str(pagination.get("nextCursor")) is not None

            for item in items:
                if not isinstance(item, dict):
                    continue
                parsed_v = self._parse_search_item(item, q, drift)
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=max(1, len(responses)),
            window_capped=window_capped or more_pages_unfetched,
            drift=tuple(drift),
        )

    def _parse_search_item(
        self, item: dict[str, Any], q: AdapterQuery, drift: list[DriftObservation]
    ) -> RawVehicle | None:
        if not _is_bev_record(item):
            return None

        vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("vin"))))
            return None

        year = _int_or_none(item.get("year"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        avail_raw = item.get("availability")
        avail_dict: dict[str, Any] = avail_raw if isinstance(avail_raw, dict) else {}
        avail_status, avail_label = _parse_status(_clean_str(avail_dict.get("status")), drift)
        dt_code, dt_label = _parse_drivetrain(_clean_str(item.get("drivetrain")), drift)

        pricing_raw = item.get("pricing")
        pricing_dict: dict[str, Any] = pricing_raw if isinstance(pricing_raw, dict) else {}
        msrp = _positive_float(pricing_dict.get("msrp"))
        disclaimer = _clean_str(pricing_dict.get("disclaimer")) or FORD_PRICING_DISCLAIMER

        vdp_url = _preserve_unchanged_https_url(item.get("vdpUrl"))
        dealer_code, dealer_zip = extract_vdp_dealer_info(vdp_url)

        dealer_raw = item.get("dealer")
        dealer_dict: dict[str, Any] = dealer_raw if isinstance(dealer_raw, dict) else {}
        dealer_name = _clean_str(dealer_dict.get("name"))
        dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Ford Dealer",
                city=_clean_str(dealer_dict.get("city")),
                state=_normalize_us_state(dealer_dict.get("state")),
                zip=dealer_zip,
            )

        raw_distance = _float_or_none(dealer_dict.get("distanceMiles"))
        distance = (
            round(raw_distance, 1) if raw_distance is not None and raw_distance >= 0 else None
        )

        media = _extract_search_media(item.get("images"))
        ext_color = _clean_str(item.get("exteriorColor"))
        if ext_color is None and media.primary is not None:
            paint_code = extract_paint_code_from_image_url(media.primary.url)
            if paint_code is not None:
                nameplate = (
                    _clean_str(item.get("nameplate"))
                    or q.model.upstream.get("code")
                    or q.model.slug
                ).lower()
                decoded_color, drift_kind = self._colors_cache.lookup(nameplate, paint_code)
                ext_color = decoded_color
                if drift_kind is not None:
                    drift.append(
                        DriftObservation(kind=drift_kind, value=f"{nameplate}:{paint_code}")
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
            trim=_clean_trim(item.get("trim")),
            exterior_color=ext_color,
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=None,
            interior_swatch_hex=None,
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
            media=media,
            links=Links(
                dealer_vehicle_page=vdp_url,
                window_sticker=_window_sticker_url(vin),
            ),
            detail_ref=detail_ref,
            attribution=Attribution(disclaimer=disclaimer),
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
            url=f"{FORD_AGENT_BASE_URL}/vehicles/{norm_vin}",
            headers={"Accept": "application/json"},
            idempotent=True,
            fallback_user_agent=self._fallback_ua,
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
        norm_vin = normalize_vin(vin) or vin.strip().upper()
        fallback_slug = (model.slug if model else None) or (ref.get("model_slug") if ref else None)

        if response.status_code == 404:
            return ParsedDetail(
                vin=norm_vin,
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
            raise UpstreamPayloadError("Ford detail response must be a JSON object.")

        returned_vin = normalize_vin(_clean_str(payload.get("vin")))
        if (returned_vin and returned_vin != norm_vin) or not _is_bev_record(payload):
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        nameplate = (_clean_str(payload.get("nameplate")) or "").lower()
        resolved_slug = _BEV_NAMEPLATES.get(nameplate) or fallback_slug

        drift: list[DriftObservation] = []
        avail_raw = payload.get("availability")
        avail_dict: dict[str, Any] = avail_raw if isinstance(avail_raw, dict) else {}
        avail_status, avail_label = _parse_status(_clean_str(avail_dict.get("status")), drift)
        dt_code, dt_label = _parse_drivetrain(_clean_str(payload.get("drivetrain")), drift)

        pricing_raw = payload.get("pricing")
        pricing_dict: dict[str, Any] = pricing_raw if isinstance(pricing_raw, dict) else {}
        msrp = _positive_float(pricing_dict.get("msrp"))
        disclaimer = _clean_str(pricing_dict.get("disclaimer")) or FORD_PRICING_DISCLAIMER

        vdp_url = _preserve_unchanged_https_url(payload.get("vdpUrl"))
        vdp_code, vdp_zip = extract_vdp_dealer_info(vdp_url)
        dealer_code = vdp_code or (ref.get("dealer_code") if ref else None)
        ref_zip = ref.get("dealer_zip") if ref else None

        dealer_raw = payload.get("dealer")
        dealer_dict: dict[str, Any] = dealer_raw if isinstance(dealer_raw, dict) else {}
        dealer_name = _clean_str(dealer_dict.get("name"))
        raw_city = _clean_str(dealer_dict.get("city"))
        raw_state = _normalize_us_state(dealer_dict.get("state"))
        street, final_city, final_state, final_zip, formatted_addr = _parse_ford_detail_address(
            _clean_str(dealer_dict.get("address")),
            fallback_city=raw_city,
            fallback_state=raw_state,
            fallback_zip=vdp_zip or ref_zip,
        )
        raw_phone = _clean_str(dealer_dict.get("phone"))
        website_url = normalize_https_url(dealer_dict.get("websiteUrl"))

        raw_dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            raw_dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Ford Dealer",
                address=street,
                city=final_city,
                state=final_state,
                zip=final_zip,
                phone=raw_phone,
                website_url=website_url,
            )

        record_media, detail_media, paint_code = _extract_detail_media(payload.get("images"))
        ext_color = _clean_str(payload.get("exteriorColor"))
        if ext_color is None and paint_code is not None and nameplate:
            decoded_color, _ = self._colors_cache.lookup(nameplate, paint_code)
            ext_color = decoded_color

        model_year = (
            _int_or_none(payload.get("year")) or (ref.get("model_year") if ref else None) or 0
        )

        links = Links(
            dealer_vehicle_page=vdp_url,
            window_sticker=_window_sticker_url(norm_vin),
        )

        raw_vehicle = RawVehicle(
            vin=norm_vin,
            model_year=model_year,
            model_variant=None,
            trim=_clean_trim(payload.get("trim")),
            exterior_color=ext_color,
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=None,
            interior_swatch_hex=None,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=None,
            seller_type="DEALER",
            dealer=raw_dealer,
            distance_miles=None,
            upstream_days_on_lot=None,
            media=record_media,
            links=links,
            detail_ref=encode_detail_ref(
                model_slug=resolved_slug,
                model_year=model_year if model_year else None,
                dealer_code=dealer_code,
                dealer_zip=final_zip,
            )
            if resolved_slug
            else None,
            attribution=Attribution(disclaimer=disclaimer),
        )

        items = self._build_detail_items(
            payload=payload,
            msrp=msrp,
            dt_code=dt_code,
            dt_label=dt_label,
            ext_color=ext_color,
            paint_code=paint_code,
            avail_status=avail_status,
            avail_label=avail_label,
            dealer_name=dealer_name,
            dealer_code=dealer_code,
            formatted_address=formatted_addr,
            raw_phone=raw_phone,
            website_url=website_url,
        )
        return ParsedDetail(
            vin=norm_vin,
            model_slug=resolved_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=links,
            media=detail_media,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self,
        *,
        payload: dict[str, Any],
        msrp: float | None,
        dt_code: Drivetrain,
        dt_label: str,
        ext_color: str | None,
        paint_code: str | None,
        avail_status: AvailabilityStatus,
        avail_label: str,
        dealer_name: str | None,
        dealer_code: str | None,
        formatted_address: str | None,
        raw_phone: str | None,
        website_url: str | None,
    ) -> list[DetailItem]:
        """Build DET-003 items in strict closed section order without placeholders."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if value is None:
                return
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in _PLACEHOLDER_TOKENS:
                return
            items.append(DetailItem(section=section, label=label, value=cleaned))

        # 1. Pricing (netPriceAfterIncentives is 0 in Ford detail -> omitted)
        if msrp is not None:
            add("Pricing", "MSRP", format_currency(msrp))

        # 2. Performance (not reported by Ford agent API)

        # 3. Drivetrain & range
        if dt_code != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", dt_label)

        # 4. Options & packages
        packages = payload.get("optionPackages")
        if isinstance(packages, list):
            for pkg in packages:
                if isinstance(pkg, dict):
                    pkg_name = _clean_str(pkg.get("name") or pkg.get("description"))
                    pkg_price = _positive_float(pkg.get("price") or pkg.get("msrp"))
                    if pkg_name:
                        formatted = (
                            f"{pkg_name}: {format_currency(pkg_price)}"
                            if pkg_price is not None
                            else pkg_name
                        )
                        add("Options & packages", "Package", formatted)
                elif isinstance(pkg, str):
                    add("Options & packages", "Package", _clean_str(pkg))

        # 5. Order & production
        add("Order & production", "Exterior Color Code", paint_code)
        add("Order & production", "Exterior Color", ext_color)

        # 6. Logistics
        if avail_status != "UNKNOWN":
            add("Logistics", "Inventory Status", avail_label)

        # 7. Specs & warranty (not reported by Ford agent API)

        # 8. Dealer
        add("Dealer", "Name", title_case(dealer_name))
        add("Dealer", "Dealer Code", dealer_code)
        add("Dealer", "Address", formatted_address)
        add("Dealer", "Phone", format_phone_display(raw_phone))
        add("Dealer", "Website", website_url)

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
