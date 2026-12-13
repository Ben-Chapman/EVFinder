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

"""Subaru of America new-inventory and VIN-detail adapter (UPS-001, UPS-010).

Subaru's inventory API is keyed by retailer, not by ZIP. Every search is therefore two upstream
requests: a dealer lookup for the searcher ZIP (``/services/dealers/distances/by/zipcode``), then
one inventory POST for the retailers inside the searcher's radius. The dealer lookup is request 1
(``build_requests``); the inventory POST is emitted by ``next_requests`` once the in-radius dealer
set is known. No retailer inside the radius means no inventory request at all.
"""

from __future__ import annotations

import html
import math
import re
from datetime import date
from typing import Any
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
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import (
    format_currency,
    normalize_hex_color,
    normalize_https_url,
)
from evfinder.schemas.models import (
    DetailItem,
    DetailMedia,
    Drivetrain,
    Links,
    Media,
    MediaPrimary,
)
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

SUBARU_ORIGIN = "https://www.subaru.com"
SUBARU_DEALERS_URL = f"{SUBARU_ORIGIN}/services/dealers/distances/by/zipcode"
SUBARU_INVENTORY_URL = f"{SUBARU_ORIGIN}/services/graphql/retailerinventory/v2"
SUBARU_DETAIL_URL = f"{SUBARU_ORIGIN}/services/graphql/vehiclebyvin/details"
SUBARU_TERMS_URL = "https://www.subaru.com/support/terms-and-conditions.html"

# The dealer lookup returns dealers nearest-first; 500 comfortably spans the 250 mi maximum radius
# (the densest metro, New York, has 181 retailers inside 250 mi) in one response.
DEALER_LOOKUP_COUNT = 500
# Subaru honours itemsPerPage up to at least 500 and returns every row of a model in one page.
INVENTORY_PAGE_SIZE = 500

_SUBARU_IMAGE_HOST = "s7d1.scene7.com"
_WINDOW_STICKER_PATH_PREFIX = "/services/vehicles/windowsticker/"
_MAX_DETAIL_ANGLES = 12

# VIN-only detail has no catalog context: the payload's model code identifies the catalog model.
_MODEL_SLUG_BY_CODE = {"SOL": "solterra", "TSK": "trailseeker", "UNC": "uncharted"}

_SUBARU_MSRP_DISCLAIMER = (
    "The manufacturer's suggested retail prices (MSRP) listed exclude tax, title, license, "
    "registration fees, and destination and delivery charges. They are subject to change at any "
    "time without prior notice. Actual prices may vary because retailers are independent "
    "businesses free to sell at any price they choose."
)

_STICKER_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")
_MALFORMED_RECORD = "MALFORMED_RECORD"
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_AWD_TOKENS_RE = re.compile(r"all[- ]wheel|\bawd\b|dual[- ]motor", re.IGNORECASE)
_FWD_TOKENS_RE = re.compile(r"front[- ]wheel|\bfwd\b", re.IGNORECASE)


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    """Strip markup (Subaru embeds ``<sup>&reg;</sup>``), decode entities, collapse whitespace.

    Never use for URLs: unescaping would corrupt query parameters such as ``&reg=``.
    """
    if not isinstance(val, str):
        return None
    s = " ".join(html.unescape(_HTML_TAG_RE.sub("", val)).split())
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
    """Reject HTML (anti-bot/CDN error pages) before any JSON parsing."""
    ct = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ct = v.lower()
            break
    head = resp.body[:4096].decode("utf-8", errors="ignore")
    if "text/html" in ct or _HTML_DOC_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Subaru returned unexpected HTML body instead of JSON.")


def _rgb_hex(rgb: Any) -> str | None:
    if not isinstance(rgb, list) or len(rgb) != 3:
        return None
    channels: list[int] = []
    for c in rgb:
        n = _int_or_none(c)
        if n is None or not 0 <= n <= 255:
            return None
        channels.append(n)
    return normalize_hex_color("#{:02x}{:02x}{:02x}".format(*channels))


def _subaru_image_url(raw: Any) -> str | None:
    """Admit only HTTPS URLs hosted on Subaru's Scene7 image CDN."""
    url = normalize_https_url(raw.strip() if isinstance(raw, str) else None)
    if not url or (urlsplit(url).hostname or "").lower() != _SUBARU_IMAGE_HOST:
        return None
    return url


def _window_sticker_url(raw: Any) -> str | None:
    """Prefix Subaru's relative sticker path; only the documented sticker route is accepted."""
    path = raw.strip() if isinstance(raw, str) else ""
    if not path.startswith(_WINDOW_STICKER_PATH_PREFIX):
        return None
    if not _STICKER_TOKEN_RE.fullmatch(path[len(_WINDOW_STICKER_PATH_PREFIX) :]):
        return None
    return normalize_https_url(f"{SUBARU_ORIGIN}{path}")


def _is_unknown_vin_500(resp: UpstreamResponse) -> bool:
    """True only for Subaru's AEM error page on an unlisted VIN (observed 2026-12-13).

    Live: HTTP 500, ``text/html``, the AEM Cloud Service error shell with ``status="500"`` and a
    healthy origin (``healthy="1"``). Anything else (empty body, JSON, other HTML) is an outage.
    """
    if resp.status_code != 500:
        return False
    body = resp.body[:8192].decode("utf-8", errors="ignore")
    return "adobeaemcloud.com" in body and 'status="500"' in body and 'healthy="1"' in body


def _derive_drivetrain(
    rec: dict[str, Any], drift: list[DriftObservation] | None = None
) -> tuple[Drivetrain, str]:
    """Drivetrain from the detail ``drivetrain`` field, else trim/feature text.

    Search rows carry no drivetrain field. Every current Subaru BEV trim is all-wheel drive except
    those whose name says FWD (Uncharted Premium FWD), so explicit FWD text wins and AWD is the
    platform default.
    """
    explicit = (_clean_str(rec.get("drivetrain")) or "").upper()
    if explicit == "FWD":
        return "FWD", "Front-Wheel Drive"
    if explicit == "AWD":
        return "AWD", "Symmetrical All-Wheel Drive"
    if explicit and drift is not None:
        drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=explicit))
    texts = [_clean_str(rec.get("trimName")) or ""]
    features = rec.get("keyFeatures")
    if isinstance(features, list):
        texts.extend(_clean_str(_as_dict(f).get("name")) or "" for f in features)
    joined = " | ".join(texts)
    if _FWD_TOKENS_RE.search(joined) and not _AWD_TOKENS_RE.search(joined):
        return "FWD", "Front-Wheel Drive"
    return "AWD", "Symmetrical All-Wheel Drive"


def _parse_dealer_lookup(resp: UpstreamResponse) -> dict[str, tuple[RawDealer, float]]:
    """Parse the dealer-distance payload into ``{dealerId: (RawDealer, miles)}``."""
    _check_not_challenge(resp)
    if resp.status_code != 200:
        raise UpstreamStatusError(resp.status_code)
    payload = resp.json()
    if not isinstance(payload, list):
        raise UpstreamPayloadError("Subaru dealer lookup response must be a JSON array.")
    dealers: dict[str, tuple[RawDealer, float]] = {}
    for entry in payload:
        rec = _as_dict(entry)
        dealer = _as_dict(rec.get("dealer"))
        dealer_id = _clean_str(dealer.get("id"))
        name = _clean_str(dealer.get("name"))
        distance = _float_or_none(rec.get("distance"))
        if not dealer_id or not name or distance is None or distance < 0:
            continue
        addr = _as_dict(dealer.get("address"))
        loc = _as_dict(dealer.get("location"))
        zip_digits = "".join(ch for ch in (_clean_str(addr.get("zipcode")) or "") if ch.isdigit())
        dealers[dealer_id] = (
            RawDealer(
                raw_code=dealer_id,
                name=name,
                address=_clean_str(addr.get("street")),
                city=_clean_str(addr.get("city")),
                state=_clean_str(addr.get("state")),
                zip=zip_digits[:5] if len(zip_digits) >= 5 else None,
                phone=_clean_str(dealer.get("phoneNumber")),
                website_url=normalize_https_url(_str_or_none(dealer.get("siteUrl"))),
                lat=_float_or_none(loc.get("latitude")),
                lon=_float_or_none(loc.get("longitude")),
            ),
            # Unrounded: the radius comparison must not let 25.004 mi pass a 25 mi search.
            distance,
        )
    return dealers


def _in_radius(
    dealers: dict[str, tuple[RawDealer, float]], radius_mi: int
) -> dict[str, tuple[RawDealer, float]]:
    return {code: entry for code, entry in dealers.items() if entry[1] <= radius_mi}


def _str_or_none(val: Any) -> str | None:
    """Stripped string for URLs (no markup or entity handling)."""
    if not isinstance(val, str):
        return None
    return val.strip() or None


def _row_media(rec: dict[str, Any]) -> Media:
    url = _subaru_image_url(rec.get("image"))
    if url:
        return Media(primary=MediaPrimary(url=url, kind="RENDER"), hotlink_only=True)
    return Media(hotlink_only=True)


class SubaruAdapter:
    """Pure Subaru of America adapter implementing UPS-001 (dealer lookup, then inventory)."""

    id = "subaru"
    version = "1.0.0"

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=True,
        max_radius=250,
        result_window_cap=INVENTORY_PAGE_SIZE,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=True,
        provides_days_on_lot=False,
        accepts_year_list=False,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=(f"https://{_SUBARU_IMAGE_HOST}",),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=3,
        max_retries=1,
        required_disclaimers=(_SUBARU_MSRP_DISCLAIMER,),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=SUBARU_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 13),
        scope_label="participating Subaru retailers",
        notes=(
            "Read-only adapter that honours robots.txt (never requests /rawdata/), makes at most "
            "3 upstream requests per search, caches for 1 hour, hotlinks images and links out to "
            "each retailer's own page (UPS-010)."
        ),
    )

    @classmethod
    def from_settings(cls, cfg: Settings) -> SubaruAdapter:
        del cfg
        return cls()

    # -- search ------------------------------------------------------------------------------

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        """Request 1: retailers near the searcher ZIP with their distance in miles."""
        return [
            UpstreamRequest(
                method="GET",
                url=SUBARU_DEALERS_URL,
                headers={"Accept": "application/json"},
                params={
                    "zipcode": q.zip.strip().zfill(5),
                    "count": str(DEALER_LOOKUP_COUNT),
                    "type": "Active",
                },
                idempotent=True,
                max_retries=self.policy.max_retries,
            )
        ]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        """Request 2: one inventory POST for the retailers inside the searched radius.

        Returns no request when no retailer is inside the radius. ``max_pages`` does not apply:
        the inventory POST is the search itself and returns a whole model in one page.
        """
        del max_pages
        in_radius = _in_radius(_parse_dealer_lookup(first), self._radius(q))
        if not in_radius:
            return []
        model_code = q.model.upstream.get("modelCode")
        if not model_code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Subaru upstream 'modelCode'.")
        return [
            UpstreamRequest(
                method="POST",
                url=SUBARU_INVENTORY_URL,
                headers={"Accept": "application/json", "Content-Type": "application/json"},
                json_body={
                    "page": 0,
                    "dealerCode": ",".join(in_radius),
                    "sortBy": "dist-asc",
                    "itemsPerPage": INVENTORY_PAGE_SIZE,
                    "models": model_code,
                },
                # A read-only query: safe to retry although it is a POST.
                idempotent=True,
                max_retries=self.policy.max_retries,
            )
        ]

    def _radius(self, q: AdapterQuery) -> int:
        return min(max(1, q.radius_mi), self.capabilities.max_radius)

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        dealers = _in_radius(_parse_dealer_lookup(responses[0]), self._radius(q))
        if not dealers:
            # No retailer inside the radius: a genuine empty result, no inventory call was made.
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)
        if len(responses) < 2:
            # The inventory POST failed or timed out: never turn that into a cached empty 200.
            raise UpstreamPayloadError("Subaru inventory response is missing (request failed).")

        resp = responses[1]
        _check_not_challenge(resp)
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code)
        payload = resp.json()
        wrapper = _as_dict(_as_dict(payload).get("pagedListWrapper"))
        items = wrapper.get("items")
        if not isinstance(items, list):
            raise UpstreamPayloadError(
                "Subaru inventory response missing 'pagedListWrapper.items'."
            )
        pager = _as_dict(wrapper.get("pager"))
        total_reported = _int_or_none(pager.get("totalItems"))

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        model_code = q.model.upstream.get("modelCode")
        for idx, rec in enumerate(items):
            if not isinstance(rec, dict):
                drift.append(DriftObservation(kind=_MALFORMED_RECORD, value=f"item:{idx}"))
                continue
            if model_code and (_clean_str(rec.get("modelCode")) or "").upper() != model_code:
                continue
            fuel = _clean_str(rec.get("fuel"))
            if fuel and "electric" not in fuel.lower():
                continue
            year = _int_or_none(rec.get("year"))
            if year is not None and q.years and year not in q.years:
                continue
            dealer_code = _clean_str(rec.get("dealerCode"))
            known = dealers.get(dealer_code) if dealer_code else None
            if known is None:
                # Not a retailer inside the searched radius (unknown or farther away): drop it.
                continue
            vehicle = self._parse_vehicle_record(
                rec,
                expected_slug=q.model.slug,
                dealer=known[0],
                distance=round(known[1], 2),
                drift=drift,
            )
            if vehicle is not None:
                vehicles.append(vehicle)

        pager_pages = _int_or_none(pager.get("totalPages")) or 1
        truncated = pager_pages > 1 or (
            total_reported is not None and total_reported > INVENTORY_PAGE_SIZE
        )
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=total_reported,
            # Truncation is reported once, through window_capped (not also as a page cap).
            total_pages=1,
            window_capped=truncated,
            drift=tuple(drift),
        )

    def _parse_vehicle_record(
        self,
        rec: dict[str, Any],
        *,
        expected_slug: str | None,
        dealer: RawDealer | None,
        distance: float | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        vin = normalize_vin(rec.get("vinNumber") if isinstance(rec.get("vinNumber"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(rec.get("vinNumber"))))
            return None
        year = _int_or_none(rec.get("year"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        dt_code, dt_label = _derive_drivetrain(rec, drift)
        exterior = _as_dict(rec.get("exteriorColor"))
        interior = _as_dict(rec.get("interiorColor"))
        links = Links(
            dealer_vehicle_page=normalize_https_url(_str_or_none(rec.get("detailsUrl"))),
            window_sticker=_window_sticker_url(rec.get("windowstickerUrl")),
        )
        dealer_code = _clean_str(rec.get("dealerCode"))
        in_transit_raw = rec.get("inTransit")
        if in_transit_raw is not None and not isinstance(in_transit_raw, bool):
            drift.append(DriftObservation(kind="UNMAPPED_STATUS", value=str(in_transit_raw)))
        in_transit = in_transit_raw is True

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=_clean_str(rec.get("trimName")),
            exterior_color=_clean_str(exterior.get("name")),
            exterior_generic_color=_clean_str(rec.get("colorCategoryName")),
            exterior_swatch_hex=_rgb_hex(exterior.get("rgb")),
            interior_color=_clean_str(interior.get("name")),
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            # Total MSRP incl. destination (tsrp) is what internetPrice is compared against.
            msrp=_positive_float(rec.get("tsrp")) or _positive_float(rec.get("msrp")),
            advertised_price=_positive_float(rec.get("internetPrice")),
            availability_status="IN_TRANSIT" if in_transit else "IN_STOCK",
            availability_label="In transit" if in_transit else "In stock",
            availability_date=None,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=None,
            media=_row_media(rec),
            links=links,
            detail_ref=(
                encode_detail_ref(
                    model_slug=expected_slug, model_year=year, dealer_code=dealer_code
                )
                if expected_slug
                else None
            ),
            attribution=None,
            interior_swatch_hex=_rgb_hex(interior.get("rgb")),
        )

    # -- detail ------------------------------------------------------------------------------

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        norm_vin = normalize_vin(vin)
        if norm_vin is None:
            return None
        return UpstreamRequest(
            method="GET",
            url=f"{SUBARU_DETAIL_URL}/{norm_vin}",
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

        def not_listed() -> ParsedDetail:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=fallback_slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
            )

        # Subaru answers an unknown/sold VIN with an HTML AEM 500 (observed 2026-12-13), so a 500
        # on a well-formed VIN means "no longer listed"; other HTML errors stay failures.
        if response.status_code == 404 or _is_unknown_vin_500(response):
            return not_listed()
        _check_not_challenge(response)
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError("Subaru VIN detail response must be a JSON object.")
        returned_vin = normalize_vin(
            payload.get("vinNumber") if isinstance(payload.get("vinNumber"), str) else None
        )
        if returned_vin != norm_vin:
            return not_listed()

        drift: list[DriftObservation] = []
        # Every catalog model is a BEV: the payload's own model code and fuel decide, whatever
        # ref/model the caller supplied.
        slug = _MODEL_SLUG_BY_CODE.get((_clean_str(payload.get("modelCode")) or "").upper())
        fuel = _clean_str(payload.get("fuel"))
        if slug is None or (fuel and "electric" not in fuel.lower()):
            return not_listed()
        if fallback_slug and fallback_slug != slug:
            return not_listed()
        dealer_code = _clean_str(payload.get("dealerCode"))
        dealer_name = _clean_str(payload.get("dealership"))
        # Identity only: the VIN index (search time) supplies address and coordinates when present.
        dealer = (
            RawDealer(raw_code=dealer_code, name=dealer_name or "Subaru Retailer")
            if dealer_code
            else None
        )
        raw_vehicle = self._parse_vehicle_record(
            payload,
            expected_slug=slug,
            dealer=dealer,
            distance=None,
            drift=drift,
        )
        if raw_vehicle is None:
            raise UpstreamPayloadError("Subaru VIN detail payload is missing required fields.")
        return ParsedDetail(
            vin=norm_vin,
            model_slug=slug,
            vehicle=raw_vehicle,
            items=tuple(self._build_detail_items(payload, raw_vehicle)),
            links=raw_vehicle.links,
            media=self._detail_media(payload),
            not_listed=False,
            drift=tuple(drift),
        )

    @staticmethod
    def _detail_media(rec: dict[str, Any]) -> DetailMedia | None:
        primary_url = _subaru_image_url(rec.get("image"))
        gallery = rec.get("gallery")
        angles: list[str] = []
        if isinstance(gallery, list):
            ordered = sorted(
                (g for g in gallery if isinstance(g, dict)),
                key=lambda g: _int_or_none(g.get("imageUrlOrder")) or 0,
            )
            for g in ordered:
                url = _subaru_image_url(g.get("imageUrl"))
                if url and url != primary_url and url not in angles:
                    angles.append(url)
                if len(angles) >= _MAX_DETAIL_ANGLES:
                    break
        if primary_url is None:
            if not angles:
                return None
            return DetailMedia(
                primary=MediaPrimary(url=angles[0], kind="PHOTO"),
                angles=angles[1:] or None,
                hotlink_only=True,
            )
        return DetailMedia(
            primary=MediaPrimary(url=primary_url, kind="RENDER"),
            angles=angles or None,
            hotlink_only=True,
        )

    def _build_detail_items(self, rec: dict[str, Any], raw: RawVehicle) -> list[DetailItem]:
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            if label and value:
                items.append(DetailItem(section=section, label=label, value=value))

        def add_lines(section: Any, label: str, lines: list[str | None]) -> None:
            kept: list[str] = []
            seen: set[str] = set()
            for line in lines:
                if line and line.lower() not in seen:
                    seen.add(line.lower())
                    kept.append(line)
            if kept:
                items.append(DetailItem(section=section, label=label, value="\n".join(kept)))

        # Pricing
        base_msrp = _positive_float(rec.get("msrp"))
        if base_msrp is not None:
            add("Pricing", "Base MSRP", format_currency(base_msrp))
        destination = _positive_float(rec.get("destinationFee"))
        if destination is not None:
            add("Pricing", "Destination & Delivery", format_currency(destination))
        tsrp = _positive_float(rec.get("tsrp"))
        if tsrp is not None:
            add("Pricing", "Total MSRP", format_currency(tsrp))
        if raw.advertised_price is not None:
            add("Pricing", "Retailer Internet Price", format_currency(raw.advertised_price))

        # Drivetrain & range
        add("Drivetrain & range", "Drivetrain", raw.drivetrain_label)
        add("Drivetrain & range", "Fuel", _clean_str(rec.get("fuel")) or "Electric")
        city, highway = _positive_float(rec.get("cityMpg")), _positive_float(rec.get("highwayMpg"))
        if city is not None and highway is not None:
            # Subaru reports MPGe for EVs; never label it miles per gallon.
            add(
                "Drivetrain & range",
                "Efficiency (city / highway)",
                f"{city:.0f} / {highway:.0f} MPGe",
            )

        # Options & packages (the raw `options` field is a code string and is never rendered)
        package = _as_dict(rec.get("optionPackage"))
        package_name = _clean_str(package.get("name"))
        package_price = _positive_float(package.get("price")) or _positive_float(
            rec.get("optionPrice")
        )
        package_features = package.get("features")
        feature_lines: list[str | None] = []
        if isinstance(package_features, list):
            feature_lines = [
                _clean_str(_as_dict(f).get("consumername")) or _clean_str(_as_dict(f).get("name"))
                for f in package_features
            ]
        feature_lines = [line for line in feature_lines if line]
        if package_name:
            label = (
                f"{package_name} ({format_currency(package_price)})"
                if package_price is not None
                else package_name
            )
            if feature_lines:
                add_lines("Options & packages", label, feature_lines)
            else:
                add("Options & packages", "Package", label)
        key_features = rec.get("keyFeatures")
        if isinstance(key_features, list):
            add_lines(
                "Options & packages",
                "Key Features",
                [_clean_str(_as_dict(f).get("name")) for f in key_features],
            )

        accessories = rec.get("accessories")
        if isinstance(accessories, list):
            add_lines(
                "Options & packages",
                "Accessories",
                [
                    _clean_str(a) if isinstance(a, str) else _clean_str(_as_dict(a).get("name"))
                    for a in accessories
                ],
            )

        # Order & production
        add("Order & production", "Stock Number", _clean_str(rec.get("stockNumber")))
        add("Order & production", "Model Code", _clean_str(rec.get("modelCode")))
        add("Order & production", "Trim Code", _clean_str(rec.get("trimCode")))
        add(
            "Order & production",
            "Exterior Color Code",
            _clean_str(_as_dict(rec.get("exteriorColor")).get("code"))
            or _clean_str(rec.get("exteriorColorCode")),
        )
        add(
            "Order & production",
            "Interior Color Code",
            _clean_str(_as_dict(rec.get("interiorColor")).get("code"))
            or _clean_str(rec.get("interiorColorCode")),
        )

        # Logistics
        add("Logistics", "Inventory Status", raw.availability_label)

        # Specs & warranty
        add("Specs & warranty", "Body Style", _clean_str(rec.get("bodyStyle")))

        # Dealer (the detail payload carries only the retailer's id and name; address and
        # coordinates come from the search-time dealer lookup via the VIN index.)
        add("Dealer", "Dealer Name", _clean_str(rec.get("dealership")))
        add("Dealer", "Dealer Code", _clean_str(rec.get("dealerCode")))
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
