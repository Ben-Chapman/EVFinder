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

"""Genesis inventory and VIN-detail adapter (MFR-GEN, UPS-001, UPS-008, UPS-010)."""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any
from urllib.parse import urlencode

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
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock, SystemClock
from evfinder.core.validation import is_valid_zip, normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    format_phone_display,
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

GENESIS_WEB_ORIGIN = "https://www.genesis.com"
GENESIS_SEARCH_URL = f"{GENESIS_WEB_ORIGIN}/bin/api/v2/inventory/search"
GENESIS_DETAIL_URL = f"{GENESIS_WEB_ORIGIN}/bin/api/v1/vehicledetails.json"
GENESIS_WINDOW_STICKER_URL = f"{GENESIS_WEB_ORIGIN}/us/en/services/windowsticker"

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "AWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "A": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "R": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "4WD": ("4WD", "Four Wheel Drive"),
    "FOUR WHEEL DRIVE": ("4WD", "Four Wheel Drive"),
}

_PLACEHOLDER_TOKENS = frozenset(
    {"null", "none", "undefined", "n/a", "na", "tbd", "—", "-", "--", "$nan"}
)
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
_CURRENCY_CLEAN_RE = re.compile(r"[^0-9.-]")


def _positive_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        cleaned = _CURRENCY_CLEAN_RE.sub("", val.strip())
        if not cleaned:
            return None
        val = cleaned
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


def _normalize_genesis_url(raw: Any) -> str | None:
    s = _clean_str(raw)
    if not s:
        return None
    if s.startswith("/") and not s.startswith("//"):
        return normalize_https_url(f"{GENESIS_WEB_ORIGIN}{s}")
    if "://" not in s and not s.startswith("//") and "." in s and " " not in s:
        return normalize_https_url(f"https://{s}")
    return normalize_https_url(s)


def _check_html_or_challenge(resp: UpstreamResponse) -> None:
    snippet = resp.text[:4096].lstrip().lower()
    if any(m in snippet for m in _CHALLENGE_MARKERS):
        raise UpstreamPayloadError("Genesis upstream blocked request with anti-bot challenge HTML.")
    if snippet.startswith(("<!doctype html", "<html")):
        raise UpstreamPayloadError(
            "Genesis upstream returned unexpected HTML page instead of JSON."
        )


def _derive_genesis_availability(
    planned_date: date | None, *, today: date
) -> tuple[AvailabilityStatus, str]:
    """MFR-GEN: future planned date -> In Transit; past, today, or empty -> In Stock."""
    if planned_date is not None and planned_date > today:
        return "IN_TRANSIT", "In Transit"
    return "IN_STOCK", "In Stock"


def _parse_genesis_drivetrain(
    item: dict[str, Any], drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    raw_short = _clean_str(item.get("Drivetrain") or item.get("drivetrain"))
    raw_long = _clean_str(item.get("DrivetrainDesc") or item.get("drivetrainDesc"))
    for cand in (raw_short, raw_long):
        if cand and cand.upper() in _DRIVETRAIN_MAP:
            code, default_label = _DRIVETRAIN_MAP[cand.upper()]
            label = title_case(raw_long) if raw_long and len(raw_long) > 2 else default_label
            return code, label or default_label
    fallback = raw_short or raw_long
    if fallback:
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=fallback))
        return "UNKNOWN", title_case(fallback) or "Unknown"
    return "UNKNOWN", "Unknown"


def _build_window_sticker_url(*, vin: str, vehicle_model: str, today: date) -> str:
    query = urlencode(
        {
            "refreshToken": today.isoformat(),
            "vehicleType": "new",
            "VIN": vin,
            "vehicleModel": vehicle_model,
        }
    )
    return f"{GENESIS_WINDOW_STICKER_URL}?{query}"


def _format_trim(raw_val: Any) -> str | None:
    cleaned = _clean_str(raw_val)
    if not cleaned:
        return None
    if cleaned.isupper():
        return title_case(cleaned)
    return cleaned


class GenesisAdapter:
    """Pure Genesis v2 search and v1 vehicledetails adapter implementing UPS-001."""

    id = "genesis"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=True,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=False,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=False,
        distance_ordered=True,
        supports_vin_only_detail=False,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=(GENESIS_WEB_ORIGIN,),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=True,
        panel_allowed=True,
        max_requests_per_search=10,
        max_retries=1,
        required_disclaimers=(),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url="https://www.genesis.com/us/en/terms-of-use",
        terms_reviewed_at=date(2026, 12, 8),
    )

    def __init__(self, *, clock: Clock | None = None, max_dealers: int = 100) -> None:
        if max_dealers < 1:
            raise ValueError("Genesis max_dealers must be >= 1.")
        self._clock: Clock = clock or SystemClock()
        self._max_dealers = max_dealers

    def _upstream_codes(self, model: CatalogModel) -> list[str]:
        primary = model.upstream.get("code")
        if not primary:
            raise ValueError(f"Catalog model {model.slug!r} has no Genesis upstream code.")
        codes = [primary]
        extra = model.upstream.get("extraCodes", "")
        for part in extra.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in codes:
                codes.append(cleaned)
        return codes

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        capped_radius = str(min(q.radius_mi, self.capabilities.max_radius))
        max_dealers = str(self._max_dealers)
        return [
            UpstreamRequest(
                method="GET",
                url=GENESIS_SEARCH_URL,
                params={
                    "model": code,
                    "zip": q.zip,
                    "radius": capped_radius,
                    "maxdealers": max_dealers,
                },
                headers={"Accept": "application/json"},
                idempotent=True,
                max_retries=self.policy.max_retries,
            )
            for code in self._upstream_codes(q.model)
        ]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del q, max_pages
        if first.status_code != 200:
            _check_html_or_challenge(first)
            raise UpstreamStatusError(first.status_code)
        _check_html_or_challenge(first)
        payload = first.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Genesis search response must be a JSON object.")
        if payload and "result" not in payload and "status" not in payload:
            raise UpstreamPayloadError("Genesis search response missing 'result' object.")
        return []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        today = self._clock.now().date()
        drift: list[DriftObservation] = []
        seen_vins: set[str] = set()
        vehicles: list[RawVehicle] = []

        for idx, resp in enumerate(responses):
            if resp.status_code != 200:
                if idx == 0:
                    _check_html_or_challenge(resp)
                    raise UpstreamStatusError(resp.status_code)
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            # Anti-bot challenge / HTML pages MUST raise on every page, never degrade to drift.
            _check_html_or_challenge(resp)
            try:
                payload = resp.json()
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            if not isinstance(payload, dict):
                if idx == 0:
                    raise UpstreamPayloadError("Genesis search response must be a JSON object.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            if not payload:
                continue

            result_obj = payload.get("result")
            if not isinstance(result_obj, dict):
                if idx == 0:
                    raise UpstreamPayloadError("Genesis search response missing 'result' object.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            items = result_obj.get("vehicles")
            if items is None:
                continue
            if not isinstance(items, list):
                if idx == 0:
                    raise UpstreamPayloadError("Genesis 'result.vehicles' must be a list.")
                drift.append(DriftObservation(kind="MALFORMED_PAGE", value=str(idx + 1)))
                continue

            for item in items:
                if not isinstance(item, dict):
                    continue
                parsed_v = self._parse_item(item, q, today=today, drift=drift)
                if parsed_v is not None and parsed_v.vin not in seen_vins:
                    seen_vins.add(parsed_v.vin)
                    vehicles.append(parsed_v)

        vehicles.sort(
            key=lambda v: (
                v.distance_miles is None,
                v.distance_miles if v.distance_miles is not None else 0.0,
            )
        )
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=len(vehicles),
            total_pages=len(responses),
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_item(
        self,
        item: dict[str, Any],
        q: AdapterQuery,
        *,
        today: date,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        raw_vin = item.get("VIN") if isinstance(item.get("VIN"), str) else item.get("vin")
        vin = normalize_vin(raw_vin if isinstance(raw_vin, str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(raw_vin)))
            return None

        year = _int_or_none(item.get("ModelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        raw_dist = _float_or_none(item.get("Distance"))
        distance = round(raw_dist, 2) if raw_dist is not None else None
        # MFR-GEN / UPS-008: Genesis returns nationwide fallbacks when 0 dealers match radius.
        if distance is not None and distance > q.radius_mi:
            return None

        planned_date = parse_iso_date(_clean_str(item.get("PlannedDeliveryDate")))
        avail_status, avail_label = _derive_genesis_availability(planned_date, today=today)
        dt_code, dt_label = _parse_genesis_drivetrain(item, drift)

        raw_model_name = _clean_str(item.get("Model"))
        is_magma = bool(raw_model_name and "magma" in raw_model_name.lower())
        model_variant = "GV60 Magma" if is_magma else None
        ws_model = "gv60-magma" if is_magma else q.model.slug

        dealer_code = _clean_str(item.get("DealerCd"))
        dealer_name = _clean_str(item.get("DlrName"))
        dealer_zip = _clean_zip5(item.get("DlrZipCode"))
        raw_dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            addr_parts = [
                p for p in (_clean_str(item.get("Address1")), _clean_str(item.get("Address2"))) if p
            ]
            raw_dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Genesis Retailer",
                address=", ".join(addr_parts) if addr_parts else None,
                city=_clean_str(item.get("City")),
                state=_clean_str(item.get("State")),
                zip=dealer_zip,
                phone=_clean_str(item.get("Phone")),
                website_url=_normalize_genesis_url(item.get("DealerUrl")),
                lat=_float_or_none(item.get("Latitude")),
                lon=_float_or_none(item.get("Longitude")),
            )

        vdp_url = _normalize_genesis_url(item.get("DealerVDPUrl"))
        ws_url = _build_window_sticker_url(vin=vin, vehicle_model=ws_model, today=today)
        msrp = _positive_float(item.get("SortablePrice")) or _positive_float(
            item.get("FormattedPrice")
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
            model_variant=model_variant,
            trim=_format_trim(item.get("TrimDesc")),
            exterior_color=_clean_str(item.get("ExtColorDesc")),
            exterior_generic_color=_clean_str(item.get("ExtColor")),
            exterior_swatch_hex=None,
            interior_color=_clean_str(item.get("IntColor")),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=planned_date,
            seller_type="DEALER",
            dealer=raw_dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=Media(hotlink_only=True),
            links=Links(dealer_vehicle_page=vdp_url, window_sticker=ws_url),
            detail_ref=detail_ref,
            attribution=None,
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
            url=GENESIS_DETAIL_URL,
            params={"zip": dealer_zip, "vin": vin},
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
        clock: Clock | None = None,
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
            raise UpstreamPayloadError("Genesis detail response must be a JSON object.")

        status_text = str(payload.get("status", ""))
        if "SUCCESS" not in status_text.upper():
            raise UpstreamPayloadError("Genesis detail response did not report SUCCESS.")

        data = payload.get("data")
        if not isinstance(data, list) or not data:
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        first_entry = data[0] if isinstance(data[0], dict) else {}
        vehicle_list = first_entry.get("Vehicle") or first_entry.get("vehicle")
        if (
            not isinstance(vehicle_list, list)
            or not vehicle_list
            or not isinstance(vehicle_list[0], dict)
        ):
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        v = vehicle_list[0]
        returned_vin = normalize_vin(_clean_str(v.get("VIN") or v.get("vin")))
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        dealer_list = first_entry.get("dealer") or first_entry.get("Dealer")
        d = (
            dealer_list[0]
            if isinstance(dealer_list, list) and dealer_list and isinstance(dealer_list[0], dict)
            else {}
        )

        today = (clock or self._clock).now().date()
        drift: list[DriftObservation] = []
        planned_date = parse_iso_date(
            _clean_str(v.get("PlannedDeliveryDate") or v.get("deliveryDate"))
        )
        avail_status, avail_label = _derive_genesis_availability(planned_date, today=today)
        dt_code, dt_label = _parse_genesis_drivetrain(v, drift)

        raw_model_name = _clean_str(v.get("Model"))
        is_magma = bool(raw_model_name and "magma" in raw_model_name.lower())
        model_variant = "GV60 Magma" if is_magma else None
        ws_model = "gv60-magma" if is_magma else (model_slug or "gv60")

        vdp_url = _normalize_genesis_url(v.get("DealerVDPUrl"))
        ws_url = _build_window_sticker_url(vin=vin, vehicle_model=ws_model, today=today)
        links = Links(dealer_vehicle_page=vdp_url, window_sticker=ws_url)

        main_img_obj = v.get("MainImage")
        main_url = (
            _normalize_genesis_url(main_img_obj.get("URL"))
            if isinstance(main_img_obj, dict)
            else None
        )
        angle_urls: list[str] = []
        all_imgs = v.get("AllImage")
        if isinstance(all_imgs, list):
            for entry in all_imgs:
                if isinstance(entry, dict):
                    u = _normalize_genesis_url(entry.get("URL"))
                    if u and u not in angle_urls:
                        angle_urls.append(u)

        media = (
            Media(primary=MediaPrimary(url=main_url, kind="RENDER"), hotlink_only=True)
            if main_url
            else Media(hotlink_only=True)
        )
        detail_media = (
            DetailMedia(
                primary=MediaPrimary(url=main_url, kind="RENDER") if main_url else None,
                angles=angle_urls or None,
                hotlink_only=True,
            )
            if (main_url or angle_urls)
            else None
        )

        dealer_code = _clean_str(d.get("DealerCd")) or _clean_str(v.get("DealerCd"))
        dealer_name = _clean_str(d.get("DlrName")) or _clean_str(v.get("DlrName"))
        dealer_zip = _clean_zip5(d.get("DlrZipCode")) or (
            _clean_zip5(ref.get("dealer_zip")) if ref else None
        )
        raw_dealer: RawDealer | None = None
        if dealer_name or dealer_code:
            addr_parts = [
                p for p in (_clean_str(d.get("Address1")), _clean_str(d.get("Address2"))) if p
            ]
            raw_dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Genesis Retailer",
                address=", ".join(addr_parts) if addr_parts else None,
                city=_clean_str(d.get("City")),
                state=_clean_str(d.get("State")),
                zip=dealer_zip,
                phone=_clean_str(d.get("Phone")),
                website_url=_normalize_genesis_url(d.get("DealerUrl")),
                lat=_float_or_none(d.get("Latitude")),
                lon=_float_or_none(d.get("Longitude")),
            )

        model_year = (
            _int_or_none(v.get("ModelYear")) or (ref.get("model_year") if ref else None) or 0
        )
        msrp = _positive_float(v.get("msrp")) or _positive_float(v.get("FormattedPrice"))

        raw_vehicle = RawVehicle(
            vin=vin,
            model_year=model_year,
            model_variant=model_variant,
            trim=_format_trim(v.get("TrimDesc") or v.get("trimDesc")),
            exterior_color=_clean_str(v.get("ExtColorDesc")),
            exterior_generic_color=_clean_str(v.get("ColorDesc")),
            exterior_swatch_hex=None,
            interior_color=_clean_str(v.get("IntColor")),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=_positive_float(v.get("DealerPrice")),
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=planned_date,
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
            avail_label=avail_label,
            planned_date=planned_date,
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
        avail_label: str,
        planned_date: date | None,
        dt_label: str,
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order; dealer address omits null parts (MFR-GEN)."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if value is None:
                return
            cleaned = value.strip()
            if not cleaned or cleaned.lower() in _PLACEHOLDER_TOKENS:
                return
            items.append(DetailItem(section=section, label=label, value=cleaned))

        # 1. Pricing
        msrp_amt = _positive_float(v.get("msrp"))
        if msrp_amt is not None:
            add("Pricing", "MSRP", format_currency(msrp_amt))
        total_price_amt = _positive_float(v.get("FormattedPrice"))
        if total_price_amt is not None and total_price_amt != msrp_amt:
            add("Pricing", "Total Price", format_currency(total_price_amt))
        freight_amt = _positive_float(v.get("Freight"))
        if freight_amt is not None:
            add("Pricing", "Freight", format_currency(freight_amt))
        for key, label in (
            ("totalPackagePrice", "Package Price"),
            ("TotalAccessoryPrice", "Accessory Price"),
            ("totalExtColorPrice", "Exterior Color Price"),
            ("totalIntColorPrice", "Interior Color Price"),
            ("MAPPrice", "Market Adjustment Price"),
            ("DealerPrice", "Dealer Price"),
        ):
            amt = _positive_float(v.get(key))
            if amt is not None:
                add("Pricing", label, format_currency(amt))

        # 2. Performance
        hp = _int_or_none(v.get("HorsePower"))
        if hp is not None and hp > 0:
            add("Performance", "Horsepower", f"{hp} hp")
        add("Performance", "EV Motor(s)", _clean_str(v.get("EVMotor")))
        add("Performance", "Engine Description", _clean_str(v.get("EngineDesc")))
        add("Performance", "Transmission", title_case(_clean_str(v.get("Trans"))))

        # 3. Drivetrain & range
        if dt_label != "Unknown":
            add("Drivetrain & range", "Drivetrain", dt_label)
        add("Drivetrain & range", "EV Range", _clean_str(v.get("EVRange")))
        epa_avg = _int_or_none(v.get("EPAEstAvgMPGRating"))
        if epa_avg is not None and epa_avg > 0:
            add("Drivetrain & range", "EPA Est. Combined", f"{epa_avg} MPGe")
        city_mpg = _int_or_none(v.get("CityMPGRating"))
        if city_mpg is not None and city_mpg > 0:
            add("Drivetrain & range", "City Efficiency", f"{city_mpg} MPGe")
        hwy_mpg = _int_or_none(v.get("HighwayMPGRating"))
        if hwy_mpg is not None and hwy_mpg > 0:
            add("Drivetrain & range", "Highway Efficiency", f"{hwy_mpg} MPGe")

        # 4. Options & packages
        packages = v.get("Packages")
        added_pkg = False
        if isinstance(packages, list):
            for pkg in packages:
                if not isinstance(pkg, dict):
                    continue
                nm = _clean_str(pkg.get("PackageNm") or pkg.get("packageDesc"))
                if not nm or nm.upper() in {"NO PACKAGE", "STANDARD"}:
                    continue
                price = _positive_float(pkg.get("PackagePrice") or pkg.get("packagePrice"))
                val = f"{title_case(nm)}: {format_currency(price)}" if price else title_case(nm)
                add("Options & packages", "Package", val)
                added_pkg = True
        if not added_pkg:
            pkg_str = _clean_str(v.get("Package") or v.get("PackageDesc"))
            if pkg_str and pkg_str.upper() not in {"NO PACKAGE", "STANDARD"}:
                add("Options & packages", "Package", title_case(pkg_str))

        accessories = v.get("Accessories")
        if isinstance(accessories, list):
            for acc in accessories:
                if not isinstance(acc, dict):
                    continue
                acc_nm = title_case(_clean_str(acc.get("AccessoryNm")))
                acc_price = _positive_float(acc.get("AccessoryPrice"))
                if acc_nm:
                    val = f"{acc_nm}: {format_currency(acc_price)}" if acc_price else acc_nm
                    add("Options & packages", "Accessory", val)

        # 5. Order & production
        add("Order & production", "Model Title", title_case(_clean_str(v.get("ModelTitle"))))
        add("Order & production", "Model Code", _clean_str(v.get("SAPModelCd")))
        add("Order & production", "Model Group Code", _clean_str(v.get("ModelGroupCd")))
        ext_cd = _clean_str(v.get("ExtColorCd"))
        if ext_cd:
            add("Order & production", "Exterior Color Code", ext_cd.upper())
        int_cd = _clean_str(v.get("IntColorCd"))
        if int_cd:
            add("Order & production", "Interior Color Code", int_cd.upper())
        add("Order & production", "Presale Vehicle Flag", _clean_str(v.get("PresaleVehicleFlag")))

        # 6. Logistics
        add("Logistics", "Inventory Status", avail_label)
        if planned_date is not None:
            add("Logistics", "Planned Delivery Date", format_date(planned_date))
        mileage = _int_or_none(v.get("Mileage"))
        if mileage is not None and mileage > 0:
            add("Logistics", "Mileage", f"{mileage:,} mi")

        # 7. Specs & warranty
        add("Specs & warranty", "Seating", _clean_str(v.get("Seating")))

        # 8. Dealer (MFR-GEN: omit null/empty address parts cleanly, never rendering "Null")
        dealer_nm = _clean_str(d.get("DlrName")) or _clean_str(v.get("DlrName"))
        add("Dealer", "Dealer Name", title_case(dealer_nm))
        add("Dealer", "Dealer Code", _clean_str(d.get("DealerCd")) or _clean_str(v.get("DealerCd")))
        street_parts = [
            title_case(p)
            for p in (_clean_str(d.get("Address1")), _clean_str(d.get("Address2")))
            if p
        ]
        street_line = ", ".join(p for p in street_parts if p)
        city = title_case(_clean_str(d.get("City")))
        state = _clean_str(d.get("State"))
        zip_cd = _clean_zip5(d.get("DlrZipCode"))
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
        add("Dealer", "Phone", format_phone_display(_clean_str(d.get("Phone"))))
        add("Dealer", "Website", _normalize_genesis_url(d.get("DealerUrl")))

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
        req = self.build_detail_request(vin, ref, model=model)
        if req is None:
            return None
        resp = await transport.send(req, read_timeout=read_timeout)
        return self.parse_detail(vin, resp, ref=ref, model=model, clock=clock)
