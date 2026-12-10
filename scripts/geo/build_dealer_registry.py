#!/usr/bin/env -S uv run --script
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

# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "duckdb>=1.2.0",
# ]
# ///
"""Offline Overture Maps Places dealer location registry builder (UPS-011).

Queries Overture Maps Places GeoParquet anonymously on public S3 (or a local Parquet/CSV/JSON
fixture for offline CI tests), filters US dealer candidates per make from `scripts/geo/makes.json`,
deduplicates same-name entries within ~0.25 mi preferring `auto_dealer`, optionally cross-validates
against the U.S. Census Geocoder batch API (flagging disagreements > 1 mi without auto-dropping),
writes deterministic gzipped registries to `data/geo/dealers/<make>.overture.json.gz`, and prints
a human-readable diff summary against the previous file.

Zero runtime API dependencies: DuckDB is used only by this offline build script.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import math
import re
import sys
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_RELEASE = "2026-11-18.0"
DEFAULT_CONFIG = Path(__file__).resolve().parent / "makes.json"
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "geo" / "dealers"
OVERTURE_S3_HTTP = "https://overturemaps-us-west-2.s3.amazonaws.com"
CENSUS_BATCH_URL = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
EARTH_RADIUS_MILES = 3958.8

US_STATE_CODES: frozenset[str] = frozenset(
    {
        "AL",
        "AK",
        "AZ",
        "AR",
        "CA",
        "CO",
        "CT",
        "DE",
        "DC",
        "FL",
        "GA",
        "HI",
        "ID",
        "IL",
        "IN",
        "IA",
        "KS",
        "KY",
        "LA",
        "ME",
        "MD",
        "MA",
        "MI",
        "MN",
        "MS",
        "MO",
        "MT",
        "NE",
        "NV",
        "NH",
        "NJ",
        "NM",
        "NY",
        "NC",
        "ND",
        "OH",
        "OK",
        "OR",
        "PA",
        "PR",
        "RI",
        "SC",
        "SD",
        "TN",
        "TX",
        "UT",
        "VT",
        "VA",
        "VI",
        "WA",
        "WV",
        "WI",
        "WY",
    }
)

GENERIC_DOMAINS: frozenset[str] = frozenset(
    {
        "audiusa.com",
        "bmwusa.com",
        "cadillac.com",
        "chevrolet.com",
        "facebook.com",
        "ford.com",
        "genesis.com",
        "gmc.com",
        "google.com",
        "hyundaiusa.com",
        "instagram.com",
        "kia.com",
        "linkedin.com",
        "mapquest.com",
        "twitter.com",
        "vw.com",
        "x.com",
        "yellowpages.com",
        "yelp.com",
        "youtube.com",
    }
)

COMMON_STOP_TOKENS: frozenset[str] = frozenset(
    {
        "and",
        "at",
        "auto",
        "automotive",
        "body",
        "by",
        "car",
        "cars",
        "center",
        "certified",
        "co",
        "collision",
        "corp",
        "corporation",
        "dealer",
        "dealership",
        "department",
        "dept",
        "for",
        "group",
        "in",
        "inc",
        "llc",
        "ltd",
        "motor",
        "motors",
        "new",
        "of",
        "on",
        "owned",
        "parts",
        "pre",
        "preowned",
        "sales",
        "service",
        "services",
        "shop",
        "store",
        "superstore",
        "the",
        "used",
    }
)

TOKEN_ALIASES: dict[str, str] = {
    "chev": "chevrolet",
    "chevy": "chevrolet",
    "ft": "fort",
    "hyu": "hyundai",
    "mt": "mount",
    "st": "saint",
    "vw": "volkswagen",
}

CATEGORY_PRIORITY: dict[str, int] = {
    "auto_dealer": 0,
    "automotive_service": 1,
    "vehicle_parts_store": 2,
}

_POSSESSIVE_RE = re.compile(r"['’]s\b", re.IGNORECASE)
_APOSTROPHE_RE = re.compile(r"['’]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_ZIP5_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
_SERVICE_NAME_RE = re.compile(
    r"\b(?:service|parts|collision|body\s+shop|repair|department)\b", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class MakeConfig:
    slug: str
    include: bool
    brand_patterns: tuple[re.Pattern[str], ...]
    name_patterns: tuple[re.Pattern[str], ...]
    website_patterns: tuple[re.Pattern[str], ...]
    exclude_name_patterns: tuple[re.Pattern[str], ...]
    stop_tokens: frozenset[str]


@dataclass(frozen=True, slots=True)
class BuildConfig:
    default_release: str
    categories: tuple[str, ...]
    excluded_taxonomies: tuple[str, ...]
    makes: tuple[MakeConfig, ...]


@dataclass(frozen=True, slots=True)
class RawPlaceRow:
    overture_id: str
    name: str
    brand_name: str | None
    basic_category: str
    tax_primary: str | None
    operating_status: str | None
    confidence: float | None
    street: str | None
    city: str | None
    state: str | None
    postcode: str | None
    country: str | None
    website: str | None
    lat: float
    lon: float


@dataclass(frozen=True, slots=True)
class DealerRegistryEntry:
    id: str
    name: str
    tokens: tuple[str, ...]
    street: str | None
    city: str | None
    state: str
    zip5: str | None
    lat: float
    lon: float
    domain: str | None
    category: str
    release: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "city": self.city,
            "domain": self.domain,
            "id": self.id,
            "lat": self.lat,
            "lon": self.lon,
            "name": self.name,
            "release": self.release,
            "state": self.state,
            "street": self.street,
            "tokens": list(self.tokens),
            "zip5": self.zip5,
        }


@dataclass(frozen=True, slots=True)
class DiffSummary:
    previous_count: int
    current_count: int
    added: tuple[DealerRegistryEntry, ...]
    removed: tuple[dict[str, Any], ...]
    moved: tuple[tuple[DealerRegistryEntry, float], ...]


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return (
        2.0
        * EARTH_RADIUS_MILES
        * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    )


def normalize_state(raw: str | None) -> str | None:
    """Normalize ISO 3166-2 (`US-CA`) or 2-letter US postal state codes."""
    if not raw:
        return None
    s = raw.strip().upper().removeprefix("US-")
    return s if s in US_STATE_CODES else None


def normalize_zip5(raw: str | None) -> str | None:
    """Extract a 5-digit US ZIP code from ZIP or ZIP+4."""
    if not raw:
        return None
    m = _ZIP5_RE.search(raw.strip())
    if not m:
        return None
    z = m.group(1)
    return z if "00501" <= z <= "99950" else None


def extract_domain(url: str | None) -> str | None:
    """Extract normalized dealer hostname, dropping generic OEM/directory domains."""
    if not url or not url.strip():
        return None
    raw = url.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    host = (
        (urllib.parse.urlsplit(raw).hostname or "")
        .lower()
        .rstrip(".")
        .removeprefix("www.")
    )
    if not host or "." not in host or host in GENERIC_DOMAINS:
        return None
    return host


def normalize_dealer_name_tokens(
    name: str | None, *, extra_stop_tokens: frozenset[str] = frozenset()
) -> tuple[str, ...]:
    """Produce sorted distinctive name tokens for name-primary matching and dedupe."""
    if not name or not name.strip():
        return ()
    cleaned = _POSSESSIVE_RE.sub("", name.lower())
    cleaned = _APOSTROPHE_RE.sub("", cleaned)
    raw_tokens = [t for t in _NON_ALNUM_RE.split(cleaned) if t]
    stop = COMMON_STOP_TOKENS | extra_stop_tokens
    out: set[str] = set()
    for tok in raw_tokens:
        canon = TOKEN_ALIASES.get(tok, tok)
        if canon in stop or tok in stop:
            continue
        out.add(canon)
    return tuple(sorted(out))


def _clean_text(raw: str | None) -> str | None:
    if not raw:
        return None
    val = " ".join(raw.strip().split())
    return val or None


def load_build_config(path: Path) -> BuildConfig:
    raw = json.loads(path.read_text(encoding="utf-8"))
    makes: list[MakeConfig] = []
    for item in raw["makes"]:
        makes.append(
            MakeConfig(
                slug=str(item["slug"]).strip().lower(),
                include=bool(item.get("include", False)),
                brand_patterns=tuple(
                    re.compile(p, re.IGNORECASE) for p in item.get("brandPatterns", [])
                ),
                name_patterns=tuple(
                    re.compile(p, re.IGNORECASE) for p in item.get("namePatterns", [])
                ),
                website_patterns=tuple(
                    re.compile(p, re.IGNORECASE)
                    for p in item.get("websitePatterns", [])
                ),
                exclude_name_patterns=tuple(
                    re.compile(p, re.IGNORECASE)
                    for p in item.get("excludeNamePatterns", [])
                ),
                stop_tokens=frozenset(
                    str(t).lower() for t in item.get("stopTokens", [])
                ),
            )
        )
    return BuildConfig(
        default_release=str(raw.get("defaultRelease", DEFAULT_RELEASE)),
        categories=tuple(str(c) for c in raw["categories"]),
        excluded_taxonomies=tuple(str(t) for t in raw.get("excludedTaxonomies", [])),
        makes=tuple(makes),
    )


def matches_make(row: RawPlaceRow, cfg: MakeConfig) -> bool:
    """Return True if an Overture US place belongs to the configured make."""
    name = row.name or ""
    brand = row.brand_name or ""
    website = row.website or ""
    for pat in cfg.exclude_name_patterns:
        if pat.search(name):
            return False
    if any(p.search(brand) for p in cfg.brand_patterns):
        return True
    if any(p.search(name) for p in cfg.name_patterns):
        return True
    return any(p.search(website) for p in cfg.website_patterns)


def _valid_coords(lat: float, lon: float) -> bool:
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and 17.0 <= lat <= 72.0
        and -180.0 <= lon <= -64.0
    )


def _parse_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
    except TypeError, ValueError:
        return None
    return f if math.isfinite(f) else None


def _row_from_mapping(m: dict[str, Any]) -> RawPlaceRow | None:
    lat = _parse_float(m.get("lat"))
    lon = _parse_float(m.get("lon"))
    if lat is None or lon is None or not _valid_coords(lat, lon):
        return None
    oid = _clean_text(str(m.get("id") or ""))
    name = _clean_text(str(m.get("name") or ""))
    if not oid or not name:
        return None
    return RawPlaceRow(
        overture_id=oid,
        name=name,
        brand_name=_clean_text(str(m.get("brand_name") or ""))
        if m.get("brand_name")
        else None,
        basic_category=_clean_text(str(m.get("basic_category") or "")) or "",
        tax_primary=_clean_text(str(m.get("tax_primary") or ""))
        if m.get("tax_primary")
        else None,
        operating_status=(
            _clean_text(str(m.get("operating_status") or ""))
            if m.get("operating_status")
            else None
        ),
        confidence=_parse_float(m.get("confidence")),
        street=_clean_text(str(m.get("street") or "")) if m.get("street") else None,
        city=_clean_text(str(m.get("city") or "")) if m.get("city") else None,
        state=_clean_text(str(m.get("state") or "")) if m.get("state") else None,
        postcode=_clean_text(str(m.get("postcode") or ""))
        if m.get("postcode")
        else None,
        country=_clean_text(str(m.get("country") or "")) if m.get("country") else None,
        website=_clean_text(str(m.get("website") or "")) if m.get("website") else None,
        lat=lat,
        lon=lon,
    )


def load_rows_from_local_file(path: Path, cfg: BuildConfig) -> list[RawPlaceRow]:
    """Load candidate Overture-shaped rows from a local `.parquet`, `.csv`, or `.json` fixture."""
    suffix = path.suffix.lower()
    if suffix == ".parquet":
        return _query_parquet_with_duckdb([str(path)], cfg, is_s3=False)

    raw_dicts: list[dict[str, Any]] = []
    if suffix == ".csv":
        with path.open("r", encoding="utf-8", newline="") as fh:
            raw_dicts.extend(csv.DictReader(fh))
    elif suffix == ".json":
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            raw_dicts.extend(x for x in loaded if isinstance(x, dict))
        elif isinstance(loaded, dict) and isinstance(loaded.get("rows"), list):
            raw_dicts.extend(x for x in loaded["rows"] if isinstance(x, dict))
    else:
        raise ValueError(
            f"Unsupported --input format: {path.suffix} (expected .parquet/.csv/.json)"
        )

    allowed_cats = set(cfg.categories)
    excluded_tax = set(cfg.excluded_taxonomies)
    rows: list[RawPlaceRow] = []
    for d in raw_dicts:
        r = _row_from_mapping(d)
        if r is None:
            continue
        if (r.country or "").upper() != "US":
            continue
        if (r.operating_status or "").lower() == "permanently_closed":
            continue
        if r.basic_category not in allowed_cats:
            continue
        if (r.tax_primary or "") in excluded_tax:
            continue
        rows.append(r)
    return rows


def _list_overture_us_partitions(release: str) -> list[str]:
    """List public S3 Parquet keys for `release` and keep only partitions intersecting US bounds."""
    import duckdb

    prefix = f"release/{release}/theme=places/type=place/"
    list_url = f"{OVERTURE_S3_HTTP}/?list-type=2&prefix={urllib.parse.quote(prefix)}"
    req = urllib.request.Request(
        list_url, headers={"User-Agent": "EVFinder-GeoBuild/1.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        xml_bytes = resp.read()
    root = ET.fromstring(xml_bytes)
    ns = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    all_urls = [
        f"s3://overturemaps-us-west-2/{el.text}"
        for el in root.findall(".//s3:Key", ns)
        if el.text and el.text.endswith(".parquet")
    ]
    if not all_urls:
        raise RuntimeError(
            f"No Parquet files found under Overture release {release!r}."
        )

    con = duckdb.connect()
    con.execute(
        "INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; SET s3_url_style='path';"
    )
    url_list_sql = "[" + ", ".join(f"'{u}'" for u in all_urls) + "]"
    meta_rows = con.execute(
        f"""
        SELECT DISTINCT file_name
        FROM parquet_metadata({url_list_sql})
        WHERE path_in_schema = 'bbox, xmin'
          AND CAST(stats_min_value AS DOUBLE) <= -64.0
          AND CAST(stats_max_value AS DOUBLE) >= -180.0
        ORDER BY file_name
        """
    ).fetchall()
    con.close()
    us_urls = [str(r[0]) for r in meta_rows]
    return us_urls or all_urls


def _query_parquet_with_duckdb(
    paths: list[str],
    cfg: BuildConfig,
    *,
    is_s3: bool,
    sql_make_regex: str | None = None,
) -> list[RawPlaceRow]:
    """Query Overture Places Parquet files (S3 or local) projecting only required columns."""
    import duckdb

    con = duckdb.connect()
    if is_s3:
        con.execute(
            "INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2'; SET s3_url_style='path'; SET threads=8;"
        )

    url_list_sql = "[" + ", ".join(f"'{p}'" for p in paths) + "]"
    # Detect whether local parquet uses nested Overture schema or flat fixture columns.
    schema_cols = {
        str(r[0])
        for r in con.execute(
            f"DESCRIBE SELECT * FROM read_parquet('{paths[0]}')"
        ).fetchall()
    }
    cats_sql = ", ".join(f"'{c}'" for c in cfg.categories)
    excl_sql = ", ".join(f"'{t}'" for t in cfg.excluded_taxonomies)
    excl_clause = (
        f"AND coalesce(taxonomy.primary, '') NOT IN ({excl_sql})" if excl_sql else ""
    )
    make_clause = ""
    if sql_make_regex:
        escaped = sql_make_regex.replace("'", "''")
        make_clause = (
            f"AND ("
            f"regexp_matches(lower(coalesce(names.primary, '')), '{escaped}') "
            f"OR regexp_matches(lower(coalesce(brand.names.primary, '')), '{escaped}') "
            f"OR regexp_matches(lower(coalesce(websites[1], '')), '{escaped}')"
            f")"
        )

    if "addresses" in schema_cols and "bbox" in schema_cols:
        sql = f"""
        SELECT
            id,
            names.primary AS name,
            brand.names.primary AS brand_name,
            basic_category,
            taxonomy.primary AS tax_primary,
            operating_status,
            confidence,
            addresses[1].freeform AS street,
            addresses[1].locality AS city,
            addresses[1].region AS state,
            addresses[1].postcode AS postcode,
            addresses[1].country AS country,
            websites[1] AS website,
            (bbox.ymin + bbox.ymax) / 2.0 AS lat,
            (bbox.xmin + bbox.xmax) / 2.0 AS lon
        FROM read_parquet({url_list_sql}, hive_partitioning=false)
        WHERE bbox.xmin BETWEEN -180.0 AND -64.0
          AND bbox.xmax BETWEEN -180.0 AND -64.0
          AND bbox.ymin BETWEEN 17.0 AND 72.0
          AND bbox.ymax BETWEEN 17.0 AND 72.0
          AND basic_category IN ({cats_sql})
          AND coalesce(operating_status, 'open') != 'permanently_closed'
          AND addresses[1].country = 'US'
          {excl_clause}
          {make_clause}
        """
    else:
        flat_excl = (
            f"AND coalesce(tax_primary, '') NOT IN ({excl_sql})" if excl_sql else ""
        )
        sql = f"""
        SELECT
            id, name, brand_name, basic_category, tax_primary, operating_status, confidence,
            street, city, state, postcode, country, website, lat, lon
        FROM read_parquet({url_list_sql})
        WHERE lat BETWEEN 17.0 AND 72.0
          AND lon BETWEEN -180.0 AND -64.0
          AND basic_category IN ({cats_sql})
          AND coalesce(operating_status, 'open') != 'permanently_closed'
          AND country = 'US'
          {flat_excl}
        """

    res = con.execute(sql)
    cols = [d[0] for d in res.description or ()]
    fetched = res.fetchall()
    con.close()

    rows: list[RawPlaceRow] = []
    for tup in fetched:
        parsed = _row_from_mapping(dict(zip(cols, tup, strict=True)))
        if parsed is not None:
            rows.append(parsed)
    return rows


def build_make_entries(
    rows: Iterable[RawPlaceRow],
    cfg: MakeConfig,
    *,
    release: str,
    dedupe_miles: float = 0.25,
) -> list[DealerRegistryEntry]:
    """Filter, normalize, deduplicate (same normalized name within `dedupe_miles`), and sort entries."""
    matched: list[tuple[tuple[Any, ...], tuple[str, ...], DealerRegistryEntry]] = []
    for row in rows:
        if not matches_make(row, cfg):
            continue
        state = normalize_state(row.state)
        if state is None:
            continue
        tokens = normalize_dealer_name_tokens(
            row.name, extra_stop_tokens=cfg.stop_tokens
        )
        domain = extract_domain(row.website)
        zip5 = normalize_zip5(row.postcode)
        entry = DealerRegistryEntry(
            id=row.overture_id,
            name=row.name,
            tokens=tokens,
            street=row.street,
            city=row.city,
            state=state,
            zip5=zip5,
            lat=round(row.lat, 5),
            lon=round(row.lon, 5),
            domain=domain,
            category=row.basic_category,
            release=release,
        )
        # Prefer auto_dealer -> open -> non-service name -> higher confidence -> richer address/domain -> stable id.
        cat_rank = CATEGORY_PRIORITY.get(row.basic_category, 9)
        status_rank = 0 if (row.operating_status or "").lower() == "open" else 1
        service_name_rank = 1 if _SERVICE_NAME_RE.search(row.name) else 0
        conf_rank = -(row.confidence if row.confidence is not None else 0.0)
        richness = -(
            int(bool(entry.street))
            + int(bool(entry.city))
            + int(bool(entry.zip5))
            + int(bool(entry.domain))
        )
        priority_key = (
            cat_rank,
            status_rank,
            service_name_rank,
            conf_rank,
            richness,
            entry.id,
        )
        dedupe_key = tokens if tokens else (_NON_ALNUM_RE.sub("", row.name.lower()),)
        matched.append((priority_key, dedupe_key, entry))

    matched.sort(key=lambda item: item[0])

    kept: list[DealerRegistryEntry] = []
    kept_by_key: dict[tuple[str, ...], list[DealerRegistryEntry]] = {}
    for _, dedupe_key, entry in matched:
        existing = kept_by_key.get(dedupe_key, [])
        if any(
            haversine_miles(entry.lat, entry.lon, prev.lat, prev.lon) <= dedupe_miles
            for prev in existing
        ):
            continue
        kept.append(entry)
        kept_by_key.setdefault(dedupe_key, []).append(entry)

    kept.sort(key=lambda e: (e.state, e.name.lower(), e.zip5 or "", e.id))
    return kept


def load_existing_registry(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        payload = json.load(fh)
    if isinstance(payload, dict) and isinstance(payload.get("dealers"), list):
        return [d for d in payload["dealers"] if isinstance(d, dict)]
    return []


def compute_diff(
    previous: list[dict[str, Any]],
    current: list[DealerRegistryEntry],
    *,
    moved_threshold_miles: float = 0.03,
) -> DiffSummary:
    prev_by_id = {str(d["id"]): d for d in previous if "id" in d}
    curr_by_id = {e.id: e for e in current}

    added = tuple(e for e in current if e.id not in prev_by_id)
    removed = tuple(d for oid, d in sorted(prev_by_id.items()) if oid not in curr_by_id)
    moved: list[tuple[DealerRegistryEntry, float]] = []
    for e in current:
        old = prev_by_id.get(e.id)
        if old is None:
            continue
        old_lat = _parse_float(old.get("lat"))
        old_lon = _parse_float(old.get("lon"))
        if old_lat is None or old_lon is None:
            continue
        dist = haversine_miles(old_lat, old_lon, e.lat, e.lon)
        if dist >= moved_threshold_miles:
            moved.append((e, round(dist, 3)))
    return DiffSummary(
        previous_count=len(previous),
        current_count=len(current),
        added=added,
        removed=removed,
        moved=tuple(moved),
    )


def format_diff_summary(make_slug: str, diff: DiffSummary) -> str:
    header = (
        f"[{make_slug}] Registry diff summary: {diff.previous_count} -> {diff.current_count} "
        f"(+{len(diff.added)} added, -{len(diff.removed)} removed, ~{len(diff.moved)} moved)"
    )
    lines = [header]
    for e in diff.added[:10]:
        lines.append(
            f"  + {e.state} | {e.name} ({e.city or ''}, {e.zip5 or ''}) [{e.category}]"
        )
    if len(diff.added) > 10:
        lines.append(f"  ... +{len(diff.added) - 10} more added")
    for d in diff.removed[:10]:
        lines.append(
            f"  - {d.get('state', '')} | {d.get('name', '')} ({d.get('city') or ''})"
        )
    if len(diff.removed) > 10:
        lines.append(f"  ... -{len(diff.removed) - 10} more removed")
    for e, dist in diff.moved[:10]:
        lines.append(f"  ~ {e.state} | {e.name} moved {dist:.3f} mi")
    if len(diff.moved) > 10:
        lines.append(f"  ... ~{len(diff.moved) - 10} more moved")
    return "\n".join(lines)


def _default_census_post(csv_bytes: bytes) -> str:
    boundary = f"----evf{uuid.uuid4().hex}"
    body = b"".join(
        [
            f'--{boundary}\r\nContent-Disposition: form-data; name="benchmark"\r\n\r\n'
            f"Public_AR_Current\r\n".encode(),
            f'--{boundary}\r\nContent-Disposition: form-data; name="addressFile"; '
            f'filename="dealers.csv"\r\nContent-Type: text/csv\r\n\r\n'.encode(),
            csv_bytes,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    req = urllib.request.Request(
        CENSUS_BATCH_URL,
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "EVFinder-GeoBuild/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read().decode("utf-8")


def run_census_check(
    entries: list[DealerRegistryEntry],
    *,
    threshold_miles: float = 1.0,
    chunk_size: int = 1000,
    post_fn: Callable[[bytes], str] = _default_census_post,
) -> dict[str, Any]:
    """Batch-validate entries against US Census Geocoder; flag (never auto-drop) deltas > threshold."""
    checkable = [e for e in entries if e.street and e.state and (e.city or e.zip5)]
    by_id = {e.id: e for e in checkable}
    matched_count = 0
    unmatched_count = 0
    flagged: list[dict[str, Any]] = []

    for start in range(0, len(checkable), chunk_size):
        chunk = checkable[start : start + chunk_size]
        buf = io.StringIO()
        writer = csv.writer(buf)
        for e in chunk:
            writer.writerow([e.id, e.street or "", e.city or "", e.state, e.zip5 or ""])
        response_csv = post_fn(buf.getvalue().encode("utf-8"))
        for row in csv.reader(io.StringIO(response_csv)):
            if not row:
                continue
            oid = row[0]
            entry = by_id.get(oid)
            if entry is None:
                continue
            if len(row) > 5 and row[2] == "Match" and "," in row[5]:
                matched_count += 1
                lon_s, lat_s = row[5].split(",", 1)
                c_lat, c_lon = float(lat_s), float(lon_s)
                delta = haversine_miles(entry.lat, entry.lon, c_lat, c_lon)
                if delta > threshold_miles:
                    flagged.append(
                        {
                            "id": entry.id,
                            "name": entry.name,
                            "state": entry.state,
                            "street": entry.street,
                            "city": entry.city,
                            "zip5": entry.zip5,
                            "overture": {"lat": entry.lat, "lon": entry.lon},
                            "census": {
                                "lat": round(c_lat, 5),
                                "lon": round(c_lon, 5),
                                "matchedAddress": row[4],
                                "matchType": row[3],
                            },
                            "deltaMiles": round(delta, 3),
                        }
                    )
            else:
                unmatched_count += 1

    flagged.sort(key=lambda x: (-x["deltaMiles"], x["state"], x["name"]))
    return {
        "totalEntries": len(entries),
        "checked": len(checkable),
        "skippedIncompleteAddress": len(entries) - len(checkable),
        "censusMatched": matched_count,
        "censusUnmatched": unmatched_count,
        "thresholdMiles": threshold_miles,
        "flaggedCount": len(flagged),
        "flagged": flagged,
    }


def serialize_registry_payload(
    *, make_slug: str, release: str, entries: list[DealerRegistryEntry]
) -> dict[str, Any]:
    return {
        "count": len(entries),
        "dealers": [e.to_dict() for e in entries],
        "licenses": ["CDLA-Permissive-2.0", "Apache-2.0", "CC0-1.0"],
        "make": make_slug,
        "release": release,
        "schemaVersion": 1,
        "source": "Overture Maps Foundation Places",
    }


def write_deterministic_gzip_json(path: Path, payload: dict[str, Any]) -> bytes:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    compressed = gzip.compress(raw, compresslevel=9, mtime=0)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(compressed)
    return compressed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build offline Overture Maps Places dealer registries (UPS-011)."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--make",
        action="append",
        dest="makes",
        help="Make slug to build (repeatable). Defaults to all makes with include=true in config.",
    )
    parser.add_argument(
        "--include-disabled",
        action="store_true",
        help="Allow building explicitly requested --make slugs that have include=false in config.",
    )
    parser.add_argument("--release", default=None, help="Overture Maps release id.")
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="Optional local .parquet/.csv/.json fixture (skips S3 network queries).",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--dedupe-miles", type=float, default=0.25)
    parser.add_argument(
        "--census-check",
        action="store_true",
        help="Batch-validate output rows against US Census Geocoder and flag deltas > threshold.",
    )
    parser.add_argument("--census-threshold-miles", type=float, default=1.0)
    parser.add_argument(
        "--census-report",
        type=Path,
        default=None,
        help="Optional path to write the JSON Census cross-validation review report.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    cfg = load_build_config(args.config)
    release = args.release or cfg.default_release
    by_slug = {m.slug: m for m in cfg.makes}

    if args.makes:
        selected: list[MakeConfig] = []
        for slug in args.makes:
            key = slug.strip().lower()
            if key not in by_slug:
                print(
                    f"ERROR: Unknown make slug {slug!r} in {args.config}",
                    file=sys.stderr,
                )
                return 2
            mc = by_slug[key]
            if not mc.include and not args.include_disabled:
                print(
                    f"ERROR: Make {key!r} has include=false in {args.config}. "
                    "Pass --include-disabled or enable it in config.",
                    file=sys.stderr,
                )
                return 2
            selected.append(mc)
    else:
        selected = [m for m in cfg.makes if m.include]

    if not selected:
        print("No makes selected for generation.", file=sys.stderr)
        return 2

    if args.input is not None:
        rows = load_rows_from_local_file(args.input, cfg)
    else:
        # Push a combined SQL regex filter across selected makes to minimize S3 column scan cost.
        union_parts: list[str] = []
        for mc in selected:
            for pat in (*mc.brand_patterns, *mc.name_patterns, *mc.website_patterns):
                union_parts.append(f"(?:{pat.pattern})")
        sql_regex = "|".join(dict.fromkeys(union_parts))
        us_urls = _list_overture_us_partitions(release)
        print(
            f"Querying {len(us_urls)} US-overlapping Overture {release} partitions for "
            f"{[m.slug for m in selected]}..."
        )
        rows = _query_parquet_with_duckdb(
            us_urls, cfg, is_s3=True, sql_make_regex=sql_regex or None
        )

    print(f"Loaded {len(rows)} candidate US Overture place rows.")
    census_reports: dict[str, Any] = {}

    for mc in selected:
        entries = build_make_entries(
            rows, mc, release=release, dedupe_miles=args.dedupe_miles
        )
        out_path = args.out_dir / f"{mc.slug}.overture.json.gz"
        previous = load_existing_registry(out_path)
        diff = compute_diff(previous, entries)
        print(format_diff_summary(mc.slug, diff))

        if args.census_check:
            report = run_census_check(
                entries, threshold_miles=args.census_threshold_miles
            )
            census_reports[mc.slug] = report
            print(
                f"[{mc.slug}] Census check: checked={report['checked']}, "
                f"matched={report['censusMatched']}, unmatched={report['censusUnmatched']}, "
                f"flagged(>{args.census_threshold_miles} mi)={report['flaggedCount']}"
            )
            for item in report["flagged"][:10]:
                print(
                    f"  ! {item['state']} | {item['name']} ({item['street']}, {item['city']}): "
                    f"delta={item['deltaMiles']} mi (id={item['id']})"
                )

        if not args.dry_run:
            payload = serialize_registry_payload(
                make_slug=mc.slug, release=release, entries=entries
            )
            compressed = write_deterministic_gzip_json(out_path, payload)
            print(
                f"[{mc.slug}] Wrote {out_path} ({len(compressed) / 1024:.1f} KB gzipped)"
            )

    if args.census_report and census_reports:
        args.census_report.parent.mkdir(parents=True, exist_ok=True)
        args.census_report.write_text(
            json.dumps(census_reports, indent=2), encoding="utf-8"
        )
        print(f"Wrote Census review report to {args.census_report}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
