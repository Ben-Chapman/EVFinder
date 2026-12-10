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

"""Volkswagen USA onehub BFF inventory and vehicle-detail adapter (MFR-VW, UPS-001, UPS-005, UPS-010)."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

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
from evfinder.core.observability import DriftTracker
from evfinder.core.validation import is_valid_zip, normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    format_phone_display,
    normalize_https_url,
    parse_iso_date,
    title_case,
)
from evfinder.normalize.geo import haversine_miles
from evfinder.schemas.models import (
    AvailabilityStatus,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Geo,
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

DEFAULT_VW_DISCOVERY_URL = "https://www.vw.com/en/inventory.html"
DEFAULT_VW_BFF_HOST = "v3-128-1.gsl.feature-app.io"
DEFAULT_VW_CONFIG_TTL_SECONDS = 6 * 60 * 60
DISCOVERY_RETRY_SECONDS = 60
MAX_VW_PAGE_SIZE = 12
DEFAULT_VW_PAGE_SIZE = 12
MILES_TO_KM = 1.60934

_VW_MEDIA_HOST = "media.volkswagen.com"
_VW_RENDER_WIDTHS: tuple[int, ...] = (320, 640, 960, 1280)
_VW_DEFAULT_WIDTH = 960

_VW_ENDPOINT_DESCRIPTOR = json.dumps(
    {
        "endpoint": {
            "type": "publish",
            "country": "us",
            "language": "en",
            "content": "onehub_pkw",
            "envName": "prod",
        }
    },
    separators=(",", ":"),
)

_BFF_HOST_RE = re.compile(r"(?<![\w-])([\w-]{1,63}\.gsl\.feature-app\.io)")
_API_KEY_RE = re.compile(r'"featureAppApiKey"\s*:\s*"([^"]+)"')
_CARID_RE = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
_AWD_RE = re.compile(r"all[\s-]*wheel|\bawd\b", re.IGNORECASE)
_RWD_RE = re.compile(r"rear[\s-]*wheel|\brwd\b", re.IGNORECASE)
_FWD_RE = re.compile(r"front[\s-]*wheel|\bfwd\b", re.IGNORECASE)
_HP_RE = re.compile(r"(\d+)\s*hp\b", re.IGNORECASE)
_MONEY_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})


def carid_to_bff_key(carid: str) -> str:
    """Encode a Volkswagen BFF ``carid`` into the deterministic ``/bff/car/get`` ``key`` parameter."""
    encoded = base64.b64encode(carid.encode("utf-8")).decode("ascii")
    return encoded.rstrip("=") + "="


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _val_of(val: Any) -> Any:
    return val.get("value") if isinstance(val, dict) and "value" in val else val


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


def _parse_money_str(raw: Any) -> float | None:
    if isinstance(raw, int | float) and not isinstance(raw, bool):
        return _positive_float(raw)
    if not isinstance(raw, str):
        return None
    m = _MONEY_NUM_RE.search(raw)
    if not m:
        return None
    return _positive_float(m.group(0).replace(",", ""))


def _extract_vw_trim(car: dict[str, Any], year: int) -> str | None:
    """Derive trim from ``title`` minus ``{year} {model}`` or ``{model}``, falling back to ``trimName``/``subtitle``."""
    title = _clean_str(car.get("title"))
    model_val = _clean_str(_val_of(car.get("model")))
    if title and model_val:
        prefixes = (f"{year} {model_val} ", f"{model_val} ")
        low_title = title.lower()
        for prefix in prefixes:
            if low_title.startswith(prefix.lower()):
                stripped = _clean_str(title[len(prefix) :])
                if stripped:
                    return stripped
    return _clean_str(car.get("trimName")) or _clean_str(_val_of(car.get("subtitle")))


def _parse_vw_drivetrain(raw_drive: Any, drift: list[DriftObservation]) -> tuple[Drivetrain, str]:
    cleaned = _clean_str(_val_of(raw_drive))
    if not cleaned:
        return "UNKNOWN", "Unknown"
    if "4motion" in cleaned.lower():
        return "AWD", "4MOTION"
    if _AWD_RE.search(cleaned):
        return "AWD", "All Wheel Drive"
    if _RWD_RE.search(cleaned):
        return "RWD", "Rear Wheel Drive"
    if _FWD_RE.search(cleaned):
        return "FWD", "Front Wheel Drive"

    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=cleaned))
    return "UNKNOWN", cleaned


def _parse_vw_availability(raw_business_model: Any) -> tuple[AvailabilityStatus, str]:
    bm = _clean_str(raw_business_model)
    if not bm:
        return "UNKNOWN", "Unknown"
    low = bm.lower()
    if low == "dealer_stock":
        return "IN_STOCK", "In Stock"
    words = bm.replace("_", " ").strip()
    label = title_case(words) or "In Transit"
    if "production" in low or "factory" in low:
        return "IN_PRODUCTION", label
    return "IN_TRANSIT", label


def _vw_render_url(url: str, width: int) -> str:
    parsed = urlsplit(url)
    params = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False) if k.lower() != "width"
    ]
    params.append(("width", str(width)))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), ""))


def _normalize_vw_render(raw_url: Any) -> tuple[str | None, list[MediaVariant] | None]:
    url = normalize_https_url(raw_url if isinstance(raw_url, str) else None)
    if not url:
        return None, None
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() == _VW_MEDIA_HOST:
        variants = [MediaVariant(width=w, url=_vw_render_url(url, w)) for w in _VW_RENDER_WIDTHS]
        return _vw_render_url(url, _VW_DEFAULT_WIDTH), variants
    return url, None


def _extract_vw_image_entries(images: Any) -> list[tuple[str, str, str]]:
    """Return ``(key, image_type, https_url)`` tuples from ``images`` (never ``interiorSwatchUrl``)."""
    if not isinstance(images, list):
        return []
    entries: list[tuple[str, str, str]] = []
    for img in images:
        if not isinstance(img, dict):
            continue
        url = normalize_https_url(_clean_str(img.get("href")) or _clean_str(img.get("url")))
        if not url:
            continue
        key = (_clean_str(img.get("key")) or "").lower()
        img_type = (_clean_str(img.get("type")) or "render").lower()
        entries.append((key, img_type, url))
    return entries


def _extract_vw_media(images: Any) -> Media:
    entries = _extract_vw_image_entries(images)
    if not entries:
        return Media(hotlink_only=True)
    by_key = {k: (t, u) for k, t, u in entries if k}
    hero_type, hero_raw = (
        by_key.get("front_right_false_")
        or by_key.get("front_center_false_")
        or (entries[0][1], entries[0][2])
    )
    side_pair = by_key.get("side_left_false_") or by_key.get("side_right_false_")
    profile_raw = side_pair[1] if side_pair and side_pair[1] != hero_raw else None

    hero_url, hero_variants = _normalize_vw_render(hero_raw)
    profile_url, profile_variants = (
        _normalize_vw_render(profile_raw) if profile_raw else (None, None)
    )
    if not hero_url:
        return Media(hotlink_only=True)
    kind = "PHOTO" if hero_type == "photo" else "RENDER"
    return Media(
        primary=MediaPrimary(
            url=hero_url,
            profile_url=profile_url,
            kind=kind,
            variants=hero_variants,
            profile_variants=profile_variants,
        ),
        hotlink_only=True,
    )


def _extract_vw_detail_media(images: Any) -> DetailMedia | None:
    base = _extract_vw_media(images)
    if base.primary is None:
        return None
    seen: set[str] = {base.primary.url}
    angles: list[str] = []
    for _k, _t, raw_url in _extract_vw_image_entries(images):
        norm_url, _ = _normalize_vw_render(raw_url)
        if norm_url and norm_url not in seen:
            seen.add(norm_url)
            angles.append(norm_url)
    return DetailMedia(
        primary=base.primary,
        angles=angles or None,
        hotlink_only=True,
    )


def _infer_vw_model_slug(car: dict[str, Any]) -> str | None:
    candidates = (
        _clean_str(_val_of(car.get("model"))),
        _clean_str(car.get("modelKtText")),
        _clean_str(car.get("title")),
    )
    for text in candidates:
        if not text:
            continue
        low = text.lower()
        if "buzz" in low:
            return "id.buzz"
        if "id.4" in low or "id4" in low or "id 4" in low:
            return "id.4"
    return None


def _extract_epa_mpge(tech_data: Any) -> list[tuple[str, str]]:
    """Extract City, Highway, and Combined EPA MPGe values from ``hypermediaTechData``."""
    edb = _as_dict(_as_dict(tech_data).get("EngineDataBusiness"))
    cons = _as_dict(edb.get("consumption"))
    data_list = cons.get("data")
    if not isinstance(data_list, list):
        return []

    found: dict[str, int] = {}

    def walk(nodes: Any) -> None:
        if not isinstance(nodes, list):
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            key = (_clean_str(node.get("key")) or "").upper()
            if key in {"URBAN", "EXTRAURBAN", "COMBINED"}:
                val = _int_or_none(node.get("rawValue")) or _int_or_none(node.get("value"))
                if val and val > 0:
                    found[key] = val
            if "values" in node:
                walk(node.get("values"))

    walk(data_list)
    rows: list[tuple[str, str]] = []
    if "URBAN" in found:
        rows.append(("City EPA Est.", f"{found['URBAN']} MPGe"))
    if "EXTRAURBAN" in found:
        rows.append(("Highway EPA Est.", f"{found['EXTRAURBAN']} MPGe"))
    if "COMBINED" in found:
        rows.append(("Combined EPA Est.", f"{found['COMBINED']} MPGe"))
    return rows


class VolkswagenAdapter:
    """Pure Volkswagen USA GSL onehub BFF adapter implementing MFR-VW and UPS-005."""

    id = "volkswagen"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=True,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=False,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=False,
        unreported_fields=("interiorColor", "pricing.advertised", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=("https://media.volkswagen.com",),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=True,
        panel_allowed=True,
        max_requests_per_search=50,
        max_retries=1,
        required_disclaimers=(),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url="https://www.vw.com/en/website-terms.html",
        terms_reviewed_at=date(2026, 12, 9),
    )

    def __init__(
        self,
        *,
        page_size: int = DEFAULT_VW_PAGE_SIZE,
        discovery_url: str = DEFAULT_VW_DISCOVERY_URL,
        fallback_bff_host: str = DEFAULT_VW_BFF_HOST,
        fallback_api_key: str = "",
        config_ttl_seconds: int = DEFAULT_VW_CONFIG_TTL_SECONDS,
    ) -> None:
        if not 1 <= page_size <= MAX_VW_PAGE_SIZE:
            raise ValueError(
                f"Volkswagen BFF page_size must be between 1 and {MAX_VW_PAGE_SIZE} (MFR-VW)."
            )
        self._page_size = page_size
        self._discovery_url = discovery_url
        self._fallback_bff_host = fallback_bff_host
        self._fallback_api_key = fallback_api_key
        self._config_ttl_seconds = config_ttl_seconds

        # UPS-005 runtime discovery state: last-known-good values, cache expiry and failure backoff.
        self._lkg_host: str | None = None
        self._lkg_api_key: str | None = None
        self._expires_at: datetime | None = None
        self._retry_at: datetime | None = None
        self._discovery_lock = asyncio.Lock()

    @classmethod
    def from_settings(cls, cfg: Settings) -> VolkswagenAdapter:
        """Build from application Settings (page size, discovery source, fallback host/key, TTL)."""
        api_key = cfg.vw_bff_api_key.get_secret_value() if cfg.vw_bff_api_key else ""
        return cls(
            page_size=cfg.page_size_for(cls.id, DEFAULT_VW_PAGE_SIZE),
            discovery_url=cfg.vw_discovery_url,
            fallback_bff_host=cfg.vw_bff_host,
            fallback_api_key=api_key,
            config_ttl_seconds=cfg.vw_config_ttl_seconds,
        )

    def _active_bff_config(self) -> tuple[str, str]:
        host = self._lkg_host or self._fallback_bff_host
        key = self._lkg_api_key if self._lkg_api_key is not None else self._fallback_api_key
        return host, key

    async def _refresh_bff_config(
        self, *, transport: UpstreamTransport, clock: Clock, read_timeout: float | None
    ) -> list[DriftObservation]:
        """Refresh the cached BFF host/key; return drift for any failure (never raises upstream errors).

        Concurrent callers coalesce on a lock and re-check the cache, so a cold start costs one
        discovery fetch. After a failure the last-known-good (else configured) values are used and
        the discovery page is not retried for ``DISCOVERY_RETRY_SECONDS``.
        """
        async with self._discovery_lock:
            now = clock.now()
            if self._expires_at is not None and now < self._expires_at:
                return []
            if self._retry_at is not None and now < self._retry_at:
                return []

            def failed(reason: str) -> list[DriftObservation]:
                self._retry_at = now + timedelta(seconds=DISCOVERY_RETRY_SECONDS)
                return [DriftObservation(kind="BFF_DISCOVERY_FAILED", value=reason)]

            req = UpstreamRequest(
                method="GET",
                url=self._discovery_url,
                headers={"Accept": "text/html,application/xhtml+xml"},
                idempotent=True,
                max_retries=self.policy.max_retries,
            )
            try:
                resp = await transport.send(req, read_timeout=read_timeout)
            except UpstreamError as exc:
                return failed(f"fetch_error:{type(exc).__name__}")
            if resp.status_code != 200:
                return failed(f"http_{resp.status_code}")

            html_text = resp.body.decode("utf-8", errors="replace")
            host_m = _BFF_HOST_RE.search(html_text)
            key_m = _API_KEY_RE.search(html_text)
            if host_m is None or key_m is None:
                return failed("regex_miss")

            self._lkg_host = host_m.group(1)
            self._lkg_api_key = key_m.group(1)
            self._expires_at = now + timedelta(seconds=self._config_ttl_seconds)
            self._retry_at = None
            return []

    async def discover_bff_config(
        self,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        drift: DriftTracker | None = None,
        read_timeout: float | None = None,
    ) -> tuple[str, str]:
        """Discover and cache BFF host + key from ``vw.com`` with fallback and alerting (UPS-005)."""
        observations = await self._refresh_bff_config(
            transport=transport, clock=clock, read_timeout=read_timeout
        )
        if drift is not None:
            for obs in observations:
                drift.record(make=self.id, kind=obs.kind, value=obs.value, detail=obs.detail)
        return self._active_bff_config()

    async def prepare(
        self,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        drift: DriftTracker,
        read_timeout: float | None = None,
    ) -> None:
        """RequestPreparer hook: resolve the BFF host/key before search requests are built.

        The search service bounds this hook with ``asyncio.wait_for``, so a discovery that outlives
        its deadline arrives here as ``CancelledError`` rather than ``UpstreamTimeoutError``. Record
        the failure (alert + retry backoff) before re-raising, so the next search uses last-known-good
        or configured values instead of hammering the discovery page every request (UPS-005).
        Cancellation is never swallowed: a genuinely cancelled request still propagates.
        """
        try:
            await self.discover_bff_config(
                transport=transport, clock=clock, drift=drift, read_timeout=read_timeout
            )
        except asyncio.CancelledError:
            self._retry_at = clock.now() + timedelta(seconds=DISCOVERY_RETRY_SECONDS)
            drift.record(make=self.id, kind="BFF_DISCOVERY_FAILED", value="cancelled")
            raise

    def _bff_url(self, path: str, params: dict[str, str]) -> str:
        host, api_key = self._active_bff_config()
        full_params = {
            **params,
            "country": "US",
            "endpoint": _VW_ENDPOINT_DESCRIPTOR,
            "language": "en",
            "market": "passenger",
        }
        if api_key:
            full_params["oneapiKey"] = api_key
        return f"https://{host}{path}?{urlencode(full_params)}"

    def _search_request(self, q: AdapterQuery, *, page: int) -> UpstreamRequest:
        if q.geo is None or q.geo.lat is None or q.geo.lon is None:
            raise ValueError("VolkswagenAdapter requires resolved ZIP geo coordinates (MFR-VW).")
        model_code = q.model.upstream.get("code")
        if not model_code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Volkswagen upstream code.")

        capped_mi = min(q.radius_mi, self.capabilities.max_radius)
        radius_km = math.ceil(capped_mi * MILES_TO_KM)
        url = self._bff_url(
            "/bff/car/search",
            {
                "t_cartype": "N",
                "t_manuf": "BQ",
                "t_model": model_code,
                "t_geo": f"{q.geo.lat},{q.geo.lon},{radius_km}",
                "sort": "DISTANCE",
                "sortdirection": "ASC",
                "pageitems": str(self._page_size),
                "page": str(page),
            },
        )
        return UpstreamRequest(
            method="GET",
            url=url,
            headers={"Accept": "application/json"},
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, page=1)]

    @staticmethod
    def _extract_search_payload(resp: UpstreamResponse) -> dict[str, Any]:
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Volkswagen BFF search response must be a JSON object.")
        if payload and "cars" not in payload and "meta" not in payload:
            raise UpstreamPayloadError("Volkswagen BFF search response missing 'cars' and 'meta'.")
        return payload

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        payload = self._extract_search_payload(first)
        meta = _as_dict(payload.get("meta"))
        page_max = _int_or_none(meta.get("pageMax")) or 0
        total_count = _int_or_none(meta.get("resultNumber")) or 0
        # The BFF enforces its own fixed page size (12) whatever `pageitems` we send; trust the
        # reported `meta.pageItems` so a configured smaller page size cannot over-compute pages.
        page_items = _int_or_none(meta.get("pageItems")) or self._page_size
        computed = math.ceil(total_count / page_items) if total_count > 0 else 0
        total_pages = max(1, page_max, computed)
        cap = min(total_pages, max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        return [self._search_request(q, page=p) for p in range(2, cap + 1)]

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1

        for idx, resp in enumerate(responses):
            try:
                payload = self._extract_search_payload(resp)
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            if idx == 0:
                meta = _as_dict(payload.get("meta"))
                total_reported = _int_or_none(meta.get("resultNumber"))
                page_max = _int_or_none(meta.get("pageMax")) or 0
                page_items = _int_or_none(meta.get("pageItems")) or self._page_size
                comp = (
                    math.ceil(total_reported / page_items)
                    if total_reported and total_reported > 0
                    else 0
                )
                total_pages = max(1, page_max, comp)

            cars = payload.get("cars")
            if cars is None:
                continue
            if not isinstance(cars, list):
                if idx == 0:
                    raise UpstreamPayloadError("Volkswagen BFF 'cars' field is not a list.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            for car in cars:
                if not isinstance(car, dict):
                    continue
                parsed_v = self._parse_car_row(
                    car,
                    model_slug=q.model.slug,
                    search_geo=q.geo,
                    drift=drift,
                )
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=total_pages,
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_car_row(
        self,
        car: dict[str, Any],
        *,
        model_slug: str | None,
        search_geo: Geo | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        # Reject Certified Pre-Owned ("U") or Used rows if upstream leaks them into a new-car search.
        cartype_code = _clean_str(_as_dict(car.get("cartype")).get("code"))
        if cartype_code and cartype_code.upper() != "N":
            return None

        vin = normalize_vin(car.get("vin") if isinstance(car.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(car.get("vin"))))
            return None

        year = _int_or_none(_val_of(car.get("modelyear"))) or _int_or_none(
            _val_of(car.get("salesModelYear"))
        )
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        color_obj = _as_dict(car.get("color"))
        ext_color = _clean_str(_val_of(color_obj.get("out")))
        in_raw = color_obj.get("in")
        int_color = _clean_str(_val_of(in_raw[0])) if isinstance(in_raw, list) and in_raw else None

        dt_code, dt_label = _parse_vw_drivetrain(car.get("drive"), drift)
        avail_status, avail_label = _parse_vw_availability(car.get("businessModel"))
        avail_date = parse_iso_date(_clean_str(car.get("availableFrom")))

        dealer_obj = _as_dict(car.get("dealer"))
        dealer_name = _clean_str(_val_of(dealer_obj.get("name")))
        dealer_code = _clean_str(str(dealer_obj.get("hid") or dealer_obj.get("key") or ""))
        street = _clean_str(_val_of(dealer_obj.get("street")))
        city = _clean_str(_val_of(dealer_obj.get("city")))
        state = _clean_str(_val_of(dealer_obj.get("region")))
        zip_raw = _clean_str(_val_of(dealer_obj.get("zip")))
        zip5 = zip_raw[:5] if zip_raw and len(zip_raw) >= 5 and is_valid_zip(zip_raw[:5]) else None
        phone = _clean_str(_val_of(dealer_obj.get("phone")))

        pos = _as_dict(dealer_obj.get("position"))
        d_lat = _float_or_none(_val_of(pos.get("latitude")))
        d_lon = _float_or_none(_val_of(pos.get("longitude")))

        dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Volkswagen Dealer",
                address=street,
                city=city,
                state=state,
                zip=zip5 or zip_raw,
                phone=phone,
                lat=d_lat,
                lon=d_lon,
            )

        distance: float | None = None
        if (
            search_geo is not None
            and search_geo.lat is not None
            and search_geo.lon is not None
            and d_lat is not None
            and d_lon is not None
        ):
            distance = round(haversine_miles(search_geo.lat, search_geo.lon, d_lat, d_lon), 2)
        else:
            raw_dist = _float_or_none(car.get("distance"))
            if raw_dist is not None and raw_dist >= 0:
                distance = round(raw_dist, 2)

        bmd = _as_dict(car.get("buildMyDealLinks"))
        online_sales = normalize_https_url(_clean_str(bmd.get("onlineSalesUrl")))

        effective_slug = model_slug or _infer_vw_model_slug(car)
        carid = _clean_str(car.get("carid"))
        ref_code = carid if carid and _CARID_RE.fullmatch(carid) else dealer_code
        detail_ref = (
            encode_detail_ref(
                model_slug=effective_slug,
                model_year=year,
                dealer_code=ref_code,
                dealer_zip=zip5,
            )
            if effective_slug
            else None
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=_extract_vw_trim(car, year),
            exterior_color=ext_color,
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=int_color,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=_positive_float(_val_of(car.get("parsedPrice"))),
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=_extract_vw_media(car.get("images")),
            links=Links(online_sales=online_sales),
            detail_ref=detail_ref,
            attribution=None,
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del model
        norm_vin = normalize_vin(vin)
        if norm_vin is None or not isinstance(ref, dict):
            return None
        carid = _clean_str(ref.get("dealer_code"))
        if not carid or not _CARID_RE.fullmatch(carid):
            return None
        url = self._bff_url("/bff/car/get", {"key": carid_to_bff_key(carid)})
        return UpstreamRequest(
            method="GET",
            url=url,
            headers={"Accept": "application/json"},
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
        drift: list[DriftObservation] = []

        if response.status_code == 404:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )
        if response.status_code == 500:
            body_txt = response.body.decode("utf-8", errors="replace")
            if "no car was found" in body_txt.lower():
                return ParsedDetail(
                    vin=norm_vin,
                    model_slug=fallback_slug,
                    vehicle=None,
                    items=(),
                    links=Links(),
                    not_listed=True,
                    drift=tuple(drift),
                )
            raise UpstreamStatusError(response.status_code)
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Volkswagen detail response must be a JSON object.")

        # Support legacy {"data": {"vehicle": ...}} detail fixtures alongside live /bff/car/get.
        if (
            "data" in payload
            and isinstance(payload.get("data"), dict)
            and "vehicle" in payload["data"]
        ):
            return self._parse_legacy_graphql_detail(
                norm_vin, payload["data"].get("vehicle"), fallback_slug=fallback_slug, drift=drift
            )

        returned_vin = normalize_vin(
            payload.get("vin") if isinstance(payload.get("vin"), str) else None
        )
        if returned_vin is None:
            raise UpstreamPayloadError("Volkswagen /bff/car/get response missing valid 'vin'.")
        if returned_vin != norm_vin:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )

        model_slug = fallback_slug or _infer_vw_model_slug(payload)
        raw_vehicle = self._parse_car_row(
            payload,
            model_slug=model_slug,
            search_geo=None,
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

        items = self._build_bff_detail_items(payload, raw_vehicle)
        return ParsedDetail(
            vin=norm_vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=raw_vehicle.links,
            media=_extract_vw_detail_media(payload.get("images")),
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_bff_detail_items(
        self, car: dict[str, Any], raw_vehicle: RawVehicle
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order from live ``/bff/car/get`` data."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cleaned_label = _clean_str(label)
            cleaned_val = _clean_str(value)
            if not cleaned_label or not cleaned_val:
                return
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

        # 1. Pricing
        price_short = _as_dict(car.get("parsedPriceDetailsShort"))
        short_items = price_short.get("items")
        emitted_pricing = False
        if isinstance(short_items, list):
            for entry in short_items:
                if not isinstance(entry, dict):
                    continue
                lbl = _clean_str(entry.get("label"))
                amt = _parse_money_str(entry.get("amount"))
                if not lbl or amt is None:
                    continue
                norm_lbl = "Destination Charge" if "destination" in lbl.lower() else lbl
                add("Pricing", norm_lbl, format_currency(amt))
                emitted_pricing = True
        if not emitted_pricing:
            net_msrp = _positive_float(car.get("msrpNetAmount"))
            if net_msrp is not None and (raw_vehicle.msrp is None or net_msrp < raw_vehicle.msrp):
                add("Pricing", "MSRP", format_currency(net_msrp))
            if raw_vehicle.msrp is not None:
                add("Pricing", "Total MSRP", format_currency(raw_vehicle.msrp))

        # 2. Performance
        motor = _as_dict(car.get("motor"))
        power_ps = _as_dict(motor.get("powerPs"))
        hp = _int_or_none(power_ps.get("raw_value")) or _int_or_none(power_ps.get("value"))
        if hp is None:
            pl = _clean_str(car.get("powerLabel"))
            m_hp = _HP_RE.search(pl) if pl else None
            if m_hp:
                hp = int(m_hp.group(1))
        if hp and hp > 0:
            add("Performance", "Horsepower", f"{hp} hp")

        # 3. Drivetrain & range
        if raw_vehicle.drivetrain != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
        fuel_val = _clean_str(_as_dict(motor.get("fuel")).get("value"))
        add("Drivetrain & range", "Fuel", fuel_val)

        batt_list = car.get("batteryCapacityAndRange")
        if isinstance(batt_list, list):
            for entry in batt_list:
                if not isinstance(entry, dict):
                    continue
                b_key = (_clean_str(entry.get("key")) or "").lower()
                b_txt = _clean_str(entry.get("text"))
                if not b_txt:
                    continue
                b_txt = b_txt.replace("kW\u00b7h", "kWh")
                if b_key == "battery-capacity":
                    add("Drivetrain & range", "Battery Capacity", b_txt)
                elif b_key == "max-charging-power-dc":
                    add("Drivetrain & range", "Maximum DC Charging Power", b_txt)
                elif b_key == "battery-charging-dc-max-10-80":
                    add("Drivetrain & range", "DC Fast Charge (10-80%)", b_txt)
                elif b_key == "battery-type":
                    add("Drivetrain & range", "Battery Type", b_txt)

        for epa_lbl, epa_val in _extract_epa_mpge(car.get("hypermediaTechData")):
            add("Drivetrain & range", epa_lbl, epa_val)

        # 4. Options & packages
        eq_tabs = car.get("equipmentTabs")
        if isinstance(eq_tabs, list):
            for tab in eq_tabs:
                if not isinstance(tab, dict):
                    continue
                sub_items = tab.get("items")
                if not isinstance(sub_items, list):
                    continue
                for cat in sub_items:
                    if not isinstance(cat, dict):
                        continue
                    cat_headline = _clean_str(cat.get("headline"))
                    vals = cat.get("values")
                    if not cat_headline or not isinstance(vals, list):
                        continue
                    texts: list[str] = []
                    for v_obj in vals:
                        if isinstance(v_obj, dict):
                            vt = _clean_str(v_obj.get("text"))
                            if vt and vt not in texts:
                                texts.append(vt)
                    if texts:
                        add("Options & packages", cat_headline, ", ".join(texts))

        # 5. Order & production
        mbv = _as_dict(_as_dict(car.get("model")).get("mbv"))
        add(
            "Order & production",
            "Model Code",
            _clean_str(car.get("salesModelCode")) or _clean_str(mbv.get("code")),
        )
        color_out = _as_dict(_as_dict(car.get("color")).get("out"))
        add("Order & production", "Exterior Color Code", _clean_str(color_out.get("code")))
        prod_date = parse_iso_date(_clean_str(car.get("dateproduction")))
        if prod_date is not None:
            add("Order & production", "Production Date", format_date(prod_date))

        # 6. Logistics
        if raw_vehicle.availability_status != "UNKNOWN":
            add("Logistics", "Inventory Status", raw_vehicle.availability_label)
        if raw_vehicle.availability_date is not None:
            add("Logistics", "Estimated Availability", format_date(raw_vehicle.availability_date))
        add("Logistics", "Delivery Info", _clean_str(_val_of(car.get("deliveryInfo"))))

        # 7. Dealer
        dealer = raw_vehicle.dealer
        if dealer is not None:
            add("Dealer", "Dealer Name", title_case(dealer.name))
            add("Dealer", "Dealer Code", dealer.raw_code)
            city_state = ", ".join(p for p in (dealer.city, dealer.state) if p)
            city_state_zip = " ".join(p for p in (city_state, dealer.zip) if p)
            full_addr = ", ".join(p for p in (dealer.address, city_state_zip) if p)
            add("Dealer", "Address", full_addr or None)
            add("Dealer", "Phone", format_phone_display(dealer.phone))
        add("Dealer", "Online Sales", raw_vehicle.links.online_sales)

        return items

    def _parse_legacy_graphql_detail(
        self,
        norm_vin: str,
        veh: Any,
        *,
        fallback_slug: str | None,
        drift: list[DriftObservation],
    ) -> ParsedDetail:
        if not isinstance(veh, dict):
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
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
                drift=tuple(drift),
            )

        year = _int_or_none(veh.get("modelYear")) or _int_or_none(veh.get("factoryModelYear"))
        if year is None:
            raise UpstreamPayloadError("Volkswagen detail response missing model year.")
        model_slug = fallback_slug or _infer_vw_model_slug(veh)
        msrp = _positive_float(veh.get("msrp"))
        bmd = _as_dict(veh.get("buildMyDealLinks"))
        online_sales = normalize_https_url(
            _clean_str(bmd.get("onlineSalesUrl")) or _clean_str(veh.get("onlineSalesURL"))
        )

        dlr_obj = _as_dict(veh.get("dealer"))
        dlr_name = _clean_str(dlr_obj.get("dealername")) or _clean_str(dlr_obj.get("name"))
        dlr_code = _clean_str(str(dlr_obj.get("dealerid") or ""))
        dealer = (
            RawDealer(
                raw_code=dlr_code,
                name=dlr_name or "Volkswagen Dealer",
                address=_clean_str(dlr_obj.get("address1")),
                city=_clean_str(dlr_obj.get("city")),
                state=_clean_str(dlr_obj.get("state")),
                zip=_clean_str(dlr_obj.get("postalcode")),
                phone=_clean_str(dlr_obj.get("phone")),
                website_url=normalize_https_url(_clean_str(dlr_obj.get("url"))),
            )
            if (dlr_name or dlr_code)
            else None
        )

        raw_vehicle = RawVehicle(
            vin=norm_vin,
            model_year=year,
            model_variant=None,
            trim=_clean_str(veh.get("trimLevel")) or _clean_str(veh.get("subTrimLevel")),
            exterior_color=_clean_str(veh.get("exteriorColorDescription")),
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=_clean_str(veh.get("interiorColorDescription")),
            drivetrain="UNKNOWN",
            drivetrain_label="Unknown",
            msrp=msrp,
            advertised_price=None,
            availability_status="IN_STOCK",
            availability_label="In Stock",
            availability_date=None,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=_float_or_none(dlr_obj.get("distance")),
            upstream_days_on_lot=None,
            media=Media(hotlink_only=True),
            links=Links(online_sales=online_sales),
            detail_ref=None,
        )

        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cl = _clean_str(label)
            cv = _clean_str(value)
            if cl and cv:
                items.append(DetailItem(section=section, label=cl, value=cv))

        if msrp is not None:
            add("Pricing", "MSRP", format_currency(msrp))
        dest = _positive_float(veh.get("destinationCharge"))
        if dest is not None:
            add("Pricing", "Destination Charge", format_currency(dest))

        add("Drivetrain & range", "Engine", _clean_str(veh.get("engineDescription")))
        mpg_city = _int_or_none(veh.get("mpgCity"))
        if mpg_city and mpg_city > 0:
            add("Drivetrain & range", "City EPA Est.", f"{mpg_city} MPGe")
        mpg_hwy = _int_or_none(veh.get("mpgHighway"))
        if mpg_hwy and mpg_hwy > 0:
            add("Drivetrain & range", "Highway EPA Est.", f"{mpg_hwy} MPGe")

        hl = veh.get("highlightFeatures")
        if isinstance(hl, list):
            feat_names = [
                n
                for f in hl
                if isinstance(f, dict) and (n := _clean_str(f.get("name"))) is not None
            ]
            if feat_names:
                add("Options & packages", "Highlighted Features", ", ".join(feat_names))

        acc_list = veh.get("dealerInstalledAccessories")
        if isinstance(acc_list, list):
            for acc in acc_list:
                if not isinstance(acc, dict):
                    continue
                desc = _clean_str(acc.get("optionDescription"))
                if not desc:
                    continue
                p_fmt = format_currency(_positive_float(acc.get("price")))
                add("Options & packages", "Accessory", f"{desc}: {p_fmt}" if p_fmt else desc)

        add("Order & production", "Model Code", _clean_str(veh.get("modelCode")))
        add("Order & production", "Model Version", _clean_str(veh.get("modelVersion")))
        add("Order & production", "Exterior Color Code", _clean_str(veh.get("exteriorColorCode")))
        add("Order & production", "Interior Color Code", _clean_str(veh.get("interiorColorCode")))

        specs = veh.get("specifications")
        if isinstance(specs, list):
            by_family: dict[str, list[str]] = {}
            for sp in specs:
                if not isinstance(sp, dict):
                    continue
                fam = _clean_str(sp.get("salesFamily"))
                desc = _clean_str(sp.get("optionDescription"))
                if fam and desc:
                    bucket = by_family.setdefault(fam, [])
                    if desc not in bucket:
                        bucket.append(desc)
            for fam, descs in by_family.items():
                add("Specs & warranty", f"{fam} Specs", ", ".join(descs))

        if dealer is not None:
            add("Dealer", "Dealer Name", title_case(dealer.name))
            add("Dealer", "Dealer Code", dealer.raw_code)
            add("Dealer", "Phone", format_phone_display(dealer.phone))

        return ParsedDetail(
            vin=norm_vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=raw_vehicle.links,
            media=None,
            not_listed=False,
            drift=tuple(drift),
        )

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
        if self.build_detail_request(vin, ref, model=model) is None:
            return None
        observations = await self._refresh_bff_config(
            transport=transport, clock=clock, read_timeout=read_timeout
        )
        req = self.build_detail_request(vin, ref, model=model)
        if req is None:
            return None
        resp = await transport.send(req, read_timeout=read_timeout)
        parsed = self.parse_detail(vin, resp, ref=ref, model=model)
        return replace(parsed, drift=(*observations, *parsed.drift)) if observations else parsed
