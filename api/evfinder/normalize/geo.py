"""Offline dealer coordinate resolution and distance sanity checks (UPS-011, UPS-008)."""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

from evfinder.adapters.base import RawDealer
from evfinder.core.observability import DriftTracker
from evfinder.schemas.models import Geo

EARTH_RADIUS_MILES = 3958.8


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
                            zip5[code] = (float(lat_s), float(lon_s))
                        except ValueError:
                            continue

        places_path = geo_dir / "places.csv.gz"
        if places_path.is_file():
            with gzip.open(places_path, "rt", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    city = (row.get("city") or "").strip().lower()
                    state = (row.get("state") or "").strip().upper()
                    lat_s = row.get("lat")
                    lon_s = row.get("lon")
                    if city and state and lat_s and lon_s:
                        try:
                            places[(city, state)] = (float(lat_s), float(lon_s))
                        except ValueError:
                            continue

        dealers_dir = geo_dir / "dealers"
        if dealers_dir.is_dir():
            for path in sorted(dealers_dir.glob("*.json")):
                raw: Any = json.loads(path.read_text(encoding="utf-8"))
                make_map: dict[str, tuple[float, float]] = {}
                entries = raw.get("dealers", raw) if isinstance(raw, dict) else raw
                if isinstance(entries, dict):
                    for code, info in entries.items():
                        if isinstance(info, dict) and "lat" in info and "lon" in info:
                            make_map[str(code)] = (float(info["lat"]), float(info["lon"]))
                elif isinstance(entries, list):
                    for info in entries:
                        if (
                            isinstance(info, dict)
                            and "dealerCode" in info
                            and "lat" in info
                            and "lon" in info
                        ):
                            make_map[str(info["dealerCode"])] = (
                                float(info["lat"]),
                                float(info["lon"]),
                            )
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

        if dealer.lat is not None and dealer.lon is not None:
            candidates.append(Geo(lat=dealer.lat, lon=dealer.lon, precision="EXACT"))

        if geo_registry_allowed:
            make_registry = self._dealers.get(make_slug, {})
            reg_coords = make_registry.get(dealer_code)
            if reg_coords is not None:
                candidates.append(Geo(lat=reg_coords[0], lon=reg_coords[1], precision="ADDRESS"))

        if dealer.zip:
            z = dealer.zip.strip()[:5]
            zip_coords = self._zip5.get(z)
            if zip_coords is not None:
                candidates.append(Geo(lat=zip_coords[0], lon=zip_coords[1], precision="ZIP"))

        if dealer.city and dealer.state:
            place_coords = self._places.get(
                (dealer.city.strip().lower(), dealer.state.strip().upper())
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
