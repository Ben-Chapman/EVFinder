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

"""Audi omnigraph StockCarSearch inventory and VIN-detail adapter (MFR-AUD, UPS-001, UPS-010)."""

from __future__ import annotations

import html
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

OMNIGRAPH_URL = "https://omnigraph.audi.com/graphql"
MAX_AUDI_PAGE_SIZE = 200
DEFAULT_AUDI_PAGE_SIZE = 48

_APOLLO_HEADERS: dict[str, str] = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "apollographql-client-name": "audiusa",
    "apollographql-client-version": "1.0.0",
}

_SEARCH_IMAGE_IDS: tuple[str, ...] = ("sc5c01", "sc4c03", "sc4c11")
_DETAIL_IMAGE_IDS: tuple[str, ...] = ("sc5c01", "sc4c03", "sc4c11", "sc4c14")
_AUDI_MEDIA_HOST = "mediaservice.audi.com"
_AUDI_RENDER_WIDTHS: tuple[int, ...] = (480, 640, 960, 1280)
_AUDI_DEFAULT_WIDTH = 960
_SENTINEL_MAX_YEAR = 2080

_TITLE_PREFIX_RE = re.compile(r"^\d{4}\s+Audi\s+", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_DUP_HP_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*hp\s+hp\b", re.IGNORECASE)

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})

_CARLINE_TO_SLUG: dict[str, str] = {
    "a6etron": "a6-sportback-etron",
    "a6sbetron": "a6-sportback-etron",
    "s6etron": "s6-sportback-etron",
    "s6sbetron": "s6-sportback-etron",
    "etrongt": "etron-gt",
    "setrongt": "etron-gt",
    "rsetrongt": "rs-etron-gt",
    "rsetrongtperformance": "rs-etron-gt",
    "q4": "q4-etron",
    "q4etron": "q4-etron",
    "q4sbetron": "q4-etron",
    "q6etron": "q6-etron",
    "q6sbetron": "q6-sportback-etron",
    "sq6etron": "sq6-etron",
    "sq6sbetron": "sq6-sportback-etron",
    "q8etron": "q8-etron",
    "q8sbetron": "q8-etron",
    "sq8etron": "sq8-etron",
    "sq8sbetron": "sq8-etron",
}

_DRIVETRAIN_MAP: dict[str, tuple[Drivetrain, str]] = {
    "QUATTRO®": ("AWD", "quattro®"),
    "QUATTRO": ("AWD", "quattro"),
    "AWD": ("AWD", "All Wheel Drive"),
    "ALL WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "ALL-WHEEL DRIVE": ("AWD", "All Wheel Drive"),
    "RWD": ("RWD", "Rear Wheel Drive"),
    "REAR WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "REAR-WHEEL DRIVE": ("RWD", "Rear Wheel Drive"),
    "FWD": ("FWD", "Front Wheel Drive"),
    "FRONT WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
    "FRONT-WHEEL DRIVE": ("FWD", "Front Wheel Drive"),
}

_STOCK_CAR_SEARCH_QUERY = """
query StockCarSearch(
  $stockIdentifier: StockIdentifierInput!,
  $searchParameter: StockCarSearchParameterInput,
  $groupIds: [String!],
  $imageIds: [String!]
) {
  stockCarSearch(
    stockIdentifier: $stockIdentifier
    searchParameter: $searchParameter
  ) {
    resultNumber
    results {
      sort { id direction }
      paging { limit offset }
      cars {
        geoDistance { unitText value { formatted number } }
        stockCar {
          id
          vin
          weblink
          titleText
          subtitleText
          cartypeText
          driveText
          gearText
          commissionNumber
          model { name salesModelyear id { code } }
          modelInfo { modelyear genericModel { code text } }
          carline { id name }
          dealer { id name region }
          carPrices { label type price { value valueAsText formattedValue } }
          salesInfo {
            availableFromDateInfo { type value }
            orderStatusText
            saleOrderTypeText
          }
          colorInfo {
            exteriorColor { colorInfo { text } baseColorInfo { code text } }
            interiorColor { colorInfo { text } baseColorInfo { code text } }
          }
          engineInfo { fuel { code text } }
          images(groupIds: $groupIds, imageIds: $imageIds) {
            url
            type
            mimeType
            id { group image }
          }
        }
      }
    }
  }
}
""".strip()

_STOCK_CAR_DETAIL_QUERY = """
query StockCarSearch(
  $stockIdentifier: StockIdentifierInput!,
  $searchParameter: StockCarSearchParameterInput,
  $groupIds: [String!],
  $imageIds: [String!]
) {
  stockCarSearch(
    stockIdentifier: $stockIdentifier
    searchParameter: $searchParameter
  ) {
    resultNumber
    results {
      cars {
        stockCar {
          id
          vin
          weblink
          commissionNumber
          titleText
          subtitleText
          cartypeText
          driveText
          gearText
          carline { id name }
          model { id { year code } name salesModelyear }
          modelInfo { modelyear genericModel { code text } }
          dealer { id name region }
          carPrices { label type price { value valueAsText formattedValue } }
          preUse { text }
          descriptionByDealer
          colorInfo {
            exteriorColor {
              label
              colorInfo { text code }
              baseColorInfo { text code }
              imageUrl
            }
            interiorColor {
              label
              colorInfo { text code }
              baseColorInfo { text code }
              imageUrl
            }
          }
          images(groupIds: $groupIds, imageIds: $imageIds) {
            id { group image }
            type
            mimeType
            url
          }
          salesInfo {
            availableFromDateInfo { type value }
            orderStatusText
            saleOrderTypeText
          }
          dynamicAttributes { id value }
          manufacturerSpecificItems {
            ... on StockCarManufacturerAudi {
              cdbItems { id value textInfos { id value } }
              cdbCategories {
                id
                label
                categories {
                  id
                  label
                  features {
                    text
                    featureType
                    prNumber { class }
                    textInfos { name details benefits }
                  }
                }
              }
            }
          }
          techDataGroups {
            id
            label
            techDataList { id text label }
          }
          engineInfo { fuel { code text } }
        }
      }
    }
  }
}
""".strip()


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


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _strip_html(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    no_tags = _HTML_TAG_RE.sub(" ", raw)
    unescaped = html.unescape(no_tags)
    return _clean_str(unescaped)


def _extract_model_variant(title_text: str | None) -> str | None:
    cleaned = _clean_str(title_text)
    if not cleaned:
        return None
    stripped = _TITLE_PREFIX_RE.sub("", cleaned).strip()
    return stripped or None


def _infer_audi_model_slug(sc: dict[str, Any]) -> str | None:
    carline = sc.get("carline")
    if isinstance(carline, dict):
        cid = _clean_str(carline.get("id"))
        if cid and cid.lower() in _CARLINE_TO_SLUG:
            return _CARLINE_TO_SLUG[cid.lower()]

    variant = (_extract_model_variant(_clean_str(sc.get("titleText"))) or "").lower()
    if "rs e-tron gt" in variant:
        return "rs-etron-gt"
    if "e-tron gt" in variant:
        return "etron-gt"
    if "sq6 sportback" in variant:
        return "sq6-sportback-etron"
    if "sq6" in variant:
        return "sq6-etron"
    if "q6 sportback" in variant:
        return "q6-sportback-etron"
    if "q6" in variant:
        return "q6-etron"
    if "s6" in variant and "e-tron" in variant:
        return "s6-sportback-etron"
    if "a6" in variant and "e-tron" in variant:
        return "a6-sportback-etron"
    if "sq8" in variant and "e-tron" in variant:
        return "sq8-etron"
    if "q8" in variant and "e-tron" in variant:
        return "q8-etron"
    if "q4" in variant:
        return "q4-etron"
    return None


def _extract_prices(car_prices: Any) -> tuple[float | None, float | None]:
    """Return ``(msrp, advertised_price)`` from Audi ``carPrices`` entries (MFR-AUD, RES-001)."""
    if not isinstance(car_prices, list):
        return None, None
    by_type: dict[str, float] = {}
    for entry in car_prices:
        if not isinstance(entry, dict):
            continue
        p_type = entry.get("type")
        price_obj = entry.get("price")
        if not isinstance(p_type, str) or not isinstance(price_obj, dict):
            continue
        val = _positive_float(price_obj.get("value"))
        if val is not None:
            by_type[p_type] = val

    msrp = by_type.get("list")
    # Audi VLP prefers `sale` (MSRP + dealerDiscount), falling back to `dealerPrice`.
    advertised = by_type.get("sale")
    if advertised is None:
        advertised = by_type.get("dealerPrice")
    return msrp, advertised


def _parse_audi_date(sales_info: dict[str, Any]) -> date | None:
    af = sales_info.get("availableFromDateInfo")
    if not isinstance(af, dict):
        return None
    parsed = parse_iso_date(_clean_str(af.get("value")))
    if parsed is not None and parsed.year >= _SENTINEL_MAX_YEAR:
        return None
    return parsed


def _parse_audi_status(
    sales_info: dict[str, Any], drift: list[DriftObservation]
) -> tuple[AvailabilityStatus, str]:
    order_status = _clean_str(sales_info.get("orderStatusText"))
    sale_order_type = _clean_str(sales_info.get("saleOrderTypeText"))
    raw = order_status
    if not raw and sale_order_type:
        raw = sale_order_type.replace("-", " ").replace("_", " ")

    if not raw:
        af = sales_info.get("availableFromDateInfo")
        if isinstance(af, dict) and (_clean_str(af.get("value")) or "").lower() == "immediately":
            return "IN_STOCK", "Available Now"
        return "UNKNOWN", "Unknown"

    label = title_case(raw) or raw
    low = raw.lower()
    if any(
        tok in low
        for tok in ("dealer stock", "in stock", "avbl -", "available inventory", "held -")
    ):
        return "IN_STOCK", label
    if any(
        tok in low
        for tok in (
            "transit",
            "intransit",
            "port",
            "inland",
            "ship -",
            "deliverable inventory",
            "at sea",
        )
    ):
        return "IN_TRANSIT", label
    if any(tok in low for tok in ("factory", "production", "dealer order", "allocated")):
        return "IN_PRODUCTION", label

    drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=raw))
    return "UNKNOWN", label


def _parse_audi_drivetrain(
    drive_text: str | None, drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    cleaned = _clean_str(drive_text)
    if not cleaned:
        return "UNKNOWN", "Unknown"
    upper = cleaned.upper()
    if upper in _DRIVETRAIN_MAP:
        return _DRIVETRAIN_MAP[upper]
    if "QUATTRO" in upper or "ALL-WHEEL" in upper or "ALL WHEEL" in upper or "AWD" in upper:
        label = cleaned if "quattro" in cleaned.lower() else "All Wheel Drive"
        return "AWD", label
    if "REAR-WHEEL" in upper or "REAR WHEEL" in upper or "RWD" in upper:
        return "RWD", "Rear Wheel Drive"
    if "FRONT-WHEEL" in upper or "FRONT WHEEL" in upper or "FWD" in upper:
        return "FWD", "Front Wheel Drive"

    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=cleaned))
    return "UNKNOWN", title_case(cleaned) or cleaned


def _audi_render_url(url: str, width: int) -> str:
    parsed = urlsplit(url)
    params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in {"wid", "mimetype"}
    ]
    params.extend([("wid", str(width)), ("mimetype", "image/webp")])
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params, safe="/"), ""))


def _normalize_audi_render(raw_url: Any) -> tuple[str | None, list[MediaVariant] | None]:
    url = normalize_https_url(raw_url if isinstance(raw_url, str) else None)
    if not url:
        return None, None
    parsed = urlsplit(url)
    if (parsed.hostname or "").lower() == _AUDI_MEDIA_HOST and parsed.path.startswith(
        "/media/fast/"
    ):
        variants = [
            MediaVariant(width=w, url=_audi_render_url(url, w)) for w in _AUDI_RENDER_WIDTHS
        ]
        return _audi_render_url(url, _AUDI_DEFAULT_WIDTH), variants
    return url, None


def _extract_render_entries(images: Any) -> list[tuple[str, str]]:
    """Return ``(image_id, https_url)`` pairs strictly from ``renderImagesPNG`` (MFR-AUD)."""
    if not isinstance(images, list):
        return []
    renders: list[tuple[str, str]] = []
    for img in images:
        if not isinstance(img, dict):
            continue
        id_obj = img.get("id")
        group = id_obj.get("group") if isinstance(id_obj, dict) else None
        img_id = id_obj.get("image") if isinstance(id_obj, dict) else ""
        if group != "renderImagesPNG":
            continue
        url = normalize_https_url(img.get("url") if isinstance(img.get("url"), str) else None)
        if url:
            renders.append((str(img_id or ""), url))
    return renders


def _extract_audi_media(images: Any) -> Media:
    renders = _extract_render_entries(images)
    if not renders:
        return Media(hotlink_only=True)
    by_id = {img_id: url for img_id, url in renders if img_id}
    hero_raw = by_id.get("sc5c01") or renders[0][1]
    profile_raw = by_id.get("sc4c03") if by_id.get("sc4c03") != hero_raw else None

    hero_url, hero_variants = _normalize_audi_render(hero_raw)
    profile_url, profile_variants = (
        _normalize_audi_render(profile_raw) if profile_raw else (None, None)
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


def _extract_audi_detail_media(images: Any) -> DetailMedia | None:
    base = _extract_audi_media(images)
    if base.primary is None:
        return None
    renders = _extract_render_entries(images)
    seen: set[str] = {base.primary.url}
    angles: list[str] = []
    for _img_id, raw_url in renders:
        norm_url, _ = _normalize_audi_render(raw_url)
        if norm_url and norm_url not in seen:
            seen.add(norm_url)
            angles.append(norm_url)
    return DetailMedia(
        primary=base.primary,
        angles=angles or None,
        hotlink_only=True,
    )


class AudiAdapter:
    """Pure Audi omnigraph StockCarSearch adapter implementing UPS-001."""

    id = "audi"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=True,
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
        supports_vin_only_detail=True,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=("https://mediaservice.audi.com",),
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
        terms_url="https://www.audiusa.com/en/legal/terms-of-service/",
        terms_reviewed_at=date(2026, 12, 8),
    )

    def __init__(self, *, page_size: int = DEFAULT_AUDI_PAGE_SIZE) -> None:
        if not 1 <= page_size <= MAX_AUDI_PAGE_SIZE:
            raise ValueError(
                f"Audi StockCarSearch page_size must be between 1 and {MAX_AUDI_PAGE_SIZE} (MFR-AUD)."
            )
        self._page_size = page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> AudiAdapter:
        """Build from application Settings (per-adapter page size override)."""
        return cls(page_size=cfg.page_size_for(cls.id, DEFAULT_AUDI_PAGE_SIZE))

    def _search_request(self, q: AdapterQuery, *, offset: int) -> UpstreamRequest:
        if q.geo is None or q.geo.lat is None or q.geo.lon is None:
            raise ValueError("AudiAdapter requires resolved ZIP geo coordinates (MFR-AUD).")
        carline = q.model.upstream.get("carline")
        code = q.model.upstream.get("code")
        if not carline and not code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Audi upstream code.")

        criteria: list[dict[str, Any]] = []
        if carline:
            criteria.append({"id": "carline", "items": [carline]})
        else:
            criteria.append({"id": "model-range", "items": [code]})
        criteria.append({"id": "stat-import", "items": ["AGC_USA_JDP"]})
        if q.years:
            criteria.append({"id": "sales-model-year", "items": [str(y) for y in q.years]})
        criteria.append({"id": "sold-order", "items": ["no"]})

        return UpstreamRequest(
            method="POST",
            url=OMNIGRAPH_URL,
            headers=dict(_APOLLO_HEADERS),
            json_body={
                "operationName": "StockCarSearch",
                "query": _STOCK_CAR_SEARCH_QUERY,
                "variables": {
                    "stockIdentifier": {
                        "marketIdentifier": {"brand": "A", "country": "us", "language": "en"},
                        "stockCarsType": "NEW",
                    },
                    "searchParameter": {
                        "geo": {
                            "latitude": q.geo.lat,
                            "longitude": q.geo.lon,
                            "maxDistance": min(q.radius_mi, self.capabilities.max_radius),
                        },
                        "paging": {"limit": self._page_size, "offset": offset},
                        "sort": {"id": "BY_DISTANCE", "direction": "ASC"},
                        "criteria": criteria,
                    },
                    "groupIds": ["renderImagesPNG"],
                    "imageIds": list(_SEARCH_IMAGE_IDS),
                },
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, offset=0)]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        scs = self._extract_search_root(first)
        total_count = _int_or_none(scs.get("resultNumber")) or 0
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

    @staticmethod
    def _extract_search_root(resp: UpstreamResponse) -> dict[str, Any]:
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Audi StockCarSearch response must be a JSON object.")
        data = payload.get("data")
        scs = data.get("stockCarSearch") if isinstance(data, dict) else None
        if not isinstance(scs, dict):
            if payload.get("errors"):
                raise UpstreamPayloadError("Audi StockCarSearch returned a GraphQL error.")
            raise UpstreamPayloadError("Audi response missing 'data.stockCarSearch'.")
        return scs

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        total_reported: int | None = None
        total_pages = 1
        expected_carline = q.model.upstream.get("carline")

        for idx, resp in enumerate(responses):
            try:
                scs = self._extract_search_root(resp)
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            if idx == 0:
                total_reported = _int_or_none(scs.get("resultNumber"))
                if total_reported and total_reported > 0:
                    total_pages = max(1, math.ceil(total_reported / self._page_size))

            results = scs.get("results")
            if results is None:
                continue
            if not isinstance(results, dict):
                if idx == 0:
                    raise UpstreamPayloadError("Audi 'stockCarSearch.results' is not an object.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            cars = results.get("cars")
            if cars is None:
                continue
            if not isinstance(cars, list):
                if idx == 0:
                    raise UpstreamPayloadError("Audi 'results.cars' is not a list.")
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            for entry in cars:
                if not isinstance(entry, dict):
                    continue
                parsed_v = self._parse_car_entry(
                    entry,
                    model_slug=q.model.slug,
                    expected_carline=expected_carline,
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

    def _parse_car_entry(
        self,
        entry: dict[str, Any],
        *,
        model_slug: str | None,
        expected_carline: str | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        sc = entry.get("stockCar")
        if not isinstance(sc, dict):
            return None

        if expected_carline:
            carline_obj = sc.get("carline")
            actual_carline = (
                _clean_str(carline_obj.get("id")) if isinstance(carline_obj, dict) else None
            )
            if actual_carline and actual_carline.lower() != expected_carline.lower():
                return None

        vin = normalize_vin(sc.get("vin") if isinstance(sc.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(sc.get("vin"))))
            return None

        model_obj = _as_dict(sc.get("model"))
        model_info = _as_dict(sc.get("modelInfo"))
        model_id_obj = _as_dict(model_obj.get("id"))
        year = (
            _int_or_none(model_obj.get("salesModelyear"))
            or _int_or_none(model_info.get("modelyear"))
            or _int_or_none(model_id_obj.get("year"))
        )
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        sales_info = _as_dict(sc.get("salesInfo"))
        avail_date = _parse_audi_date(sales_info)
        avail_status, avail_label = _parse_audi_status(sales_info, drift)
        dt_code, dt_label = _parse_audi_drivetrain(_clean_str(sc.get("driveText")), drift)

        msrp, advertised = _extract_prices(sc.get("carPrices"))

        color_info = _as_dict(sc.get("colorInfo"))
        ext_block = _as_dict(color_info.get("exteriorColor"))
        int_block = _as_dict(color_info.get("interiorColor"))
        ext_ci = _as_dict(ext_block.get("colorInfo"))
        ext_base = _as_dict(ext_block.get("baseColorInfo"))
        int_ci = _as_dict(int_block.get("colorInfo"))

        dealer_obj = _as_dict(sc.get("dealer"))
        dealer_code = _clean_str(dealer_obj.get("id"))
        dealer_name = _clean_str(dealer_obj.get("name"))
        dealer: RawDealer | None = None
        if dealer_code or dealer_name:
            dealer = RawDealer(
                raw_code=dealer_code,
                name=dealer_name or "Audi Dealer",
            )

        distance: float | None = None
        geo_dist = _as_dict(entry.get("geoDistance"))
        val_obj = _as_dict(geo_dist.get("value"))
        if val_obj:
            dist_num = _float_or_none(val_obj.get("number"))
            if dist_num is None:
                dist_num = _float_or_none(val_obj.get("formatted"))
            if dist_num is not None and dist_num >= 0:
                distance = round(dist_num, 2)

        vdp_url = normalize_https_url(
            sc.get("weblink") if isinstance(sc.get("weblink"), str) else None
        )
        effective_slug = model_slug or _infer_audi_model_slug(sc)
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
            model_variant=_extract_model_variant(_clean_str(sc.get("titleText"))),
            trim=_clean_str(sc.get("subtitleText")),
            exterior_color=_clean_str(ext_ci.get("text")),
            exterior_generic_color=_clean_str(ext_base.get("text")),
            exterior_swatch_hex=None,
            interior_color=_clean_str(int_ci.get("text")),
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
            media=_extract_audi_media(sc.get("images")),
            links=Links(dealer_vehicle_page=vdp_url),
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
            url=OMNIGRAPH_URL,
            headers=dict(_APOLLO_HEADERS),
            json_body={
                "operationName": "StockCarSearch",
                "query": _STOCK_CAR_DETAIL_QUERY,
                "variables": {
                    "stockIdentifier": {
                        "stockCarsType": "NEW",
                        "marketIdentifier": {
                            "language": "en",
                            "country": "us",
                            "brand": "A",
                        },
                    },
                    "searchParameter": {
                        "paging": {"limit": 2, "offset": 0},
                        "criteria": [
                            {"id": "stat-import", "items": ["AGC_USA_JDP"]},
                            {"id": "t_vin", "items": [norm_vin]},
                        ],
                    },
                    "groupIds": ["renderImagesPNG"],
                    "imageIds": list(_DETAIL_IMAGE_IDS),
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
            raise UpstreamStatusError(response.status_code)

        scs = self._extract_search_root(response)
        results = scs.get("results")
        cars = results.get("cars") if isinstance(results, dict) else None
        if not isinstance(cars, list) or not cars or not isinstance(cars[0], dict):
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        first_entry = cars[0]
        sc = first_entry.get("stockCar")
        if not isinstance(sc, dict):
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        returned_vin = normalize_vin(sc.get("vin") if isinstance(sc.get("vin"), str) else None)
        if returned_vin and returned_vin != vin:
            return ParsedDetail(
                vin=vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        model_slug = fallback_slug or _infer_audi_model_slug(sc)
        drift: list[DriftObservation] = []
        raw_vehicle = self._parse_car_entry(
            first_entry,
            model_slug=model_slug,
            expected_carline=None,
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

        detail_media = _extract_audi_detail_media(sc.get("images"))
        items = self._build_detail_items(sc, raw_vehicle)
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

    def _build_detail_items(self, sc: dict[str, Any], raw_vehicle: RawVehicle) -> list[DetailItem]:
        """Build DET-003 items in closed section order without empty or placeholder entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cleaned_label = _clean_str(label)
            cleaned_val = _clean_str(value)
            if not cleaned_label or not cleaned_val:
                return
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

        def add_lines(section: Any, label: str, lines: list[str]) -> None:
            """Add one item whose value is one cleaned, deduped line per option (#7)."""
            cleaned_label = _clean_str(label)
            if not cleaned_label:
                return
            kept: list[str] = []
            for line in lines:
                cleaned = _clean_str(line)
                if cleaned and cleaned not in kept:
                    kept.append(cleaned)
            if kept:
                items.append(
                    DetailItem(section=section, label=cleaned_label, value="\n".join(kept))
                )

        # 1. Pricing
        if raw_vehicle.msrp is not None:
            add("Pricing", "MSRP", format_currency(raw_vehicle.msrp))
        car_prices = sc.get("carPrices")
        if isinstance(car_prices, list):
            for entry in car_prices:
                if not isinstance(entry, dict):
                    continue
                if entry.get("type") == "dealerDiscount" and isinstance(entry.get("price"), dict):
                    disc = _float_or_none(entry["price"].get("value"))
                    if disc is not None and disc != 0:
                        add("Pricing", "Dealer Discount", format_currency(disc))
        if raw_vehicle.advertised_price is not None and (
            raw_vehicle.msrp is None or raw_vehicle.advertised_price != raw_vehicle.msrp
        ):
            add("Pricing", "Sale Price", format_currency(raw_vehicle.advertised_price))

        # Bucket techDataGroups into Performance, Drivetrain & range, and Specs & warranty.
        perf_rows: list[tuple[str, str]] = []
        range_rows: list[tuple[str, str]] = []
        spec_rows: list[tuple[str, str]] = []
        tech_groups = sc.get("techDataGroups")
        if isinstance(tech_groups, list):
            for grp in tech_groups:
                if not isinstance(grp, dict):
                    continue
                td_list = grp.get("techDataList")
                if not isinstance(td_list, list):
                    continue
                for td in td_list:
                    if not isinstance(td, dict):
                        continue
                    t_id = (_clean_str(td.get("id")) or "").lower()
                    t_label = _clean_str(td.get("label"))
                    t_text = _clean_str(td.get("text"))
                    if not t_label or not t_text:
                        continue
                    t_text = _DUP_HP_RE.sub(r"\1 hp", t_text)
                    low_label = t_label.lower()
                    if t_id in {"max_output", "horsepower", "power"} or "max. output" in low_label:
                        perf_rows.append(("Horsepower", t_text))
                    elif t_id in {"max_torque", "torque"} or "torque" in low_label:
                        perf_rows.append(("Torque", t_text))
                    elif t_id == "acceleration" or "0-60" in low_label or "0 - 60" in low_label:
                        perf_rows.append(("0-60 mph", t_text))
                    elif t_id in {"topspeed", "top_speed"} or "top speed" in low_label:
                        perf_rows.append(("Top Speed", t_text))
                    elif t_id == "engine_type" or "engine type" in low_label:
                        perf_rows.append(("Motor Type", t_text))
                    elif any(
                        kw in low_label or kw in t_id
                        for kw in ("battery", "range", "mpge", "charging", "charge")
                    ):
                        range_rows.append((t_label, t_text))
                    else:
                        spec_rows.append((t_label, t_text))

        # 2. Performance
        for lbl, val in perf_rows:
            add("Performance", lbl, val)

        # 3. Drivetrain & range
        if raw_vehicle.drivetrain != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
        engine_info = _as_dict(sc.get("engineInfo"))
        fuel_obj = _as_dict(engine_info.get("fuel"))
        add("Drivetrain & range", "Fuel", _clean_str(fuel_obj.get("text")))
        for lbl, val in range_rows:
            add("Drivetrain & range", lbl, val)

        # 4. Options & packages
        msi = sc.get("manufacturerSpecificItems")
        if isinstance(msi, dict):
            cdb_cats = msi.get("cdbCategories")
            if isinstance(cdb_cats, list):
                for cat in cdb_cats:
                    if not isinstance(cat, dict):
                        continue
                    cat_label = _clean_str(cat.get("label"))
                    if not cat_label:
                        continue
                    feats: list[str] = []
                    sub_cats = cat.get("categories")
                    if isinstance(sub_cats, list):
                        for sub in sub_cats:
                            if not isinstance(sub, dict):
                                continue
                            feat_list = sub.get("features")
                            if isinstance(feat_list, list):
                                for feat in feat_list:
                                    if isinstance(feat, dict):
                                        ft = _clean_str(feat.get("text"))
                                        if ft and ft not in feats:
                                            feats.append(ft)
                    if feats:
                        add_lines("Options & packages", cat_label, feats)

        # 5. Order & production
        add("Order & production", "Commission Number", _clean_str(sc.get("commissionNumber")))
        model_obj = _as_dict(sc.get("model"))
        model_id_obj = _as_dict(model_obj.get("id"))
        model_info = _as_dict(sc.get("modelInfo"))
        gen_model = _as_dict(model_info.get("genericModel"))
        add(
            "Order & production",
            "Model Code",
            _clean_str(model_id_obj.get("code")) or _clean_str(gen_model.get("code")),
        )
        color_info = _as_dict(sc.get("colorInfo"))
        ext_ci = _as_dict(_as_dict(color_info.get("exteriorColor")).get("colorInfo"))
        int_ci = _as_dict(_as_dict(color_info.get("interiorColor")).get("colorInfo"))
        add("Order & production", "Exterior Color Code", _clean_str(ext_ci.get("code")))
        add("Order & production", "Interior Color Code", _clean_str(int_ci.get("code")))
        cartype = _clean_str(sc.get("cartypeText"))
        if cartype and cartype.upper() not in {"N", "U"}:
            add("Order & production", "Body Type", cartype)

        # 6. Logistics
        if raw_vehicle.availability_status != "UNKNOWN":
            add("Logistics", "Inventory Status", raw_vehicle.availability_label)
        if raw_vehicle.availability_date is not None:
            add("Logistics", "Estimated Availability", format_date(raw_vehicle.availability_date))

        # 7. Specs & warranty
        for lbl, val in spec_rows:
            add("Specs & warranty", lbl, val)

        # 8. Dealer
        if raw_vehicle.dealer is not None:
            add("Dealer", "Dealer Name", title_case(raw_vehicle.dealer.name))
            add("Dealer", "Dealer Code", raw_vehicle.dealer.raw_code)
        add("Dealer", "Dealer Note", _strip_html(sc.get("descriptionByDealer")))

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
