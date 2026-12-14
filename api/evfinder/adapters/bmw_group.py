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

"""Shared BMW Group ``inventory-search-service`` GraphQL adapter core (MFR-BMW, MFR-MINI, NFR-003).

BMW USA and MINI USA front the same BMW Group inventory backend: the same ``getInventory`` /
``getInventoryByIdentifier`` operations, ``InventoryVehicle`` type, ``dealerInfo`` shape,
``orderStatus`` code space, pagination, and unlisted-VIN behavior. ``BmwGroupAdapter`` owns that
contract (request envelope, pagination, dealer join, row parsing, VIN detail, detail items).

Each brand subclass declares only what differs: endpoint, GraphQL documents, search filter,
media extraction, model-slug inference, an optional row guard (MINI's BEV check), and its
capabilities / terms. Every request uses typed GraphQL variables; no user input is ever
interpolated into query text.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any, ClassVar, Self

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
    format_phone_display,
    normalize_https_url,
    parse_iso_date,
    title_case,
)
from evfinder.normalize.geo import extract_city_state_from_address
from evfinder.schemas.models import (
    AvailabilityStatus,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Links,
    Media,
)
from evfinder.settings import Settings
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTransport,
)

MAX_PAGE_SIZE = 2000
DEFAULT_PAGE_SIZE = 2000

JSON_HEADERS: dict[str, str] = {
    "Accept": "application/json",
    "Content-Type": "application/json",
}

ORDER_STATUSES: tuple[str, ...] = ("0", "1", "2", "3", "4", "5")
SORTING: tuple[dict[str, str], ...] = (
    {"order": "ASC", "criteria": "DISTANCE_TO_LOCATOR_ZIP"},
    {"order": "ASC", "criteria": "PRICE"},
)

_ORDER_STATUS_MAP: dict[str, tuple[AvailabilityStatus, str]] = {
    "0": ("IN_STOCK", "At Dealership"),
    "1": ("IN_STOCK", "At Dealership"),
    "2": ("IN_TRANSIT", "Arriving Soon"),
    "3": ("IN_TRANSIT", "Arriving Soon"),
    "4": ("IN_PRODUCTION", "In Production"),
    "5": ("IN_PRODUCTION", "In Production"),
}

#: ``dealerInfo`` selection set every brand query requests; ``_index_dealer_info`` parses it.
DEALER_INFO_FIELDS = """    dealerInfo {
      centerID
      newVehicleSales {
        dealerName
        distance
        latitude
        longitude
        locationID
        dealerURL
        phoneNumber
        address { lineOne lineTwo city state zipcode }
      }
    }"""

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--", "$nan"})


def as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def positive_float(val: Any) -> float | None:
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


def _nonneg_int_or_none(val: Any) -> int | None:
    num = _int_or_none(val)
    if num is None or num < 0:
        return None
    return num


def clean_str(val: Any) -> str | None:
    if not isinstance(val, str):
        return None
    s = " ".join(val.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def _parse_status(raw_status: Any, drift: list[DriftObservation]) -> tuple[AvailabilityStatus, str]:
    code = clean_str(str(raw_status)) if raw_status is not None else None
    if not code:
        return "UNKNOWN", "Unknown"
    mapped = _ORDER_STATUS_MAP.get(code)
    if mapped is not None:
        return mapped
    drift.append(DriftObservation(kind="UNMAPPED_STATUS_CODE", value=code))
    return "UNKNOWN", code


def _parse_drivetrain(
    engine_drive_type: Any, drift: list[DriftObservation]
) -> tuple[Drivetrain, str]:
    dt_obj = as_dict(engine_drive_type)
    raw = clean_str(dt_obj.get("name"))
    if not raw:
        return "UNKNOWN", "Unknown"
    label = " ".join(raw.replace("/", " ").split())
    upper = raw.upper()
    if (
        "AWD" in upper
        or "XDRIVE" in upper
        or "ALL4" in upper
        or "ALL WHEEL" in upper
        or "ALL-WHEEL" in upper
    ):
        return "AWD", label
    if "FWD" in upper or "FRONT WHEEL" in upper or "FRONT-WHEEL" in upper:
        return "FWD", label
    if "RWD" in upper or "SDRIVE" in upper or "REAR WHEEL" in upper or "REAR-WHEEL" in upper:
        return "RWD", label

    drift.append(DriftObservation(kind="UNMAPPED_DRIVETRAIN", value=raw))
    return "UNKNOWN", label


def _extract_colors(item: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """Return ``(exterior_color, exterior_generic_color, interior_color)``.

    Preference: the row's own color description (MINI selects it), then the ``isPaint`` /
    ``isUpholstery`` option name, then the generic color family.
    """
    paint_name: str | None = None
    upholstery_name: str | None = None
    options = item.get("options")
    if isinstance(options, list):
        for opt in options:
            if not isinstance(opt, dict):
                continue
            if paint_name is None and opt.get("isPaint") is True:
                paint_name = clean_str(opt.get("name"))
            if upholstery_name is None and opt.get("isUpholstery") is True:
                upholstery_name = clean_str(opt.get("name"))

    ext_generic = clean_str(item.get("exteriorGenericColor"))
    int_generic = clean_str(item.get("interiorGenericColor"))
    exterior = clean_str(item.get("exteriorColorDescription")) or paint_name or ext_generic
    interior = clean_str(item.get("interiorColorDescription")) or upholstery_name or int_generic
    return exterior, ext_generic, interior


def _index_dealer_info(dealer_info_raw: Any) -> dict[str, RawDealer]:
    """Build ``centerID -> RawDealer`` lookup from ``dealerInfo`` with ``EXACT`` coordinates."""
    dealers: dict[str, RawDealer] = {}
    if not isinstance(dealer_info_raw, list):
        return dealers

    for entry in dealer_info_raw:
        if not isinstance(entry, dict):
            continue
        center_id = clean_str(str(entry.get("centerID") or ""))
        if not center_id:
            continue
        sales_list = entry.get("newVehicleSales")
        sales = (
            sales_list[0]
            if isinstance(sales_list, list) and sales_list and isinstance(sales_list[0], dict)
            else {}
        )
        name = clean_str(sales.get("dealerName"))
        if not name:
            continue

        addr_raw = sales.get("address")
        if isinstance(addr_raw, list) and addr_raw and isinstance(addr_raw[0], dict):
            addr_obj = addr_raw[0]
        elif isinstance(addr_raw, dict):
            addr_obj = addr_raw
        else:
            addr_obj = {}

        addr_parts = [
            p for p in (clean_str(addr_obj.get("lineOne")), clean_str(addr_obj.get("lineTwo"))) if p
        ]
        dealers[center_id] = RawDealer(
            raw_code=center_id,
            name=name,
            address=", ".join(addr_parts) if addr_parts else None,
            city=clean_str(addr_obj.get("city")),
            state=clean_str(addr_obj.get("state")),
            zip=clean_str(addr_obj.get("zipcode")),
            phone=clean_str(sales.get("phoneNumber")),
            website_url=normalize_https_url(clean_str(sales.get("dealerURL"))),
            lat=_float_or_none(sales.get("latitude")),
            lon=_float_or_none(sales.get("longitude")),
        )
    return dealers


def _is_unlisted_vin_graphql_error(payload: dict[str, Any]) -> bool:
    """Detect the live ``INTERNAL_ERROR`` on ``getInventoryByIdentifier`` for unlisted VINs."""
    errors = payload.get("errors")
    if not isinstance(errors, list) or not errors:
        return False
    for err in errors:
        if not isinstance(err, dict):
            return False
        if err.get("path") != ["getInventoryByIdentifier"]:
            return False
        ext = as_dict(err.get("extensions"))
        if ext.get("classification") != "INTERNAL_ERROR":
            return False
    return True


class BmwGroupAdapter(ABC):
    """Pure BMW Group GraphQL adapter core implementing UPS-001 with typed variables only.

    Subclasses set the class attributes below and implement the brand hooks.
    """

    id: str
    version: str = "1.0.0"
    capabilities: AdapterCapabilities
    policy: TermsPolicy

    #: Brand name used in upstream error messages and fallback dealer names.
    brand_label: ClassVar[str]
    #: Dealer name used when a row's dealer is missing from ``dealerInfo`` and has no city.
    fallback_dealer_name: ClassVar[str]
    graphql_url: ClassVar[str]
    inventory_query: ClassVar[str]
    detail_query: ClassVar[str]

    def __init__(self, *, page_size: int = DEFAULT_PAGE_SIZE) -> None:
        if not 1 <= page_size <= MAX_PAGE_SIZE:
            raise ValueError(
                f"{self.brand_label} getInventory page_size must be between 1 and {MAX_PAGE_SIZE}"
                " (UPS-001)."
            )
        self._page_size = page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> Self:
        """Build from application Settings (per-adapter page size override)."""
        return cls(page_size=cfg.page_size_for(cls.id, DEFAULT_PAGE_SIZE))

    # ----------------------------------------------------------------------------- brand hooks

    @abstractmethod
    def search_filter(self, q: AdapterQuery) -> dict[str, Any]:
        """Return the ``FilterInput`` variable for one catalog-model search (without radius)."""

    @abstractmethod
    def extract_media(self, item: dict[str, Any]) -> Media:
        """Return search-row media (hotlinked upstream URLs only)."""

    @abstractmethod
    def extract_detail_media(self, item: dict[str, Any]) -> DetailMedia | None:
        """Return VIN-detail media (primary plus extra angles), or ``None`` without imagery."""

    @abstractmethod
    def infer_model_slug(self, item: dict[str, Any]) -> str | None:
        """Map an upstream row to a catalog model slug for VIN-only detail lookups."""

    def accept_row(
        self,
        item: dict[str, Any],
        *,
        model: CatalogModel | None,
        drift: list[DriftObservation],
    ) -> bool:
        """Return False to drop a row the brand's filter cannot exclude upstream."""
        del item, model, drift
        return True

    def advertised_price(self, item: dict[str, Any]) -> float | None:
        """Return the dealer advertised price when the brand reports one."""
        del item
        return None

    def extract_trim(self, item: dict[str, Any]) -> str | None:
        """Return the vehicle trim when the brand reports one apart from the model name."""
        del item
        return None

    # ------------------------------------------------------------------------- inventory search

    def _search_request(self, q: AdapterQuery, *, page_index: int) -> UpstreamRequest:
        if not q.years:
            raise ValueError(f"Catalog model {q.model.slug!r} has no supported years in window.")

        return UpstreamRequest(
            method="POST",
            url=self.graphql_url,
            headers=dict(JSON_HEADERS),
            json_body={
                "operationName": "GetInventory",
                "query": self.inventory_query,
                "variables": {
                    "zip": q.zip,
                    "filter": {
                        "locatorRange": min(q.radius_mi, self.capabilities.max_radius),
                        **self.search_filter(q),
                    },
                    "sorting": [dict(s) for s in SORTING],
                    "pagination": {"pageIndex": page_index, "pageSize": self._page_size},
                },
            },
            idempotent=True,
            max_retries=self.policy.max_retries,
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [self._search_request(q, page_index=1)]

    def _extract_inventory_root(self, resp: UpstreamResponse) -> dict[str, Any]:
        payload = resp.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError(
                f"{self.brand_label} GraphQL response must be a JSON object."
            )
        data = payload.get("data")
        inv = data.get("getInventory") if isinstance(data, dict) else None
        if not isinstance(inv, dict):
            if payload.get("errors"):
                raise UpstreamPayloadError(
                    f"{self.brand_label} getInventory returned a GraphQL error."
                )
            raise UpstreamPayloadError(f"{self.brand_label} response missing 'data.getInventory'.")
        return inv

    def _total_pages(self, inv: dict[str, Any]) -> int:
        reported_pages = _int_or_none(inv.get("totalPages")) or 0
        total_count = _int_or_none(inv.get("numberOfFilteredVehicles")) or 0
        computed_pages = math.ceil(total_count / self._page_size) if total_count > 0 else 1
        return max(1, reported_pages, computed_pages)

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        inv = self._extract_inventory_root(first)
        cap = min(self._total_pages(inv), max_pages, self.policy.max_requests_per_search)
        if cap <= 1:
            return []
        return [self._search_request(q, page_index=p) for p in range(2, cap + 1)]

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        if not responses:
            return ParsedInventory(vehicles=(), total_reported=0, total_pages=0)

        drift: list[DriftObservation] = []
        vehicles: list[RawVehicle] = []
        dealers_by_id: dict[str, RawDealer] = {}
        page_rows: list[list[dict[str, Any]]] = []
        total_reported: int | None = None
        total_pages = 1

        # Pass 1: validate pages and merge dealerInfo across all fetched pages before joining rows.
        for idx, resp in enumerate(responses):
            try:
                inv = self._extract_inventory_root(resp)
            except UpstreamPayloadError:
                if idx == 0:
                    raise
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            if idx == 0:
                total_reported = _int_or_none(inv.get("numberOfFilteredVehicles"))
                total_pages = self._total_pages(inv)

            dealers_by_id.update(_index_dealer_info(inv.get("dealerInfo")))

            result_list = inv.get("result")
            if result_list is None:
                continue
            if not isinstance(result_list, list):
                if idx == 0:
                    raise UpstreamPayloadError(
                        f"{self.brand_label} 'getInventory.result' is not a list."
                    )
                drift.append(DriftObservation(kind=MALFORMED_PAGE, value=str(idx + 1)))
                continue

            page_rows.append([r for r in result_list if isinstance(r, dict)])

        # Pass 2: parse each vehicle with fresh per-row locals (no shared state across iterations).
        for rows in page_rows:
            for item in rows:
                if not self.accept_row(item, model=q.model, drift=drift):
                    continue
                parsed_v = self._parse_vehicle_row(
                    item,
                    dealers_by_id=dealers_by_id,
                    model_slug=q.model.slug,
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

    def _fallback_dealer(
        self, dealer_id: str | None, dealer_location: str | None
    ) -> RawDealer | None:
        if not dealer_id and not dealer_location:
            return None
        city: str | None = None
        state: str | None = None
        if dealer_location:
            extracted = extract_city_state_from_address(dealer_location)
            if extracted is not None:
                city, state = extracted
        name = f"{self.brand_label} of {city}" if city else self.fallback_dealer_name
        return RawDealer(
            raw_code=dealer_id,
            name=name,
            city=city,
            state=state,
        )

    def _parse_vehicle_row(
        self,
        item: dict[str, Any],
        *,
        dealers_by_id: dict[str, RawDealer],
        model_slug: str | None,
        drift: list[DriftObservation],
    ) -> RawVehicle | None:
        vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if vin is None:
            drift.append(DriftObservation(kind="INVALID_VIN", value=str(item.get("vin"))))
            return None

        year = _int_or_none(item.get("modelYear"))
        if year is None:
            drift.append(DriftObservation(kind="MISSING_MODEL_YEAR", value=vin))
            return None

        avail_status, avail_label = _parse_status(item.get("orderStatus"), drift)
        avail_date = parse_iso_date(clean_str(item.get("dealerEstArrivalDate")))
        dt_code, dt_label = _parse_drivetrain(item.get("engineDriveType"), drift)
        ext_color, ext_generic, int_color = _extract_colors(item)

        dealer_id = clean_str(str(item.get("dealerId") or ""))
        dealer_loc = clean_str(item.get("dealerLocation"))
        dealer = dealers_by_id.get(dealer_id) if dealer_id else None
        if dealer is None:
            dealer = self._fallback_dealer(dealer_id, dealer_loc)

        dist_val = _float_or_none(item.get("distanceToLocatorZip"))
        distance = round(dist_val, 2) if dist_val is not None and dist_val >= 0 else None

        vdp_url = normalize_https_url(clean_str(item.get("vehicleDetailsPage")))
        detail_ref = (
            encode_detail_ref(
                model_slug=model_slug,
                model_year=year,
                dealer_code=dealer.raw_code if dealer else dealer_id,
                dealer_zip=dealer.zip if dealer else None,
            )
            if model_slug
            else None
        )

        return RawVehicle(
            vin=vin,
            model_year=year,
            model_variant=None,
            trim=self.extract_trim(item),
            exterior_color=ext_color,
            exterior_generic_color=ext_generic,
            exterior_swatch_hex=None,
            interior_color=int_color,
            drivetrain=dt_code,
            drivetrain_label=dt_label,
            msrp=positive_float(item.get("totalMsrp")),
            advertised_price=self.advertised_price(item),
            availability_status=avail_status,
            availability_label=avail_label,
            availability_date=avail_date,
            seller_type="DEALER",
            dealer=dealer,
            distance_miles=distance,
            upstream_days_on_lot=(
                _nonneg_int_or_none(item.get("daysOnLot"))
                if self.capabilities.provides_days_on_lot
                else None
            ),
            media=self.extract_media(item),
            links=Links(dealer_vehicle_page=vdp_url),
            detail_ref=detail_ref,
            attribution=None,
        )

    # ------------------------------------------------------------------------------ VIN detail

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        norm_vin = normalize_vin(vin)
        if norm_vin is None:
            return None
        return UpstreamRequest(
            method="POST",
            url=self.graphql_url,
            headers=dict(JSON_HEADERS),
            json_body={
                "operationName": "GetInventoryByIdentifier",
                "query": self.detail_query,
                "variables": {"identifier": norm_vin},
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
        norm_vin = normalize_vin(vin) or vin
        fallback_slug = (model.slug if model else None) or (
            ref.get("model_slug") if isinstance(ref, dict) else None
        )

        def not_listed(
            slug: str | None = fallback_slug, drift: tuple[DriftObservation, ...] = ()
        ) -> ParsedDetail:
            return ParsedDetail(
                vin=norm_vin,
                model_slug=slug,
                vehicle=None,
                items=(),
                links=Links(),
                not_listed=True,
                drift=drift,
            )

        if response.status_code == 404:
            return not_listed()
        if response.status_code != 200:
            raise UpstreamStatusError(response.status_code)

        payload = response.json()
        if not isinstance(payload, dict):
            raise UpstreamPayloadError(
                f"{self.brand_label} getInventoryByIdentifier response must be a JSON object."
            )

        data = payload.get("data")
        inv = data.get("getInventoryByIdentifier") if isinstance(data, dict) else None
        if not isinstance(inv, dict):
            if _is_unlisted_vin_graphql_error(payload):
                return not_listed()
            raise UpstreamPayloadError(
                f"{self.brand_label} response missing 'data.getInventoryByIdentifier'."
            )

        result_list = inv.get("result")
        if (
            not isinstance(result_list, list)
            or not result_list
            or not isinstance(result_list[0], dict)
        ):
            return not_listed()

        item = result_list[0]
        returned_vin = normalize_vin(item.get("vin") if isinstance(item.get("vin"), str) else None)
        if returned_vin and returned_vin != norm_vin:
            return not_listed()

        drift: list[DriftObservation] = []
        if not self.accept_row(item, model=model, drift=drift):
            return not_listed(drift=tuple(drift))

        model_slug = fallback_slug or self.infer_model_slug(item)
        dealers_by_id = _index_dealer_info(inv.get("dealerInfo"))
        raw_vehicle = self._parse_vehicle_row(
            item,
            dealers_by_id=dealers_by_id,
            model_slug=model_slug,
            drift=drift,
        )
        if raw_vehicle is None:
            return not_listed(slug=model_slug, drift=tuple(drift))

        items = self._build_detail_items(item, raw_vehicle)
        return ParsedDetail(
            vin=norm_vin,
            model_slug=model_slug,
            vehicle=raw_vehicle,
            items=tuple(items),
            links=raw_vehicle.links,
            media=self.extract_detail_media(item),
            not_listed=False,
            drift=tuple(drift),
        )

    def _build_detail_items(
        self, item: dict[str, Any], raw_vehicle: RawVehicle
    ) -> list[DetailItem]:
        """Build DET-003 items in closed section order without empty or ``$NaN`` entries."""
        items: list[DetailItem] = []

        def add(section: Any, label: str, value: str | None) -> None:
            cleaned_label = clean_str(label)
            cleaned_val = clean_str(value)
            if not cleaned_label or not cleaned_val:
                return
            items.append(DetailItem(section=section, label=cleaned_label, value=cleaned_val))

        # 1. Pricing (never emits "$NaN" when prices are missing or 0).
        base_msrp = positive_float(item.get("baseMsrp"))
        dest_fee = positive_float(item.get("destinationAndHandling"))
        total_msrp = raw_vehicle.msrp
        if base_msrp is not None and (total_msrp is None or base_msrp < total_msrp):
            add("Pricing", "Base MSRP", format_currency(base_msrp))
        if dest_fee is not None:
            add("Pricing", "Destination and Handling", format_currency(dest_fee))
        if total_msrp is not None:
            add("Pricing", "Total MSRP", format_currency(total_msrp))
        if raw_vehicle.advertised_price is not None:
            add("Pricing", "Dealer Price", format_currency(raw_vehicle.advertised_price))

        # 2. Performance
        hp = positive_float(item.get("horsepower"))
        if hp is not None:
            add("Performance", "Horsepower", f"{round(hp)} hp")
        accel = positive_float(item.get("acceleration"))
        if accel is not None:
            add("Performance", "0-60 mph", f"{accel:g} sec")

        # 3. Drivetrain & range
        if raw_vehicle.drivetrain != "UNKNOWN":
            add("Drivetrain & range", "Drivetrain", raw_vehicle.drivetrain_label)
        mpge = positive_float(item.get("milesPerGallonEqv"))
        if mpge is not None:
            add("Drivetrain & range", "EPA Est. Combined", f"{round(mpge)} MPGe")
        add("Drivetrain & range", "Powertrain", clean_str(item.get("powertrain")))
        fuel_raw = clean_str(item.get("fuelType"))
        if fuel_raw:
            add("Drivetrain & range", "Fuel", "Electric" if fuel_raw == "E" else fuel_raw)

        # 4. Options & packages (deduplicate repeated package rows by code/name).
        paint_code: str | None = None
        upholstery_code: str | None = None
        packages: list[str] = []
        accessories: list[str] = []
        installed_opts: list[str] = []
        seen_opt_keys: set[tuple[str, str]] = set()
        options_raw = item.get("options")
        if isinstance(options_raw, list):
            for opt in options_raw:
                if not isinstance(opt, dict):
                    continue
                opt_code = clean_str(opt.get("code"))
                opt_name = clean_str(opt.get("name"))
                if opt.get("isPaint") is True:
                    if paint_code is None and opt_code:
                        paint_code = opt_code
                    continue
                if opt.get("isUpholstery") is True:
                    if upholstery_code is None and opt_code:
                        upholstery_code = opt_code
                    continue
                if not opt_name:
                    continue
                bucket = (
                    "pkg"
                    if opt.get("isPackage") is True
                    else ("acc" if opt.get("isAccessory") is True else "opt")
                )
                dedupe_key = (bucket, (opt_code or opt_name).lower())
                if dedupe_key in seen_opt_keys:
                    continue
                seen_opt_keys.add(dedupe_key)
                price = positive_float(opt.get("price"))
                price_fmt = format_currency(price) if price is not None else None
                formatted = f"{opt_name}: {price_fmt}" if price_fmt else opt_name
                if bucket == "pkg":
                    packages.append(formatted)
                elif bucket == "acc":
                    accessories.append(formatted)
                else:
                    installed_opts.append(formatted)

        for pkg in packages:
            add("Options & packages", "Package", pkg)
        for acc in accessories:
            add("Options & packages", "Accessory", acc)
        for opt_val in installed_opts:
            add("Options & packages", "Option", opt_val)
        add("Options & packages", "Technical Highlights", clean_str(item.get("technicalText")))

        # 5. Order & production
        add("Order & production", "Production Number", clean_str(item.get("productionNumber")))
        add(
            "Order & production",
            "Model Code",
            clean_str(item.get("qualifiedModelCode")) or clean_str(item.get("code")),
        )
        add(
            "Order & production",
            "Paint Code",
            paint_code or clean_str(item.get("exteriorColorCode")),
        )
        add(
            "Order & production",
            "Upholstery Code",
            upholstery_code or clean_str(item.get("interiorColorCode")),
        )
        add(
            "Order & production",
            "Body Style",
            clean_str(as_dict(item.get("bodyStyle")).get("name")),
        )

        # 6. Logistics
        if raw_vehicle.availability_status != "UNKNOWN":
            add("Logistics", "Inventory Status", raw_vehicle.availability_label)
        if raw_vehicle.availability_date is not None:
            add("Logistics", "Estimated Arrival Date", format_date(raw_vehicle.availability_date))
        if raw_vehicle.upstream_days_on_lot is not None:
            add("Logistics", "Days on Lot", str(raw_vehicle.upstream_days_on_lot))
        add("Logistics", "Order Type", clean_str(item.get("orderType")))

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
            add("Dealer", "Website", dealer.website_url)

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
