# Offline Geo Datasets

Offline server-side datasets loaded at start-up by `GeoResolver` (SRCH-007, UPS-011).
Zero network geocoding occurs at runtime.

- **`zip5.csv.gz`**: 5-digit US ZIP Code Tabulation Area (ZCTA) centroids (`zip,lat,lon`),
  derived from the U.S. Census Bureau 2025 National ZCTA Gazetteer
  (`2025_Gaz_zcta_national.txt`, `GEOID`, `INTPTLAT`, `INTPTLONG`).
- **`places.csv.gz`**: US Census place centroids (`city,state,lat,lon`), derived from the
  U.S. Census Bureau 2025 National Places Gazetteer
  (`2025_Gaz_place_national.txt`, `USPS`, `NAME`, `INTPTLAT`, `INTPTLONG`), with Census
  LSAD suffixes normalized so standard city names resolve directly.
- **`dealers/<make>.json`**: Reviewed per-make dealer coordinate registries keyed by
  canonical `dealerCode` (`<make>:<code>`) holding only public business facts
  (`dealerCode`, `name`, `address`, `city`, `state`, `zip`, `lat`, `lon`), resolving at
  `ADDRESS` precision for makes with `geoRegistryAllowed=true` (UPS-010, UPS-011).
  Ford is intentionally excluded.
  - `dealers/hyundai.json` is seeded from the prototype's offline-geocoded LA-area
    Hyundai dealership coordinates (`web/scripts/raw/dealer-geo.json`).

U.S. Census Bureau works are public domain in the United States under 17 U.S.C. § 105.
