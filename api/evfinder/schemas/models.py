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

"""Public wire contracts.

The published JSON Schema is generated from these models (see ``export.py``); the web client's
types are generated from that schema. Optional fields are omitted when unset; nullable fields are
always present.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


def _is_none(value: object) -> bool:
    return value is None


def _omit() -> Any:
    return Field(default=None, exclude_if=_is_none)


class Wire(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid", frozen=True
    )


Precision = Literal["EXACT", "ADDRESS", "ZIP", "CITY", "NONE"]
ColorFamily = Literal[
    "WHITE", "BLACK", "GRAY", "SILVER", "BLUE", "RED", "GREEN", "BROWN", "ORANGE_YELLOW", "OTHER"
]
Drivetrain = Literal["AWD", "RWD", "FWD", "4WD", "UNKNOWN"]
AvailabilityStatus = Literal["IN_STOCK", "IN_TRANSIT", "IN_PRODUCTION", "UNKNOWN"]
# Manufacturer-operated location type for direct-sales makes; omitted for franchised dealers.
# HUB marks non-public storage/PDI sites whose street address the maker does not publish.
DealerKind = Literal["DELIVERY_CENTER", "STUDIO", "SERVICE_CENTER", "SHOWROOM", "HUB"]
Section = Literal[
    "Pricing",
    "Performance",
    "Drivetrain & range",
    "Options & packages",
    "Order & production",
    "Logistics",
    "Specs & warranty",
    "Dealer",
]


class Geo(Wire):
    lat: float | None
    lon: float | None
    precision: Precision


class Dealer(Wire):
    name: str
    code: str | None = _omit()
    address: str | None = _omit()
    city: str | None = _omit()
    state: str | None = _omit()
    zip: str | None = _omit()
    phone: str | None = _omit()
    website_url: str | None = _omit()
    kind: DealerKind | None = _omit()
    geo: Geo


class MediaVariant(Wire):
    width: int
    url: str


class MediaPrimary(Wire):
    url: str
    profile_url: str | None = _omit()
    kind: Literal["RENDER", "PHOTO"]
    variants: list[MediaVariant] | None = _omit()
    profile_variants: list[MediaVariant] | None = _omit()


class Media(Wire):
    primary: MediaPrimary | None = _omit()
    hotlink_only: bool
    attribution: str | None = _omit()


class DetailMedia(Wire):
    primary: MediaPrimary | None = _omit()
    angles: list[str] | None = _omit()
    hotlink_only: bool


class Links(Wire):
    dealer_vehicle_page: str | None = _omit()
    window_sticker: str | None = _omit()
    online_sales: str | None = _omit()


class Availability(Wire):
    status: AvailabilityStatus
    label: str
    date: date | None


class Pricing(Wire):
    advertised: float | None


class Seller(Wire):
    type: Literal["DEALER", "MANUFACTURER_DIRECT"]


class Attribution(Wire):
    disclaimer: str | None = _omit()
    source_label: str | None = _omit()


class VehicleCore(Wire):
    id: str
    vin: str | None
    make: str
    make_slug: str
    model: str
    model_slug: str
    model_variant: str | None
    model_year: int
    trim: str | None
    exterior_color: str | None
    exterior_color_family: ColorFamily | None
    exterior_swatch_hex: str | None
    interior_color: str | None
    interior_swatch_hex: str | None = None
    drivetrain: Drivetrain
    drivetrain_label: str
    msrp: float | None
    pricing: Pricing
    availability: Availability
    seller: Seller
    dealer_code: str | None
    upstream_days_on_lot: int | None
    media: Media
    links: Links
    attribution: Attribution | None

    @model_validator(mode="before")
    @classmethod
    def _backfill_id_from_vin(cls, data: Any) -> Any:
        # Backfill id from vin when deserializing pre-upgrade L2 cache entries.
        if isinstance(data, dict) and "id" not in data and isinstance(data.get("vin"), str):
            return {**data, "id": data["vin"]}
        return data


class Vehicle(VehicleCore):
    """Vehicle record as delivered inside an inventory response."""

    distance_miles: float | None
    detail_ref: str | None


class Listing(VehicleCore):
    """Vehicle snapshot without search-relative fields, plus its dealer."""

    dealer: Dealer | None
    retrieved_at: datetime


class InventoryQuery(Wire):
    make: str
    model: str
    zip: str
    radius: int


class Warning(Wire):
    code: str
    message: str
    params: dict[str, Any] | None = _omit()


class SearchOrigin(Wire):
    """Server-resolved ZIP centroid for map framing."""

    zip: str
    lat: float
    lng: float


class InventoryMeta(Wire):
    years: list[int]
    total_reported: int | None
    returned: int
    complete: bool
    warnings: list[Warning]
    unreported_fields: list[str]
    totals_allowed: bool
    disclaimers: list[str] = Field(default_factory=list)
    scope_label: str | None = _omit()
    fetched_at: datetime
    source: str
    origin: SearchOrigin | None = _omit()
    # False when the maker's search ignores distance (regional delivery), so vehicles were not
    # clipped to ``query.radius``. Omitted (treat as True) for radius-filtered makes.
    radius_applied: bool | None = _omit()


class InventoryResponse(Wire):
    query: InventoryQuery
    vehicles: list[Vehicle]
    dealers: dict[str, Dealer]
    meta: InventoryMeta


class DetailItem(Wire):
    section: Section | None = _omit()
    label: str
    value: str


class VinDetailResponse(Wire):
    id: str
    vin: str | None
    listing: Listing
    items: list[DetailItem]
    links: Links
    media: DetailMedia | None = _omit()

    @model_validator(mode="before")
    @classmethod
    def _backfill_id_from_vin(cls, data: Any) -> Any:
        # Backfill id from vin when deserializing pre-upgrade L2 cache entries.
        if isinstance(data, dict) and "id" not in data and isinstance(data.get("vin"), str):
            return {**data, "id": data["vin"]}
        return data


# Catalog -----------------------------------------------------------------------------------


class CatalogNotice(Wire):
    title: str
    body: str
    url: str | None = _omit()


class CatalogCapabilities(Wire):
    has_detail: bool
    has_window_sticker: bool
    has_dealer_vdp: bool
    needs_geo: bool
    direct_sales: bool = False


class CatalogPhoto(Wire):
    file: str
    focus: str
    zoom: float | None = _omit()


class CatalogModelOut(Wire):
    slug: str
    display_name: str
    body_style: str
    lifecycle: Literal["active", "winding-down"]
    commercial: bool
    supported_years: list[int]
    aliases: list[str]
    showcase: list[CatalogPhoto]
    capabilities: CatalogCapabilities
    enabled: bool
    notice: CatalogNotice | None = _omit()


class CatalogMakeOut(Wire):
    slug: str
    name: str
    brand_color: str
    enabled: bool
    notice: CatalogNotice | None = _omit()
    models: list[CatalogModelOut]


class YearWindow(Wire):
    first: int
    last: int


class MapConfig(Wire):
    style_light: str | None = _omit()
    style_dark: str | None = _omit()


class CatalogResponse(Wire):
    model_year_window: YearWindow
    makes: list[CatalogMakeOut]
    map: MapConfig | None = _omit()
    # Omitted when the configured landing default is not selectable.
    default_model_key: str | None = _omit()


# Errors ------------------------------------------------------------------------------------


class ErrorBody(Wire):
    code: str
    message: str
    detail: Any | None = _omit()
    request_id: str


class ErrorEnvelope(Wire):
    error: ErrorBody


class VersionResponse(Wire):
    api_version: str


# Client errors -----------------------------------------------------------------------------


class ClientErrorIn(Wire):
    error_message: str = Field(min_length=1, max_length=4096)
    user_agent: str = Field(min_length=1, max_length=1024)
    app_version: str = Field(min_length=1, max_length=128)


class ClientErrorAccepted(Wire):
    status: Literal["OK"] = "OK"
