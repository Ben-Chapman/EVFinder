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

"""Nissan USA GraphQL inventory and VIN-detail adapter (UPS-001, UPS-002, UPS-010, UPS-011).

Queries ``https://graphql.nissanusa.com/graphql`` (or the configured Cloudflare relay route
``POST <relay>/nissan/graphql`` when ``EVF_RELAY_URL`` / ``EVF_RELAY_KEY`` are set) using
``getInventory`` (for ZIP+radius search) and ``getInventoryVehiclesById`` (for standalone
VIN-only detail), with typed GraphQL variables only.

Key upstream contract details:
- ``modelNames: ["Nissan LEAF"]`` / ``["Nissan ARIYA"]`` filters cleanly across model years
  without depending on year-specific numeric ``modelCodes`` that rotate each model year.
- ``pagination.limit`` is capped at 12 by Nissan (larger values error), so searches paginate via
  ``offset`` up to ``MAX_NISSAN_PAGES`` (10 pages = 120 nearest vehicles). Larger result sets emit
  ``total_pages`` > cap so ``InventoryService`` records ``PAGE_CAP`` and ``complete=False``.
- ``exactMatch`` is ``False`` (and ``closeMatches == totalMatches``) whenever no Build & Price trim
  or option filter is specified; browse-by-model searches must not drop ``exactMatch=False`` rows.
  Instead, parse-time guards strictly require electric fuel and the queried Nissan model.
- ``dealer.geolocation`` supplies exact coordinates directly (``provides_dealer_coordinates=True``).
- ``etaTargetDate`` is populated with a placeholder date even on ``On the lot`` vehicles, so
  ``availability_date`` is only emitted for in-transit / in-production vehicles.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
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
    normalize_hex_color,
    normalize_https_url,
    parse_iso_date,
)
from evfinder.schemas.models import (
    AvailabilityStatus,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Links,
    Media,
    MediaPrimary,
    Section,
)
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

if TYPE_CHECKING:
    from evfinder.settings import Settings

NISSAN_ORIGIN = "https://www.nissanusa.com"
NISSAN_GRAPHQL_URL = "https://graphql.nissanusa.com/graphql"
NISSAN_TERMS_URL = "https://www.nissanusa.com/legal-terms.html"
NISSAN_IMAGE_HOST = "https://www.nissanusa.com"
NISSAN_RELAY_PATH = "/nissan/graphql"

MAX_NISSAN_PAGE_SIZE = 12
DEFAULT_NISSAN_PAGE_SIZE = 12
# 10 pages * 12 = 120 nearest vehicles; keeps worst-case searches bounded and polite.
MAX_NISSAN_PAGES = 10

# Geographic center of the contiguous US for VIN-only detail queries (the GraphQL schema requires
# a Geolocation variable even on getInventoryVehiclesById; distance is never surfaced from detail).
_DETAIL_LOCATION: dict[str, Any] = {
    "latitude": 39.8283,
    "longitude": -98.5795,
    "postalCode": "66952",
}

_MODEL_SLUG_BY_NAME: dict[str, str] = {
    "nissan leaf": "leaf",
    "leaf": "leaf",
    "nissan ariya": "ariya",
    "ariya": "ariya",
}

_NISSAN_DISCLAIMER = (
    "Prices, colors, materials, equipment, specifications, and vehicle availability are subject "
    "to change without notice and do not constitute an offer to sell or lease. Confirm all "
    "pricing and details with the Nissan dealer."
)

_NISSAN_IMAGE_HOSTNAME = "www.nissanusa.com"
_WINDOW_STICKER_PREFIX = "https://www.nissanusa.com/vps/"
_NON_BEV_FUEL_TOKENS = ("gas", "gasoline", "diesel", "hybrid", "plug-in", "phev", "flex")
_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})
_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_FOOTNOTE_RE = re.compile(r"\s*\[\[[^\]]*\]\]")
_AWD_RE = re.compile(r"\b(?:awd|e-?4orce)\b|all[- ]wheel", re.IGNORECASE)
_FWD_RE = re.compile(r"\bfwd\b|front[- ]wheel", re.IGNORECASE)
_RWD_RE = re.compile(r"\brwd\b|rear[- ]wheel", re.IGNORECASE)
_4WD_RE = re.compile(r"\b(?:4wd|4x4)\b|four[- ]wheel", re.IGNORECASE)

_LOCATION_STATUS_MAP: dict[str, tuple[AvailabilityStatus, str]] = {
    "on the lot": ("IN_STOCK", "On the lot"),
    "in stock": ("IN_STOCK", "In Stock"),
    "available": ("IN_STOCK", "Available"),
    "available now": ("IN_STOCK", "Available"),
    "at dealer": ("IN_STOCK", "At Dealer"),
    "dealer stock": ("IN_STOCK", "Dealer Stock"),
    "in transit": ("IN_TRANSIT", "In Transit"),
    "on the way": ("IN_TRANSIT", "In Transit"),
    "en route": ("IN_TRANSIT", "In Transit"),
    "at port": ("IN_TRANSIT", "In Transit"),
    "shipping": ("IN_TRANSIT", "In Transit"),
    "arriving soon": ("IN_TRANSIT", "Arriving Soon"),
    "in production": ("IN_PRODUCTION", "In Production"),
    "being built": ("IN_PRODUCTION", "In Production"),
    "order": ("IN_PRODUCTION", "In Production"),
}

_MODEL_FIELDS = """
        engine {
          driveTrain
          fuelType
          power
          fuelEconomy
          performance
          __typename
        }
        specs {
          driveTrain
          engine
          fuelConsumption
          performance
          __typename
        }
        vin
        exactMatch
        hasDetailedData
        keyFeatures
        price
        priceWithoutFeesLevies
        csPurchaseOnline
        monthlyPayment {
          lenderName
          term
          estimatedPaymentAmount
          selected
          apr
          transactionType
          __typename
        }
        csEntryURL
        id
        modelCode
        modelYear
        modelName
        gradeName
        versionName
        versionCode
        vehicleTypes
        displayName
        locationStatus
        etaTargetDate
        destinationHandlingCharge
        eimCode
        fullColour {
          id
          label
          price
          image {
            small
            medium
            large
            __typename
          }
          __typename
        }
        upholstery {
          id
          label
          price
          hexCode
          image {
            small
            medium
            large
            __typename
          }
          __typename
        }
        options {
          value
          price
          category
          __typename
        }
        details {
          id
          type
          value
          __typename
        }
        windowStickerURI
        ecomURI
        fallbackExteriorImage {
          srcSet {
            id
            small
            medium
            large
            __typename
          }
          id
          __typename
        }
        fallbackInteriorImage {
          id
          srcSet {
            id
            small
            medium
            large
            __typename
          }
          __typename
        }
        dealer {
          id
          name
          address {
            addressLine1
            addressLine2
            postalCode
            city
            stateCode
            state
            __typename
          }
          phoneNumber
          services
          websiteURL
          inventoryWebsiteURL
          isEcomDealer
          distance {
            km
            miles
            __typename
          }
          geolocation {
            latitude
            longitude
            __typename
          }
          __typename
        }
        __typename
""".strip()

_GET_INVENTORY_QUERY = f"""
query getInventory($market: Market!, $showAllFilters: Boolean, $dealerId: String, $modelCodes: [String], $versionCodes: [String], $modelNames: [String], $versionNames: [String], $location: Geolocation!, $queryFilters: [InventoryFilterQuery!]!, $pagination: PaginationInput, $radius: Int, $sortMode: InventorySortModeEnum, $mustHaveService: DealerServiceFlagEnum) {{
  Inventory {{
    getInventory(
      market: $market
      showAllFilters: $showAllFilters
      dealerId: $dealerId
      modelCodes: $modelCodes
      versionCodes: $versionCodes
      modelNames: $modelNames
      versionNames: $versionNames
      location: $location
      queryFilters: $queryFilters
      pagination: $pagination
      radius: $radius
      sortMode: $sortMode
      mustHaveService: $mustHaveService
    ) {{
      searchRadius
      totalMatches
      exactMatches
      closeMatches
      offset
      totalPrice {{
        id
        minValue
        maxValue
        type
        __typename
      }}
      filters {{
        id
        type
        values
        __typename
      }}
      models {{
        {_MODEL_FIELDS}
      }}
      __typename
    }}
    __typename
  }}
}}
""".strip()

_GET_INVENTORY_BY_ID_QUERY = f"""
query getInventoryVehiclesById($market: Market!, $inventoryIds: [String!], $location: Geolocation!, $pagination: PaginationInput) {{
  Inventory {{
    getInventoryVehiclesById(
      market: $market
      inventoryIds: $inventoryIds
      location: $location
      pagination: $pagination
    ) {{
      totalMatches
      models {{
        {_MODEL_FIELDS}
      }}
      __typename
    }}
    __typename
  }}
}}
""".strip()


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(_FOOTNOTE_RE.sub("", val).strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _str_or_none(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    return val.strip() or None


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
    """Reject HTML (Akamai 403 Access Denied or unexpected HTML) before JSON parsing."""
    ct = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ct = v.lower()
            break
    head = resp.body[:4096].decode("utf-8", errors="ignore")
    if "text/html" in ct or _HTML_DOC_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Nissan returned unexpected HTML body instead of JSON.")


def _parse_nissan_date(raw: Any) -> date | None:
    """Parse ISO or Nissan US ``MM/DD/YY`` / ``MM/DD/YYYY`` dates without timezone shift."""
    text = _clean_str(raw)
    if not text:
        return None
    iso = parse_iso_date(text)
    if iso is not None:
        return iso
    for fmt in ("%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _nissan_image_url(raw: Any) -> str | None:
    """Admit only HTTPS asset URLs hosted on ``www.nissanusa.com``."""
    url = normalize_https_url(_str_or_none(raw))
    if not url or (urlsplit(url).hostname or "").lower() != _NISSAN_IMAGE_HOSTNAME:
        return None
    return url


def _window_sticker_url(raw: Any) -> str | None:
    """Admit only Nissan's documented ``/vps/<VIN>`` window-sticker links (never fetched)."""
    url = normalize_https_url(_str_or_none(raw))
    if not url or not url.startswith(_WINDOW_STICKER_PREFIX):
        return None
    return url


def _first_srcset_url(media_node: Any) -> str | None:
    src_set = _as_dict(_as_dict(media_node).get("srcSet"))
    for key in ("large", "medium", "small"):
        url = _nissan_image_url(src_set.get(key))
        if url is not None:
            return url
    return None


def _extract_media(item: dict[str, Any]) -> Media:
    url = _first_srcset_url(item.get("fallbackExteriorImage"))
    if url is not None:
        return Media(primary=MediaPrimary(url=url, kind="RENDER"), hotlink_only=True)
    return Media(hotlink_only=True)


def _extract_detail_media(item: dict[str, Any]) -> DetailMedia | None:
    ext = _first_srcset_url(item.get("fallbackExteriorImage"))
    if ext is None:
        return None
    interior = _first_srcset_url(item.get("fallbackInteriorImage"))
    angles = [interior] if interior and interior != ext else None
    return DetailMedia(
        primary=MediaPrimary(url=ext, kind="RENDER"),
        angles=angles,
        hotlink_only=True,
    )


def _parse_drivetrain(
    item: dict[str, Any], drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    candidates: list[str] = []
    engine = _as_dict(item.get("engine"))
    if raw_dt := _clean_str(engine.get("driveTrain")):
        candidates.append(raw_dt)
    specs = _as_dict(item.get("specs"))
    if raw_spec_dt := _clean_str(specs.get("driveTrain")):
        candidates.append(raw_spec_dt)
    details = item.get("details")
    if isinstance(details, list):
        for entry in details:
            rec = _as_dict(entry)
            if (_clean_str(rec.get("type")) or "").lower() == "drivetrain" and (
                val := _clean_str(rec.get("value"))
            ):
                candidates.append(val)
    if grade := _clean_str(item.get("gradeName")):
        candidates.append(grade)

    for raw in candidates:
        if _AWD_RE.search(raw):
            label = "e-4ORCE AWD" if "4orce" in raw.lower() else "All-Wheel Drive"
            return "AWD", label
        if _FWD_RE.search(raw):
            return "FWD", "Front-Wheel Drive"
        if _RWD_RE.search(raw):
            return "RWD", "Rear-Wheel Drive"
        if _4WD_RE.search(raw):
            return "4WD", "Four-Wheel Drive"

    first_explicit = _clean_str(engine.get("driveTrain")) or _clean_str(specs.get("driveTrain"))
    if first_explicit:
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=first_explicit))
        return "UNKNOWN", first_explicit
    return "UNKNOWN", "Unknown"


def _parse_availability(
    item: dict[str, Any], drift: list[DriftObservation]
) -> tuple[AvailabilityStatus, str, date | None]:
    raw = _clean_str(item.get("locationStatus"))
    if not raw:
        return "UNKNOWN", "Unknown", None
    mapped = _LOCATION_STATUS_MAP.get(raw.lower())
    if mapped is not None:
        status, label = mapped
    else:
        drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=raw))
        status, label = "UNKNOWN", raw
    # Nissan populates etaTargetDate with a static placeholder on "On the lot" vehicles;
    # only expose ETA dates for vehicles still in transit or in production.
    eta = (
        _parse_nissan_date(item.get("etaTargetDate"))
        if status in ("IN_TRANSIT", "IN_PRODUCTION")
        else None
    )
    return status, label, eta


def _parse_dealer(
    dealer_obj: dict[str, Any], *, include_distance: bool = True
) -> tuple[RawDealer | None, float | None]:
    dealer_id = _clean_str(dealer_obj.get("id"))
    name = _clean_str(dealer_obj.get("name"))
    if not dealer_id and not name:
        return None, None
    addr = _as_dict(dealer_obj.get("address"))
    addr_parts = [
        p
        for p in (
            _clean_str(addr.get("addressLine1")),
            _clean_str(addr.get("addressLine2")),
        )
        if p
    ]
    postal_digits = "".join(ch for ch in (_clean_str(addr.get("postalCode")) or "") if ch.isdigit())
    geo = _as_dict(dealer_obj.get("geolocation"))
    distance: float | None = None
    if include_distance:
        dist_val = _float_or_none(_as_dict(dealer_obj.get("distance")).get("miles"))
        if dist_val is not None and dist_val >= 0:
            distance = round(dist_val, 2)

    dealer = RawDealer(
        raw_code=dealer_id,
        name=name or "Nissan Dealer",
        address=", ".join(addr_parts) if addr_parts else None,
        city=_clean_str(addr.get("city")),
        state=_clean_str(addr.get("stateCode")),
        zip=postal_digits[:5] if len(postal_digits) >= 5 else None,
        phone=_clean_str(dealer_obj.get("phoneNumber")),
        website_url=normalize_https_url(_str_or_none(dealer_obj.get("websiteURL"))),
        lat=_float_or_none(geo.get("latitude")),
        lon=_float_or_none(geo.get("longitude")),
    )
    return dealer, distance


def _infer_model_slug(item: dict[str, Any]) -> str | None:
    name = _clean_str(item.get("modelName"))
    if not name:
        return None
    return _MODEL_SLUG_BY_NAME.get(name.lower())


def _is_bev_and_expected_model(
    item: dict[str, Any],
    *,
    model: CatalogModel | None,
    drift: list[DriftObservation],
) -> bool:
    """Strictly guard against non-BEV or wrong-model rows returned by ``getInventory*``."""
    engine = _as_dict(item.get("engine"))
    fuel = _clean_str(engine.get("fuelType"))
    if fuel is not None:
        low_fuel = fuel.lower()
        if any(tok in low_fuel for tok in _NON_BEV_FUEL_TOKENS) or "electric" not in low_fuel:
            drift.append(
                DriftObservation(
                    kind="NON_BEV_ROW",
                    value=_clean_str(item.get("modelCode")) or "unknown",
                    detail=f"fuelType={fuel}",
                )
            )
            return False

    row_slug = _infer_model_slug(item)
    row_name = _clean_str(item.get("modelName"))
    if model is not None:
        expected_name = (model.upstream.get("modelName") or "").strip().lower()
        if row_slug == model.slug or (
            row_name is not None and expected_name and row_name.lower() == expected_name
        ):
            return True
    elif row_slug is not None:
        return True

    drift.append(
        DriftObservation(
            kind="WRONG_MODEL_ROW",
            value=_clean_str(item.get("modelCode")) or row_name or "unknown",
            detail=f"modelName={row_name}" if row_name else None,
        )
    )
    return False


def _is_widened_radius(inv: dict[str, Any], effective_radius: int) -> bool:
    """True when Nissan widened a zero-match local search (``searchRadius == 0`` = nationwide)."""
    sr = _int_or_none(inv.get("searchRadius"))
    return sr is not None and (sr == 0 or sr > effective_radius)


def _is_unlisted_vin_graphql_error(payload: dict[str, Any]) -> bool:
    """Detect Nissan's live ``ExternalError`` on ``getInventoryVehiclesById`` for unlisted VINs."""
    errors = payload.get("errors")
    if not isinstance(errors, list) or not errors:
        return False
    for err in errors:
        if not isinstance(err, dict):
            return False
        if err.get("path") != ["Inventory", "getInventoryVehiclesById"]:
            return False
        if err.get("errorType") != "ExternalError":
            return False
    return True


def _extract_detail_items(item: dict[str, Any], raw_vehicle: RawVehicle) -> tuple[DetailItem, ...]:
    items: list[DetailItem] = []

    def add(section: Section, label: str, value: str | None) -> None:
        cleaned_label = _clean_str(label)
        cleaned_val = _clean_str(value)
        if cleaned_label and cleaned_val:
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

    dest_fee = _positive_float(item.get("destinationHandlingCharge"))
    if dest_fee is not None:
        add("Pricing", "Destination and Handling", format_currency(dest_fee))
    if raw_vehicle.msrp is not None:
        add("Pricing", "Total MSRP", format_currency(raw_vehicle.msrp))

    engine = _as_dict(item.get("engine"))
    if raw_vehicle.drivetrain != "UNKNOWN":
        add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
    add("Drivetrain & range", "Motor", _clean_str(engine.get("power")))
    add("Drivetrain & range", "Battery / Range", _clean_str(item.get("versionName")))
    add("Drivetrain & range", "EPA Fuel Economy", _clean_str(engine.get("fuelEconomy")))
    details = item.get("details")
    if isinstance(details, list):
        for entry in details:
            rec = _as_dict(entry)
            if (_clean_str(rec.get("type")) or "").lower() == "transmission":
                add("Drivetrain & range", "Transmission", _clean_str(rec.get("value")))
                break

    options = item.get("options")
    if isinstance(options, list):
        for opt in options:
            rec = _as_dict(opt)
            label = _clean_str(rec.get("value"))
            if not label:
                continue
            price = _positive_float(rec.get("price"))
            price_str = format_currency(price) if price is not None else "Included"
            add("Options & packages", label, price_str)

    return tuple(items)


class NissanAdapter:
    """Pure Nissan USA GraphQL inventory and VIN-detail adapter implementing UPS-001."""

    id = "nissan"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=True,
        has_detail=True,
        has_window_sticker=True,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=False,
        provides_days_on_lot=False,
        accepts_year_list=True,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("pricing.advertised", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=(NISSAN_IMAGE_HOST,),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=MAX_NISSAN_PAGES,
        max_retries=0,
        required_disclaimers=(_NISSAN_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=NISSAN_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 14),
        forward_user_agent=True,
        notes=(
            "Owner-directed integration with Nissan Website Terms of Use on record (read-only, "
            "hotlink images, >= 1 h cache, history_allowed=False, panel_allowed=False, "
            "max_requests_per_search=10, max_retries=0). Nissan's Akamai edge denies non-browser "
            "User-Agents, so requests forward the visitor's User-Agent (or configured desktop "
            "browser UA for probes) through the Cloudflare relay when configured."
        ),
    )

    def __init__(
        self,
        *,
        page_size: int = DEFAULT_NISSAN_PAGE_SIZE,
        relay: UpstreamRelay | None = None,
    ) -> None:
        if not 1 <= page_size <= MAX_NISSAN_PAGE_SIZE:
            raise ValueError(
                f"Nissan getInventory page_size must be between 1 and {MAX_NISSAN_PAGE_SIZE}."
            )
        self._page_size = page_size
        self._relay = relay

    @classmethod
    def from_settings(cls, cfg: Settings) -> NissanAdapter:
        """Build from application Settings (per-adapter page size and relay settings)."""
        return cls(
            page_size=cfg.page_size_for(cls.id, DEFAULT_NISSAN_PAGE_SIZE),
            relay=UpstreamRelay.from_settings(cfg),
        )

    def _graphql_url(self) -> str:
        if self._relay is not None:
            return f"{self._relay.url.rstrip('/')}{NISSAN_RELAY_PATH}"
        return NISSAN_GRAPHQL_URL

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
        }
        if self._relay is not None:
            headers[RELAY_KEY_HEADER] = self._relay.key
        return headers

    def _search_request(self, q: AdapterQuery, *, offset: int) -> UpstreamRequest:
        if q.geo is None or q.geo.lat is None or q.geo.lon is None:
            raise ValueError("NissanAdapter requires resolved ZIP geo coordinates (UPS-011).")
        model_name = (q.model.upstream.get("modelName") or "").strip()
        if not model_name:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Nissan upstream 'modelName'.")

        return UpstreamRequest(
            method="POST",
            url=self._graphql_url(),
            headers=self._headers(),
            json_body={
                "operationName": "getInventory",
                "query": _GET_INVENTORY_QUERY,
                "variables": {
                    "market": {
                        "lang": "en",
                        "region": "us",
                        "brand": "nissan",
                        "application": "inventory",
                    },
                    "queryFilters": [],
                    "mustHaveService": None,
                    "location": {
                        "latitude": q.geo.lat,
                        "longitude": q.geo.lon,
                        "postalCode": q.zip.strip().zfill(5),
                    },
                    "radius": min(max(1, q.radius_mi), self.capabilities.max_radius),
                    "sortMode": "relevance",
                    "pagination": {
                        "offset": offset,
                        "limit": self._page_size,
                    },
                    "dealerId": "",
                    "modelNames": [model_name],
                    "versionCodes": [],
                },
            },
            idempotent=True,
            forward_user_agent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, offset=0)]

    @staticmethod
    def _extract_inventory_root(resp: UpstreamResponse) -> dict[str, Any]:
        _check_not_challenge(resp)
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code)
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Nissan GraphQL response must be a JSON object.")
        data = payload.get("data")
        inventory = data.get("Inventory") if isinstance(data, dict) else None
        inv = inventory.get("getInventory") if isinstance(inventory, dict) else None
        if not isinstance(inv, dict):
            if payload.get("errors"):
                raise UpstreamPayloadError("Nissan getInventory returned a GraphQL error.")
            raise UpstreamPayloadError("Nissan response missing 'data.Inventory.getInventory'.")
        return inv

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        inv = self._extract_inventory_root(first)
        effective_radius = min(max(1, q.radius_mi), self.capabilities.max_radius)
        if _is_widened_radius(inv, effective_radius):
            return []
        total_count = _int_or_none(inv.get("totalMatches")) or 0
        if total_count <= self._page_size:
            return []
        total_pages = math.ceil(total_count / self._page_size)
        cap = min(total_pages, max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        return [
            self._search_request(q, offset=(page - 1) * self._page_size)
            for page in range(2, cap + 1)
        ]

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1
        widened = False
        effective_radius = min(max(1, q.radius_mi), self.capabilities.max_radius)

        for idx, resp in enumerate(responses):
            try:
                inv = self._extract_inventory_root(resp)
            except UpstreamPayloadError, UpstreamStatusError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            if idx == 0:
                widened = _is_widened_radius(inv, effective_radius)
                total_reported = _int_or_none(inv.get("totalMatches"))
                if not widened and total_reported is not None and total_reported > 0:
                    total_pages = max(1, math.ceil(total_reported / self._page_size))

            models = inv.get("models")
            if models is None:
                continue
            if not isinstance(models, list):
                if idx == 0:
                    raise UpstreamPayloadError("Nissan 'getInventory.models' is not a list.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            for entry in models:
                if not isinstance(entry, dict):
                    continue
                if not _is_bev_and_expected_model(entry, model=q.model, drift=drift):
                    continue
                raw_dist = _float_or_none(
                    _as_dict(_as_dict(entry.get("dealer")).get("distance")).get("miles")
                )
                if raw_dist is not None and raw_dist > effective_radius:
                    continue
                parsed_v = self._parse_vehicle_row(entry, model_slug=q.model.slug, drift=drift)
                if parsed_v is not None:
                    vehicles.append(parsed_v)

        if widened:
            total_reported = len(vehicles)
            total_pages = 1

        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            total_pages=total_pages,
            window_capped=False,
            drift=tuple(drift),
        )

    def _parse_vehicle_row(
        self,
        item: dict[str, Any],
        *,
        model_slug: str | None,
        drift: list[DriftObservation],
        include_distance: bool = True,
    ) -> RawVehicle | None:
        vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("vin"))))
            return None

        year = _int_or_none(item.get("modelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        drivetrain, drivetrain_label = _parse_drivetrain(item, drift)
        avail_status, avail_label, avail_date = _parse_availability(item, drift)

        full_colour = _as_dict(item.get("fullColour"))
        upholstery = _as_dict(item.get("upholstery"))
        ext_color = _clean_str(full_colour.get("label"))
        int_color = _clean_str(upholstery.get("label"))
        int_hex = normalize_hex_color(_clean_str(upholstery.get("hexCode")))

        msrp = _positive_float(item.get("price")) or _positive_float(
            item.get("priceWithoutFeesLevies")
        )

        dealer_obj = _as_dict(item.get("dealer"))
        dealer, distance = _parse_dealer(dealer_obj, include_distance=include_distance)

        links = Links(
            dealer_vehicle_page=normalize_https_url(_str_or_none(item.get("csEntryURL"))),
            window_sticker=_window_sticker_url(item.get("windowStickerURI")),
            online_sales=normalize_https_url(_str_or_none(item.get("ecomURI"))),
        )
        detail_ref = (
            encode_detail_ref(
                model_slug=model_slug,
                model_year=year,
                dealer_code=dealer.raw_code if dealer else None,
                dealer_zip=dealer.zip if dealer else None,
            )
            if model_slug
            else None
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=_clean_str(item.get("gradeName")),
            exterior_color=ext_color,
            exterior_generic_color=None,
            exterior_swatch_hex=None,
            interior_color=int_color,
            drivetrain=drivetrain,
            drivetrain_label=drivetrain_label,
            msrp=msrp,
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=_extract_media(item),
            links=links,
            detail_ref=detail_ref,
            interior_swatch_hex=int_hex,
        )

    # ----------------------------------------------------------------------------- VIN detail

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        norm_vin = normalize_vin(vin)
        if norm_vin is None:
            return None
        return UpstreamRequest(
            method="POST",
            url=self._graphql_url(),
            headers=self._headers(),
            json_body={
                "operationName": "getInventoryVehiclesById",
                "query": _GET_INVENTORY_BY_ID_QUERY,
                "variables": {
                    "market": {
                        "lang": "en",
                        "region": "us",
                        "brand": "nissan",
                        "application": "inventory",
                    },
                    "inventoryIds": [norm_vin],
                    "location": dict(_DETAIL_LOCATION),
                    "pagination": {"offset": 0, "limit": 1},
                },
            },
            idempotent=True,
            forward_user_agent=True,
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
        _check_not_challenge(response)
        if response.status_code == 404:
            return ParsedDetail(
                vin=vin.upper(),
                model_slug=model.slug if model else (ref.get("model_slug") if ref else None),
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Nissan detail GraphQL response must be a JSON object.")

        if _is_unlisted_vin_graphql_error(payload):
            return ParsedDetail(
                vin=vin.upper(),
                model_slug=model.slug if model else (ref.get("model_slug") if ref else None),
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        data = payload.get("data")
        inventory = data.get("Inventory") if isinstance(data, dict) else None
        by_id = inventory.get("getInventoryVehiclesById") if isinstance(inventory, dict) else None
        if not isinstance(by_id, dict):
            if payload.get("errors"):
                raise UpstreamPayloadError(
                    "Nissan getInventoryVehiclesById returned a GraphQL error."
                )
            raise UpstreamPayloadError(
                "Nissan detail response missing 'data.Inventory.getInventoryVehiclesById'."
            )

        models = by_id.get("models")
        if not isinstance(models, list) or not models or not isinstance(models[0], dict):
            return ParsedDetail(
                vin=vin.upper(),
                model_slug=model.slug if model else (ref.get("model_slug") if ref else None),
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        item = models[0]
        drift: list[DriftObservation] = []
        if not _is_bev_and_expected_model(item, model=model, drift=drift):
            return ParsedDetail(
                vin=vin.upper(),
                model_slug=None,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )

        inferred_slug = _infer_model_slug(item)
        resolved_slug = (
            model.slug
            if model is not None
            else (
                inferred_slug or (str(ref["model_slug"]) if ref and ref.get("model_slug") else None)
            )
        )
        raw_vehicle = self._parse_vehicle_row(
            item, model_slug=resolved_slug, drift=drift, include_distance=False
        )
        if raw_vehicle is None:
            return ParsedDetail(
                vin=vin.upper(),
                model_slug=resolved_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )

        return ParsedDetail(
            vin=raw_vehicle.vin,
            model_slug=resolved_slug,
            vehicle=raw_vehicle,
            items=_extract_detail_items(item, raw_vehicle),
            links=raw_vehicle.links,
            media=_extract_detail_media(item),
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
        req = self.build_detail_request(vin, ref, model=model)
        if req is None:
            return None
        resp = await transport.send(req, read_timeout=read_timeout)
        return self.parse_detail(vin, resp, ref=ref, model=model)
