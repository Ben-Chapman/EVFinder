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

"""GM AEC RPO paint and interior color resolution (MFR-CHE, MFR-GMC, MFR-CAD, RES-001, UPS-007)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import unquote

from evfinder.adapters.base import DriftObservation

GmBrandSlug = Literal["chevrolet", "gmc", "cadillac"]

_PLACEHOLDER_TOKENS = frozenset({"null", "none", "undefined", "n/a", "tbd", "—", "-", "--"})
_GMDS_SUFFIX_RE = re.compile(r"gmds\d*$", re.IGNORECASE)
_NOT_AVAILABLE_SUFFIX_RE = re.compile(
    r"\s*(?:[–—-]\s*not\s+available.*|\((?:no\s+longer|not)\s+available[^)]*\)|\([^)]*limited\s+availability[^)]*\))\s*$",
    re.IGNORECASE,
)
_SEAT_TRIM_SUFFIX_RE = re.compile(r"\s+seat\s+trim\b.*$", re.IGNORECASE)
_EXTERIOR_GCODE_RE = re.compile(r"^G[A-Z0-9]{2}$")

# Ported from legacy app/src/manufacturers/cadillacMappings.js (MFR-CAD).
CADILLAC_EXTERIOR_COLORS: dict[str, str] = {
    "GB8": "Stellar Black Metallic",
    "GXD": "Argent Silver Metallic",
    "G1W": "Crystal White Tricoat",
    "GNT": "Radiant Red Tintcoat",
    "G6I": "Emerald Lake Metallic",
    "GTR": "Opulent Blue Metallic",
    "G7X": "Nimbus Metallic",
    "GBA": "Black Raven",
    "G1U": "Satin Steel Metallic",
    "G1E": "Electric Blue",
    "GAG": "Monarch Orange",
    "G9K": "Manhattan Noir Metallic",
    "GAZ": "Zeus Bronze Metallic",
    "G0U": "Summit White",
    "G1L": "Radiant Silver Metallic",
    "GAB": "Black Cherry Tintcoat",
    "GAI": "Deep Space Metallic",
    "GSJ": "Flare Metallic",
    "GLG": "Midnight Steel Frost",
}

CADILLAC_INTERIOR_COLORS: dict[str, str] = {
    "1SC": "Noir with Santorini Blue Accents",
    "1SF": "Noir with Santorini Blue Accents",
    "1SD": "Noir with Santorini Blue Accents",
    "1SJ": "Sky Cool Gray with Santorini Blue Accents",
    "1SK": "Noir with Sky Cool Gray Accents",
    "E4T": "Sky Cool Gray with Santorini Blue Accents",
    "EGW": "Noir",
    "EMY": "Camelia with Backen Black accents",
    "ENK": "Harbor Blue with Backen Black accents",
    "ENB": "Sheer Gray with Dark Medium Cinder accents",
    "H7D": "Backen Black with Santorini Accents",
    "1SA": "Jet Black",
    "1SB": "Jet Black with Red Accents",
    "1SE": "Sky Cool Gray",
    "E38": "Semi-Aniline Leather in Jet Black",
    "E72": "Semi-Aniline Leather in Sky Cool Gray",
}

# Ported from legacy app/src/manufacturers/gmcMappings.js + live 2026-12-08 Denali Extended Range (MFR-GMC).
GMC_INTERIOR_BY_TRIM: dict[str, str] = {
    "Elevation Standard Range": "After Dark (Black), CoreTec seat trim",
    "Elevation Extended Range": "After Dark (Black), CoreTec seat trim",
    "Denali Standard Range": "After Dark (Black), Premium leather alternative seating surfaces",
    "Denali Extended Range": "After Dark (Black), Premium leather alternative seating surfaces",
    "Extended Range Denali": "After Dark (Black), Premium leather alternative seating surfaces",
    "Max Range Denali": "After Dark (Black), Premium leather alternative seating surfaces",
    "AT4 Extended Range": "Forest Storm, CoreTec seat trim",
    "AT4 Max Range": "Forest Storm, CoreTec seat trim",
    "Denali Max Range": "Desert Dune, Premium leather alternative seating surfaces",
    "2X": "Granite Drift, Premium leather-alternative seating surfaces",
    "3X": "Lunar Horizon (Jet Black/Light Grey), Premium leather-alternative seating surfaces",
}

# Fallback mapping for legacy Chevrolet interior codes when facets are absent (MFR-CHE, RES-001).
CHEVROLET_INTERIOR_COLORS: dict[str, str] = {
    "ESU": "Black with Red Accents",
    "EKD": "Sky Cool Gray",
    "H9F": "Black with Blue Accents",
    "H7D": "Black with Blue Accents",
    "EKV": "Black",
    "E2H": "Jet Black",
    "EMJ": "Black",
    "EMG": "Sky Cool Gray",
    "EPJ": "Adrenaline Red",
    "H1N": "Jet Black",
}


def clean_color_name(value: Any, *, is_interior: bool = False) -> str | None:
    """Clean marketing color names, stripping upholstery material and order-status suffixes."""
    if not isinstance(value, str):
        return None
    s = " ".join(value.strip().split())
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    s = _NOT_AVAILABLE_SUFFIX_RE.sub("", s).strip()
    if is_interior:
        s = s.split(",", 1)[0].strip()
        s = _SEAT_TRIM_SUFFIX_RE.sub("", s).strip()
        s = _NOT_AVAILABLE_SUFFIX_RE.sub("", s).strip()
    if not s or s.lower() in _PLACEHOLDER_TOKENS:
        return None
    return s


def extract_gm_image_codes(image_url: str | None) -> tuple[str, ...]:
    """Extract RPO option codes from a GM configurator image URL (raw or percent-encoded)."""
    if not image_url or not isinstance(image_url, str):
        return ()

    unquoted = unquote(image_url)
    parts = unquoted.split("/")
    search_parts = parts[3:] if "://" in unquoted and len(parts) > 3 else parts
    option_seg = ""
    for part in search_parts:
        if "_" in part and len(part) > 50:
            option_seg = part
            break

    if not option_seg:
        # Prefer the last slash-segment carrying underscore-delimited option tokens so
        # intermediate segments like ``TT35743__3VL`` do not shadow ``GBA_0ST_1NF.jpg``.
        for part in reversed(search_parts):
            if "_" in part:
                option_seg = part
                break

    if not option_seg:
        return ()

    base = option_seg.split("?", 1)[0].split("&", 1)[0].split(".", 1)[0]
    tokens: list[str] = []
    raw_tokens = base.split("_")
    for idx, tok in enumerate(raw_tokens):
        cleaned = _GMDS_SUFFIX_RE.sub("", tok) if idx == len(raw_tokens) - 1 else tok
        if len(cleaned) >= 2:
            tokens.append(cleaned)
    return tuple(tokens)


def _extract_facet_codes(entry: dict[str, Any]) -> list[str]:
    for key in ("values", "value", "code"):
        raw = entry.get(key)
        if isinstance(raw, list):
            return [s.strip() for s in raw if isinstance(s, str) and s.strip()]
        if isinstance(raw, str) and raw.strip():
            return [raw.strip()]
    return []


@dataclass(frozen=True, slots=True)
class GmColorFacets:
    """Normalized exterior and interior code -> marketing name maps from AEC ``/facets``."""

    exterior: dict[str, str] = field(default_factory=dict)
    interior: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> GmColorFacets:
        if not isinstance(payload, dict):
            return cls()
        root = payload.get("facets") if isinstance(payload.get("facets"), dict) else payload
        data = root.get("data") if isinstance(root, dict) else None
        if not isinstance(data, dict):
            return cls()

        ext: dict[str, str] = {}
        raw_ext = data.get("exteriorColor")
        if isinstance(raw_ext, list):
            for entry in raw_ext:
                if not isinstance(entry, dict):
                    continue
                name = clean_color_name(
                    entry.get("displayValue") or entry.get("name") or entry.get("label"),
                    is_interior=False,
                )
                if name:
                    for code in _extract_facet_codes(entry):
                        ext[code] = name

        intr: dict[str, str] = {}
        raw_intr = data.get("interiorColor")
        if isinstance(raw_intr, list):
            for entry in raw_intr:
                if not isinstance(entry, dict):
                    continue
                name = clean_color_name(
                    entry.get("displayValue") or entry.get("name") or entry.get("label"),
                    is_interior=True,
                )
                if name:
                    for code in _extract_facet_codes(entry):
                        intr[code] = name

        return cls(exterior=ext, interior=intr)


def _is_exterior_gcode(code: str) -> bool:
    return bool(_EXTERIOR_GCODE_RE.fullmatch(code))


def resolve_gm_colors(
    *,
    brand: GmBrandSlug,
    image_url: str | None,
    facets: GmColorFacets,
    package_codes: Sequence[str] | None = None,
    trim: str | None = None,
    base_exterior: str | None = None,
    base_interior: str | None = None,
    drift: list[DriftObservation] | None = None,
) -> tuple[str | None, str | None]:
    """Resolve ``(exterior_color, interior_color)`` without returning ``"N/A"`` or raw option codes."""
    clean_base_ext = clean_color_name(base_exterior, is_interior=False)
    clean_base_int = clean_color_name(base_interior, is_interior=True)
    image_codes = extract_gm_image_codes(image_url)

    if brand == "cadillac":
        return _resolve_cadillac_colors(
            image_codes=image_codes,
            package_codes=package_codes or (),
            facets=facets,
            fallback_ext=clean_base_ext,
            fallback_int=clean_base_int,
            drift=drift,
        )

    if brand == "gmc":
        return _resolve_gmc_colors(
            image_codes=image_codes,
            facets=facets,
            trim=trim,
            fallback_ext=clean_base_ext,
            fallback_int=clean_base_int,
            drift=drift,
        )

    return _resolve_chevrolet_colors(
        image_codes=image_codes,
        facets=facets,
        fallback_ext=clean_base_ext,
        fallback_int=clean_base_int,
        drift=drift,
    )


def _resolve_cadillac_colors(
    *,
    image_codes: tuple[str, ...],
    package_codes: Sequence[str],
    facets: GmColorFacets,
    fallback_ext: str | None,
    fallback_int: str | None,
    drift: list[DriftObservation] | None,
) -> tuple[str | None, str | None]:
    ext: str | None = None
    intr: str | None = None
    has_facet_interiors = bool(facets.interior)
    unmapped_gcodes: list[str] = []

    # Pass 1: packageOemCodes (facets first, then static Cadillac tables).
    for raw_code in package_codes:
        if not isinstance(raw_code, str) or not raw_code.strip():
            continue
        code = raw_code.strip()
        if code in facets.exterior:
            ext = facets.exterior[code]
        elif code in facets.interior:
            intr = facets.interior[code]
        elif not has_facet_interiors and code in CADILLAC_INTERIOR_COLORS:
            intr = CADILLAC_INTERIOR_COLORS[code]
        elif code in CADILLAC_EXTERIOR_COLORS:
            ext = CADILLAC_EXTERIOR_COLORS[code]
        elif _is_exterior_gcode(code):
            unmapped_gcodes.append(code)

    # Pass 2: image URL RPO codes override pass 1 (specific RPOs beat trim package defaults).
    for code in image_codes:
        if code in facets.exterior:
            ext = facets.exterior[code]
        elif code in facets.interior:
            intr = facets.interior[code]
        elif code in CADILLAC_EXTERIOR_COLORS:
            ext = CADILLAC_EXTERIOR_COLORS[code]
        elif not has_facet_interiors and code in CADILLAC_INTERIOR_COLORS:
            intr = CADILLAC_INTERIOR_COLORS[code]
        elif _is_exterior_gcode(code):
            unmapped_gcodes.append(code)

    if ext is None:
        if drift is not None and unmapped_gcodes:
            drift.append(DriftObservation(kind="UNMAPPED_COLOR_CODE", value=unmapped_gcodes[0]))
        ext = fallback_ext
    if intr is None:
        intr = fallback_int
    return ext, intr


def _resolve_gmc_colors(
    *,
    image_codes: tuple[str, ...],
    facets: GmColorFacets,
    trim: str | None,
    fallback_ext: str | None,
    fallback_int: str | None,
    drift: list[DriftObservation] | None,
) -> tuple[str | None, str | None]:
    paint_code = next((c for c in image_codes if _is_exterior_gcode(c)), None)
    ext: str | None = None
    if paint_code and paint_code in facets.exterior:
        ext = facets.exterior[paint_code]
    else:
        if paint_code and drift is not None:
            drift.append(DriftObservation(kind="UNMAPPED_COLOR_CODE", value=paint_code))
        ext = fallback_ext

    # Interior precedence (MFR-GMC): direct upstream interior -> live facet code -> static trim map.
    intr: str | None = fallback_int
    if intr is None and facets.interior:
        for code in image_codes:
            if code in facets.interior:
                intr = facets.interior[code]
                break

    if intr is None and trim:
        clean_trim = trim.strip()
        if clean_trim in GMC_INTERIOR_BY_TRIM:
            intr = clean_color_name(GMC_INTERIOR_BY_TRIM[clean_trim], is_interior=True)
        elif clean_trim and clean_trim.lower() not in _PLACEHOLDER_TOKENS and drift is not None:
            drift.append(DriftObservation(kind="UNMAPPED_TRIM_INTERIOR", value=clean_trim))

    return ext, intr


def _resolve_chevrolet_colors(
    *,
    image_codes: tuple[str, ...],
    facets: GmColorFacets,
    fallback_ext: str | None,
    fallback_int: str | None,
    drift: list[DriftObservation] | None,
) -> tuple[str | None, str | None]:
    paint_code = image_codes[0] if image_codes else None
    ext: str | None = None
    if paint_code and paint_code in facets.exterior:
        ext = facets.exterior[paint_code]
    else:
        if paint_code and drift is not None:
            drift.append(DriftObservation(kind="UNMAPPED_COLOR_CODE", value=paint_code))
        ext = fallback_ext

    intr: str | None = None
    if facets.interior:
        for code in image_codes:
            if code in facets.interior:
                intr = facets.interior[code]
                break
    else:
        for code in image_codes:
            if code in CHEVROLET_INTERIOR_COLORS:
                intr = CHEVROLET_INTERIOR_COLORS[code]
                break

    if intr is None:
        intr = fallback_int
    return ext, intr
