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

"""Adapter interface, capability declarations and request policy."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.core.validation import ListingIdFormat
from evfinder.schemas.models import (
    Attribution,
    AvailabilityStatus,
    DealerKind,
    DetailItem,
    DetailMedia,
    Drivetrain,
    Geo,
    Links,
    Media,
)
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamTransport

if TYPE_CHECKING:
    from evfinder.core.observability import DriftTracker


@dataclass(frozen=True, slots=True)
class HeaderException:
    """Typed per-adapter header exception required for an upstream lookup."""

    name: str
    value: str
    reason: str
    match: Literal["exact", "prefix"] = "exact"

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("HeaderException.name must be non-empty.")
        if not self.value.strip():
            raise ValueError("HeaderException.value must be non-empty.")
        if not self.reason.strip():
            raise ValueError(
                "HeaderException.reason must document why the header exception is required."
            )
        if self.match == "prefix" and self.name.strip().lower() in ("origin", "referer"):
            parsed = urlsplit(self.value.strip())
            if parsed.scheme != "https" or not parsed.netloc or not parsed.path.startswith("/"):
                raise ValueError(
                    "Prefix HeaderException for Origin/Referer must include an https://<host>/ path."
                )

    def matches(self, candidate: str) -> bool:
        """Return True if ``candidate`` header value is covered by this exception."""
        val = candidate.strip()
        target = self.value.strip()
        return val.startswith(target) if self.match == "prefix" else val == target


@dataclass(frozen=True, slots=True)
class TermsPolicy:
    """Machine-readable upstream request and caching policy."""

    max_cache_ttl: int
    history_allowed: bool
    panel_allowed: bool
    max_requests_per_search: int
    max_retries: int
    required_disclaimers: tuple[str, ...]
    link_policy: Literal["unchanged", "standard"]
    image_policy: Literal["hotlink_only", "rehost_allowed"]
    geo_registry_allowed: bool
    totals_allowed: bool
    terms_url: str | None
    terms_reviewed_at: date
    extra_headers: tuple[HeaderException, ...] = ()
    scope_label: str | None = None
    notes: str | None = None
    # The adapter's requests carry the visitor's User-Agent
    # (``UpstreamRequest.forward_user_agent``); ``notes`` must say why the upstream needs it.
    forward_user_agent: bool = False

    def __post_init__(self) -> None:
        if self.forward_user_agent and not (self.notes or "").strip():
            raise ValueError(
                "TermsPolicy.forward_user_agent requires notes documenting why the upstream "
                "needs a browser User-Agent."
            )
        seen: set[str] = set()
        for entry in self.extra_headers:
            key = entry.name.strip().lower()
            if key in seen:
                raise ValueError(f"Duplicate header exception declared for {entry.name!r}.")
            seen.add(key)

    def extra_header_map(self) -> dict[str, str]:
        """Return exact-match declared header exceptions as a ``{name: value}`` dict."""
        return {entry.name: entry.value for entry in self.extra_headers if entry.match == "exact"}


@dataclass(frozen=True, slots=True)
class AdapterCapabilities:
    """Declared adapter capabilities."""

    needs_geo: bool = False
    has_detail: bool = False
    has_window_sticker: bool = False
    max_radius: int = 250
    result_window_cap: int | None = None
    national_query: bool = False
    provides_in_transit: bool = True
    provides_advertised_price: bool = False
    provides_days_on_lot: bool = False
    accepts_year_list: bool = False
    provides_dealer_coordinates: bool = False
    distance_ordered: bool = False
    supports_vin_only_detail: bool = False
    unreported_fields: tuple[str, ...] = ()
    allowed_transports: tuple[Literal["server", "client-direct"], ...] = ("server",)
    image_hosts: tuple[str, ...] = ()
    # Model slugs whose VIN-detail endpoint is known to 404 for vehicles the inventory search still
    # lists (Ford E-Transit). For those models only, a detail 404 is answered from the fresh
    # search-row snapshot instead of "no longer listed" (within max_cache_ttl).
    detail_404_snapshot_models: tuple[str, ...] = ()
    # Calls from cloud egress are blocked by the maker, so deployed envs must configure
    # the Cloudflare relay; app start-up refuses otherwise.
    requires_relay: bool = False
    # Format of the canonical listing identifier emitted by this adapter ("vin" for 17-char ISO
    # VINs, "hex32" for Rivian-style 32-char hex configIds or VINs).
    listing_id_format: ListingIdFormat = "vin"
    # True when upstream search depends only on the searcher ZIP (e.g. direct delivery) rather than
    # search radius. All radii then share a single cache bucket, and radius filtering
    # (``normalize_inventory``, ``filter_response_by_radius``) keeps every vehicle regardless of
    # distance and emits ``InventoryMeta.radius_applied = False``.
    radius_independent: bool = False
    # Non-200 HTTP statuses (e.g. Rivian's HTTP 400 NO_DC) that InventoryService should pass to
    # the adapter's next_requests/parse hooks instead of immediately treating as upstream failure.
    accepted_non_200_statuses: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class AdapterQuery:
    """Yearless adapter search query covering all model years in the catalog window."""

    model: CatalogModel
    years: tuple[int, ...]
    zip: str
    radius_mi: int
    geo: Geo | None = None


@dataclass(frozen=True, slots=True)
class RawDealer:
    """Dealer data emitted by an adapter prior to geo resolution."""

    raw_code: str | None
    name: str
    address: str | None = None
    city: str | None = None
    state: str | None = None
    zip: str | None = None
    phone: str | None = None
    website_url: str | None = None
    lat: float | None = None
    lon: float | None = None
    kind: DealerKind | None = None


@dataclass(frozen=True, slots=True)
class RawVehicle:
    """Adapter-parsed vehicle record prior to shared normalization (color family, geo, window)."""

    vin: str | None
    model_year: int
    model_variant: str | None
    trim: str | None
    exterior_color: str | None
    exterior_generic_color: str | None
    exterior_swatch_hex: str | None
    interior_color: str | None
    drivetrain: Drivetrain
    drivetrain_label: str
    msrp: float | None
    advertised_price: float | None
    availability_status: AvailabilityStatus
    availability_label: str
    availability_date: date | None
    seller_type: Literal["DEALER", "MANUFACTURER_DIRECT"]
    dealer: RawDealer | None
    distance_miles: float | None
    upstream_days_on_lot: int | None
    media: Media
    links: Links
    detail_ref: str | None
    attribution: Attribution | None = None
    interior_swatch_hex: str | None = None
    listing_id: str | None = None


MALFORMED_PAGE = "MALFORMED_PAGE"


@dataclass(frozen=True, slots=True)
class DriftObservation:
    """Structured drift signal emitted by a pure adapter ``parse`` method."""

    kind: str
    value: str
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedInventory:
    """Pure adapter output consumed by the shared normalization pipeline."""

    vehicles: tuple[RawVehicle, ...]
    total_reported: int | None = None
    total_pages: int = 1
    window_capped: bool = False
    drift: tuple[DriftObservation, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedDetail:
    """Pure adapter VIN-detail output prior to dealer geo resolution and response assembly."""

    vin: str | None
    model_slug: str | None
    vehicle: RawVehicle | None
    items: tuple[DetailItem, ...]
    links: Links
    media: DetailMedia | None = None
    not_listed: bool = False
    drift: tuple[DriftObservation, ...] = ()
    listing_id: str | None = None


@runtime_checkable
class Adapter(Protocol):
    """Pure make-adapter contract."""

    id: str
    version: str
    capabilities: AdapterCapabilities
    policy: TermsPolicy

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]: ...

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]: ...

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory: ...

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None: ...

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail: ...

    async def detail(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        model: CatalogModel | None = None,
        read_timeout: float | None = None,
    ) -> ParsedDetail | None: ...


@runtime_checkable
class CursorPaginated(Protocol):
    """Optional adapter hook for sequential opaque-cursor pagination.

    Adapters whose upstream issues a signed/opaque cursor per page (e.g. ``nextPageToken``)
    implement ``next_page_request`` so ``InventoryService`` can walk pages sequentially up to
    the configured page/request ceiling while respecting the shared search deadline.
    """

    def next_page_request(
        self,
        response: UpstreamResponse,
        q: AdapterQuery,
        *,
        page_index: int,
    ) -> UpstreamRequest | None: ...


@runtime_checkable
class RequestPreparer(Protocol):
    """Optional adapter hook: resolve runtime configuration before requests are built.

    Implementations must absorb upstream failures by falling back to last-known-good or configured
    values and reporting drift; only cancellation may propagate.
    """

    async def prepare(
        self,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        drift: DriftTracker,
        read_timeout: float | None = None,
    ) -> None: ...


@runtime_checkable
class BackgroundRefreshable(Protocol):
    """Optional adapter hook: warm adapter-owned caches outside any user request."""

    refresh_interval_seconds: float

    async def refresh_background(
        self, *, transport: UpstreamTransport, read_timeout: float | None = None
    ) -> None: ...


class AdapterRegistry:
    """Maps adapter IDs from catalog make configs to registered Adapter instances."""

    def __init__(self, adapters: list[Adapter] | None = None) -> None:
        self._by_id: dict[str, Adapter] = {}
        for adapter in adapters or ():
            self.register(adapter)

    def register(self, adapter: Adapter) -> None:
        if adapter.id in self._by_id:
            raise ValueError(f"Duplicate adapter id registered: {adapter.id!r}")
        self._by_id[adapter.id] = adapter

    def get(self, adapter_id: str | None) -> Adapter | None:
        if not adapter_id:
            return None
        return self._by_id.get(adapter_id)

    def all(self) -> list[Adapter]:
        return list(self._by_id.values())

    def image_hosts(self) -> tuple[str, ...]:
        """Deduplicated, sorted manufacturer image CDN origins for CSP img-src."""
        hosts: set[str] = set()
        for adapter in self._by_id.values():
            for host in adapter.capabilities.image_hosts:
                hosts.add(host)
        return tuple(sorted(hosts))
