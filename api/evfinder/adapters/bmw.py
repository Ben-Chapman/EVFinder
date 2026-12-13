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

"""BMW USA GraphQL inventory and VIN-detail adapter (MFR-BMW, NFR-003, UPS-001, UPS-010).

Thin brand configuration over the shared BMW Group core in ``bmw_group``.
"""

from __future__ import annotations

from datetime import date
from typing import Any, ClassVar

from evfinder.adapters.base import AdapterCapabilities, AdapterQuery, TermsPolicy
from evfinder.adapters.bmw_group import (
    ORDER_STATUSES,
    BmwGroupAdapter,
    as_dict,
    clean_str,
)
from evfinder.normalize.formatters import normalize_https_url
from evfinder.schemas.models import DetailMedia, Media, MediaPrimary

BMW_GRAPHQL_URL = "https://www.bmwusa.com/inventory/graphql"
COSY_BASE_URL = "https://prod.cosy.bmw.cloud/vsr/cosySec"
#: BMW Group "BMW Terms" (the old bmwusa.com HTML terms page now 404s).
BMW_TERMS_URL = (
    "https://login.bmwusa.com/pm2/pm-document-service/api/v1link/documents/policyName/"
    "MY_BMW_APP_TAC/US/PDF?language=en"
)

_SERIES_CODE_TO_SLUG: dict[str, str] = {
    "i3": "i3",
    "i4": "i4",
    "i5": "i5",
    "i7": "i7",
    "9": "ix",
    "ix": "ix",
    "ix3": "ix3",
}

_GET_INVENTORY_QUERY = """
query GetInventory(
  $zip: String!,
  $filter: FilterInput,
  $sorting: [SortingInput],
  $pagination: PaginationInput
) {
  getInventory(
    zip: $zip,
    bucket: BYO,
    filter: $filter,
    sorting: $sorting,
    pagination: $pagination
  ) {
    numberOfFilteredVehicles
    pageNumber
    totalPages
    errorCode
    dealerInfo {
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
    }
    result {
      vin
      name
      modelYear
      code
      qualifiedModelCode
      series { code name }
      bodyStyle { name }
      engineDriveType { name }
      baseMsrp
      totalMsrp
      destinationAndHandling
      orderStatus
      orderType
      sold
      daysOnLot
      dealerEstArrivalDate
      marketingText
      technicalText
      interiorGenericColor
      exteriorGenericColor
      hybridFlag
      sportsFlag
      vehicleDetailsPage
      milesPerGallon
      milesPerGallonEqv
      dealerId
      dealerLocation
      distanceToLocatorZip
      initialCOSYURL
      interiorCOSYURL
      cosy {
        exteriorFrontViewUrlPart
        driverSideViewUrlPart
        exteriorRearViewUrlPart
        dashboardViewUrlPart
        panoramaViewUrlPart
        walkaround360DegViewUrlPart
      }
      options { name code isPaint isUpholstery }
      vehicleProcessingCenter
      isAtPmaDealer
    }
  }
}
""".strip()

_GET_INVENTORY_BY_IDENTIFIER_QUERY = """
query GetInventoryByIdentifier($identifier: String!) {
  getInventoryByIdentifier(identifier: $identifier) {
    dealerInfo {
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
    }
    result {
      code
      id
      dealerId
      dealerLocation
      vin
      baseMsrp
      totalMsrp
      destinationAndHandling
      name
      powertrain
      fuelType
      marketingText
      orderStatus
      orderType
      daysOnLot
      dealerEstArrivalDate
      technicalText
      acceleration
      horsepower
      milesPerGallon
      milesPerGallonEqv
      modelYear
      productionNumber
      initialCOSYURL
      interiorCOSYURL
      sold
      hybridFlag
      sportsFlag
      vehicleDetailsPage
      interiorGenericColor
      exteriorGenericColor
      cosy {
        exteriorFrontViewUrlPart
        driverSideViewUrlPart
        exteriorRearViewUrlPart
        dashboardViewUrlPart
        panoramaViewUrlPart
        walkaround360DegViewUrlPart
      }
      qualifiedModelCode
      series { code name }
      bodyStyle { code name }
      engineDriveType { code name }
      options {
        name
        code
        optionPackageCodeKey
        price
        wholesalePrice
        optionType
        optionAttribute
        isPaint
        isUpholstery
        isPackage
        isTrim
        isAccessory
        isWheel
        isStandard
        isLine
        isTop
        isUni
        isMetallic
        isIndividual
        isMarketing
      }
      vehicleProcessingCenter
      isAtPmaDealer
      packagesDisclaimer
    }
  }
}
""".strip()


def _cosy_part_url(part: Any) -> str | None:
    token = clean_str(part)
    if not token:
        return None
    if token.startswith(("https://", "http://", "//")):
        return normalize_https_url(token)
    return normalize_https_url(f"{COSY_BASE_URL}?{token.lstrip('?')}")


class BmwAdapter(BmwGroupAdapter):
    """BMW USA: ``filter.series`` keyed search, COSY render media, no advertised price."""

    id = "bmw"
    requirement_id: ClassVar[str] = "MFR-BMW"
    brand_label: ClassVar[str] = "BMW"
    fallback_dealer_name: ClassVar[str] = "BMW Center"
    graphql_url: ClassVar[str] = BMW_GRAPHQL_URL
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
        provides_advertised_price=False,
        provides_days_on_lot=True,
        accepts_year_list=True,
        provides_dealer_coordinates=True,
        distance_ordered=True,
        supports_vin_only_detail=True,
        unreported_fields=("pricing.advertised",),
        allowed_transports=("server",),
        image_hosts=("https://prod.cosy.bmw.cloud",),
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
        terms_url=BMW_TERMS_URL,
        terms_reviewed_at=date(2026, 12, 13),
    )

    def search_filter(self, q: AdapterQuery) -> dict[str, Any]:
        series_code = q.model.upstream.get("code")
        if not series_code:
            raise ValueError(f"Catalog model {q.model.slug!r} has no BMW upstream series code.")
        return {
            "excludeStopSale": False,
            "series": series_code,
            "minModelYear": min(q.years),
            "maxModelYear": max(q.years),
            "statuses": list(ORDER_STATUSES),
        }

    def extract_media(self, item: dict[str, Any]) -> Media:
        cosy = as_dict(item.get("cosy"))
        hero = (
            normalize_https_url(clean_str(item.get("initialCOSYURL")))
            or _cosy_part_url(cosy.get("exteriorFrontViewUrlPart"))
            or _cosy_part_url(cosy.get("panoramaViewUrlPart"))
        )
        side = _cosy_part_url(cosy.get("driverSideViewUrlPart"))
        profile = side if side and side != hero else None
        if hero:
            return Media(
                primary=MediaPrimary(url=hero, profile_url=profile, kind="RENDER"),
                hotlink_only=True,
            )
        return Media(hotlink_only=True)

    def extract_detail_media(self, item: dict[str, Any]) -> DetailMedia | None:
        base = self.extract_media(item)
        if base.primary is None:
            return None
        cosy = as_dict(item.get("cosy"))
        candidates = (
            _cosy_part_url(cosy.get("driverSideViewUrlPart")),
            _cosy_part_url(cosy.get("exteriorRearViewUrlPart")),
            _cosy_part_url(cosy.get("dashboardViewUrlPart")),
            normalize_https_url(clean_str(item.get("interiorCOSYURL"))),
            _cosy_part_url(cosy.get("panoramaViewUrlPart")),
        )
        seen: set[str] = {base.primary.url}
        angles: list[str] = []
        for url in candidates:
            if url and url not in seen:
                seen.add(url)
                angles.append(url)
        return DetailMedia(primary=base.primary, angles=angles or None, hotlink_only=True)

    def infer_model_slug(self, item: dict[str, Any]) -> str | None:
        series_code = clean_str(as_dict(item.get("series")).get("code"))
        if series_code and series_code.lower() in _SERIES_CODE_TO_SLUG:
            return _SERIES_CODE_TO_SLUG[series_code.lower()]
        name = (clean_str(item.get("name")) or "").lower()
        for prefix, slug in (
            ("ix3", "ix3"),
            ("ix", "ix"),
            ("i3", "i3"),
            ("i4", "i4"),
            ("i5", "i5"),
            ("i7", "i7"),
        ):
            if name.startswith(prefix):
                return slug
        return None
