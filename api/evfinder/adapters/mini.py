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

"""MINI USA GraphQL inventory and VIN-detail adapter (MFR-MINI, NFR-003, UPS-001, UPS-010).

Thin brand configuration over the shared BMW Group core in ``bmw_group``. MINI differs from BMW
in endpoint, the ``brand: MI`` argument, model-code keyed search (``filter.models``, e.g.
``27MP``), Shift Digital photo media, the ``internetPrice`` advertised price, and a parse-time
BEV guard: the ``U25`` Countryman platform also carries gas S / JCW variants (MFR-MINI).
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

from evfinder.adapters.base import (
    AdapterCapabilities,
    AdapterQuery,
    DriftObservation,
    TermsPolicy,
)
from evfinder.adapters.bmw_group import (
    DEALER_INFO_FIELDS,
    BmwGroupAdapter,
    clean_str,
    positive_float,
)
from evfinder.catalog.models import CatalogModel
from evfinder.normalize.formatters import normalize_https_url
from evfinder.schemas.models import DetailMedia, Media, MediaPrimary

MINI_GRAPHQL_URL = "https://www.miniusa.com/bin/services/gateway.inventory.json/v1/inventory-search-service/graphql"
#: BMW Group "MINI Terms" PDF (clause-identical to the BMW Terms) exactly as the miniusa.com
#: footer links it; ``KeyId`` is the public document-service key in that link (401 without it).
MINI_TERMS_URL = (
    "https://login.bmwusa.com/pm2/pm-document-service/api/v1link/documents/policyName/"
    "MINI_APP_TAC/US/PDF?KeyId=dbf0a542-ebd1-4ff0-a9a7-55172fbfce35&language=en"
)
MINI_IMAGE_HOST = "https://mini.assets.shiftdigitalinventory.com"

#: ``fuelType`` value MINI reports for battery-electric vehicles (``"O"`` = petrol).
_BEV_FUEL_TYPE = "E"

#: Two-letter model-code suffix (after the two-digit model year) -> catalog slug. ``MP`` is the
#: Countryman SE ALL4; ``MM``/``MR``/``MU``/``MO`` are gas Countryman variants (never mapped).
_MODEL_SUFFIX_TO_SLUG: dict[str, str] = {"MP": "countryman-se-all4"}

#: ``priorityCode`` values of unsold new stock, as MINI's own inventory client filters them
#: (``2`` = dealer ``Center Own Use``, ``3`` = ``Priority Stock``); ``1`` is a customer-sold order.
_NEW_STOCK_PRIORITIES: tuple[str, ...] = ("2", "3", "4", "5")

_SEARCH_FIELDS = """
      vin
      name
      modelYear
      code
      qualifiedModelCode
      modelRange { code name }
      bodyStyle { code name }
      engineDriveType { code name }
      fuelType
      powertrain
      horsepower
      acceleration
      milesPerGallonEqv
      baseMsrp
      totalMsrp
      destinationAndHandling
      internetPrice
      orderStatus
      orderType
      priorityCode
      used
      serviceloaner
      dealerEstArrivalDate
      productionNumber
      technicalText
      exteriorColorCode
      exteriorColorDescription
      exteriorGenericColor
      interiorColorCode
      interiorColorDescription
      interiorGenericColor
      vehicleDetailsPage
      dealerId
      dealerLocation
      distanceToLocatorZip
      images
"""

#: VIN detail adds the full option list (packages, accessories, prices); search rows omit it
#: because it is ~70% of each row and the row already carries its colour descriptions.
_DETAIL_FIELDS = (
    _SEARCH_FIELDS
    + """      options { name code price isPaint isUpholstery isPackage isAccessory }
"""
)

_GET_INVENTORY_QUERY = f"""
query GetInventory(
  $zip: String!,
  $filter: FilterInput,
  $sorting: [SortingInput],
  $pagination: PaginationInput
) {{
  getInventory(
    brand: MI,
    zip: $zip,
    bucket: BYO,
    filter: $filter,
    sorting: $sorting,
    pagination: $pagination
  ) {{
    numberOfFilteredVehicles
    pageNumber
    totalPages
    errorCode
{DEALER_INFO_FIELDS}
    result {{
{_SEARCH_FIELDS}
    }}
  }}
}}
""".strip()

_GET_INVENTORY_BY_IDENTIFIER_QUERY = f"""
query GetInventoryByIdentifier($identifier: String!) {{
  getInventoryByIdentifier(identifier: $identifier) {{
{DEALER_INFO_FIELDS}
    result {{
{_DETAIL_FIELDS}
    }}
  }}
}}
""".strip()


def _model_suffix(code: Any) -> str | None:
    """Return the model-code suffix (``"27MP"`` -> ``"MP"``), or ``None`` when malformed."""
    cleaned = clean_str(code)
    if cleaned is None or len(cleaned) != 4 or not cleaned[:2].isdigit():
        return None
    return cleaned[2:].upper()


def _is_new_stock(item: dict[str, Any]) -> bool:
    """Return whether a row is new, unsold stock (not used, not a loaner, not customer-sold)."""
    if item.get("used") is True or item.get("serviceloaner") is True:
        return False
    priority = clean_str(item.get("priorityCode"))
    return priority is None or priority in _NEW_STOCK_PRIORITIES


def _image_urls(item: dict[str, Any]) -> list[str]:
    """Split MINI's pipe-delimited ``images`` string into unique hotlinkable HTTPS URLs."""
    raw = item.get("images")
    if not isinstance(raw, str):
        return []
    urls: list[str] = []
    for part in raw.split("|"):
        url = normalize_https_url(clean_str(part))
        if url and url.startswith(f"{MINI_IMAGE_HOST}/") and url not in urls:
            urls.append(url)
    return urls


class MiniAdapter(BmwGroupAdapter):
    """MINI USA: ``filter.models`` keyed search, dealer photos, advertised ``internetPrice``."""

    id = "mini"
    brand_label: ClassVar[str] = "MINI"
    fallback_dealer_name: ClassVar[str] = "MINI Dealer"
    graphql_url: ClassVar[str] = MINI_GRAPHQL_URL
    inventory_query: ClassVar[str] = _GET_INVENTORY_QUERY
    detail_query: ClassVar[str] = _GET_INVENTORY_BY_IDENTIFIER_QUERY

    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=False,
        max_radius=250,
        result_window_cap=None,
        national_query=False,
        provides_in_transit=True,
        provides_advertised_price=True,
        provides_days_on_lot=False,
        accepts_year_list=True,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("upstreamDaysOnLot",),
        allowed_transports=("server",),
        image_hosts=(MINI_IMAGE_HOST,),
    )

    # Same BMW Group Terms of Use as bmwusa.com, so the same policy as BmwAdapter (MFR-MINI).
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
        terms_url=MINI_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 13),
    )

    def search_filter(self, q: AdapterQuery) -> dict[str, Any]:
        suffix = q.model.upstream.get("modelCode")
        if not suffix:
            raise ValueError(f"Catalog model {q.model.slug!r} has no MINI upstream modelCode.")
        # New, unsold stock only, as MINI's own client asks: without these MINI also returns used
        # cars, service loaners, and customer-sold orders. ``sold`` is deliberately not sent: MINI
        # flags almost all unsold dealer stock ``sold: true``, so ``sold: false`` empties results.
        # ``excludeStopSale`` stays off as for BMW (UPS-008).
        return {
            "models": [f"{year % 100:02d}{suffix}" for year in sorted(q.years)],
            "fuelTypes": [_BEV_FUEL_TYPE],
            "excludeStopSale": False,
            "used": False,
            "serviceLoaner": False,
            "priorities": list(_NEW_STOCK_PRIORITIES),
        }

    def accept_row(
        self,
        item: dict[str, Any],
        *,
        model: CatalogModel | None,
        drift: list[DriftObservation],
    ) -> bool:
        """Keep only new, unsold Countryman SE rows (search rows and standalone VIN detail alike).

        A row must carry a known SE model code (and the queried model's, when one is given) and,
        when reported, ``fuelType`` ``E``; VIN detail has no upstream filter, so used, loaner, and
        customer-sold vehicles are dropped here too.
        """
        code = clean_str(item.get("code")) or "unknown"
        fuel = clean_str(item.get("fuelType"))
        suffix = _model_suffix(item.get("code"))
        slug = _MODEL_SUFFIX_TO_SLUG.get(suffix) if suffix else None
        fuel_is_bev = fuel is None or fuel.upper() == _BEV_FUEL_TYPE

        kind: str | None = None
        if not fuel_is_bev or (slug is None and fuel is None):
            kind = "NON_BEV_ROW"
        elif slug is None or (model is not None and slug != model.slug):
            kind = "WRONG_MODEL_ROW"
        elif not _is_new_stock(item):
            kind = "NOT_NEW_STOCK_ROW"
        if kind is None:
            return True
        drift.append(
            DriftObservation(kind=kind, value=code, detail=f"fuelType={fuel}" if fuel else None)
        )
        return False

    def advertised_price(self, item: dict[str, Any]) -> float | None:
        return positive_float(item.get("internetPrice"))

    def extract_media(self, item: dict[str, Any]) -> Media:
        urls = _image_urls(item)
        if not urls:
            return Media(hotlink_only=True)
        return Media(primary=MediaPrimary(url=urls[0], kind="PHOTO"), hotlink_only=True)

    def extract_detail_media(self, item: dict[str, Any]) -> DetailMedia | None:
        urls = _image_urls(item)
        if not urls:
            return None
        return DetailMedia(
            primary=MediaPrimary(url=urls[0], kind="PHOTO"),
            angles=urls[1:] or None,
            hotlink_only=True,
        )

    def infer_model_slug(self, item: dict[str, Any]) -> str | None:
        suffix = _model_suffix(item.get("code"))
        return _MODEL_SUFFIX_TO_SLUG.get(suffix) if suffix else None
