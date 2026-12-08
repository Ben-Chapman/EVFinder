"""Offline dealer coordinate resolution and distance sanity checks (UPS-011, UPS-008)."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import re
from pathlib import Path
from typing import Any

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


def _valid_coords(lat: float, lon: float) -> bool:
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90.0 <= lat <= 90.0
        and -180.0 <= lon <= 180.0
    )


def _normalize_place_name(city: str) -> str:
    return " ".join(city.strip().lower().split())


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
    """Great-circle distance in statute miles using R = 3958.8 mi (UPS-008)."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_MILES * c


def derive_dealer_code(make_slug: str, dealer: RawDealer) -> str:
    """Derive canonical ``make:code`` key or stable hash of normalized identity (RES-001, UPS-011)."""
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


class GeoResolver:
    """Server-side offline coordinate resolver implementing the UPS-011 precision ladder."""

    def __init__(
        self,
        *,
        zip5: dict[str, tuple[float, float]] | None = None,
        places: dict[tuple[str, str], tuple[float, float]] | None = None,
        dealers: dict[str, dict[str, tuple[float, float]]] | None = None,
        tolerance_miles: float = 10.0,
        tolerance_ratio: float = 0.25,
    ) -> None:
        self._zip5 = dict(zip5 or {})
        self._places = dict(places or {})
        self._dealers = {k: dict(v) for k, v in (dealers or {}).items()}
        self._tolerance_miles = tolerance_miles
        self._tolerance_ratio = tolerance_ratio

    @classmethod
    def from_dir(
        cls,
        geo_dir: Path,
        *,
        tolerance_miles: float = 10.0,
        tolerance_ratio: float = 0.25,
    ) -> GeoResolver:
        zip5: dict[str, tuple[float, float]] = {}
        places: dict[tuple[str, str], tuple[float, float]] = {}
        dealers: dict[str, dict[str, tuple[float, float]]] = {}

        zip_path = geo_dir / "zip5.csv.gz"
        if zip_path.is_file():
            with gzip.open(zip_path, "rt", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    code = (row.get("zip") or row.get("ZCTA") or "").strip().zfill(5)
                    lat_s = row.get("lat") or row.get("INTPTLAT")
                    lon_s = row.get("lon") or row.get("INTPTLONG")
                    if len(code) == 5 and lat_s and lon_s:
                        try:
                            lat_f, lon_f = float(lat_s), float(lon_s)
                        except ValueError:
                            continue
                        if _valid_coords(lat_f, lon_f):
                            zip5[code] = (lat_f, lon_f)

        places_path = geo_dir / "places.csv.gz"
        if places_path.is_file():
            with gzip.open(places_path, "rt", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    city = _normalize_place_name(row.get("city") or "")
                    state = (row.get("state") or "").strip().upper()
                    lat_s = row.get("lat")
                    lon_s = row.get("lon")
                    if city and state and lat_s and lon_s:
                        try:
                            lat_f, lon_f = float(lat_s), float(lon_s)
                        except ValueError:
                            continue
                        if _valid_coords(lat_f, lon_f):
                            places[(city, state)] = (lat_f, lon_f)

        dealers_dir = geo_dir / "dealers"
        if dealers_dir.is_dir():
            for path in sorted(dealers_dir.glob("*.json")):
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
                dealers[path.stem] = make_map

        return cls(
            zip5=zip5,
            places=places,
            dealers=dealers,
            tolerance_miles=tolerance_miles,
            tolerance_ratio=tolerance_ratio,
        )

    def lookup_zip(self, zip_code: str) -> Geo | None:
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

    def resolve_dealer(
        self,
        *,
        make_slug: str,
        dealer_code: str,
        dealer: RawDealer,
        geo_registry_allowed: bool,
        search_zip: str | None = None,
        reported_distance_miles: float | None = None,
        drift: DriftTracker | None = None,
    ) -> Geo:
        """Resolve dealer coordinates in strict UPS-011 precision order with distance sanity checks."""
        candidates: list[Geo] = []

        if (
            dealer.lat is not None
            and dealer.lon is not None
            and _valid_coords(dealer.lat, dealer.lon)
        ):
            candidates.append(Geo(lat=dealer.lat, lon=dealer.lon, precision="EXACT"))

        if geo_registry_allowed:
            make_registry = self._dealers.get(make_slug, {})
            reg_coords = make_registry.get(dealer_code)
            if reg_coords is None and dealer.raw_code and dealer.raw_code.strip():
                reg_coords = make_registry.get(dealer.raw_code.strip())
            if reg_coords is not None:
                candidates.append(Geo(lat=reg_coords[0], lon=reg_coords[1], precision="ADDRESS"))

        zip_coords: tuple[float, float] | None = None
        if dealer.zip and dealer.zip.strip():
            zip_coords = self._zip5.get(dealer.zip.strip()[:5])
        if zip_coords is None:
            extracted_zip = extract_zip_from_address(dealer.address)
            if extracted_zip:
                zip_coords = self._zip5.get(extracted_zip)
        if zip_coords is not None:
            candidates.append(Geo(lat=zip_coords[0], lon=zip_coords[1], precision="ZIP"))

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

        search_geo = self.lookup_zip(search_zip) if search_zip else None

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
                if drift is not None:
                    drift.record(
                        make=make_slug,
                        kind="DEALER_GEO_MISMATCH",
                        value=dealer_code,
                        detail=f"Demoted {cand.precision} coordinate outside distance tolerance.",
                    )
                continue
            return cand

        return Geo(lat=None, lon=None, precision="NONE")


def build_gzip_csv(rows: list[dict[str, Any]], fieldnames: list[str]) -> bytes:
    """Helper for writing offline CSV.GZ geo datasets in tests and build scripts."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    return gzip.compress(buf.getvalue().encode("utf-8"))
