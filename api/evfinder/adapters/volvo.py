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

"""Volvo Car USA federated GraphQL ``stockCars`` inventory and VIN-detail adapter.

Queries ``https://www.volvocars.com/api/graphql`` (or the configured Cloudflare relay route
``POST <relay>/volvo/graphql`` when ``EVF_RELAY_URL`` / ``EVF_RELAY_KEY`` are set) using the public
site-navigation client key published on ``volvocars.com``. Supports ZIP+radius search via
``dealerLocation`` (filtered in miles with ``referenceLocation`` and sorted by distance) and
standalone VIN-only detail via the ``vin`` filter.

Key upstream contract details:
- ``dealerLocation`` accepts ``uom: "mi"`` for radius filtering, but ``closestDealer.distance``
  is always returned in kilometers, so the adapter converts it to miles.
- ``take`` is capped at 100 by Volvo's CLE search service (larger values return HTTP 400).
- ``dealer.addresses[].district`` carries full US state names (e.g. ``"California"``), which
  the adapter normalizes to canonical 2-letter USPS codes.
- ``specification.color`` and ``specification.upholstery`` provide both display names and
  factory hex swatch values directly.
"""

from __future__ import annotations

import math
import re
from datetime import date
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
from evfinder.clock import Clock, SystemClock
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    format_date,
    normalize_hex_color,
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
    MediaVariant,
)
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

VOLVO_GRAPHQL_URL = "https://www.volvocars.com/api/graphql"
VOLVO_RELAY_PATH = "/volvo/graphql"
VOLVO_TERMS_URL = "https://www.volvocars.com/us/legal/terms/user-agreement-and-copyright-notice/"
VOLVO_VDP_BASE = "https://www.volvocars.com/us/inventory/cars"
VOLVO_MEDIA_HOST = "wizz.volvocars.com"
VOLVO_IMAGE_ORIGIN = f"https://{VOLVO_MEDIA_HOST}"

DEFAULT_VOLVO_CLIENT_NAME = "site-navigation"
# Public browser client identifier published in window.VolvoCarsSiteNavigationConfig on volvocars.com.
DEFAULT_VOLVO_CLIENT_KEY = "qrvpcjhbzapasvcdtncbq"  # gitleaks:allow
DEFAULT_VOLVO_PAGE_SIZE = 48
MAX_VOLVO_PAGE_SIZE = 100
MAX_VOLVO_PAGES = 20

_KM_PER_MILE = 1.609344
_VOLVO_RENDER_WIDTHS: tuple[int, ...] = (480, 640, 960, 1280)
_VOLVO_DEFAULT_WIDTH = 960

_VEHICLE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\D+")

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})

_VOLVO_DISCLAIMER = (
    "MSRP shown excludes taxes, title, registration, and dealer fees. "
    "Confirm final pricing and availability with the Volvo retailer."
)

_MODEL_KEY_TO_SLUG: dict[str, str] = {
    "ex30-bev": "ex30",
    "ex40-bev": "ex40",
    "ex60-bev": "ex60",
    "ex90-bev": "ex90",
}

_HERO_ANGLE_PRIORITY: tuple[str, ...] = (
    "exterior-studio-proportional-three-quarters-front-left-default",
    "exterior-studio-proportional-three-quarters-front-right-default",
    "exterior-studio-proportional-front-default",
)
_PROFILE_ANGLE_PRIORITY: tuple[str, ...] = (
    "exterior-studio-proportional-side-left-default",
    "exterior-studio-proportional-side-right-default",
)

_US_STATE_NAME_TO_CODE: dict[str, str] = {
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
    "virginia": "VA",
    "virgin islands": "VI",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
}
_US_STATE_CODES = frozenset(_US_STATE_NAME_TO_CODE.values())

_STOCK_CARS_SEARCH_QUERY = """
query VolvoStockCarsSearch($filter: CLESearchFilterWithDistributionChannel!, $locale: String!) {
  stockCars(filter: $filter) {
    metadata { totalHits }
    hits {
      vehicle {
        id
        vin
        distributionChannelType
        availability { available }
        dealer {
          id
          parmaPartnerCode
          doingBusinessAs
          names { language text }
          addresses { language addressLine1 city district postalCode countryCode }
          location { lat lon }
        }
        closestDealer { dealerId distance }
        pricePerMarket { marketCode msrpAmount }
        order {
          commonSalesType
          isDealerStock
          isNsc
          deliveryDate
          customerDeliveryLeadTime { units value }
        }
        specification {
          carKeyExpanded { carType modelYear }
          commercialModelYear { name }
          model(locale: $locale) { key displayName { value } }
          trim(locale: $locale) { displayName { value } }
          edition(locale: $locale) { displayName { value } }
          color {
            code
            content(locale: $locale) {
              displayName { value }
              hex { value }
              baseColor { value }
              baseColour { value }
            }
          }
          upholstery {
            code
            content(locale: $locale) {
              displayName { value }
              hex { value }
              upholsteryBaseColour { value formatted }
            }
          }
          driveline {
            content(locale: $locale) {
              driveType { value formatted }
              displayName { value }
            }
          }
          engine {
            content(locale: $locale) {
              fuelType { value formatted }
              engineType { value formatted }
              shortName { value }
            }
          }
          visualizations(marketOrLocale: $locale) {
            galleries {
              exteriorStudioProportional {
                images { default { key transparentUrl url } }
              }
            }
          }
        }
      }
    }
  }
}
""".strip()

_STOCK_CAR_DETAIL_QUERY = """
query VolvoStockCarDetail($filter: CLESearchFilterWithDistributionChannel!, $locale: String!) {
  stockCars(filter: $filter) {
    metadata { totalHits }
    hits {
      vehicle {
        id
        vin
        distributionChannelType
        availability { available }
        dealer {
          id
          parmaPartnerCode
          doingBusinessAs
          names { language text }
          addresses { language addressLine1 city district postalCode countryCode }
          location { lat lon }
        }
        pricePerMarket { marketCode msrpAmount }
        order {
          commonSalesType
          isDealerStock
          isNsc
          deliveryDate
          customerDeliveryLeadTime { units value }
        }
        specification {
          carKeyExpanded { carType modelYear }
          commercialModelYear { name }
          pno { pno12 pno34 }
          model(locale: $locale) { key displayName { value } }
          trim(locale: $locale) { displayName { value } }
          edition(locale: $locale) { displayName { value } }
          color {
            code
            content(locale: $locale) {
              displayName { value }
              hex { value }
              baseColor { value }
              baseColour { value }
            }
          }
          upholstery {
            code
            content(locale: $locale) {
              displayName { value }
              hex { value }
              upholsteryBaseColour { value formatted }
            }
          }
          driveline {
            content(locale: $locale) {
              driveType { value formatted }
              displayName { value }
            }
          }
          engine {
            content(locale: $locale) {
              fuelType { value formatted }
              engineType { value formatted }
              shortName { value }
            }
          }
          technicalData(locale: $locale) {
            electricRange { formatted }
            horsepowerTotal { formatted }
          }
          options {
            code
            content(locale: $locale) { displayName { value } }
          }
          packages {
            code
            content(locale: $locale) { displayName { value } }
          }
          features {
            code
            content(locale: $locale) { displayName { value } }
          }
          visualizations(marketOrLocale: $locale) {
            galleries {
              exteriorStudioProportional {
                images { default { key transparentUrl url } }
              }
              interiorStudio {
                images { default { key url } }
              }
            }
          }
        }
      }
    }
  }
}
""".strip()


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
    """Reject HTML (WAF denial / anti-bot challenge pages) before JSON parsing."""
    ct = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ct = v.lower()
            break
    head = resp.body[:4096].decode("utf-8", errors="ignore")
    if "text/html" in ct or _HTML_DOC_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Volvo upstream returned HTML error.")
        raise UpstreamPayloadError("Volvo upstream returned unexpected HTML instead of JSON.")


def _normalize_state(raw: Any, drift: list[DriftObservation] | None = None) -> str | None:
    cleaned = _clean_str(raw)
    if not cleaned:
        return None
    upper = cleaned.upper()
    if upper in _US_STATE_CODES:
        return upper
    mapped = _US_STATE_NAME_TO_CODE.get(cleaned.lower())
    if mapped is None and drift is not None:
        drift.append(DriftObservation(kind="UNMAPPED_STATE", value=cleaned))
    return mapped


def _zip5(raw: Any) -> str | None:
    digits = _DIGITS_RE.sub("", raw) if isinstance(raw, str) else ""
    return digits[:5] if len(digits) >= 5 else None


def _pick_localized(entries: Any, *, field: str) -> str | None:
    if not isinstance(entries, list):
        return None
    fallback: str | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        text = _clean_str(entry.get(field))
        if not text:
            continue
        lang = (_clean_str(entry.get("language")) or "").lower()
        if lang.startswith("en"):
            return text
        if fallback is None:
            fallback = text
    return fallback


def _pick_address(entries: Any) -> dict[str, Any]:
    if not isinstance(entries, list):
        return {}
    fallback: dict[str, Any] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        lang = (_clean_str(entry.get("language")) or "").lower()
        if lang.startswith("en"):
            return entry
        if not fallback:
            fallback = entry
    return fallback


def _is_bev(spec: dict[str, Any]) -> bool:
    engine_content = _as_dict(_as_dict(spec.get("engine")).get("content"))
    engine_type = (
        _clean_str(_as_dict(engine_content.get("engineType")).get("value")) or ""
    ).upper()
    fuel_type = (_clean_str(_as_dict(engine_content.get("fuelType")).get("value")) or "").upper()
    if engine_type:
        return engine_type == "BEV"
    if fuel_type:
        return fuel_type in {"PURE_ELECTRIC", "ELECTRIC", "BEV"}
    model_key = (_clean_str(_as_dict(spec.get("model")).get("key")) or "").lower()
    return model_key.endswith("-bev")


def _extract_msrp(price_per_market: Any) -> float | None:
    if not isinstance(price_per_market, list):
        return None
    fallback: float | None = None
    for entry in price_per_market:
        if not isinstance(entry, dict):
            continue
        amount = _positive_float(entry.get("msrpAmount"))
        if amount is None:
            continue
        mkt = (_clean_str(entry.get("marketCode")) or "").upper()
        if mkt == "US":
            return amount
        if fallback is None:
            fallback = amount
    return fallback


def _parse_drivetrain(
    spec: dict[str, Any], drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    dl_content = _as_dict(_as_dict(spec.get("driveline")).get("content"))
    drive_type = _as_dict(dl_content.get("driveType"))
    code = (_clean_str(drive_type.get("value")) or "").upper()
    display = _clean_str(dl_content.get("displayName"))
    if not code and display:
        upper_disp = display.upper()
        if "AWD" in upper_disp or "TWIN MOTOR" in upper_disp:
            code = "AWD"
        elif "RWD" in upper_disp:
            code = "RWD"
        elif "FWD" in upper_disp:
            code = "FWD"

    if code == "AWD":
        return "AWD", "All-Wheel Drive"
    if code == "RWD":
        return "RWD", "Rear-Wheel Drive"
    if code == "FWD":
        return "FWD", "Front-Wheel Drive"
    if not code:
        return "UNKNOWN", "Unknown"

    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=code))
    return "UNKNOWN", title_case(code) or code


def _parse_availability(
    order: dict[str, Any],
    *,
    today: date,
) -> tuple[AvailabilityStatus, str, date | None]:
    is_dealer_stock = order.get("isDealerStock")
    lead = _as_dict(order.get("customerDeliveryLeadTime"))
    units = (_clean_str(lead.get("units")) or "").upper()
    lead_val = _int_or_none(lead.get("value"))
    delivery_date = parse_iso_date(_clean_str(order.get("deliveryDate")))
    # Only surface deliveryDate as a future ETA when there is a multi-day/week lead time AND the
    # date is not already in the past (some stock rows retain historical arrival dates).
    has_future_lead = (units == "WEEKS" and lead_val is not None and lead_val > 0) or (
        units == "DAYS" and lead_val is not None and lead_val > 2
    )
    eta_date = (
        delivery_date
        if has_future_lead and delivery_date is not None and delivery_date >= today
        else None
    )

    if is_dealer_stock is True:
        if not has_future_lead:
            return "IN_STOCK", "In Stock", None
        return "IN_TRANSIT", "In Transit", eta_date

    if is_dealer_stock is False:
        if units == "WEEKS" and lead_val is not None and lead_val >= 8:
            return "IN_PRODUCTION", "In Production", eta_date
        return "IN_TRANSIT", "In Transit", eta_date

    if lead_val is not None and units == "DAYS" and lead_val <= 0:
        return "IN_STOCK", "In Stock", None
    return "UNKNOWN", "Unknown", None


def _wizz_width_url(url: str, width: int) -> str:
    parsed = urlsplit(url)
    params = [
        (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=False) if k.lower() != "w"
    ]
    params.append(("w", str(width)))
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), ""))


def _normalize_wizz_url(raw_url: Any) -> tuple[str | None, list[MediaVariant] | None]:
    url = normalize_https_url(raw_url if isinstance(raw_url, str) else None)
    if not url:
        return None, None
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() != VOLVO_MEDIA_HOST:
        return None, None
    variants = [MediaVariant(width=w, url=_wizz_width_url(url, w)) for w in _VOLVO_RENDER_WIDTHS]
    return _wizz_width_url(url, _VOLVO_DEFAULT_WIDTH), variants


def _extract_gallery_entries(
    visualizations: Any, *, gallery_name: str, prefer_transparent: bool
) -> list[tuple[str, str]]:
    if not isinstance(visualizations, list):
        return []
    entries: list[tuple[str, str]] = []
    for viz in visualizations:
        if not isinstance(viz, dict):
            continue
        galleries = _as_dict(viz.get("galleries"))
        gallery = _as_dict(galleries.get(gallery_name))
        images = gallery.get("images")
        if not isinstance(images, list):
            continue
        for item in images:
            if not isinstance(item, dict):
                continue
            default_obj = _as_dict(item.get("default"))
            key = _clean_str(default_obj.get("key")) or ""
            raw_url = (
                default_obj.get("transparentUrl") or default_obj.get("url")
                if prefer_transparent
                else default_obj.get("url") or default_obj.get("transparentUrl")
            )
            url = normalize_https_url(raw_url if isinstance(raw_url, str) else None)
            if url and (urlsplit(url).hostname or "").lower() == VOLVO_MEDIA_HOST:
                entries.append((key, url))
    return entries


def _extract_volvo_media(visualizations: Any) -> Media:
    renders = _extract_gallery_entries(
        visualizations, gallery_name="exteriorStudioProportional", prefer_transparent=True
    )
    if not renders:
        return Media(hotlink_only=True)
    by_key = {key: url for key, url in renders if key}
    hero_raw = next((by_key[k] for k in _HERO_ANGLE_PRIORITY if k in by_key), renders[0][1])
    profile_raw = next(
        (by_key[k] for k in _PROFILE_ANGLE_PRIORITY if k in by_key and by_key[k] != hero_raw),
        None,
    )
    hero_url, hero_variants = _normalize_wizz_url(hero_raw)
    profile_url, profile_variants = (
        _normalize_wizz_url(profile_raw) if profile_raw else (None, None)
    )
    if not hero_url:
        return Media(hotlink_only=True)
    return Media(
        primary=MediaPrimary(
            url=hero_url,
            profile_url=profile_url,
            kind="RENDER",
            variants=hero_variants,
            profile_variants=profile_variants,
        ),
        hotlink_only=True,
    )


def _extract_volvo_detail_media(visualizations: Any) -> DetailMedia | None:
    base = _extract_volvo_media(visualizations)
    if base.primary is None:
        return None
    exterior = _extract_gallery_entries(
        visualizations, gallery_name="exteriorStudioProportional", prefer_transparent=True
    )
    interior = _extract_gallery_entries(
        visualizations, gallery_name="interiorStudio", prefer_transparent=False
    )
    seen: set[str] = {base.primary.url}
    angles: list[str] = []
    for _key, raw_url in (*exterior, *interior):
        norm_url, _ = _normalize_wizz_url(raw_url)
        if norm_url and norm_url not in seen:
            seen.add(norm_url)
            angles.append(norm_url)
    return DetailMedia(
        primary=base.primary,
        angles=angles or None,
        hotlink_only=True,
    )


def _vdp_url(vehicle_id: str | None) -> str | None:
    if not vehicle_id or not _VEHICLE_ID_RE.fullmatch(vehicle_id):
        return None
    return f"{VOLVO_VDP_BASE}/{vehicle_id}"


def _build_model_variant(spec: dict[str, Any]) -> str | None:
    model_name = _clean_str(_as_dict(_as_dict(spec.get("model")).get("displayName")).get("value"))
    dl_name = _clean_str(
        _as_dict(_as_dict(_as_dict(spec.get("driveline")).get("content")).get("displayName")).get(
            "value"
        )
    )
    edition_name = _clean_str(
        _as_dict(_as_dict(spec.get("edition")).get("displayName")).get("value")
    )
    parts: list[str] = []
    if model_name:
        parts.append(model_name)
    if edition_name and edition_name.lower() not in (model_name or "").lower():
        parts.append(edition_name)
    if dl_name:
        # Avoid trailing "Fully electric" marketing suffix when already clear.
        cleaned_dl = re.sub(r"\s+fully\s+electric$", "", dl_name, flags=re.IGNORECASE).strip()
        if cleaned_dl:
            parts.append(cleaned_dl)
    return " ".join(parts) if parts else None


class VolvoAdapter:
    """Volvo Car USA GraphQL ``stockCars`` inventory and VIN-detail adapter."""

    id = "volvo"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        requires_relay=True,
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
        supports_vin_only_detail=True,
        unreported_fields=("pricing.advertised", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=(VOLVO_IMAGE_ORIGIN,),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=True,
        panel_allowed=True,
        max_requests_per_search=MAX_VOLVO_PAGES,
        max_retries=1,
        required_disclaimers=(_VOLVO_DISCLAIMER,),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=VOLVO_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 27),
        scope_label="participating Volvo retailers",
        notes=(
            "Read-only personal/non-commercial adapter querying www.volvocars.com/api/graphql "
            "(through the Cloudflare relay when configured because Volvo's Akamai edge denies "
            "Google Cloud egress) stockCars with the public site-navigation client identifier, "
            "cached for 1 hour, hotlink-only studio renders from wizz.volvocars.com, and direct "
            "links to each vehicle's volvocars.com listing."
        ),
    )

    def __init__(
        self,
        *,
        page_size: int = DEFAULT_VOLVO_PAGE_SIZE,
        client_name: str = DEFAULT_VOLVO_CLIENT_NAME,
        client_key: str = DEFAULT_VOLVO_CLIENT_KEY,
        relay: UpstreamRelay | None = None,
        clock: Clock | None = None,
    ) -> None:
        if not 1 <= page_size <= MAX_VOLVO_PAGE_SIZE:
            raise ValueError(
                f"Volvo stockCars page_size must be between 1 and {MAX_VOLVO_PAGE_SIZE}."
            )
        self._page_size = page_size
        self._relay = relay
        self._clock: Clock = clock or SystemClock()
        self._headers: dict[str, str] = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "apollographql-client-name": client_name,
            "federated-graph-client-name": client_name,
            "federated-graph-client-key": client_key,
        }
        if relay is not None:
            self._headers[RELAY_KEY_HEADER] = relay.key

    @classmethod
    def from_settings(cls, cfg: Settings, *, clock: Clock | None = None) -> VolvoAdapter:
        """Build from application Settings (per-adapter page size and relay settings)."""
        return cls(
            page_size=cfg.page_size_for(cls.id, DEFAULT_VOLVO_PAGE_SIZE),
            relay=UpstreamRelay.from_settings(cfg),
            clock=clock,
        )

    def _graphql_url(self) -> str:
        if self._relay is not None:
            return f"{self._relay.url}{VOLVO_RELAY_PATH}"
        return VOLVO_GRAPHQL_URL

    def _search_request(self, q: AdapterQuery, *, skip: int) -> UpstreamRequest:
        if q.geo is None or q.geo.lat is None or q.geo.lon is None:
            raise ValueError("VolvoAdapter requires resolved ZIP geo coordinates.")
        model_key = q.model.upstream.get("modelKey")
        if not model_key:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Volvo upstream 'modelKey'.")
        radius = min(max(1, q.radius_mi), self.capabilities.max_radius)

        return UpstreamRequest(
            method="POST",
            url=self._graphql_url(),
            headers=dict(self._headers),
            json_body={
                "operationName": "VolvoStockCarsSearch",
                "query": _STOCK_CARS_SEARCH_QUERY,
                "variables": {
                    "locale": "en-US",
                    "filter": {
                        "take": self._page_size,
                        "skip": skip,
                        "referenceLocation": {"lat": q.geo.lat, "lon": q.geo.lon},
                        "sort": {
                            "field": "dealerLocation",
                            "lat": q.geo.lat,
                            "lon": q.geo.lon,
                            "desc": False,
                        },
                        "filter": {
                            "value": {
                                "marketCode": {"value": {"value": "US"}},
                                "distributionChannelType": {"value": {"value": "StockCar"}},
                                "engineType": {"value": {"value": "BEV"}},
                                "modelKey": {"value": {"value": model_key}},
                                "available": {"value": {"value": True}},
                                "dealerLocation": {
                                    "value": {
                                        "value": {
                                            "lat": q.geo.lat,
                                            "lon": q.geo.lon,
                                            "distance": radius,
                                            "uom": "mi",
                                        }
                                    }
                                },
                            }
                        },
                    },
                },
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, skip=0)]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        sc = self._extract_stock_cars_root(first)
        total_count = _int_or_none(_as_dict(sc.get("metadata")).get("totalHits")) or 0
        if total_count <= self._page_size:
            return []
        total_pages = math.ceil(total_count / self._page_size)
        cap = min(total_pages, max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        return [
            self._search_request(q, skip=(page - 1) * self._page_size) for page in range(2, cap + 1)
        ]

    @staticmethod
    def _extract_stock_cars_root(resp: UpstreamResponse) -> dict[str, Any]:
        _check_not_challenge(resp)
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Volvo stockCars response must be a JSON object.")
        data = payload.get("data")
        sc = data.get("stockCars") if isinstance(data, dict) else None
        if not isinstance(sc, dict):
            if payload.get("errors"):
                raise UpstreamPayloadError("Volvo stockCars returned a GraphQL error.")
            raise UpstreamPayloadError("Volvo response missing 'data.stockCars'.")
        return sc

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1
        expected_model_key = q.model.upstream.get("modelKey")

        for idx, resp in enumerate(responses):
            try:
                sc = self._extract_stock_cars_root(resp)
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            if idx == 0:
                total_reported = _int_or_none(_as_dict(sc.get("metadata")).get("totalHits"))
                if total_reported and total_reported > 0:
                    total_pages = max(1, math.ceil(total_reported / self._page_size))

            hits = sc.get("hits")
            if hits is None:
                continue
            if not isinstance(hits, list):
                if idx == 0:
                    raise UpstreamPayloadError("Volvo 'stockCars.hits' is not a list.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            for hit in hits:
                if not isinstance(hit, dict):
                    continue
                parsed_v = self._parse_vehicle(
                    _as_dict(hit.get("vehicle")),
                    model_slug=q.model.slug,
                    expected_model_key=expected_model_key,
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

    def _parse_vehicle(
        self,
        veh: dict[str, Any],
        *,
        model_slug: str | None,
        expected_model_key: str | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        if not veh:
            return None
        avail_obj = _as_dict(veh.get("availability"))
        if avail_obj.get("available") is False:
            return None

        spec = _as_dict(veh.get("specification"))
        if not _is_bev(spec):
            return None

        actual_model_key = _clean_str(_as_dict(spec.get("model")).get("key"))
        if (
            expected_model_key
            and actual_model_key
            and actual_model_key.lower() != expected_model_key.lower()
        ):
            return None

        raw_vin = veh.get("vin")
        if raw_vin is None or (isinstance(raw_vin, str) and not raw_vin.strip()):
            # Pre-production factory allocations carry no VIN until assigned; skip quietly.
            return None
        vin = normalize_vin(raw_vin if isinstance(raw_vin, str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(raw_vin)))
            return None

        car_key = _as_dict(spec.get("carKeyExpanded"))
        comm_my = _as_dict(spec.get("commercialModelYear"))
        # Prefer commercialModelYear (matches the US retail MY & VIN 10th-char year; carKeyExpanded
        # can reflect a later engineering cycle year on carryover EX30 builds).
        year = _int_or_none(comm_my.get("name")) or _int_or_none(car_key.get("modelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        dt_code, dt_label = _parse_drivetrain(spec, drift)
        avail_status, avail_label, avail_date = _parse_availability(
            _as_dict(veh.get("order")), today=self._clock.now().date()
        )
        msrp = _extract_msrp(veh.get("pricePerMarket"))

        color_content = _as_dict(_as_dict(spec.get("color")).get("content"))
        ext_color = _clean_str(_as_dict(color_content.get("displayName")).get("value"))
        ext_base_raw = _clean_str(
            _as_dict(color_content.get("baseColor")).get("value")
        ) or _clean_str(_as_dict(color_content.get("baseColour")).get("value"))
        ext_generic = title_case(ext_base_raw)
        ext_hex = normalize_hex_color(_clean_str(_as_dict(color_content.get("hex")).get("value")))

        uph_content = _as_dict(_as_dict(spec.get("upholstery")).get("content"))
        int_color = _clean_str(_as_dict(uph_content.get("displayName")).get("value"))
        int_hex = normalize_hex_color(_clean_str(_as_dict(uph_content.get("hex")).get("value")))

        dealer_obj = _as_dict(veh.get("dealer"))
        dealer_code = _clean_str(dealer_obj.get("id"))
        dealer_name = _pick_localized(dealer_obj.get("names"), field="text") or _clean_str(
            dealer_obj.get("doingBusinessAs")
        )
        addr = _pick_address(dealer_obj.get("addresses"))
        loc = _as_dict(dealer_obj.get("location"))
        lat = _float_or_none(loc.get("lat"))
        lon = _float_or_none(loc.get("lon"))

        dealer: RawDealer | None = None
        if dealer_code or dealer_name:
            dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Volvo Retailer",
                address=_clean_str(addr.get("addressLine1")),
                city=_clean_str(addr.get("city")),
                state=_normalize_state(addr.get("district"), drift),
                zip=_zip5(addr.get("postalCode")),
                lat=lat,
                lon=lon,
            )

        distance_miles: float | None = None
        closest = _as_dict(veh.get("closestDealer"))
        dist_km = _float_or_none(closest.get("distance"))
        if dist_km is not None and dist_km >= 0:
            distance_miles = round(dist_km / _KM_PER_MILE, 2)

        vehicle_id = _clean_str(veh.get("id"))
        effective_slug = model_slug or (
            _MODEL_KEY_TO_SLUG.get(actual_model_key.lower()) if actual_model_key else None
        )
        detail_ref = (
            encode_detail_ref(
                model_slug=effective_slug,
                model_year=year,
                dealer_code=dealer_code,
            )
            if effective_slug
            else None
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=_build_model_variant(spec),
            trim=_clean_str(_as_dict(_as_dict(spec.get("trim")).get("displayName")).get("value")),
            exterior_color=ext_color,
            exterior_generic_color=ext_generic,
            exterior_swatch_hex=ext_hex,
            interior_color=int_color,
            interior_swatch_hex=int_hex,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=msrp,
            advertised_price=None,
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance_miles,
            upstream_days_on_lot=None,
            media=_extract_volvo_media(spec.get("visualizations")),
            links=Links(dealer_vehicle_page=_vdp_url(vehicle_id)),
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
            method="POST",
            url=self._graphql_url(),
            headers=dict(self._headers),
            json_body={
                "operationName": "VolvoStockCarDetail",
                "query": _STOCK_CAR_DETAIL_QUERY,
                "variables": {
                    "locale": "en-US",
                    "filter": {
                        "take": 2,
                        "skip": 0,
                        "filter": {
                            "value": {
                                "marketCode": {"value": {"value": "US"}},
                                "distributionChannelType": {"value": {"value": "StockCar"}},
                                "vin": {"value": {"value": norm_vin}},
                            }
                        },
                    },
                },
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
        fallback_slug = (model.slug if model else None) or (
            ref.get("model_slug") if isinstance(ref, dict) else None
        )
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
            _check_not_challenge(response)
            raise UpstreamStatusError(response.status_code)

        sc = self._extract_stock_cars_root(response)
        hits = sc.get("hits")
        if not isinstance(hits, list) or not hits or not isinstance(hits[0], dict):
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        veh = _as_dict(hits[0].get("vehicle"))
        returned_vin = normalize_vin(veh.get("vin") if isinstance(veh.get("vin"), str) else None)
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        spec = _as_dict(veh.get("specification"))
        actual_key = _clean_str(_as_dict(spec.get("model")).get("key"))
        inferred_slug = _MODEL_KEY_TO_SLUG.get(actual_key.lower()) if actual_key else None
        model_slug = fallback_slug or inferred_slug

        drift: list[DriftObservation] = []
        raw_vehicle = self._parse_vehicle(
            veh,
            model_slug=model_slug,
            expected_model_key=None,
            drift=drift,
        )
        if raw_vehicle is None:
            return ParsedDetail(
                vin=vin,
                model_slug=model_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=tuple(drift),
            )

        detail_media = _extract_volvo_detail_media(spec.get("visualizations"))
        items = self._build_detail_items(veh, spec, raw_vehicle)
        return ParsedDetail(
            vin=vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=raw_vehicle.links,
            media=detail_media,
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self, veh: dict[str, Any], spec: dict[str, Any], raw_vehicle: RawVehicle
    ) -> list[DetailItem]:
        """Build detail items in closed section order without empty or placeholder entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cleaned_label = _clean_str(label)
            cleaned_val = _clean_str(value)
            if not cleaned_label or not cleaned_val:
                return
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

        def add_lines(section: Any, label: str, entries: Any) -> None:
            if not isinstance(entries, list):
                return
            kept: list[str] = []
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                name = _clean_str(
                    _as_dict(_as_dict(entry.get("content")).get("displayName")).get("value")
                )
                if name and name not in kept:
                    kept.append(name)
            if kept:
                items.append(DetailItem(section=section, label=label, value="\n".join(kept)))

        # 1. Pricing
        if raw_vehicle.msrp is not None:
            add("Pricing", "MSRP", format_currency(raw_vehicle.msrp))

        # 2. Performance
        tech = _as_dict(spec.get("technicalData"))
        add(
            "Performance",
            "Horsepower",
            _clean_str(_as_dict(tech.get("horsepowerTotal")).get("formatted")),
        )

        # 3. Drivetrain & range
        if raw_vehicle.drivetrain != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
        dl_name = _clean_str(
            _as_dict(
                _as_dict(_as_dict(spec.get("driveline")).get("content")).get("displayName")
            ).get("value")
        )
        add("Drivetrain & range", "Powertrain", dl_name)
        add(
            "Drivetrain & range",
            "Estimated Electric Range",
            _clean_str(_as_dict(tech.get("electricRange")).get("formatted")),
        )
        engine_content = _as_dict(_as_dict(spec.get("engine")).get("content"))
        add(
            "Drivetrain & range",
            "Fuel",
            _clean_str(_as_dict(engine_content.get("fuelType")).get("formatted")),
        )

        # 4. Options & packages
        add_lines("Options & packages", "Packages", spec.get("packages"))
        add_lines("Options & packages", "Installed Options", spec.get("options"))
        add_lines("Options & packages", "Included Features", spec.get("features"))

        # 5. Order & production
        pno = _as_dict(spec.get("pno"))
        add("Order & production", "Model Code", _clean_str(pno.get("pno12")))
        add(
            "Order & production",
            "Exterior Color Code",
            _clean_str(_as_dict(spec.get("color")).get("code")),
        )
        add(
            "Order & production",
            "Interior Color Code",
            _clean_str(_as_dict(spec.get("upholstery")).get("code")),
        )

        # 6. Logistics
        if raw_vehicle.availability_status != "UNKNOWN":
            add("Logistics", "Inventory Status", raw_vehicle.availability_label)
        if raw_vehicle.availability_date is not None:
            add("Logistics", "Estimated Delivery", format_date(raw_vehicle.availability_date))

        # 7. Dealer
        if raw_vehicle.dealer is not None:
            add("Dealer", "Retailer Name", raw_vehicle.dealer.name)
            add("Dealer", "Retailer Code", raw_vehicle.dealer.raw_code)
            dealer_obj = _as_dict(veh.get("dealer"))
            add("Dealer", "Partner Code", _clean_str(dealer_obj.get("parmaPartnerCode")))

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
