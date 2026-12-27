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

"""Rivian Automotive direct-to-consumer Shop inventory and vehicle-detail adapter.

Queries Rivian's Shop BFF endpoints (``https://rivian.com/configurations/api/v1/shop/search``,
``shop/vehicle``, and ``vehicle-ruleset``). Rivian sells direct-to-consumer without franchised
dealers and identifies ready-to-deliver configurations by a 32-character lowercase hex
``configId`` rather than a 17-character VIN (VINs are assigned after reservation/order matching).
"""

from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any

from evfinder.adapters.base import (
    AdapterCapabilities,
    AdapterQuery,
    DriftObservation,
    ParsedDetail,
    ParsedInventory,
    RawVehicle,
    TermsPolicy,
)
from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.adapters.rivian_options import (
    BATTERY_SHORT_LABELS,
    BUILD_TRIM_LABELS,
    EXTERIOR_PAINTS,
    INTERIOR_THEMES,
    MOTOR_LABELS,
    STATIC_OPTION_LABELS,
    build_compositor_url,
    parse_ruleset_labels,
)
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import normalize_listing_id
from evfinder.normalize.formatters import format_currency, normalize_https_url
from evfinder.schemas.models import (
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
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

RIVIAN_SEARCH_URL = "https://rivian.com/configurations/api/v1/shop/search"
RIVIAN_DETAIL_URL = "https://rivian.com/configurations/api/v1/shop/vehicle"
RIVIAN_RULESET_URL = "https://rivian.com/configurations/api/v1/vehicle-ruleset"
RIVIAN_VDP_BASE_URL = "https://rivian.com/configurations/inventory/new"
RIVIAN_TERMS_URL = "https://rivian.com/legal/terms"
RIVIAN_IMAGE_HOST = "https://media.rivian.com"

MAX_RIVIAN_RESULTS = 30
DEFAULT_RULESET_VERSION = "VEHICLE_SHOP_34.1"
# Two fixed coast hub ZIPs resolve cross-region Rivian Shop configIds without embedding searcher
# ZIPs in shareable detailRefs or splitting VIN detail cache keys.
RIVIAN_DETAIL_HUB_ZIPS: tuple[str, str] = ("10001", "92618")

_RIVIAN_PRICING_DISCLAIMER = (
    "Prices shown are Rivian Shop configuration prices in U.S. dollars and exclude taxes, title, "
    "registration, destination/documentation fees, and any applicable regional transfer fee. "
    "Configuration availability, delivery windows, and incentives are subject to change on "
    "rivian.com."
)

_MODEL_SLUG_BY_SKU: dict[str, str] = {
    "R1S": "r1s",
    "R1T": "r1t",
    "R2": "r2",
}

_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_PAINT_SUFFIX_RE = re.compile(r"\s+paint$", re.IGNORECASE)
_INTERIOR_SUFFIX_RE = re.compile(r"\s+interior$", re.IGNORECASE)

# Option groups rendered in dedicated header/card fields (skip in generic options list).
_SKIPPED_DETAIL_GROUPS: frozenset[str] = frozenset(
    {
        "V_GEN",
        "MODEL_YEAR",
        "RGN",
        "PKG",
        "MOT",
        "DTN",
        "BLD",
        "BAT",
        "EXP",
        "INT",
    }
)


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    return s or None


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
    if "text/html" in ct or _HTML_DOC_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Rivian returned unexpected HTML body instead of JSON.")


def _gql_error_codes(payload: Any) -> set[str]:
    """Extract Apollo ``extensions.code`` values from a Rivian ``GQLError`` JSON envelope."""
    if not isinstance(payload, dict):
        return set()
    codes: set[str] = set()
    err = payload.get("error")
    gql_errors = err.get("graphQLErrors") if isinstance(err, dict) else payload.get("errors")
    if isinstance(gql_errors, list):
        for item in gql_errors:
            if isinstance(item, dict):
                ext = item.get("extensions")
                if isinstance(ext, dict) and isinstance(ext.get("code"), str):
                    codes.add(ext["code"].strip().upper())
    return codes


def _parse_json_object(resp: UpstreamResponse, *, context: str) -> dict[str, Any]:
    _check_not_challenge(resp)
    try:
        data = json.loads(resp.body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpstreamPayloadError(f"Rivian {context} response was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise UpstreamPayloadError(f"Rivian {context} response was not a JSON object.")
    return data


def _extract_option_map(raw_options: Any) -> tuple[dict[str, list[str]], list[str]]:
    """Group ``marketingOptions`` by ``groupId`` and preserve the flat ``optionId`` list."""
    by_group: dict[str, list[str]] = {}
    all_ids: list[str] = []
    if not isinstance(raw_options, list):
        return by_group, all_ids
    for item in raw_options:
        if not isinstance(item, dict):
            continue
        gid = _clean_str(item.get("groupId"))
        oid = _clean_str(item.get("optionId"))
        if not gid or not oid:
            continue
        by_group.setdefault(gid.upper(), []).append(oid)
        all_ids.append(oid)
    return by_group, all_ids


def _format_delivery_timing(timing_raw: Any) -> tuple[AvailabilityStatus, str]:
    """Map Rivian ``deliveryTiming`` to canonical status and human-readable delivery window."""
    timing = _as_dict(timing_raw)
    if not timing:
        return "UNKNOWN", "Check delivery timing"
    is_inv = bool(timing.get("isInventory"))
    status: AvailabilityStatus = "IN_STOCK" if is_inv else "IN_TRANSIT"
    low = _int_or_none(timing.get("lowerBoundary"))
    high = _int_or_none(timing.get("upperBoundary"))
    unit_raw = (_clean_str(timing.get("unit")) or "WEEKS").lower()
    prefix = "Ready in" if is_inv else "Est. delivery"

    if low is not None and high is not None and low > 0 and high > 0:
        if low == high:
            unit = unit_raw[:-1] if (low == 1 and unit_raw.endswith("s")) else unit_raw
            return status, f"{prefix} {low} {unit}"
        return status, f"{prefix} {low}\u2013{high} {unit_raw}"
    if high is not None and high > 0:
        unit = unit_raw[:-1] if (high == 1 and unit_raw.endswith("s")) else unit_raw
        return status, f"{prefix} {high} {unit}"
    if low is not None and low > 0:
        unit = unit_raw[:-1] if (low == 1 and unit_raw.endswith("s")) else unit_raw
        return status, f"{prefix} {low}+ {unit}"
    return status, "Ready for delivery" if is_inv else "In transit"


def _build_vdp_url(config_id: str) -> str | None:
    return normalize_https_url(f"{RIVIAN_VDP_BASE_URL}/{config_id}/build")


def _build_media(sku: str, option_ids: list[str]) -> Media:
    front_1920 = build_compositor_url(sku=sku, option_ids=option_ids, angle="front", width=1920)
    front_960 = build_compositor_url(sku=sku, option_ids=option_ids, angle="front", width=960)
    front_480 = build_compositor_url(sku=sku, option_ids=option_ids, angle="front", width=480)
    side_1920 = build_compositor_url(sku=sku, option_ids=option_ids, angle="side", width=1920)
    side_960 = build_compositor_url(sku=sku, option_ids=option_ids, angle="side", width=960)
    if not front_1920:
        return Media(primary=None, hotlink_only=True)
    variants = [
        MediaVariant(width=w, url=u)
        for w, u in ((480, front_480), (960, front_960), (1920, front_1920))
        if u is not None
    ]
    profile_variants = [
        MediaVariant(width=w, url=u)
        for w, u in ((960, side_960), (1920, side_1920))
        if u is not None
    ]
    return Media(
        primary=MediaPrimary(
            url=front_1920,
            profile_url=side_1920,
            kind="RENDER",
            variants=variants or None,
            profile_variants=profile_variants or None,
        ),
        hotlink_only=True,
    )


def _build_detail_media(sku: str, option_ids: list[str]) -> DetailMedia | None:
    media = _build_media(sku, option_ids)
    if media.primary is None:
        return None
    angles = [
        url
        for angle in ("front", "side", "rear", "driver", "backseats")
        if (url := build_compositor_url(sku=sku, option_ids=option_ids, angle=angle, width=1920))
        is not None
    ]
    return DetailMedia(
        primary=media.primary,
        angles=angles or None,
        hotlink_only=True,
    )


class RivianAdapter:
    """Direct-to-consumer Rivian Shop adapter for R1S and R1T."""

    id = "rivian"
    version = "1"
    refresh_interval_seconds: float = 6 * 3600.0

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=MAX_RIVIAN_RESULTS,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=True,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=False,
        distance_ordered=False,
        supports_vin_only_detail=True,
        unreported_fields=(
            "dealer",
            "distanceMiles",
            "upstreamDaysOnLot",
            "vin",
            "links.windowSticker",
        ),
        allowed_transports=("server",),
        image_hosts=(RIVIAN_IMAGE_HOST,),
        detail_404_snapshot_models=("r1s", "r1t"),
        listing_id_format="hex32",
        radius_independent=True,
        accepted_non_200_statuses=(400,),
    )

    policy = TermsPolicy(
        max_cache_ttl=900,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=1,
        max_retries=1,
        required_disclaimers=(_RIVIAN_PRICING_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=False,
        totals_allowed=True,
        terms_url=RIVIAN_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 27),
        scope_label="Direct delivery to your ZIP",
        notes=(
            "Read-only adapter: at most 1 search request per ZIP (shared across radii), 15-minute "
            "cache, hotlinked media.rivian.com compositor renders, and direct links to "
            "rivian.com/configurations/inventory/new/<configId>/build. Note: Rivian General Terms "
            "clause (j) restricts automated access; keep request budget minimal and respect cache "
            "TTLs."
        ),
    )

    def __init__(self) -> None:
        self._live_labels: dict[str, str] = {}
        self._ruleset_versions: dict[str, str] = {
            "R1S": DEFAULT_RULESET_VERSION,
            "R1T": DEFAULT_RULESET_VERSION,
        }

    @classmethod
    def from_settings(cls, cfg: Settings) -> RivianAdapter:
        del cfg
        return cls()

    def _option_label(self, option_id: str, drift: list[DriftObservation]) -> str | None:
        label = self._live_labels.get(option_id) or STATIC_OPTION_LABELS.get(option_id)
        if label is None:
            drift.append(DriftObservation(kind="UNKNOWN_OPTION_CODE", value=option_id))
        return label

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        sku = q.model.upstream.get("model")
        if not sku:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Rivian upstream model code.")
        return [
            UpstreamRequest(
                method="POST",
                url=RIVIAN_SEARCH_URL,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                json_body={
                    "input": {
                        "models": [sku],
                        "postalCode": q.zip,
                        "shopType": "NEW_VEHICLE_CONFIG",
                        "options": {"transferFeesFilter": "ALL_MATCHES"},
                        "filters": [],
                    }
                },
                idempotent=True,
                max_retries=self.policy.max_retries,
                priority="user",
            )
        ]

    def _check_search_response(self, response: UpstreamResponse) -> dict[str, Any] | None:
        """Validate search status before parsing; return parsed JSON or None for NO_DC."""
        if response.status_code not in (200, 400):
            raise UpstreamStatusError(
                response.status_code, f"Rivian search failed with HTTP {response.status_code}."
            )
        data = _parse_json_object(response, context="search")
        if response.status_code == 400:
            if "NO_DC" in _gql_error_codes(data):
                return None
            raise UpstreamStatusError(400, "Rivian search rejected request with HTTP 400.")
        return data

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del q, max_pages
        self._check_search_response(first)
        return []

    @staticmethod
    def _not_listed(
        config_id: str,
        model_slug: str | None,
        drift: tuple[DriftObservation, ...] = (),
    ) -> ParsedDetail:
        return ParsedDetail(
            vin=None,
            listing_id=config_id,
            model_slug=model_slug,
            vehicle=None,
            items=(),
            links=Links(),
            not_listed=True,
            drift=drift,
        )

    def _parse_vehicle_record(
        self,
        rec: dict[str, Any],
        *,
        expected_sku: str | None,
        fallback_model_slug: str | None,
        drift: list[DriftObservation],
    ) -> tuple[RawVehicle, str, str] | None:
        shop_type = (_clean_str(rec.get("shopType")) or "").upper()
        if shop_type and shop_type != "NEW_VEHICLE_CONFIG":
            return None

        raw_sku = (_clean_str(rec.get("model")) or "").upper()
        if expected_sku and raw_sku and raw_sku != expected_sku.upper():
            return None
        sku = raw_sku or (expected_sku.upper() if expected_sku else "")
        model_slug = _MODEL_SLUG_BY_SKU.get(sku) or fallback_model_slug
        if not sku or not model_slug:
            return None

        config_id = normalize_listing_id(rec.get("configId"), fmt="hex32")
        if not config_id:
            return None

        year = _int_or_none(rec.get("modelYear"))
        if year is None or year < 2020 or year > 2100:
            return None

        by_group, all_ids = _extract_option_map(rec.get("marketingOptions"))

        # Trim: Build tier + Battery pack (e.g. "Dual Max", "Tri Max", "Quad", "Dual Standard").
        bld_code = by_group.get("BLD", [None])[0]
        bat_code = by_group.get("BAT", [None])[0]
        mot_code = by_group.get("MOT", [None])[0]

        base_trim = BUILD_TRIM_LABELS.get(bld_code or "")
        if base_trim is None and bld_code:
            raw_bld = self._option_label(bld_code, drift)
            if raw_bld:
                base_trim = re.sub(rf"^{re.escape(sku)}\s+", "", raw_bld, flags=re.IGNORECASE)
        bat_short = BATTERY_SHORT_LABELS.get(bat_code or "")
        if base_trim and bat_short and bat_short.lower() not in base_trim.lower():
            trim: str | None = f"{base_trim} {bat_short}"
        else:
            trim = base_trim or bat_short

        # Drivetrain: all current R1S / R1T builds are AWD (Dual/Tri/Quad).
        drivetrain: Drivetrain = "AWD"
        drivetrain_label = MOTOR_LABELS.get(mot_code or "") or "AWD"
        if mot_code and mot_code not in MOTOR_LABELS:
            resolved_mot = self._option_label(mot_code, drift)
            if resolved_mot:
                drivetrain_label = resolved_mot

        # Exterior color + verified swatch hex + generic color family.
        exp_code = by_group.get("EXP", [None])[0]
        ext_color: str | None = None
        ext_generic: str | None = None
        ext_hex: str | None = None
        if exp_code:
            paint = EXTERIOR_PAINTS.get(exp_code)
            if paint is not None:
                ext_color = paint.name
                ext_generic = paint.generic_color
                ext_hex = paint.swatch_hex
            else:
                raw_label = self._option_label(exp_code, drift)
                if raw_label:
                    ext_color = _PAINT_SUFFIX_RE.sub("", raw_label).strip()

        # Interior color + verified swatch hex.
        int_code = by_group.get("INT", [None])[0]
        int_color: str | None = None
        int_hex: str | None = None
        if int_code:
            theme = INTERIOR_THEMES.get(int_code)
            if theme is not None:
                int_color = theme.name
                int_hex = theme.swatch_hex
            else:
                raw_label = self._option_label(int_code, drift)
                if raw_label:
                    int_color = _INTERIOR_SUFFIX_RE.sub("", raw_label).strip()

        # Pricing:
        # - shop/search has `listingPrice` (before discount), `finalPrice` (after discount),
        #   and `vehicleDiscountAmount`.
        # - shop/vehicle has `listingPriceWithoutDiscounts`, `listingPrice`, `vehicleDiscountAmount`.
        listing_price = _positive_float(rec.get("listingPrice"))
        without_disc = _positive_float(rec.get("listingPriceWithoutDiscounts"))
        final_price = _positive_float(rec.get("finalPrice"))
        discount = _positive_float(rec.get("vehicleDiscountAmount"))

        msrp = without_disc or listing_price
        advertised: float | None = None
        if msrp is not None:
            if final_price is not None and final_price < msrp:
                advertised = final_price
            elif discount is not None and msrp - discount > 0:
                advertised = round(msrp - discount, 2)

        avail_status, avail_label = _format_delivery_timing(rec.get("deliveryTiming"))
        media = _build_media(sku, all_ids)
        vdp_url = _build_vdp_url(config_id)
        detail_ref = encode_detail_ref(model_slug=model_slug, model_year=year)

        vehicle = RawVehicle(
            vin=None,
            listing_id=config_id,
            model_year=year,
            model_variant=None,
            trim=trim,
            exterior_color=ext_color,
            exterior_generic_color=ext_generic,
            exterior_swatch_hex=ext_hex,
            interior_color=int_color,
            interior_swatch_hex=int_hex,
            drivetrain=drivetrain,
            drivetrain_label=drivetrain_label,
            msrp=msrp,
            advertised_price=advertised,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=None,
            seller_type="MANUFACTURER_DIRECT",
            dealer=None,
            distance_miles=None,
            upstream_days_on_lot=None,
            media=media,
            links=Links(online_sales=vdp_url),
            detail_ref=detail_ref,
        )
        return vehicle, sku, model_slug

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)

        data = self._check_search_response(responses[0])
        if data is None:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)

        shop_search = data.get("shopSearch")
        if not isinstance(shop_search, dict):
            raise UpstreamPayloadError("Rivian search response missing 'shopSearch' object.")
        raw_results = shop_search.get("results")
        if not isinstance(raw_results, list):
            raise UpstreamPayloadError("Rivian search response missing 'shopSearch.results' list.")

        expected_sku = q.model.upstream.get("model")
        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        seen_ids: set[str] = set()

        for item in raw_results:
            if not isinstance(item, dict):
                continue
            parsed = self._parse_vehicle_record(
                item,
                expected_sku=expected_sku,
                fallback_model_slug=q.model.slug,
                drift=drift,
            )
            if parsed is None:
                continue
            veh, _, _ = parsed
            cid = veh.listing_id or ""
            if not cid or cid in seen_ids:
                continue
            seen_ids.add(cid)
            vehicles.append(veh)

        window_capped = len(raw_results) >= MAX_RIVIAN_RESULTS
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=None if window_capped else len(vehicles),
            total_pages=1,
            window_capped=window_capped,
            drift=tuple(drift),
        )

    def _detail_request_for_zip(self, config_id: str, postal_code: str) -> UpstreamRequest:
        return UpstreamRequest(
            method="POST",
            url=RIVIAN_DETAIL_URL,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            json_body={
                "configId": config_id,
                "postalCode": postal_code,
                "shopType": "NEW_VEHICLE_CONFIG",
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
            priority="user",
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        norm_id = normalize_listing_id(vin, fmt="hex32")
        if not norm_id:
            return None
        return self._detail_request_for_zip(norm_id, RIVIAN_DETAIL_HUB_ZIPS[0])

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        norm_id = normalize_listing_id(vin, fmt="hex32") or vin.strip().lower()
        fallback_slug = (
            model.slug if model is not None else (ref.get("model_slug") if ref else None)
        )

        if response.status_code == 404:
            return self._not_listed(norm_id, fallback_slug)
        if response.status_code not in (200, 400):
            raise UpstreamStatusError(
                response.status_code, f"Rivian detail failed with HTTP {response.status_code}."
            )

        data = _parse_json_object(response, context="detail")
        if response.status_code == 400:
            codes = _gql_error_codes(data)
            if "VEHICLE_NOT_FOUND" in codes or "NO_DC" in codes:
                return self._not_listed(norm_id, fallback_slug)
            raise UpstreamStatusError(400, "Rivian detail rejected request with HTTP 400.")

        sv = data.get("shopVehicle")
        if sv is None:
            return self._not_listed(norm_id, fallback_slug)
        if not isinstance(sv, dict):
            raise UpstreamPayloadError("Rivian detail response missing 'shopVehicle' object.")

        drift: list[DriftObservation] = []
        parsed_veh = self._parse_vehicle_record(
            sv,
            expected_sku=None,
            fallback_model_slug=fallback_slug,
            drift=drift,
        )
        if parsed_veh is None:
            return self._not_listed(norm_id, fallback_slug, tuple(drift))
        vehicle, sku, resolved_slug = parsed_veh
        if vehicle.listing_id != norm_id:
            return self._not_listed(norm_id, fallback_slug, tuple(drift))
        by_group, all_ids = _extract_option_map(sv.get("marketingOptions"))

        # Assemble structured Window Sticker detail items (omitting ZIP-relative transfer fees
        # because detail responses are cached ZIP-independently across users).
        items: list[DetailItem] = []

        # Pricing section
        base_price = _positive_float(sv.get("basePrice"))
        if base_price is not None and (fmt_base := format_currency(base_price)):
            items.append(DetailItem(section="Pricing", label="Base price", value=fmt_base))
        if vehicle.msrp is not None and (fmt_msrp := format_currency(vehicle.msrp)):
            items.append(DetailItem(section="Pricing", label="Total price", value=fmt_msrp))
        disc_amt = _positive_float(sv.get("vehicleDiscountAmount"))
        if disc_amt is not None and (fmt_disc := format_currency(disc_amt)):
            disc_title = _clean_str(sv.get("vehicleDiscountTitle")) or "Price reduction"
            items.append(
                DetailItem(
                    section="Pricing",
                    label=disc_title,
                    value=f"-{fmt_disc}",
                )
            )
        if vehicle.advertised_price is not None and (
            fmt_adv := format_currency(vehicle.advertised_price)
        ):
            items.append(DetailItem(section="Pricing", label="Direct price", value=fmt_adv))

        # Drivetrain & range section
        if vehicle.trim:
            items.append(
                DetailItem(section="Drivetrain & range", label="Build", value=vehicle.trim)
            )
        dtn_code = by_group.get("DTN", [None])[0]
        if dtn_code:
            dtn_label = self._option_label(dtn_code, drift)
            if dtn_label:
                items.append(
                    DetailItem(section="Drivetrain & range", label="Powertrain", value=dtn_label)
                )
        bat_code = by_group.get("BAT", [None])[0]
        if bat_code:
            bat_label = self._option_label(bat_code, drift)
            if bat_label:
                items.append(
                    DetailItem(section="Drivetrain & range", label="Battery", value=bat_label)
                )
        epa_range = _int_or_none(sv.get("range"))
        if epa_range is not None and epa_range > 0:
            items.append(
                DetailItem(
                    section="Drivetrain & range", label="EPA-est. range", value=f"{epa_range} mi"
                )
            )

        # Options & packages section (priced options from optionsPricing + marketingOptions)
        opt_price_map: dict[str, float] = {}
        raw_pricing = sv.get("optionsPricing")
        if isinstance(raw_pricing, list):
            for entry in raw_pricing:
                if not isinstance(entry, dict):
                    continue
                oid = _clean_str(entry.get("optionId"))
                price_obj = _as_dict(entry.get("price"))
                amt = _positive_float(price_obj.get("amount"))
                if oid and amt is not None:
                    opt_price_map[oid] = amt

        seen_opt_labels: set[str] = set()
        for gid, oids in by_group.items():
            if gid in _SKIPPED_DETAIL_GROUPS:
                continue
            for oid in oids:
                label = self._option_label(oid, drift)
                if not label or label in seen_opt_labels:
                    continue
                seen_opt_labels.add(label)
                price = opt_price_map.get(oid)
                val = (format_currency(price) or "Included") if price is not None else "Included"
                items.append(DetailItem(section="Options & packages", label=label, value=val))

        # Order & production section (omit hub-state-relative lease eligibility)
        gen_code = by_group.get("V_GEN", [None])[0]
        if gen_code:
            gen_label = self._option_label(gen_code, drift)
            if gen_label:
                items.append(
                    DetailItem(section="Order & production", label="Generation", value=gen_label)
                )
        upgrades = _as_dict(sv.get("upgradeEligibility"))
        if isinstance(upgrades.get("autonomy"), bool):
            items.append(
                DetailItem(
                    section="Order & production",
                    label="Autonomy upgrade eligible",
                    value="Yes" if upgrades["autonomy"] else "No",
                )
            )

        detail_media = _build_detail_media(sku, all_ids)
        return ParsedDetail(
            vin=None,
            listing_id=vehicle.listing_id,
            model_slug=resolved_slug,
            vehicle=vehicle,
            items=tuple(items),
            links=vehicle.links,
            media=detail_media,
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
        del clock
        norm_id = normalize_listing_id(vin, fmt="hex32")
        if not norm_id:
            return None

        req = self._detail_request_for_zip(norm_id, RIVIAN_DETAIL_HUB_ZIPS[0])
        resp = await transport.send(req, read_timeout=read_timeout)
        parsed = self.parse_detail(norm_id, resp, ref=ref, model=model)
        if parsed.not_listed and resp.status_code in (400, 404):
            fallback_req = self._detail_request_for_zip(norm_id, RIVIAN_DETAIL_HUB_ZIPS[1])
            fallback_resp = await transport.send(fallback_req, read_timeout=read_timeout)
            parsed = self.parse_detail(norm_id, fallback_resp, ref=ref, model=model)
        return parsed

    async def refresh_background(
        self, *, transport: UpstreamTransport, read_timeout: float | None = None
    ) -> None:
        """Warm live Rivian ruleset option labels outside user requests."""
        first_err: Exception | None = None
        for sku, version in tuple(self._ruleset_versions.items()):
            req = UpstreamRequest(
                method="POST",
                url=RIVIAN_RULESET_URL,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                json_body={"country": "US", "sku": sku, "version": version},
                idempotent=True,
                max_retries=0,
                priority="probe",
            )
            try:
                resp = await transport.send(req, read_timeout=read_timeout)
                if resp.status_code != 200:
                    raise UpstreamStatusError(
                        resp.status_code,
                        f"Rivian ruleset refresh for {sku} failed with HTTP {resp.status_code}.",
                    )
                payload = _parse_json_object(resp, context=f"ruleset:{sku}")
            except Exception as exc:  # noqa: BLE001 - deferred re-raise after remaining SKUs
                if first_err is None:
                    first_err = exc
                continue
            labels = parse_ruleset_labels(payload)
            if labels:
                self._live_labels.update(labels)
        if first_err is not None:
            raise first_err
