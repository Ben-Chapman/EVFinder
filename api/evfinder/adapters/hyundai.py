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

"""Hyundai BSI inventory and VIN-detail adapter (MFR-HYU, UPS-001, UPS-010)."""

from __future__ import annotations

import math
from datetime import date
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from evfinder.adapters.base import (
    MALFORMED_PAGE,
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
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    format_phone_display,
    normalize_hex_color,
    normalize_https_url,
    parse_iso_date,
    title_case,
)
from evfinder.schemas.models import (
    AvailabilityStatus,
    DetailItem,
    Drivetrain,
    Links,
    Media,
    MediaPrimary,
    MediaVariant,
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

BSI_SEARCH_URL = "https://papp-bsi-api.hyundaiusa.com/inventory/item/v2/search"
VIN_DETAIL_URL = "https://www.hyundaiusa.com/var/hyundai/services/inventory/vehicleDetails.vin.json"
HYUNDAI_WEB_ORIGIN = "https://www.hyundaiusa.com"

# Hyundai BSI rejects distances below 25 miles with HTTP 400.
MIN_BSI_DISTANCE_MILES = 25

_STATUS_MAP: dict[str, tuple[AvailabilityStatus, str]] = {
    "DS": ("IN_STOCK", "Dealer Stock"),
    "AA": ("IN_TRANSIT", "At Sea"),
    "IR": ("IN_TRANSIT", "In Transit"),
    "IT": ("IN_TRANSIT", "In Transit"),
    "PA": ("IN_TRANSIT", "Port Arrival"),
    "TN": ("IN_TRANSIT", "Ready for Shipment"),
    "VA": ("IN_TRANSIT", "In Transit"),
}

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "AWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "4WD": ("4WD", "Four Wheel Drive"),
    "FOUR WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
}

_DETAIL_MODEL_NAMES: dict[str, str] = {
    "ioniq-5": "Ioniq 5",
    "ioniq-5n": "Ioniq 5 N",
    "ioniq-6": "Ioniq 6",
    "ioniq-9": "Ioniq 9",
    "kona-ev": "Kona Electric",
}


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


_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _parse_drivetrain(
    item: dict[str, Any], drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    raw_short = _clean_str(item.get("drivetrainName")) or _clean_str(item.get("drivetrain"))
    raw_long = _clean_str(item.get("drivetrainDescription")) or _clean_str(
        item.get("drivetrainDesc")
    )
    raw_alt = _clean_str(item.get("drivetrain"))

    for candidate in (raw_short, raw_alt, raw_long):
        if candidate and candidate.upper() in _DRIVETRAIN_MAP:
            code, default_label = _DRIVETRAIN_MAP[candidate.upper()]
            label = title_case(raw_long) or default_label
            return code, label

    fallback = raw_long or raw_short or raw_alt
    if fallback:
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=fallback))
        return "UNKNOWN", title_case(fallback) or "Unknown"
    return "UNKNOWN", "Unknown"


def _parse_status(
    code: str | None, planned_date: date | None, drift: list[DriftObservation]
) -> tuple[AvailabilityStatus, str]:
    if not code:
        return "UNKNOWN", "Unknown"
    upper = code.strip().upper()
    mapped = _STATUS_MAP.get(upper)
    if mapped is None:
        drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=upper))
        return "UNKNOWN", upper
    status, label = mapped
    # MFR-HYU: a DS vehicle with no planned date shows "Available Now".
    if upper == "DS" and planned_date is None:
        return status, "Available Now"
    return status, label


_SCENE7_HOST = "s7d1.scene7.com"
_SCENE7_WIDTHS: tuple[int, ...] = (480, 640, 960, 1280, 1600)
_SCENE7_DEFAULT_WIDTH = 960


def _extract_swatch_hex(item: dict[str, Any], *, key: str = "exterior") -> str | None:
    swatches = item.get("bsiSwatchImages")
    if isinstance(swatches, dict):
        val = swatches.get(key)
        if isinstance(val, list):
            for candidate in val:
                hex_val = normalize_hex_color(candidate if isinstance(candidate, str) else None)
                if hex_val:
                    return hex_val
        elif isinstance(val, str):
            return normalize_hex_color(val)
    return None


def _scene7_url(url: str, width: int) -> str:
    parsed = urlsplit(url)
    params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in {"wid", "hei", "fmt", "qlt"}
    ]
    params.extend([("wid", str(width)), ("fmt", "webp-alpha"), ("qlt", "85")])
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), ""))


def _normalize_media_url(raw_url: Any) -> tuple[str | None, list[MediaVariant] | None]:
    url = normalize_https_url(raw_url)
    if not url:
        return None, None
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() == _SCENE7_HOST and parsed.path.startswith("/is/image/"):
        variants = [MediaVariant(width=w, url=_scene7_url(url, w)) for w in _SCENE7_WIDTHS]
        return _scene7_url(url, _SCENE7_DEFAULT_WIDTH), variants
    return url, None


def _extract_media(item: dict[str, Any]) -> Media:
    hero, hero_variants = _normalize_media_url(item.get("exteriorImage"))
    profile, profile_variants = _normalize_media_url(item.get("bsiExteriorImage"))
    if hero:
        return Media(
            primary=MediaPrimary(
                url=hero,
                profile_url=profile,
                kind="RENDER",
                variants=hero_variants,
                profile_variants=profile_variants,
            ),
            hotlink_only=True,
        )
    if profile:
        return Media(
            primary=MediaPrimary(
                url=profile,
                kind="RENDER",
                variants=profile_variants,
            ),
            hotlink_only=True,
        )
    return Media(hotlink_only=True)


def _format_trim(item: dict[str, Any]) -> str | None:
    display = _clean_str(item.get("trimDisplayName"))
    if display:
        return title_case(display)
    raw = _clean_str(item.get("trim")) or _clean_str(item.get("trimDesc"))
    return title_case(raw) if raw else None


class HyundaiAdapter:
    """Pure Hyundai BSI and vehicleDetails adapter implementing UPS-001."""

    id = "hyundai"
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
        accepts_year_list=True,
        provides_dealer_coordinates=False,
        distance_ordered=True,
        supports_vin_only_detail=False,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=("https://s7d1.scene7.com", "https://www.hyundaiusa.com"),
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
        terms_url=None,
        terms_reviewed_at=date(2026, 12, 7),
        extra_headers=(
            HeaderException(
                name="Referer",
                value=f"{HYUNDAI_WEB_ORIGIN}/us/en/inventory-search/details?",
                reason=(
                    "Hyundai vehicleDetails.vin.json requires the hyundaiusa.com details-page "
                    "Referer header (returns HTTP 403 without it under genuine python-httpx2 UA)."
                ),
                match="prefix",
            ),
        ),
        notes=(
            "BSI inventory search sends genuine python-httpx2 UA with no Origin/Referer. "
            "VIN detail (vehicleDetails.vin.json) requires a hyundaiusa.com details-page Referer "
            "(verified 403 without Referer vs 200 with Referer)."
        ),
    )

    def __init__(self, *, page_size: int = 24) -> None:
        if not 1 <= page_size <= 24:
            raise ValueError("Hyundai BSI page_size must be between 1 and 24 (MFR-HYU).")
        self._page_size = page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> HyundaiAdapter:
        """Build from application Settings (Stage 0 adapter registry extension point)."""
        return cls(page_size=cfg.page_size_for(cls.id, cfg.hyundai_page_size))

    def _search_request(self, q: AdapterQuery, *, page: int) -> UpstreamRequest:
        code = q.model.upstream.get("code")
        if not code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Hyundai upstream code.")
        return UpstreamRequest(
            method="POST",
            url=BSI_SEARCH_URL,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            json_body={
                "zipCode": q.zip,
                "distance": max(q.radius_mi, MIN_BSI_DISTANCE_MILES),
                "page": page,
                "pageSize": self._page_size,
                "modelYear": list(q.years),
                "modelName": [{"code": code, "trims": []}],
                "sort": {"attributeName": "distance", "order": "asc"},
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, page=1)]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        payload = first.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Hyundai BSI response must be a JSON object.")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise UpstreamPayloadError("Hyundai BSI response missing 'data' object.")
        total_pages = _int_or_none(data.get("totalPages")) or 1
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
                payload = resp.json()
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                payload = None
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
                if idx == 0:
                    raise UpstreamPayloadError("Hyundai BSI page 1 response has unexpected shape.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            data = payload["data"]
            if idx == 0:
                total_reported = _int_or_none(data.get("total"))
                total_pages = max(1, _int_or_none(data.get("totalPages")) or 1)

            items = data.get("items")
            if items is None:
                continue
            if not isinstance(items, list):
                if idx == 0:
                    raise UpstreamPayloadError("Hyundai BSI 'data.items' is not a list.")
                continue

            for item in items:
                if not isinstance(item, dict):
                    continue
                parsed_v = self._parse_item(item, q, drift)
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=total_pages,
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_item(
        self, item: dict[str, Any], q: AdapterQuery, drift: list[DriftObservation]
    ) -> RawVehicle | None:
        vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("vin"))))
            return None

        year = _int_or_none(item.get("modelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        planned_date = parse_iso_date(
            item.get("plannedDeliveryDate")
            if isinstance(item.get("plannedDeliveryDate"), str)
            else None
        )
        status_code = _clean_str(item.get("inventoryStatusCode"))
        avail_status, avail_label = _parse_status(status_code, planned_date, drift)
        dt_code, dt_label = _parse_drivetrain(item, drift)

        dealer_name = _clean_str(item.get("dealerName"))
        dealer_code = _clean_str(item.get("dealerCode"))
        dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Hyundai Dealer",
                address=_clean_str(item.get("dealerAddress")),
                city=_clean_str(item.get("dealerCity")),
                state=_clean_str(item.get("dealerState")),
                zip=_clean_str(item.get("dealerZip")),
                phone=_clean_str(item.get("dealerPhone")),
                website_url=normalize_https_url(item.get("dealerUrl")),
                lat=_float_or_none(item.get("dealerLat")),
                lon=_float_or_none(item.get("dealerLng")),
            )

        distance = _float_or_none(item.get("distanceFromOrigin"))
        if distance is not None:
            distance = round(distance, 1)

        vdp_url = normalize_https_url(item.get("dealerVDPURL"))
        detail_ref = encode_detail_ref(
            model_slug=q.model.slug,
            model_year=year,
            dealer_code=dealer_code,
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=_format_trim(item),
            exterior_color=_clean_str(item.get("exteriorColor")),
            exterior_generic_color=_clean_str(item.get("exteriorGenericColor")),
            exterior_swatch_hex=_extract_swatch_hex(item, key="exterior"),
            interior_color=_clean_str(item.get("interiorColor")),
            interior_swatch_hex=_extract_swatch_hex(item, key="interior"),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=_positive_float(item.get("msrp")),
            advertised_price=_positive_float(item.get("dealerInternetPrice")),
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=planned_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=_extract_media(item),
            links=Links(dealer_vehicle_page=vdp_url),
            detail_ref=detail_ref,
            attribution=None,
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        if not ref:
            return None
        model_slug = ref.get("model_slug") or (model.slug if model else None)
        model_year = ref.get("model_year")
        if not isinstance(model_slug, str) or not isinstance(model_year, int):
            return None

        detail_model = (
            (model.upstream.get("detailModel") if model else None)
            or _DETAIL_MODEL_NAMES.get(model_slug)
            or (model.display_name.replace("IONIQ", "Ioniq") if model else model_slug)
        )
        return UpstreamRequest(
            method="GET",
            url=VIN_DETAIL_URL,
            params={
                "model": detail_model,
                "year": str(model_year),
                "vin": vin,
                "brand": "hyundai",
            },
            headers={
                "Accept": "application/json",
                "Referer": (
                    f"{HYUNDAI_WEB_ORIGIN}/us/en/inventory-search/details"
                    f"?model={detail_model}&year={model_year}&vin={vin}"
                ),
            },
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
        if response.status_code == 404:
            return ParsedDetail(
                vin=vin,
                model_slug=model.slug if model else None,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Hyundai detail response must be a JSON object.")

        status_text = str(payload.get("status", ""))
        if "SUCCESS" not in status_text.upper():
            raise UpstreamPayloadError("Hyundai detail response did not report SUCCESS.")

        data = payload.get("data")
        if not isinstance(data, list) or not data:
            return ParsedDetail(
                vin=vin,
                model_slug=model.slug if model else None,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        first_entry = data[0] if isinstance(data[0], dict) else {}
        vehicle_list = first_entry.get("vehicle")
        if (
            not isinstance(vehicle_list, list)
            or not vehicle_list
            or not isinstance(vehicle_list[0], dict)
        ):
            return ParsedDetail(
                vin=vin,
                model_slug=model.slug if model else None,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        v = vehicle_list[0]
        dealer_list = first_entry.get("dealer")
        d = (
            dealer_list[0]
            if isinstance(dealer_list, list) and dealer_list and isinstance(dealer_list[0], dict)
            else {}
        )

        drift: list[DriftObservation] = []
        returned_vin = normalize_vin(_clean_str(v.get("vin")))
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=model.slug if model else None,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        planned_date = parse_iso_date(_clean_str(v.get("plannedDeliveryDate")))
        avail_status, avail_label = _parse_status(
            _clean_str(v.get("inventoryStatus")), planned_date, drift
        )
        dt_code, dt_label = _parse_drivetrain(v, drift)

        di_raw = v.get("DI")
        di: dict[str, Any] = di_raw if isinstance(di_raw, dict) else {}
        vdp_raw = di.get("DealerVDPURL")
        vdp_url = normalize_https_url(vdp_raw if isinstance(vdp_raw, str) else None)
        links = Links(dealer_vehicle_page=vdp_url)

        raw_dealer: RawDealer | None = None
        dealer_code = _clean_str(d.get("dealerCd")) or _clean_str(v.get("dealerCd"))
        dealer_name = _clean_str(d.get("dealerNm"))
        if dealer_name or dealer_code:
            addr_parts = [
                p for p in (_clean_str(d.get("address1")), _clean_str(d.get("address2"))) if p
            ]
            raw_dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Hyundai Dealer",
                address=", ".join(addr_parts) if addr_parts else None,
                city=_clean_str(d.get("city")),
                state=_clean_str(d.get("state")),
                zip=_clean_str(d.get("zipCd")),
                phone=_clean_str(d.get("phone")),
                website_url=normalize_https_url(d.get("dealerUrl")),
                lat=_float_or_none(d.get("latitude")),
                lon=_float_or_none(d.get("longitude")),
            )

        model_year = (
            _int_or_none(v.get("modelYear")) or (ref.get("model_year") if ref else None) or 0
        )
        model_slug = (model.slug if model else None) or (ref.get("model_slug") if ref else None)

        raw_vehicle = RawVehicle(
            vin=vin,
            model_year=model_year,
            model_variant=None,
            trim=_format_trim(v),
            exterior_color=_clean_str(v.get("extColorDesc")),
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=_clean_str(v.get("intColorDesc")),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=_positive_float(v.get("msrp")),
            advertised_price=_positive_float(v.get("DealerPrice")),
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=planned_date,
            seller_type="DEALER",
            dealer=raw_dealer,
            distance_miles=None,
            upstream_days_on_lot=None,
            media=Media(hotlink_only=True),
            links=links,
            detail_ref=encode_detail_ref(
                model_slug=model_slug,
                model_year=model_year if model_year else None,
                dealer_code=dealer_code,
            )
            if model_slug
            else None,
            attribution=None,
        )

        items = self._build_detail_items(
            v, d, avail_label=avail_label, planned_date=planned_date, dt_label=dt_label
        )
        return ParsedDetail(
            vin=vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=links,
            media=None,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self,
        v: dict[str, Any],
        d: dict[str, Any],
        *,
        avail_label: str,
        planned_date: date | None,
        dt_label: str | None,
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order without empty or placeholder entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if value is None:
                return
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in _PLACEHOLDER_TOKENS:
                return
            items.append(DetailItem(section=section, label=label, value=cleaned))

        # 1. Pricing
        for key, label in (
            ("msrp", "MSRP"),
            ("freight", "Freight Charge"),
            ("totalOptions", "Total Options Price"),
            ("totalPackagePrice", "Total Package Price"),
            ("totalPackageOptionPrice", "Total Package Options Price"),
            ("totalAccessoryPrice", "Total Accessory Price"),
            ("totalExtColorPrice", "Total Exterior Color Price"),
            ("totalIntColorPrice", "Total Interior Color Price"),
            ("MAPPrice", "Market Adjustment Price"),
            ("rbcSavings", "RBC Savings"),
            ("DealerPrice", "Dealer Price"),
        ):
            amt = _positive_float(v.get(key))
            if amt is not None:
                add("Pricing", label, format_currency(amt))

        # 2. Performance
        hp = _int_or_none(v.get("horsepower"))
        if hp is not None and hp > 0:
            add("Performance", "Horsepower", f"{hp} hp")
        add("Performance", "Engine Description", _clean_str(v.get("engineDesc")))
        add("Performance", "Engine Displacement", _clean_str(v.get("engineDisplacement")))
        cyl = _int_or_none(v.get("cylinders"))
        if cyl is not None and cyl > 0:
            add("Performance", "Cylinders", str(cyl))
        add("Performance", "Transmission", title_case(_clean_str(v.get("transmissionDesc"))))

        # 3. Drivetrain & range
        add("Drivetrain & range", "Drivetrain", dt_label)
        epa_avg = _int_or_none(v.get("epaEstAvgMpg"))
        if epa_avg is not None and epa_avg > 0:
            add("Drivetrain & range", "EPA Est. Combined", f"{epa_avg} MPGe")
        city_mpg = _int_or_none(v.get("cityMpg"))
        if city_mpg is not None and city_mpg > 0:
            add("Drivetrain & range", "City Efficiency", f"{city_mpg} MPGe")
        hwy_mpg = _int_or_none(v.get("highwayMpg"))
        if hwy_mpg is not None and hwy_mpg > 0:
            add("Drivetrain & range", "Highway Efficiency", f"{hwy_mpg} MPGe")
        add("Drivetrain & range", "Fuel", title_case(_clean_str(v.get("fuelDesc"))))

        # 4. Options & packages
        packages = v.get("packages")
        if isinstance(packages, list):
            for pkg in packages:
                if isinstance(pkg, dict):
                    pkg_name = _clean_str(
                        pkg.get("packageDesc") or pkg.get("packageNm") or pkg.get("name")
                    )
                    pkg_price = _positive_float(pkg.get("packagePrice") or pkg.get("price"))
                    if pkg_name:
                        val = (
                            f"{title_case(pkg_name)}: {format_currency(pkg_price)}"
                            if pkg_price
                            else title_case(pkg_name)
                        )
                        add("Options & packages", "Package", val)
                elif isinstance(pkg, str) and _clean_str(pkg):
                    add("Options & packages", "Package", title_case(pkg))
        elif isinstance(packages, str) and _clean_str(packages):
            add("Options & packages", "Packages", title_case(packages))

        # Installed factory/port accessories first; fall back to WebDCSAccessories when empty.
        installed = v.get("accessories")
        if isinstance(installed, list) and installed:
            for acc in installed:
                if not isinstance(acc, dict):
                    continue
                name = title_case(_clean_str(acc.get("accessoryNm") or acc.get("accessoryDesc")))
                price = _positive_float(acc.get("accessoryPrice"))
                if name:
                    formatted = f"{name}: {format_currency(price)}" if price is not None else name
                    add("Options & packages", "Accessory", formatted)
        else:
            web_acc = v.get("WebDCSAccessories")
            if isinstance(web_acc, list) and web_acc:
                for acc in web_acc:
                    if not isinstance(acc, dict):
                        continue
                    name = title_case(_clean_str(acc.get("Part")))
                    price = _positive_float(acc.get("PartPrice"))
                    if name:
                        formatted = (
                            f"{name}: {format_currency(price)}" if price is not None else name
                        )
                        add("Options & packages", "Accessory", formatted)

        # 5. Order & production
        add("Order & production", "Model Code", _clean_str(v.get("modelCd")))
        add("Order & production", "Model Group Code", _clean_str(v.get("modelGroupCd")))
        colors = v.get("colors")
        if isinstance(colors, list) and colors and isinstance(colors[0], dict):
            add(
                "Order & production",
                "Exterior Color Code",
                _clean_str(colors[0].get("SAPExteriorColorCode")),
            )
            int_colors = colors[0].get("SAPInteriorColorCode")
            if isinstance(int_colors, list) and int_colors and isinstance(int_colors[0], dict):
                add(
                    "Order & production",
                    "Interior Color Code",
                    _clean_str(int_colors[0].get("SAPInteriorColorCode")),
                )
        add("Order & production", "Color Description", title_case(_clean_str(v.get("colorDesc"))))
        add("Order & production", "Door Code", _clean_str(v.get("doorCd")))
        add("Order & production", "Class", title_case(_clean_str(v.get("classDesc"))))
        add("Order & production", "EPA Class", title_case(_clean_str(v.get("epaClassDesc"))))

        # 6. Logistics
        add("Logistics", "Inventory Status", avail_label)
        if planned_date is not None:
            add("Logistics", "Planned Delivery Date", format_date(planned_date))
        mileage = _int_or_none(v.get("mileage"))
        if mileage is not None and mileage > 0:
            add("Logistics", "Mileage", f"{mileage:,} mi")

        # 7. Specs & warranty (none emitted by Hyundai detail payload today)

        # 8. Dealer
        add("Dealer", "Dealer Name", title_case(_clean_str(d.get("dealerNm"))))
        add("Dealer", "Dealer Code", _clean_str(d.get("dealerCd")) or _clean_str(v.get("dealerCd")))
        addr_line = title_case(_clean_str(d.get("address1")))
        city = title_case(_clean_str(d.get("city")))
        state = _clean_str(d.get("state"))
        zip_cd = _clean_str(d.get("zipCd"))
        city_state_zip = " ".join(
            part
            for part in (f"{city}," if city else None, state.upper() if state else None, zip_cd)
            if part
        )
        full_addr = ", ".join(part for part in (addr_line, city_state_zip) if part)
        if full_addr:
            add("Dealer", "Address", full_addr)
        add("Dealer", "Phone", format_phone_display(_clean_str(d.get("phone"))))
        add("Dealer", "Website", normalize_https_url(d.get("dealerUrl")))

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
