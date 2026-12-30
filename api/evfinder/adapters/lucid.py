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

"""Lucid Motors direct-to-consumer inventory and vehicle-detail adapter.

Queries Lucid's Buy Now store endpoints (``buynow.lucidmotors.com/api/v4/en_us/store/inventory``)
for Air and Gravity inventory and ``vehicle/checkoutDetail`` for full vehicle configuration and
pricing details. Customer-facing Studios, Delivery Centers, and Service Centers are emitted with
typed ``DealerKind`` values and resolved via ``data/geo/dealers/lucid.json``; non-public Storage
Yards, Satellite yards, and Hub-only PDI facilities fail closed to ``kind="HUB"`` with internal
yard names and street addresses stripped.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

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
from evfinder.adapters.lucid_options import (
    LUCID_IMAGE_HOST,
    build_renderchain_url,
    resolve_drivetrain,
    resolve_exterior_paint,
    resolve_interior_theme,
)
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock, SystemClock
from evfinder.core.validation import is_valid_zip, normalize_vin
from evfinder.normalize.formatters import format_currency, normalize_https_url
from evfinder.schemas.models import (
    AvailabilityStatus,
    DealerKind,
    DetailItem,
    DetailMedia,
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

LUCID_AIR_SEARCH_URL = "https://buynow.lucidmotors.com/api/v4/en_us/store/inventory/vehicles"
LUCID_GRAVITY_SEARCH_URL = (
    "https://buynow.lucidmotors.com/api/v4/en_us/store/inventory/vehicles/gravity"
)
LUCID_DETAIL_URL = (
    "https://buynow.lucidmotors.com/api/v4/en_us/store/inventory/vehicle/checkoutDetail"
)
LUCID_VDP_BASE_URL = "https://lucidmotors.com/inventory-vehicle"
LUCID_LOCATIONS_URL = "https://lucidmotors.com/locations"
LUCID_TERMS_URL = "https://lucidmotors.com/legal#terms-of-use"

MAX_LUCID_RESULTS = 200
_METERS_PER_MILE = 1609.344

_LUCID_PRICING_DISCLAIMER = (
    "Prices shown are Lucid Motors configuration MSRP in U.S. dollars (including destination fee) "
    "and exclude taxes, title, registration, and documentation fees. Promotional credits and "
    "after-discount pricing are subject to eligibility requirements, regional availability, and "
    "delivery deadlines on lucidmotors.com."
)

_MODEL_SLUG_BY_CODE: dict[str, str] = {
    "AIR": "air",
    "GRAVITY": "gravity",
}

_PUBLIC_LOCATION_TOKENS: frozenset[str] = frozenset(
    {
        "Studio",
        "Delivery Center",
        "Service",
        "Used Delivery Center",
        "Demo Delivery Center",
    }
)
_KNOWN_LOCATION_TOKENS: frozenset[str] = _PUBLIC_LOCATION_TOKENS | frozenset(
    {"Hub", "Storage Yards", "Satellite"}
)
_NON_PUBLIC_NAME_MARKERS: tuple[str, ...] = ("storage", "pdi", "vroom&board")

_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_WEEKS_AVAIL_RE = re.compile(r"^AVAILABLE\s+IN\s+(\d+)\s+WEEKS?$", re.IGNORECASE)
_UUID_RE = re.compile(r"^[0-9a-f]{24}$", re.IGNORECASE)
# Bounded to 7 chars so ``{uuid}.{short_code}`` (24 + 1 + 7 = 32) always fits detail_ref's cap.
_SHORT_CODE_RE = re.compile(r"^[A-Za-z0-9]{4,7}$")
_BATCH_NUM_RE = re.compile(r"^[0-9]{1,20}$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_RENDERCHAIN_HOST = urlsplit(LUCID_IMAGE_HOST).netloc.lower()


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
        if resp.status_code not in (200, 201):
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Lucid returned unexpected HTML body instead of JSON.")


def _parse_json_object(resp: UpstreamResponse, *, context: str) -> dict[str, Any]:
    _check_not_challenge(resp)
    try:
        data = json.loads(resp.body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpstreamPayloadError(f"Lucid {context} response was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise UpstreamPayloadError(f"Lucid {context} response was not a JSON object.")
    return data


def _build_vdp_url(
    uuid: str | None, short_code: str | None, batch_number: str | None
) -> str | None:
    if not uuid or not short_code:
        return None
    params: list[tuple[str, str]] = [("UUID", uuid), ("shortCode", short_code)]
    if batch_number:
        params.append(("id", batch_number))
    return normalize_https_url(f"{LUCID_VDP_BASE_URL}?{urlencode(params)}")


def _encode_lucid_detail_ref(
    *,
    model_slug: str,
    model_year: int,
    uuid: str | None,
    short_code: str | None,
) -> str | None:
    if not uuid or not short_code:
        return None
    if not _UUID_RE.fullmatch(uuid) or not _SHORT_CODE_RE.fullmatch(short_code):
        return None
    return encode_detail_ref(
        model_slug=model_slug,
        model_year=model_year,
        dealer_code=f"{uuid.lower()}.{short_code}",
    )


def _extract_detail_keys(ref: dict[str, Any] | None) -> tuple[str, str, str | None] | None:
    """Extract ``(uuid, short_code, batch_number)`` from a decoded ``detail_ref`` or explicit dict."""
    if not isinstance(ref, dict):
        return None
    raw_uuid = _clean_str(ref.get("uuid"))
    raw_sc = _clean_str(ref.get("short_code"))
    raw_batch = _clean_str(ref.get("batch_number"))
    if raw_uuid and raw_sc:
        if _UUID_RE.fullmatch(raw_uuid) and _SHORT_CODE_RE.fullmatch(raw_sc):
            batch = raw_batch if raw_batch and _BATCH_NUM_RE.fullmatch(raw_batch) else None
            return raw_uuid.lower(), raw_sc, batch
        return None

    dc = _clean_str(ref.get("dealer_code"))
    if not dc or "." not in dc:
        return None
    parts = dc.split(".")
    if len(parts) != 2:
        return None
    uuid_part, sc_part = parts[0], parts[1]
    if not _UUID_RE.fullmatch(uuid_part) or not _SHORT_CODE_RE.fullmatch(sc_part):
        return None
    return uuid_part.lower(), sc_part, None


def _parse_availability(
    raw_avail: Any,
    *,
    is_in_transit: bool,
    today: date,
    drift: list[DriftObservation],
) -> tuple[AvailabilityStatus, str, date | None]:
    text = _clean_str(raw_avail)
    if text:
        upper = text.upper()
        if upper == "AVAILABLE NOW":
            if is_in_transit:
                return "IN_TRANSIT", "In transit", None
            return "IN_STOCK", "Available now", None
        m = _WEEKS_AVAIL_RE.fullmatch(upper)
        if m:
            weeks = int(m.group(1))
            if weeks > 0:
                unit = "week" if weeks == 1 else "weeks"
                return (
                    "IN_TRANSIT",
                    f"Available in {weeks} {unit}",
                    today + timedelta(weeks=weeks),
                )
        if is_in_transit:
            return "IN_TRANSIT", text.capitalize(), None
        drift.append(DriftObservation(kind="UNKNOWN_AVAILABILITY", value=text))
        return "UNKNOWN", text.capitalize(), None
    if is_in_transit:
        return "IN_TRANSIT", "In transit", None
    return "UNKNOWN", "Check availability", None


def _parse_location(
    raw_addr: Any,
    *,
    drift: list[DriftObservation],
) -> tuple[RawDealer | None, float | None]:
    """Classify Lucid's ``address`` into a public center or a fail-closed sanitized ``HUB``."""
    addr = _as_dict(raw_addr)
    if not addr:
        return None, None

    dist_m = _float_or_none(addr.get("distanceinMeters"))
    distance_miles: float | None = (
        round(dist_m / _METERS_PER_MILE, 1) if dist_m is not None and dist_m >= 0 else None
    )

    city = _clean_str(addr.get("city"))
    state_raw = _clean_str(addr.get("state"))
    state = state_raw.upper() if state_raw else None
    zip_raw = _clean_str(addr.get("zipcode"))
    zip5 = zip_raw[:5] if zip_raw and len(zip_raw) >= 5 and is_valid_zip(zip_raw[:5]) else None

    if not city and not zip5:
        return None, distance_miles

    loc_name = _clean_str(addr.get("locationName"))
    raw_loc_type = _clean_str(addr.get("locationType")) or ""
    tokens = [t.strip() for t in raw_loc_type.split(";") if t.strip()]

    if not tokens:
        drift.append(DriftObservation(kind="UNKNOWN_LOCATION_TYPE", value="<empty>"))

    unknown_tokens = [
        t
        for t in tokens
        if t not in _KNOWN_LOCATION_TOKENS
        and "storage" not in t.lower()
        and "satellite" not in t.lower()
    ]
    if unknown_tokens:
        drift.append(DriftObservation(kind="UNKNOWN_LOCATION_TYPE", value=raw_loc_type))

    has_non_public_token = any("storage" in t.lower() or "satellite" in t.lower() for t in tokens)
    is_hub_only = raw_loc_type.strip().lower() == "hub"
    has_non_public_name = bool(
        loc_name and any(marker in loc_name.lower() for marker in _NON_PUBLIC_NAME_MARKERS)
    )
    has_public_token = any(t in _PUBLIC_LOCATION_TOKENS for t in tokens)

    # Fail closed to HUB for any non-public yard, satellite, Hub-only PDI, or unknown type.
    if (
        not tokens
        or has_non_public_token
        or is_hub_only
        or has_non_public_name
        or not has_public_token
        or bool(unknown_tokens)
    ):
        city_slug = (
            _NON_ALNUM_RE.sub("-", (city or zip5 or "unknown").lower()).strip("-") or "unknown"
        )
        state_slug = (state or "us").lower()
        return (
            RawDealer(
                raw_code=f"hub-{state_slug}-{city_slug}",
                name="Lucid Delivery Hub",
                kind="HUB",
                address=None,
                city=city,
                state=state,
                zip=zip5,
                phone=None,
                website_url=None,
                lat=None,
                lon=None,
            ),
            distance_miles,
        )

    if "Delivery Center" in tokens:
        kind: DealerKind = "DELIVERY_CENTER"
    elif "Studio" in tokens:
        kind = "STUDIO"
    elif "Service" in tokens:
        kind = "SERVICE_CENTER"
    else:
        kind = "DELIVERY_CENTER"

    if loc_name:
        display_name = loc_name if loc_name.lower().startswith("lucid") else f"Lucid {loc_name}"
    else:
        display_name = "Lucid Studio"

    return (
        RawDealer(
            raw_code=_clean_str(addr.get("locationReferenceId")),
            name=display_name,
            kind=kind,
            address=_clean_str(addr.get("addressLine1")),
            city=city,
            state=state,
            zip=zip5,
            phone=_clean_str(addr.get("phone")),
            website_url=LUCID_LOCATIONS_URL,
            lat=None,
            lon=None,
        ),
        distance_miles,
    )


def _build_media(record: dict[str, Any]) -> Media:
    primary_1280 = build_renderchain_url(
        record, cam="CAM_EXT_08", env="alpha", width=1280, height=960
    )
    primary_960 = build_renderchain_url(
        record, cam="CAM_EXT_08", env="alpha", width=960, height=720
    )
    primary_480 = build_renderchain_url(
        record, cam="CAM_EXT_08", env="alpha", width=480, height=360
    )
    profile_1280 = build_renderchain_url(
        record, cam="CAM_EXT_07", env="studio", width=1280, height=960
    )
    profile_960 = build_renderchain_url(
        record, cam="CAM_EXT_07", env="studio", width=960, height=720
    )
    if not primary_1280:
        return Media(primary=None, hotlink_only=True)
    variants = [
        MediaVariant(width=w, url=u)
        for w, u in ((480, primary_480), (960, primary_960), (1280, primary_1280))
        if u is not None
    ]
    profile_variants = [
        MediaVariant(width=w, url=u)
        for w, u in ((960, profile_960), (1280, profile_1280))
        if u is not None
    ]
    return Media(
        primary=MediaPrimary(
            url=primary_1280,
            profile_url=profile_1280,
            kind="RENDER",
            variants=variants or None,
            profile_variants=profile_variants or None,
        ),
        hotlink_only=True,
    )


def _is_renderchain_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc.lower() == _RENDERCHAIN_HOST


def _build_detail_media(
    record: dict[str, Any], checkout_data: dict[str, Any]
) -> DetailMedia | None:
    base_media = _build_media(record)
    angles: list[str] = []
    seen: set[str] = set()
    images = _as_dict(checkout_data.get("images"))
    for group in ("exterior", "interior"):
        raw_list = images.get(group)
        if not isinstance(raw_list, list):
            continue
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            url = normalize_https_url(_clean_str(entry.get("imageUrl")))
            if url and _is_renderchain_url(url) and url not in seen:
                seen.add(url)
                angles.append(url)

    primary = base_media.primary
    if primary is None and angles:
        primary = MediaPrimary(url=angles[0], kind="RENDER")
    if primary is None:
        return None
    if not angles:
        angles = [u for u in (primary.url, primary.profile_url) if u]
    return DetailMedia(
        primary=primary,
        angles=angles or None,
        hotlink_only=True,
    )


def _build_detail_items(
    vd: dict[str, Any],
    checkout_data: dict[str, Any],
    vehicle: RawVehicle,
) -> list[DetailItem]:
    items: list[DetailItem] = []
    vehicle_info = checkout_data.get("vehicleInfo")
    info_entries = (
        [e for e in vehicle_info if isinstance(e, dict)] if isinstance(vehicle_info, list) else []
    )

    by_label: dict[str, dict[str, Any]] = {}
    feature_entries: list[dict[str, Any]] = []
    for entry in info_entries:
        lbl = (_clean_str(entry.get("label")) or "").lower()
        if lbl == "features":
            contents = entry.get("contents")
            if isinstance(contents, list):
                feature_entries.extend(c for c in contents if isinstance(c, dict))
        elif lbl:
            by_label[lbl] = entry

    # Pricing section
    variant_info = by_label.get("variant")
    base_price = _positive_float(variant_info.get("value")) if variant_info else None
    if base_price is not None and (fmt_base := format_currency(base_price)):
        items.append(DetailItem(section="Pricing", label="Base price", value=fmt_base))

    pricing = _as_dict(checkout_data.get("pricing"))
    add_ons = _as_dict(pricing.get("addOns"))
    add_ons_val = _positive_float(add_ons.get("value"))
    if add_ons_val is not None and (fmt_addons := format_currency(add_ons_val)):
        items.append(DetailItem(section="Pricing", label="Selected options", value=fmt_addons))

    fees = pricing.get("fees")
    if isinstance(fees, list):
        for fee in fees:
            if not isinstance(fee, dict):
                continue
            fee_name = _clean_str(fee.get("name")) or "Fee"
            fee_val = _positive_float(fee.get("value"))
            if fee_val is not None and (fmt_fee := format_currency(fee_val)):
                items.append(DetailItem(section="Pricing", label=fee_name, value=fmt_fee))

    if vehicle.msrp is not None and (fmt_msrp := format_currency(vehicle.msrp)):
        items.append(DetailItem(section="Pricing", label="Total MSRP", value=fmt_msrp))
    if (
        vehicle.msrp is not None
        and vehicle.advertised_price is not None
        and vehicle.advertised_price < vehicle.msrp
    ):
        savings = round(vehicle.msrp - vehicle.advertised_price, 2)
        if fmt_sav := format_currency(savings):
            items.append(
                DetailItem(section="Pricing", label="Lucid promotional credit", value=f"-{fmt_sav}")
            )
        if fmt_adv := format_currency(vehicle.advertised_price):
            items.append(DetailItem(section="Pricing", label="Direct price", value=fmt_adv))

    # Drivetrain & range + Options & packages sections
    drivetrain_specs: tuple[tuple[str, str], ...] = (
        ("variant", "Trim"),
        ("drivetrain", "Drivetrain"),
    )
    for key, display_label in drivetrain_specs:
        entry = by_label.get(key)
        if not entry:
            continue
        name = _clean_str(entry.get("name"))
        if key == "variant" and name and (name.islower() or "_" in name):
            name = vehicle.trim or name.replace("_", " ").title()
        if name:
            items.append(DetailItem(section="Drivetrain & range", label=display_label, value=name))

    option_specs: tuple[tuple[str, str], ...] = (
        ("color", "Exterior paint"),
        ("appearance", "Appearance"),
        ("roof", "Roof"),
        ("wheels", "Wheels"),
        ("interior", "Interior"),
    )
    for key, display_label in option_specs:
        entry = by_label.get(key)
        if not entry:
            continue
        name = _clean_str(entry.get("name"))
        if not name:
            continue
        val_num = _positive_float(entry.get("value"))
        if val_num is not None and (fmt_v := format_currency(val_num)):
            display_val = f"{name} ({fmt_v})"
        else:
            display_val = name
        items.append(
            DetailItem(section="Options & packages", label=display_label, value=display_val)
        )

    # Features & packages entries
    seen_features: set[str] = set()
    for feat in feature_entries:
        fname = _clean_str(feat.get("name"))
        if not fname:
            continue
        fval = _positive_float(feat.get("value"))
        if fname.lower().startswith("without ") and fval is None:
            continue
        if fname in seen_features:
            continue
        seen_features.add(fname)
        val_str = (format_currency(fval) or "Included") if fval is not None else "Included"
        items.append(DetailItem(section="Options & packages", label=fname, value=val_str))

    # Fallback configuration lines from vehicleDetailsData when checkoutData.vehicleInfo is absent.
    if not info_entries:
        fallback_fields: tuple[tuple[str, str], ...] = (
            ("wheels", "Wheels"),
            ("roof", "Roof"),
            ("appearance", "Appearance"),
            ("soundSystem", "Sound system"),
            ("driverAssistance", "Driver assistance"),
            ("seating", "Seating"),
            ("packages", "Package"),
        )
        for field_key, label in fallback_fields:
            obj = _as_dict(vd.get(field_key))
            tname = _clean_str(obj.get("technicalName"))
            if tname and not tname.lower().startswith("without "):
                items.append(DetailItem(section="Options & packages", label=label, value=tname))

    return items


class LucidAdapter:
    """Direct-to-consumer Lucid Motors Buy Now inventory adapter for Air and Gravity."""

    id = "lucid"
    version = "1"

    capabilities = AdapterCapabilities(
        needs_geo=True,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=MAX_LUCID_RESULTS,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=True,
        provides_days_on_lot=False,
        accepts_year_list=True,
        provides_dealer_coordinates=False,
        distance_ordered=False,
        supports_vin_only_detail=False,
        unreported_fields=(
            "upstreamDaysOnLot",
            "links.windowSticker",
        ),
        allowed_transports=("server",),
        image_hosts=(LUCID_IMAGE_HOST,),
        listing_id_format="vin",
        radius_independent=True,
    )

    policy = TermsPolicy(
        max_cache_ttl=900,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=1,
        max_retries=1,
        required_disclaimers=(_LUCID_PRICING_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=LUCID_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 29),
        scope_label="Direct delivery to your ZIP",
        notes=(
            "Read-only adapter: at most 1 search request per ZIP (shared across radii), 15-minute "
            "cache, hotlinked renderchain.lucidmotors.com vehicle renders, and direct shareable "
            "links to lucidmotors.com/inventory-vehicle. Note: Lucid Terms of Use (July 2024) "
            "restrict automated access; keep request budget minimal (1 req/ZIP) and respect cache "
            "TTLs."
        ),
    )

    def __init__(self, *, clock: Clock | None = None) -> None:
        self._clock: Clock = clock if clock is not None else SystemClock()

    @classmethod
    def from_settings(cls, cfg: Settings, *, clock: Clock | None = None) -> LucidAdapter:
        del cfg
        return cls(clock=clock)

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        model_key = (q.model.upstream.get("model") or "").strip().lower()
        if model_key not in ("air", "gravity"):
            raise ValueError(
                f"Catalog model {q.model.slug!r} has invalid Lucid upstream model {model_key!r}."
            )
        if q.geo is None or q.geo.lat is None or q.geo.lon is None:
            raise ValueError(f"Lucid search for {q.zip!r} requires resolved lat/lon coordinates.")

        years = ",".join(str(y) for y in sorted(q.years))
        params: dict[str, str] = {
            "long": f"{q.geo.lon:.5f}",
            "lat": f"{q.geo.lat:.5f}",
            "type": "new",
            "modelYear": years,
            "sortType": "price",
            "sortOrder": "asc",
            "distance": str(self.capabilities.max_radius),
            "zipCountry": "USA",
            "requestedVehiclesNum": str(MAX_LUCID_RESULTS),
        }
        if model_key == "air":
            url = LUCID_AIR_SEARCH_URL
            params["modelVariant"] = "PURE,AT,GT,TRIMO"
        else:
            url = LUCID_GRAVITY_SEARCH_URL

        return [
            UpstreamRequest(
                method="GET",
                url=url,
                params=params,
                headers={"Accept": "application/json"},
                idempotent=True,
                max_retries=self.policy.max_retries,
                priority="user",
            )
        ]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del q, max_pages
        if first.status_code != 200:
            raise UpstreamStatusError(
                first.status_code, f"Lucid search failed with HTTP {first.status_code}."
            )
        _parse_json_object(first, context="search")
        return []

    @staticmethod
    def _not_listed(
        vin: str,
        model_slug: str | None,
        drift: tuple[DriftObservation, ...] = (),
    ) -> ParsedDetail:
        return ParsedDetail(
            vin=vin,
            listing_id=vin,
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
        expected_model_slug: str | None,
        fallback_model_slug: str | None,
        today: date,
        drift: list[DriftObservation],
    ) -> tuple[RawVehicle, str] | None:
        title_status = (_clean_str(rec.get("titleStatus")) or "").lower()
        if title_status and title_status != "new":
            return None

        vin = normalize_vin(rec.get("VIN"))
        if not vin:
            return None

        model_obj = _as_dict(rec.get("model"))
        raw_model_code = (
            _clean_str(model_obj.get("sapCode") or model_obj.get("zlCode")) or ""
        ).upper()
        model_slug = _MODEL_SLUG_BY_CODE.get(raw_model_code) or fallback_model_slug
        if not model_slug:
            return None
        if (
            expected_model_slug
            and raw_model_code
            and _MODEL_SLUG_BY_CODE.get(raw_model_code) != expected_model_slug
        ):
            return None

        year = _int_or_none(rec.get("modelYear"))
        if year is None or year < 2020 or year > 2100:
            return None

        mv = _as_dict(rec.get("modelVariant"))
        variant_code = _clean_str(mv.get("sapCode") or mv.get("zlCode"))
        trim = _clean_str(mv.get("technicalName")) or variant_code

        md = _as_dict(rec.get("motorDrive"))
        dt_code, dt_label = resolve_drivetrain(
            _clean_str(md.get("sapCode") or md.get("zlCode")),
            _clean_str(md.get("technicalName")),
            variant_code=variant_code,
        )

        color_obj = _as_dict(rec.get("color"))
        ext_color, ext_generic, ext_hex = resolve_exterior_paint(
            _clean_str(color_obj.get("sapCode") or color_obj.get("zlCode")),
            _clean_str(color_obj.get("technicalName")),
        )

        int_obj = _as_dict(rec.get("interior"))
        int_color, int_hex = resolve_interior_theme(
            _clean_str(int_obj.get("sapCode") or int_obj.get("zlCode")),
            _clean_str(int_obj.get("technicalName")),
        )

        price_obj = _as_dict(rec.get("price"))
        msrp = _positive_float(price_obj.get("value"))
        after_disc = _positive_float(price_obj.get("afterDiscountPrice"))
        advertised = (
            after_disc
            if (msrp is not None and after_disc is not None and after_disc < msrp)
            else None
        )

        avail_status, avail_label, avail_date = _parse_availability(
            rec.get("availability"),
            is_in_transit=bool(rec.get("isInTransit")),
            today=today,
            drift=drift,
        )

        dealer, distance_miles = _parse_location(rec.get("address"), drift=drift)
        media = _build_media(rec)

        uuid = _clean_str(rec.get("uuid"))
        short_code = _clean_str(rec.get("shortCode"))
        batch_number = _clean_str(rec.get("batchNumber"))
        vdp_url = _build_vdp_url(uuid, short_code, batch_number)
        detail_ref = _encode_lucid_detail_ref(
            model_slug=model_slug,
            model_year=year,
            uuid=uuid,
            short_code=short_code,
        )

        vehicle = RawVehicle(
            vin=vin,
            listing_id=vin,
            model_year=year,
            model_variant=None,
            trim=trim,
            exterior_color=ext_color,
            exterior_generic_color=ext_generic,
            exterior_swatch_hex=ext_hex,
            interior_color=int_color,
            interior_swatch_hex=int_hex,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=advertised,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="MANUFACTURER_DIRECT",
            dealer=dealer,
            distance_miles=distance_miles,
            upstream_days_on_lot=None,
            media=media,
            links=Links(online_sales=vdp_url),
            detail_ref=detail_ref,
        )
        return vehicle, model_slug

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)

        resp = responses[0]
        if resp.status_code != 200:
            raise UpstreamStatusError(
                resp.status_code, f"Lucid search failed with HTTP {resp.status_code}."
            )
        data = _parse_json_object(resp, context="search")
        raw_rows = data.get("data")
        if not isinstance(raw_rows, list):
            raise UpstreamPayloadError("Lucid search response missing 'data' list.")

        today = self._clock.now().date()
        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        seen_vins: set[str] = set()

        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            parsed = self._parse_vehicle_record(
                item,
                expected_model_slug=q.model.slug,
                fallback_model_slug=q.model.slug,
                today=today,
                drift=drift,
            )
            if parsed is None:
                continue
            veh, _ = parsed
            vin = veh.vin or ""
            if not vin or vin in seen_vins:
                continue
            seen_vins.add(vin)
            vehicles.append(veh)

        window_capped = len(raw_rows) >= MAX_LUCID_RESULTS
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=None if window_capped else len(vehicles),
            total_pages=1,
            window_capped=window_capped,
            drift=tuple(drift),
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del model
        if not normalize_vin(vin):
            return None
        keys = _extract_detail_keys(ref)
        if keys is None:
            return None
        uuid, short_code, batch_number = keys
        body: dict[str, Any] = {
            "shortCode": short_code,
            "uuid": uuid,
            "salesMode": False,
            "type": "new",
            "zipCountry": "USA",
            "orderChannel": "INVENTORY_ORDER",
        }
        if batch_number is not None:
            body["batchNumber"] = batch_number
        return UpstreamRequest(
            method="POST",
            url=LUCID_DETAIL_URL,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            json_body=body,
            idempotent=True,
            max_retries=self.policy.max_retries,
            priority="user",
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
        norm_vin = normalize_vin(vin) or vin.strip().upper()
        fallback_slug = (
            model.slug if model is not None else (ref.get("model_slug") if ref else None)
        )

        if response.status_code == 404:
            return self._not_listed(norm_vin, fallback_slug)
        if response.status_code not in (200, 201):
            raise UpstreamStatusError(
                response.status_code, f"Lucid detail failed with HTTP {response.status_code}."
            )

        data = _parse_json_object(response, context="detail")
        embedded_status = data.get("statusCode")
        if (
            embedded_status == 404
            or str(data.get("errorCode") or "").strip().upper() == "VEHICLE_NOT_FOUND"
            or data.get("isExpiredShortCode") is True
        ):
            return self._not_listed(norm_vin, fallback_slug)
        if (
            isinstance(embedded_status, int)
            and not isinstance(embedded_status, bool)
            and embedded_status >= 400
        ):
            raise UpstreamStatusError(
                embedded_status,
                f"Lucid detail returned embedded status {embedded_status}.",
            )

        vd = data.get("vehicleDetailsData")
        if not isinstance(vd, dict):
            raise UpstreamPayloadError("Lucid detail response missing 'vehicleDetailsData' object.")

        drift: list[DriftObservation] = []
        today = (clock or self._clock).now().date()
        parsed_veh = self._parse_vehicle_record(
            vd,
            expected_model_slug=None,
            fallback_model_slug=fallback_slug,
            today=today,
            drift=drift,
        )
        if parsed_veh is None:
            return self._not_listed(norm_vin, fallback_slug, tuple(drift))
        vehicle, resolved_slug = parsed_veh
        if vehicle.vin != norm_vin:
            return self._not_listed(norm_vin, fallback_slug, tuple(drift))

        checkout_data = _as_dict(data.get("checkoutData"))
        items = _build_detail_items(vd, checkout_data, vehicle)
        detail_media = _build_detail_media(vd, checkout_data)

        return ParsedDetail(
            vin=vehicle.vin,
            listing_id=vehicle.vin,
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
        req = self.build_detail_request(vin, ref, model=model)
        if req is None:
            return None
        resp = await transport.send(req, read_timeout=read_timeout)
        return self.parse_detail(vin, resp, ref=ref, model=model, clock=clock)
