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

"""Offline dealer coordinate resolution and distance sanity checks."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import re
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from evfinder.adapters.base import RawDealer
from evfinder.core.observability import DriftTracker
from evfinder.schemas.models import Geo

EARTH_RADIUS_MILES = 3958.8

_US_STATE_CODES: frozenset[str] = frozenset(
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

_STATE_ZIP_RE = re.compile(r"\b([A-Za-z]{2})\s+(\d{5})(?:-\d{4})?\b")
_TRAILING_COMMA_ZIP_RE = re.compile(
    r"[A-Za-z]\.?\s*,\s*(\d{5})(?:-\d{4})?(?:\s*,?\s*(?:USA?|United States))?\s*$",
    re.IGNORECASE,
)
_TRAILING_COUNTRY_RE = re.compile(r"(?:,\s*|\s+)(?:USA?|United States)\s*$", re.IGNORECASE)
_STATE_ONLY_OR_ZIP_RE = re.compile(r"^([A-Za-z]{2})(?:\s+\d{5}(?:-\d{4})?)?$")
_CITY_STATE_TAIL_RE = re.compile(
    r"^([A-Za-z][A-Za-z.\s'-]*?)\s+([A-Za-z]{2})(?:\s+\d{5}(?:-\d{4})?)?$"
)
_STATE_PREFIX_CODE_RE = re.compile(r"^([A-Za-z]{2})[A-Za-z0-9]{2,}$")

_POSSESSIVE_RE = re.compile(r"['’]s\b", re.IGNORECASE)
_APOSTROPHE_RE = re.compile(r"['’]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_ORDINAL_RE = re.compile(r"\b(\d+)(?:st|nd|rd|th)\b")
_LEADING_DIGITS_RE = re.compile(r"^(\d+)")

_COMMON_STOP_TOKENS: frozenset[str] = frozenset(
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

_NAME_TOKEN_ALIASES: dict[str, str] = {
    "chev": "chevrolet",
    "chevy": "chevrolet",
    "ft": "fort",
    "hyu": "hyundai",
    "mt": "mount",
    "st": "saint",
    "vw": "volkswagen",
}

_MAKE_STOP_TOKENS: dict[str, frozenset[str]] = {
    "audi": frozenset({"audi"}),
    "bmw": frozenset({"bmw"}),
    "cadillac": frozenset({"cadillac"}),
    "chevrolet": frozenset({"chevrolet", "chevy", "chev"}),
    "ford": frozenset({"ford"}),
    "genesis": frozenset({"genesis"}),
    "gmc": frozenset({"gmc"}),
    "hyundai": frozenset({"hyundai", "hyu"}),
    "kia": frozenset({"kia"}),
    "mercedes-benz": frozenset({"mercedes", "benz", "mb"}),
    "mini": frozenset({"mini"}),
    "nissan": frozenset({"nissan"}),
    "subaru": frozenset({"subaru"}),
    "volkswagen": frozenset({"volkswagen", "vw"}),
    "volvo": frozenset({"volvo"}),
}

_STREET_ABBR: dict[str, str] = {
    "ave": "ave",
    "avenue": "ave",
    "blvd": "blvd",
    "boulevard": "blvd",
    "court": "ct",
    "ct": "ct",
    "dr": "dr",
    "drive": "dr",
    "e": "e",
    "east": "e",
    "fl": "rt",
    "highway": "hwy",
    "hwy": "hwy",
    "il": "rt",
    "lane": "ln",
    "ln": "ln",
    "n": "n",
    "ne": "ne",
    "nj": "rt",
    "north": "n",
    "northeast": "ne",
    "northwest": "nw",
    "nw": "nw",
    "ny": "rt",
    "parkway": "pkwy",
    "pkwy": "pkwy",
    "pl": "pl",
    "place": "pl",
    "rd": "rd",
    "road": "rd",
    "route": "rt",
    "rt": "rt",
    "rte": "rt",
    "s": "s",
    "se": "se",
    "south": "s",
    "southeast": "se",
    "southwest": "sw",
    "sr": "rt",
    "st": "st",
    "state": "rt",
    "street": "st",
    "sw": "sw",
    "tpke": "tpke",
    "turnpike": "tpke",
    "us": "rt",
    "w": "w",
    "west": "w",
}

_GENERIC_DOMAINS: frozenset[str] = frozenset(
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
        "miniusa.com",
        "nissanusa.com",
        "subaru.com",
        "twitter.com",
        "volvocars.com",
        "vw.com",
        "x.com",
        "yellowpages.com",
        "yelp.com",
        "youtube.com",
    }
)

_CATEGORY_RANK: dict[str, int] = {
    "auto_dealer": 0,
    "automotive_service": 1,
    "vehicle_parts_store": 2,
}


@dataclass(frozen=True, slots=True)
class OvertureDealerEntry:
    """In-memory normalized entry loaded from `data/geo/dealers/<make>.overture.json.gz`."""

    id: str
    name: str
    state: str
    lat: float
    lon: float
    tokens: frozenset[str]
    name_full_norm: str
    name_compact: str
    street_num: str
    street_num_full: str
    street_tokens: frozenset[str]
    domain: str | None
    category_rank: int
    city: str | None = None
    zip5: str | None = None


def _valid_coords(lat: float, lon: float) -> bool:
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
    )


def _normalize_place_name(city: str) -> str:
    return " ".join(city.strip().lower().split())


def normalize_dealer_name(
    name: str | None, *, make_slug: str | None = None
) -> tuple[frozenset[str], str, str]:
    """Normalize dealer name into `(distinctive_tokens, full_norm, compact_distinctive)`."""
    if not name or not name.strip():
        return frozenset(), "", ""
    # Strip trailing `'s` possessives first, then fold intra-word apostrophes (`O'Hare` -> `ohare`).
    cleaned = _POSSESSIVE_RE.sub("", name.lower())
    cleaned = _APOSTROPHE_RE.sub("", cleaned)
    raw_tokens = [t for t in _NON_ALNUM_RE.split(cleaned) if t]
    if not raw_tokens:
        return frozenset(), "", ""

    make_stop = _MAKE_STOP_TOKENS.get((make_slug or "").lower(), frozenset())
    if make_slug:
        make_stop = make_stop | frozenset({make_slug.lower()})
    stop = _COMMON_STOP_TOKENS | make_stop

    norm_all = [_NAME_TOKEN_ALIASES.get(t, t) for t in raw_tokens]
    distinctive = [t for t in norm_all if t not in stop]
    distinctive_set = frozenset(distinctive)
    full_norm = " ".join(norm_all)
    compact = "".join(distinctive)
    return distinctive_set, full_norm, compact


def _parse_street(street: str | None) -> tuple[str, str, frozenset[str]]:
    """Parse `(leading_digits, full_house_token, normalized_street_tokens)` for tie-breaking."""
    if not street or not street.strip():
        return "", "", frozenset()
    cleaned = re.sub(r"[^a-z0-9\s-]", " ", street.lower())
    raw_tokens = cleaned.split()
    num1, num_full = "", ""
    if raw_tokens and raw_tokens[0][0].isdigit():
        num_full = raw_tokens[0]
        m = _LEADING_DIGITS_RE.match(raw_tokens[0])
        num1 = m.group(1) if m else ""
        rest_str = " ".join(raw_tokens[1:])
    else:
        rest_str = " ".join(raw_tokens)

    rest_str = _ORDINAL_RE.sub(r"\1", rest_str.replace("-", " "))
    tokens = frozenset(
        _STREET_ABBR.get(t, t) for t in rest_str.split() if t and (len(t) > 1 or t.isdigit())
    )
    return num1, num_full, tokens


def _extract_domain(url: str | None) -> str | None:
    if not url or not url.strip():
        return None
    raw = url.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    host = (urllib.parse.urlsplit(raw).hostname or "").lower().rstrip(".").removeprefix("www.")
    if not host or "." not in host or host in _GENERIC_DOMAINS:
        return None
    return host


def _infer_dealer_state(dealer: RawDealer) -> str | None:
    """Infer 2-letter US state from structured field, address tail, or state-prefixed code."""
    if dealer.state and dealer.state.strip():
        st = dealer.state.strip().upper().removeprefix("US-")
        if st in _US_STATE_CODES:
            return st
    extracted = extract_city_state_from_address(dealer.address)
    if extracted is not None:
        return extracted[1]
    if dealer.raw_code and dealer.raw_code.strip():
        m = _STATE_PREFIX_CODE_RE.match(dealer.raw_code.strip())
        if m:
            prefix = m.group(1).upper()
            if prefix in _US_STATE_CODES:
                return prefix
    return None


def _score_name_match(
    d_tokens: frozenset[str],
    d_full: str,
    d_compact: str,
    cand: OvertureDealerEntry,
) -> float:
    """Compute primary name similarity score (`0..100`) between upstream dealer and Overture POI."""
    if d_full and cand.name_full_norm and d_full == cand.name_full_norm:
        return 100.0
    if d_compact and cand.name_compact and d_compact == cand.name_compact:
        return 96.0
    if not d_tokens or not cand.tokens:
        return 0.0

    # Exact token matches plus stem/typo/compound token matches (`napletons`~`napleton`, `autonation`~`auto`+`nation`).
    matched_d = 0
    matched_o_set: set[str] = set()
    for dt in d_tokens:
        if dt in cand.tokens:
            matched_d += 1
            matched_o_set.add(dt)
            continue
        # Stem/prefix match for minor pluralization or typos (min length 5 to avoid short false hits).
        hit = next(
            (
                ot
                for ot in cand.tokens
                if len(dt) >= 5
                and len(ot) >= 5
                and (dt.startswith(ot) or ot.startswith(dt) or dt[:5] == ot[:5])
            ),
            None,
        )
        if hit is not None:
            matched_d += 1
            matched_o_set.add(hit)
            continue
        # Joined compound match (`autonation` in `autonationvalencia` or `cardinaleway` in `cardinalewayelmonte`).
        if len(dt) >= 5 and dt in cand.name_compact:
            matched_d += 1

    for ot in cand.tokens:
        if ot not in matched_o_set and len(ot) >= 5 and ot in d_compact:
            matched_o_set.add(ot)

    if matched_d == 0:
        return 0.0

    recall = matched_d / len(d_tokens)
    precision = len(matched_o_set) / len(cand.tokens) if cand.tokens else 0.0
    if recall + precision == 0.0:
        return 0.0
    f1 = 2.0 * recall * precision / (recall + precision)
    # Weighted blend favoring full recall of the upstream dealer name while rewarding precision.
    return round(35.0 + 45.0 * f1 + 15.0 * recall, 2)


def _score_street_tie(
    d_num: str,
    d_num_full: str,
    d_st_tokens: frozenset[str],
    cand: OvertureDealerEntry,
) -> int:
    """Street tie-breaker: `2` = house number + street overlap, `1` = house number or strong street, `0` = none."""
    if not d_num and not d_st_tokens:
        return 0
    house_match = False
    if d_num and cand.street_num:
        if "-" in d_num_full and "-" in cand.street_num_full:
            house_match = d_num_full == cand.street_num_full
        else:
            house_match = d_num == cand.street_num or d_num_full == cand.street_num_full

    st_overlap = len(d_st_tokens & cand.street_tokens)
    if st_overlap == 0 and d_st_tokens and cand.street_tokens:
        # Handle minor street typos like `Milwauke` vs `Milwaukee`.
        st_overlap = sum(
            1
            for a in d_st_tokens
            if len(a) >= 5 and any(len(b) >= 5 and a[:5] == b[:5] for b in cand.street_tokens)
        )

    if house_match and st_overlap >= 1:
        return 2
    if house_match or (st_overlap >= 2 and len(d_st_tokens) >= 2):
        return 1
    return 0


def _score_domain_tie(dealer_domain: str | None, cand_domain: str | None) -> int:
    if not dealer_domain or not cand_domain:
        return 0
    if dealer_domain == cand_domain or dealer_domain in cand_domain or cand_domain in dealer_domain:
        return 1
    return 0


def extract_zip_from_address(address: str | None) -> str | None:
    """Extract a 5-digit US ZIP code from a formatted dealer address, ignoring street numbers."""
    if not address or not address.strip():
        return None
    text = " ".join(address.strip().split())

    # Prefer explicit `<ST> <ZIP5>` where <ST> is a valid US state/territory abbreviation.
    state_matches = [
        m.group(2)
        for m in _STATE_ZIP_RE.finditer(text)
        if m.group(1).upper() in _US_STATE_CODES and "00501" <= m.group(2) <= "99950"
    ]
    if state_matches:
        return state_matches[-1]

    # Fallback: trailing `, <ZIP5>` preceded by alphabetic city/region text (never leading house numbers).
    trailing = _TRAILING_COMMA_ZIP_RE.search(text)
    if trailing:
        z = trailing.group(1)
        if "00501" <= z <= "99950":
            return z
    return None


def extract_city_state_from_address(address: str | None) -> tuple[str, str] | None:
    """Extract `(city, state)` from a formatted US street/city address when structured fields are absent."""
    if not address or not address.strip():
        return None
    text = _TRAILING_COUNTRY_RE.sub("", " ".join(address.strip().split())).strip().rstrip(",")
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if not parts:
        return None

    last = parts[-1]
    state_match = _STATE_ONLY_OR_ZIP_RE.match(last)
    if state_match and len(parts) >= 2:
        state = state_match.group(1).upper()
        city = parts[-2]
        if state in _US_STATE_CODES and any(ch.isalpha() for ch in city):
            return city, state

    tail_match = _CITY_STATE_TAIL_RE.match(last)
    if tail_match:
        city, state_raw = tail_match.group(1).strip(), tail_match.group(2).upper()
        if state_raw in _US_STATE_CODES and any(ch.isalpha() for ch in city):
            return city, state_raw

    return None


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles using R = 3958.8 mi."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_MILES * c


def derive_dealer_code(make_slug: str, dealer: RawDealer) -> str:
    """Derive canonical ``make:code`` key or stable hash of normalized identity."""
    if dealer.raw_code and dealer.raw_code.strip():
        return f"{make_slug}:{dealer.raw_code.strip()}"
    parts = [
        (dealer.name or "").strip().lower(),
        (dealer.city or "").strip().lower(),
        (dealer.state or "").strip().lower(),
        (dealer.zip or "").strip().lower(),
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"{make_slug}:h-{digest}"


def _parse_overture_entry(make_slug: str, raw: dict[str, Any]) -> OvertureDealerEntry | None:
    name = str(raw.get("name") or "").strip()
    state = str(raw.get("state") or "").strip().upper().removeprefix("US-")
    if not name or state not in _US_STATE_CODES:
        return None
    lon_val = raw.get("lon", raw.get("lng"))
    if "lat" not in raw or lon_val is None:
        return None
    try:
        lat_f, lon_f = float(raw["lat"]), float(lon_val)
    except TypeError, ValueError:
        return None
    if not _valid_coords(lat_f, lon_f):
        return None

    raw_tokens = raw.get("tokens")
    if isinstance(raw_tokens, list):
        tokens = frozenset(str(t).strip().lower() for t in raw_tokens if str(t).strip())
        # Fold punctuation/spaces cleanly for exact full-name check & word-ordered compact check.
        norm_words = [
            _NAME_TOKEN_ALIASES.get(t, t)
            for t in _NON_ALNUM_RE.split(
                _APOSTROPHE_RE.sub("", _POSSESSIVE_RE.sub("", name.lower()))
            )
            if t
        ]
        full_norm = " ".join(norm_words)
        compact = "".join(t for t in norm_words if t in tokens)
    else:
        tokens, full_norm, compact = normalize_dealer_name(name, make_slug=make_slug)

    street_num, street_num_full, street_tokens = _parse_street(
        str(raw["street"]) if raw.get("street") else None
    )
    raw_dom = raw.get("domain")
    if isinstance(raw_dom, str) and raw_dom and "://" not in raw_dom and "/" not in raw_dom:
        clean_dom = raw_dom.strip().lower().removeprefix("www.")
        domain = clean_dom if "." in clean_dom and clean_dom not in _GENERIC_DOMAINS else None
    else:
        domain = _extract_domain(str(raw_dom)) if raw_dom else None
    category = str(raw.get("category") or "auto_dealer").strip().lower()
    return OvertureDealerEntry(
        id=str(raw.get("id") or ""),
        name=name,
        state=state,
        lat=lat_f,
        lon=lon_f,
        tokens=tokens,
        name_full_norm=full_norm,
        name_compact=compact,
        street_num=street_num,
        street_num_full=street_num_full,
        street_tokens=street_tokens,
        domain=domain,
        category_rank=_CATEGORY_RANK.get(category, 9),
        city=str(raw["city"]).strip() if raw.get("city") else None,
        zip5=str(raw["zip5"]).strip()[:5] if raw.get("zip5") else None,
    )


def _load_zip5(path: Path) -> dict[str, tuple[float, float]]:
    zip5: dict[str, tuple[float, float]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header:
            idx_map = {h.strip(): i for i, h in enumerate(header)}
            z_i = idx_map.get("zip", idx_map.get("ZCTA", 0))
            lat_i = idx_map.get("lat", idx_map.get("INTPTLAT", 1))
            lon_i = idx_map.get("lon", idx_map.get("INTPTLONG", 2))
            need = max(z_i, lat_i, lon_i)
            for row in reader:
                if len(row) <= need:
                    continue
                code = row[z_i].strip().zfill(5)
                if len(code) != 5:
                    continue
                try:
                    lat_f, lon_f = float(row[lat_i]), float(row[lon_i])
                except ValueError:
                    continue
                if _valid_coords(lat_f, lon_f):
                    zip5[code] = (lat_f, lon_f)
    return zip5


def _load_places(path: Path) -> dict[tuple[str, str], tuple[float, float]]:
    places: dict[tuple[str, str], tuple[float, float]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header:
            idx_map = {h.strip(): i for i, h in enumerate(header)}
            c_i = idx_map.get("city", 0)
            s_i = idx_map.get("state", 1)
            lat_i = idx_map.get("lat", 2)
            lon_i = idx_map.get("lon", 3)
            need = max(c_i, s_i, lat_i, lon_i)
            for row in reader:
                if len(row) <= need:
                    continue
                city = _normalize_place_name(row[c_i])
                state = row[s_i].strip().upper()
                if not city or not state:
                    continue
                try:
                    lat_f, lon_f = float(row[lat_i]), float(row[lon_i])
                except ValueError:
                    continue
                if _valid_coords(lat_f, lon_f):
                    places[(city, state)] = (lat_f, lon_f)
    return places


def _load_dealer_overrides(path: Path) -> dict[str, tuple[float, float]]:
    raw: Any = json.loads(path.read_text(encoding="utf-8"))
    make_map: dict[str, tuple[float, float]] = {}
    entries = raw.get("dealers", raw) if isinstance(raw, dict) else raw
    if isinstance(entries, dict):
        for code, info in entries.items():
            if isinstance(info, dict) and "lat" in info:
                lon_val = info.get("lon", info.get("lng"))
                if lon_val is None:
                    continue
                try:
                    lat_f, lon_f = float(info["lat"]), float(lon_val)
                except TypeError, ValueError:
                    continue
                if _valid_coords(lat_f, lon_f):
                    make_map[str(code)] = (lat_f, lon_f)
    elif isinstance(entries, list):
        for info in entries:
            if isinstance(info, dict) and "dealerCode" in info and "lat" in info:
                lon_val = info.get("lon", info.get("lng"))
                if lon_val is None:
                    continue
                try:
                    lat_f, lon_f = float(info["lat"]), float(lon_val)
                except TypeError, ValueError:
                    continue
                if _valid_coords(lat_f, lon_f):
                    make_map[str(info["dealerCode"])] = (lat_f, lon_f)
    return make_map


def _load_overture(make_slug: str, path: Path) -> list[OvertureDealerEntry] | None:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        raw_ov: Any = json.load(fh)
    raw_list = raw_ov.get("dealers", raw_ov) if isinstance(raw_ov, dict) else raw_ov
    if not isinstance(raw_list, list):
        return None
    parsed_entries: list[OvertureDealerEntry] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        parsed = _parse_overture_entry(make_slug, item)
        if parsed is not None:
            parsed_entries.append(parsed)
    return parsed_entries


class _PendingDealerPaths(NamedTuple):
    override: Path | None
    overture: Path | None


class GeoResolver:
    """Server-side offline coordinate resolver implementing the dealer precision ladder."""

    def __init__(
        self,
        *,
        zip5: dict[str, tuple[float, float]] | None = None,
        places: dict[tuple[str, str], tuple[float, float]] | None = None,
        dealers: dict[str, dict[str, tuple[float, float]]] | None = None,
        overture_dealers: dict[str, list[OvertureDealerEntry]] | None = None,
        tolerance_miles: float = 10.0,
        tolerance_ratio: float = 0.25,
    ) -> None:
        self._zip5 = dict(zip5 or {})
        self._places = dict(places or {})
        self._dealers = {k: dict(v) for k, v in (dealers or {}).items()}
        self._overture_all: dict[str, tuple[OvertureDealerEntry, ...]] = {}
        self._overture_by_state: dict[str, dict[str, tuple[OvertureDealerEntry, ...]]] = {}
        for make_slug, entries in (overture_dealers or {}).items():
            self._index_overture(make_slug, entries)
        # Lazy-load state (populated only by ``from_dir(lazy=True)``): paths awaiting first use.
        self._lazy_lock = threading.Lock()
        self._pending_zip5: Path | None = None
        self._pending_places: Path | None = None
        self._pending_dealers: dict[str, _PendingDealerPaths] = {}
        self._tolerance_miles = tolerance_miles
        self._tolerance_ratio = tolerance_ratio

    def _index_overture(self, make_slug: str, entries: list[OvertureDealerEntry]) -> None:
        all_tuple = tuple(entries)
        by_state: dict[str, list[OvertureDealerEntry]] = {}
        for entry in all_tuple:
            by_state.setdefault(entry.state, []).append(entry)
        self._overture_by_state[make_slug] = {st: tuple(lst) for st, lst in by_state.items()}
        self._overture_all[make_slug] = all_tuple

    def _ensure_zip5(self) -> None:
        if self._pending_zip5 is None:
            return
        with self._lazy_lock:
            path = self._pending_zip5
            if path is None:
                return
            self._zip5 = _load_zip5(path)
            self._pending_zip5 = None

    def _ensure_places(self) -> None:
        if self._pending_places is None:
            return
        with self._lazy_lock:
            path = self._pending_places
            if path is None:
                return
            self._places = _load_places(path)
            self._pending_places = None

    def _ensure_dealers(self, make_slug: str) -> None:
        if make_slug not in self._pending_dealers:
            return
        with self._lazy_lock:
            pending = self._pending_dealers.get(make_slug)
            if pending is None:
                return
            override_path, overture_path = pending.override, pending.overture
            if override_path is not None:
                self._dealers[make_slug] = _load_dealer_overrides(override_path)
            if overture_path is not None:
                parsed = _load_overture(make_slug, overture_path)
                if parsed is not None:
                    self._index_overture(make_slug, parsed)
            del self._pending_dealers[make_slug]

    @classmethod
    def from_dir(
        cls,
        geo_dir: Path,
        *,
        tolerance_miles: float = 10.0,
        tolerance_ratio: float = 0.25,
        lazy: bool = False,
    ) -> GeoResolver:
        """Load the offline geo datasets; ``lazy`` defers parsing each file to its first use."""
        zip_path = geo_dir / "zip5.csv.gz"
        places_path = geo_dir / "places.csv.gz"
        dealers_dir = geo_dir / "dealers"
        override_paths: dict[str, Path] = {}
        overture_paths: dict[str, Path] = {}
        if dealers_dir.is_dir():
            # Hand-kept per-make override files keyed by dealerCode (`<make>.json`).
            for path in sorted(dealers_dir.glob("*.json")):
                override_paths[path.stem] = path
            # Offline Overture Maps Places registries (`<make>.overture.json.gz`).
            for path in sorted(dealers_dir.glob("*.overture.json.gz")):
                make_slug = path.name.removesuffix(".overture.json.gz").strip().lower()
                if make_slug:
                    overture_paths[make_slug] = path

        resolver = cls(tolerance_miles=tolerance_miles, tolerance_ratio=tolerance_ratio)
        resolver._pending_zip5 = zip_path if zip_path.is_file() else None
        resolver._pending_places = places_path if places_path.is_file() else None
        for make_slug in sorted(override_paths.keys() | overture_paths.keys()):
            resolver._pending_dealers[make_slug] = _PendingDealerPaths(
                override_paths.get(make_slug), overture_paths.get(make_slug)
            )
        if not lazy:
            resolver._ensure_zip5()
            resolver._ensure_places()
            for make_slug in list(resolver._pending_dealers):
                resolver._ensure_dealers(make_slug)
        return resolver

    def lookup_zip(self, zip_code: str) -> Geo | None:
        self._ensure_zip5()
        coords = self._zip5.get(zip_code)
        if coords is None:
            return None
        return Geo(lat=coords[0], lon=coords[1], precision="ZIP")

    def _within_tolerance(
        self,
        *,
        search_geo: Geo,
        lat: float,
        lon: float,
        reported_distance_miles: float,
    ) -> bool:
        if search_geo.lat is None or search_geo.lon is None:
            return True
        computed = haversine_miles(search_geo.lat, search_geo.lon, lat, lon)
        allowed_diff = max(self._tolerance_miles, self._tolerance_ratio * reported_distance_miles)
        return abs(computed - reported_distance_miles) <= allowed_diff

    def _rank_overture_candidates(
        self,
        *,
        make_slug: str,
        dealer: RawDealer,
        vdp_url: str | None,
        search_geo: Geo | None,
        reported_distance_miles: float | None,
    ) -> list[OvertureDealerEntry]:
        """Rank Overture POI candidates primarily by dealer name, with street/domain/distance tie-breakers."""
        self._ensure_dealers(make_slug)
        by_state = self._overture_by_state.get(make_slug)
        all_entries = self._overture_all.get(make_slug)
        if not all_entries:
            return []

        inferred_state = _infer_dealer_state(dealer)
        pool: tuple[OvertureDealerEntry, ...]
        if inferred_state and by_state and inferred_state in by_state:
            pool = by_state[inferred_state]
        else:
            pool = all_entries

        d_tokens, d_full, d_compact = normalize_dealer_name(dealer.name, make_slug=make_slug)
        d_num, d_num_full, d_st_tokens = _parse_street(dealer.address)
        dealer_domain = _extract_domain(dealer.website_url) or _extract_domain(vdp_url)

        has_dist_ref = (
            search_geo is not None
            and search_geo.lat is not None
            and search_geo.lon is not None
            and reported_distance_miles is not None
        )

        scored: list[tuple[tuple[float, int, int, float, int, str], OvertureDealerEntry]] = []
        for cand in pool:
            name_score = _score_name_match(d_tokens, d_full, d_compact, cand)
            street_tie = _score_street_tie(d_num, d_num_full, d_st_tokens, cand)
            domain_tie = _score_domain_tie(dealer_domain, cand.domain)

            # Accept strong name matches (>= 45) first. When no name match fits (e.g. generic "Hyundai"
            # Overture row or a recently acquired/rebranded dealership), allow exact same-make, same-state
            # street/domain matches strictly below real name matches (still gated by distance sanity check).
            if name_score >= 45.0:
                effective_name_score = name_score
            elif domain_tie == 1 and street_tie == 2:
                effective_name_score = 35.0
            elif not cand.tokens and (street_tie == 2 or domain_tie == 1):
                effective_name_score = 20.0
            elif street_tie == 2:
                effective_name_score = 15.0
            else:
                continue

            dist_closeness = 0.0
            if (
                has_dist_ref
                and search_geo is not None
                and search_geo.lat is not None
                and search_geo.lon is not None
                and reported_distance_miles is not None
            ):
                calc_d = haversine_miles(search_geo.lat, search_geo.lon, cand.lat, cand.lon)
                dist_closeness = -round(abs(calc_d - reported_distance_miles), 3)

            # Primary key: dealer name similarity; tie-breakers: street -> domain -> distance -> category -> id.
            rank_key = (
                round(effective_name_score, 1),
                street_tie,
                domain_tie,
                dist_closeness,
                -cand.category_rank,
                cand.id,
            )
            scored.append((rank_key, cand))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [cand for _, cand in scored]

    def resolve_dealer(
        self,
        *,
        make_slug: str,
        dealer_code: str,
        dealer: RawDealer,
        geo_registry_allowed: bool,
        search_zip: str | None = None,
        reported_distance_miles: float | None = None,
        vdp_url: str | None = None,
        drift: DriftTracker | None = None,
    ) -> Geo:
        """Resolve dealer coordinates in strict precision order with distance sanity checks."""
        search_geo = self.lookup_zip(search_zip) if search_zip else None
        candidates: list[Geo] = []
        # Non-public hubs publish no street address and are never in the reviewed registry or
        # Overture, so they skip both layers and never raise registry drift.
        use_registry = geo_registry_allowed and dealer.kind != "HUB"

        # 1. Upstream exact coordinates (EXACT).
        if (
            dealer.lat is not None
            and dealer.lon is not None
            and _valid_coords(dealer.lat, dealer.lon)
        ):
            candidates.append(Geo(lat=dealer.lat, lon=dealer.lon, precision="EXACT"))

        # 2. Reviewed per-make override layer keyed by dealerCode (ADDRESS).
        if use_registry:
            self._ensure_dealers(make_slug)
            make_registry = self._dealers.get(make_slug, {})
            reg_coords = make_registry.get(dealer_code)
            if reg_coords is None and dealer.raw_code and dealer.raw_code.strip():
                reg_coords = make_registry.get(dealer.raw_code.strip())
            if reg_coords is not None:
                candidates.append(Geo(lat=reg_coords[0], lon=reg_coords[1], precision="ADDRESS"))

            # 3. Offline Overture Maps Places name-primary match (ADDRESS precision).
            for ov_cand in self._rank_overture_candidates(
                make_slug=make_slug,
                dealer=dealer,
                vdp_url=vdp_url,
                search_geo=search_geo,
                reported_distance_miles=reported_distance_miles,
            ):
                candidates.append(Geo(lat=ov_cand.lat, lon=ov_cand.lon, precision="ADDRESS"))

        # 4. Upstream or address-parsed ZIP centroid (ZIP).
        self._ensure_zip5()
        zip_coords: tuple[float, float] | None = None
        if dealer.zip and dealer.zip.strip():
            zip_coords = self._zip5.get(dealer.zip.strip()[:5])
        if zip_coords is None:
            extracted_zip = extract_zip_from_address(dealer.address)
            if extracted_zip:
                zip_coords = self._zip5.get(extracted_zip)
        if zip_coords is not None:
            candidates.append(Geo(lat=zip_coords[0], lon=zip_coords[1], precision="ZIP"))

        # 5. Upstream or address-parsed city/state centroid (CITY).
        self._ensure_places()
        place_coords: tuple[float, float] | None = None
        if dealer.city and dealer.city.strip() and dealer.state and dealer.state.strip():
            place_coords = self._places.get(
                (_normalize_place_name(dealer.city), dealer.state.strip().upper())
            )
        if place_coords is None:
            extracted_place = extract_city_state_from_address(dealer.address)
            if extracted_place is not None:
                place_coords = self._places.get(
                    (_normalize_place_name(extracted_place[0]), extracted_place[1].strip().upper())
                )
        if place_coords is not None:
            candidates.append(Geo(lat=place_coords[0], lon=place_coords[1], precision="CITY"))

        # Drift alerts fire for any make with a reviewed registry: Overture and/or override-only.
        registry_active = use_registry and (
            make_slug in self._overture_all or make_slug in self._dealers
        )
        saw_mismatch = False
        for cand in candidates:
            if (
                reported_distance_miles is not None
                and search_geo is not None
                and cand.lat is not None
                and cand.lon is not None
                and not self._within_tolerance(
                    search_geo=search_geo,
                    lat=cand.lat,
                    lon=cand.lon,
                    reported_distance_miles=reported_distance_miles,
                )
            ):
                saw_mismatch = True
                if drift is not None:
                    drift.record(
                        make=make_slug,
                        kind="DEALER_GEO_MISMATCH",
                        value=dealer_code,
                        detail=f"Demoted {cand.precision} coordinate outside distance tolerance.",
                    )
                continue
            if (
                registry_active
                and drift is not None
                and cand.precision not in ("EXACT", "ADDRESS")
                and not saw_mismatch
            ):
                drift.record(
                    make=make_slug,
                    kind="DEALER_GEO_UNMATCHED",
                    value=dealer_code,
                    detail=f"Unmatched dealer (fallback {cand.precision}): {dealer.name}",
                )
            return cand

        # 6. Unmatched -> NONE; emit privacy-safe drift alert when a reviewed registry is active
        # (dealer code + name ONLY, never user ZIP).
        if registry_active and drift is not None:
            drift.record(
                make=make_slug,
                kind="DEALER_GEO_UNMATCHED",
                value=dealer_code,
                detail=f"Unmatched dealer: {dealer.name}",
            )
        return Geo(lat=None, lon=None, precision="NONE")


def build_gzip_csv(rows: list[dict[str, Any]], fieldnames: list[str]) -> bytes:
    """Helper for writing offline CSV.GZ geo datasets in tests and build scripts."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return gzip.compress(buf.getvalue().encode("utf-8"))
