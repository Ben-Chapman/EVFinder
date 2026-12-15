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

"""Honda Prologue new-inventory adapter (UPS-001, UPS-010, Q43).

One GET per model year against ``/platform/api/v3/inventoryAndDealers``. The response carries the
nearest dealers (with exact coordinates and driving distance) and ``inventory[]`` rows grouped by
dealer and trim, each listing its VINs. Honda has no radius parameter and no VIN-detail endpoint:
the adapter filters dealers by Honda's own driving distance and answers VIN pages from the search
snapshot (``has_detail=False``).
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, ClassVar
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
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import normalize_vin
from evfinder.normalize.formatters import normalize_https_url
from evfinder.schemas.models import Drivetrain, Links, Media, MediaPrimary
from evfinder.settings import Settings
from evfinder.upstream.relay import RELAY_KEY_HEADER, UpstreamRelay
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

HONDA_ORIGIN = "https://automobiles.honda.com"
HONDA_INVENTORY_PATH = "/platform/api/v3/inventoryAndDealers"
HONDA_TERMS_URL = "https://www.honda.com/privacy/terms-and-conditions"

# The inventory page asks for 50 dealers; Honda has no radius parameter, so the 50 nearest dealers
# are the search window. A response whose 50th dealer is still inside the radius is window-capped.
MAX_DEALERS = 50

_IMAGE_PATH_PREFIX = "/platform/api/v4/images/Exterior/"
_MALFORMED_RECORD = "MALFORMED_RECORD"
_HTML_DOC_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)
_AWD_RE = re.compile(r"\bawd\b", re.IGNORECASE)
_FWD_RE = re.compile(r"\b(?:2wd|fwd)\b", re.IGNORECASE)
_DIGITS_RE = re.compile(r"\D+")

_HONDA_MSRP_DISCLAIMER = (
    "MSRP shown includes the destination charge and excludes tax, license, registration and "
    "accessories. Dealer prices may vary."
)


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.split())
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
    """Reject HTML (Akamai denial / CDN error pages) before any JSON parsing."""
    ct = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ct = v.lower()
            break
    head = resp.body[:4096].decode("utf-8", errors="ignore")
    if "text/html" in ct or _HTML_DOC_RE.search(head):
        if resp.status_code != 200:
            raise UpstreamStatusError(resp.status_code, "Upstream returned HTML error/challenge.")
        raise UpstreamPayloadError("Honda returned unexpected HTML body instead of JSON.")


def _zip5(raw: Any) -> str | None:
    digits = _DIGITS_RE.sub("", raw) if isinstance(raw, str) else ""
    return digits[:5] if len(digits) >= 5 else None


def _honda_image_url(path: Any) -> str | None:
    """Admit only Honda's own configurator exterior renders on automobiles.honda.com."""
    if not isinstance(path, str) or not path.startswith(_IMAGE_PATH_PREFIX):
        return None
    return normalize_https_url(f"{HONDA_ORIGIN}{path}")


def _dealer_url(raw: Any) -> str | None:
    url = normalize_https_url(raw.strip() if isinstance(raw, str) else None)
    if url is None:
        return None
    return url if urlsplit(url).hostname else None


def _parse_dealer(rec: dict[str, Any]) -> tuple[str, RawDealer, float | None] | None:
    code = _clean_str(rec.get("DealerNumber"))
    name = _clean_str(rec.get("Name"))
    if code is None or name is None:
        return None
    dealer = RawDealer(
        raw_code=code,
        name=name,
        address=_clean_str(rec.get("Address")),
        city=_clean_str(rec.get("City")),
        state=_clean_str(rec.get("State")),
        zip=_zip5(rec.get("ZipCode")),
        phone=_clean_str(rec.get("Phone")),
        website_url=_dealer_url(rec.get("WebAddress")),
        lat=_float_or_none(rec.get("Latitude")),
        lon=_float_or_none(rec.get("Longitude")),
    )
    miles = _float_or_none(rec.get("DrivingDistanceMiles"))
    return code, dealer, (round(miles, 2) if miles is not None and miles >= 0 else None)


def _drivetrain(marketing_name: str | None, highlight: str | None) -> tuple[Drivetrain, str]:
    for text in (marketing_name, highlight):
        if text and _AWD_RE.search(text):
            return "AWD", "All-Wheel Drive"
        if text and _FWD_RE.search(text):
            return "FWD", "Front-Wheel Drive"
    return "UNKNOWN", "Unknown"


class HondaAdapter:
    """Pure Honda Prologue adapter: one inventory-and-dealers GET per model year."""

    id = "honda"
    version = "1.0.0"
    # Akamai blocks cloud egress (§9 Q43): deployed environments must route through the relay.
    requires_relay: ClassVar[bool] = True

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=False,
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
        unreported_fields=("pricing.advertised", "upstreamDaysOnLot"),
        allowed_transports=("server",),
        image_hosts=(HONDA_ORIGIN,),
    )

    policy = TermsPolicy(
        max_cache_ttl=3600,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=3,
        max_retries=1,
        required_disclaimers=(_HONDA_MSRP_DISCLAIMER,),
        forward_user_agent=True,
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=HONDA_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 14),
        scope_label="participating Honda dealers",
        notes=(
            "Read-only adapter: one GET per model year (at most 3 per search), cached for 1 hour, "
            "images hotlinked from automobiles.honda.com, links out to each dealer's own page. "
            "Honda's Terms (last updated 2025-02-20) bar automated crawling and bypassing access "
            "restrictions; the owner directed the integration with that on record (§9 Q43). "
            "Akamai refuses Google Cloud egress, so requests go through our Cloudflare Worker "
            "relay (§9 Q41, Q43) and carry the searcher's own User-Agent (§9 Q42); the edge "
            "answers 403 to a non-browser UA."
        ),
    )

    def __init__(self, *, relay: UpstreamRelay | None = None) -> None:
        self._relay = relay
        # §9 Q43: with a relay only the origin changes; Honda's path is kept under ``/honda``.
        self._url = (
            f"{HONDA_ORIGIN}{HONDA_INVENTORY_PATH}"
            if relay is None
            else f"{relay.url}/honda{HONDA_INVENTORY_PATH}"
        )

    @classmethod
    def from_settings(cls, cfg: Settings) -> HondaAdapter:
        return cls(relay=UpstreamRelay.from_settings(cfg))

    # -- search ------------------------------------------------------------------------------

    def _radius(self, q: AdapterQuery) -> int:
        return min(max(1, q.radius_mi), self.capabilities.max_radius)

    def _search_request(self, q: AdapterQuery, year: int) -> UpstreamRequest:
        group = q.model.upstream.get("modelGroup")
        if not group:
            raise ValueError(f"Catalog model {q.model.slug!r} has no Honda upstream 'modelGroup'.")
        headers = {"Accept": "application/json"}
        if self._relay is not None:
            headers[RELAY_KEY_HEADER] = self._relay.key
        return UpstreamRequest(
            method="GET",
            url=self._url,
            headers=headers,
            params={
                "productDivisionCode": "A",
                "modelYear": str(int(year)),
                "modelGroup": group,
                "zipCode": q.zip.strip().zfill(5),
                "maxDealers": str(MAX_DEALERS),
                "preferredDealerId": "",
                "showOnlineRetailingURL": "true",
            },
            idempotent=True,
            forward_user_agent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        """One request per model year, newest first (the newest year holds almost all stock)."""
        return [self._search_request(q, year) for year in sorted(set(q.years), reverse=True)]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del q, max_pages
        _check_not_challenge(first)
        return []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        radius = self._radius(q)
        group = (q.model.upstream.get("modelGroup") or "").lower()
        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        seen: set[str] = set()
        capped = False
        dropped_year = False

        for idx, resp in enumerate(responses):
            _check_not_challenge(resp)
            try:
                if resp.status_code != 200:
                    raise UpstreamStatusError(resp.status_code)
                payload = resp.json()
                if not isinstance(payload, dict):
                    raise UpstreamPayloadError("Honda inventory response must be a JSON object.")
                if payload.get("IsValidZip") is False:
                    continue
                dealers_raw = payload.get("dealers")
                groups = payload.get("inventory")
                if not isinstance(dealers_raw, list) or not isinstance(groups, list):
                    raise UpstreamPayloadError(
                        "Honda inventory response lacks dealers or inventory."
                    )
            except UpstreamStatusError, UpstreamPayloadError:
                # UPS-004: only the first (newest) year is mandatory; later years degrade.
                if idx == 0:
                    raise
                dropped_year = True
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            dealers: dict[str, tuple[RawDealer, float | None]] = {}
            far_dealer = False
            for d_idx, rec in enumerate(dealers_raw):
                parsed_dealer = _parse_dealer(_as_dict(rec))
                if parsed_dealer is None:
                    drift.append(DriftObservation(kind=_MALFORMED_RECORD, value=f"dealer:{d_idx}"))
                    continue
                code, dealer, miles = parsed_dealer
                if miles is None:
                    # Keep it: the pipeline's haversine fallback places it (UPS-008, RES-005).
                    drift.append(DriftObservation(kind="MISSING_DEALER_DISTANCE", value=code))
                elif miles > radius:
                    far_dealer = True
                    continue
                dealers[code] = (dealer, miles)
            capped = capped or (
                len(dealers_raw) >= MAX_DEALERS and bool(dealers) and not far_dealer
            )

            models = _as_dict(payload.get("models"))
            for g_idx, rec in enumerate(groups):
                if not isinstance(rec, dict):
                    drift.append(
                        DriftObservation(kind=_MALFORMED_RECORD, value=f"group:{idx}:{g_idx}")
                    )
                    continue
                if group and (_clean_str(rec.get("ModelGroupName")) or "").lower() != group:
                    continue
                known = dealers.get(_clean_str(rec.get("DealerNumber")) or "")
                if known is None:
                    continue
                vehicles.extend(
                    self._parse_group(rec, models=models, dealer=known, seen=seen, drift=drift)
                )

        vehicles.sort(key=lambda v: (v.distance_miles is None, v.distance_miles or 0.0))
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=None if capped or dropped_year else len(vehicles),
            total_pages=1,
            window_capped=capped,
            drift=tuple(drift),
        )

    def _parse_group(
        self,
        rec: dict[str, Any],
        *,
        models: dict[str, Any],
        dealer: tuple[RawDealer, float | None],
        seen: set[str],
        drift: list[DriftObservation],
    ) -> list[RawVehicle]:
        year = _int_or_none(rec.get("ModelYear"))
        vins = rec.get("VINs")
        if year is None or not isinstance(vins, list):
            drift.append(DriftObservation(kind=_MALFORMED_RECORD, value=str(rec.get("ModelId"))))
            return []

        model_id = _clean_str(rec.get("ModelId"))
        model_rec = _as_dict(models.get(model_id)) if model_id else {}
        marketing = _clean_str(model_rec.get("ModelMarketingName")) or _clean_str(
            rec.get("ModelMarketingName")
        )
        dt_code, dt_label = _drivetrain(
            marketing, _clean_str(model_rec.get("ModelHighlightFeature"))
        )
        if dt_code == "UNKNOWN":
            drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=str(marketing)))

        msrp_base = _positive_float(rec.get("ModelMSRP"))
        destination = _positive_float(rec.get("DHCost"))
        msrp = msrp_base + (destination or 0.0) if msrp_base is not None else None

        on_site = _int_or_none(rec.get("NumberOnSite")) or 0
        in_transit = _int_or_none(rec.get("NumberInTransit")) or 0
        if on_site > 0 and in_transit == 0:
            status, label = "IN_STOCK", "In stock"
        elif in_transit > 0 and on_site == 0:
            status, label = "IN_TRANSIT", "In transit"
        else:
            # Honda counts on-site and in-transit units per group but not per VIN.
            status, label = "UNKNOWN", "In stock or in transit"

        media = self._media(model_rec, rec)
        out: list[RawVehicle] = []
        for vrec in vins:
            item = _as_dict(vrec)
            vin = normalize_vin(item.get("VIN") if isinstance(item.get("VIN"), str) else None)
            if vin is None:
                drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("VIN"))))
                continue
            if vin in seen:
                continue
            seen.add(vin)
            out.append(
                RawVehicle(
                    vin=vin,
                    model_year=year,
                    model_variant=None,
                    trim=_clean_str(rec.get("ModelTrim")),
                    exterior_color=_clean_str(rec.get("ExteriorColor")),
                    exterior_generic_color=None,
                    exterior_swatch_hex=None,
                    interior_color=_clean_str(rec.get("InteriorColor")),
                    drivetrain=dt_code,
                    drivetrain_label=dt_label,
                    msrp=msrp,
                    advertised_price=None,
                    availability_status=status,
                    availability_label=label,
                    availability_date=None,
                    seller_type="DEALER",
                    dealer=dealer[0],
                    distance_miles=dealer[1],
                    upstream_days_on_lot=None,
                    media=media,
                    links=Links(dealer_vehicle_page=_dealer_url(item.get("VehicleDetailPageURL"))),
                    detail_ref=None,
                    attribution=None,
                )
            )
        return out

    @staticmethod
    def _media(model_rec: dict[str, Any], rec: dict[str, Any]) -> Media:
        photos = _as_dict(model_rec.get("VehiclePhotos"))
        by_color = _as_dict(photos.get(_clean_str(rec.get("ExteriorColorMfgCode")) or ""))
        paths = by_color.get(_clean_str(rec.get("InteriorColorCode")) or "")
        if isinstance(paths, list):
            for path in paths:
                url = _honda_image_url(path)
                if url is not None:
                    return Media(primary=MediaPrimary(url=url, kind="RENDER"), hotlink_only=True)
        return Media(hotlink_only=True)

    # -- detail (not offered: the VIN page is answered from the search snapshot) --------------

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del vin, ref, model
        return None

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        del response
        return ParsedDetail(
            vin=normalize_vin(vin) or vin,
            model_slug=(model.slug if model else None)
            or (ref.get("model_slug") if isinstance(ref, dict) else None),
            vehicle=None,
            items=(),
            links=Links(),
            not_listed=True,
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
        del vin, ref, transport, clock, model, read_timeout
        return None
