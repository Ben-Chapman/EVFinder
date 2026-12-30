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

"""Lucid Motors option tables, color swatches, and Renderchain URL helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from evfinder.schemas.models import Drivetrain

LUCID_IMAGE_HOST = "https://renderchain.lucidmotors.com"

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True, slots=True)
class PaintSpec:
    """Verified Lucid exterior paint metadata."""

    name: str
    generic_color: str
    swatch_hex: str


@dataclass(frozen=True, slots=True)
class InteriorSpec:
    """Verified Lucid interior theme metadata."""

    name: str
    swatch_hex: str


# Verified Lucid Motors exterior paints (Air & Gravity MY2025–MY2027).
EXTERIOR_PAINTS: dict[str, PaintSpec] = {
    "L102": PaintSpec("Stellar White", "White", "#f1f2ef"),
    "L203": PaintSpec("Cosmos Silver", "Silver", "#c1c5ca"),
    "L205": PaintSpec("Quantum Grey", "Gray", "#555a60"),
    "L304": PaintSpec("Zenith Red", "Red", "#7d1d24"),
    "L400": PaintSpec("Eureka Gold", "Brown", "#b39964"),
    "L501": PaintSpec("Supernova Bronze Metallic", "Brown", "#6c5645"),
    "L701": PaintSpec("Aurora Green Metallic", "Green", "#2e463a"),
    "L801": PaintSpec("Sapphire Blue", "Blue", "#1f3e78"),
    "L806": PaintSpec("Fathom Blue", "Blue", "#284160"),
    "L901": PaintSpec("Infinite Black", "Black", "#17181b"),
    "L929P": PaintSpec("Abyss Black", "Black", "#141619"),
}

_EXTERIOR_BY_NAME: dict[str, PaintSpec] = {
    spec.name.lower(): spec for spec in EXTERIOR_PAINTS.values()
}

# Verified Lucid California-named interior themes keyed by SAP/ZL code.
INTERIOR_THEMES: dict[str, InteriorSpec] = {
    "INT02": InteriorSpec("Mojave Extended Leather", "#232528"),
    "INT04": InteriorSpec("Mojave Leather", "#232528"),
    "INT06": InteriorSpec("Tahoe Extended Leather", "#7a5136"),
    "INT08": InteriorSpec("Tahoe Leather", "#7a5136"),
    "INT10": InteriorSpec("Santa Cruz", "#63676d"),
    "INT12": InteriorSpec("Santa Cruz", "#63676d"),
    "INT18": InteriorSpec("Mojave PurLuxe Core", "#232528"),
    "INT21": InteriorSpec("Mojave PurLuxe", "#232528"),
    "INT22": InteriorSpec("Mojave PurLuxe Premium", "#232528"),
    "INT23": InteriorSpec("Yosemite PurLuxe Premium", "#dfd8cb"),
    "INT24": InteriorSpec("Tahoe Leather", "#7a5136"),
    "INT25": InteriorSpec("Ojai Leather", "#8b7e72"),
    "INT26": InteriorSpec("Mojave PurLuxe Premium", "#232528"),
    "INT30": InteriorSpec("Mojave PurLuxe", "#232528"),
}

# Theme-family swatch hexes for California-named upholstery themes when a new INT code appears.
_INTERIOR_FAMILY_HEX: tuple[tuple[str, str], ...] = (
    ("mojave", "#232528"),
    ("tahoe", "#7a5136"),
    ("santa cruz", "#63676d"),
    ("yosemite", "#dfd8cb"),
    ("ojai", "#8b7e72"),
)

# Lucid motorDrive codes/labels mapped to canonical drivetrain and display label.
DRIVETRAIN_BY_CODE: dict[str, tuple[Drivetrain, str]] = {
    "DV2W": ("RWD", "Single Motor RWD"),
    "SM-RWD": ("RWD", "Single Motor RWD"),
    "DV4W": ("AWD", "Dual Motor AWD"),
    "DM-AWD": ("AWD", "Dual Motor AWD"),
    "TRIMO": ("AWD", "Tri-Motor AWD"),
    "TM-AWD": ("AWD", "Tri-Motor AWD"),
}


def resolve_exterior_paint(
    code: str | None, technical_name: str | None
) -> tuple[str | None, str | None, str | None]:
    """Resolve ``(color_name, generic_color, swatch_hex)`` from Lucid paint code/name."""
    clean_code = code.strip().upper() if isinstance(code, str) and code.strip() else None
    clean_name = (
        " ".join(technical_name.strip().split())
        if isinstance(technical_name, str) and technical_name.strip()
        else None
    )
    spec = EXTERIOR_PAINTS.get(clean_code) if clean_code else None
    if spec is None and clean_name:
        low = clean_name.lower()
        spec = _EXTERIOR_BY_NAME.get(low)
        if spec is None:
            for key, candidate in _EXTERIOR_BY_NAME.items():
                if low.startswith(key) or key.startswith(low):
                    spec = candidate
                    break
    if spec is not None:
        return clean_name or spec.name, spec.generic_color, spec.swatch_hex
    return clean_name, None, None


def resolve_interior_theme(
    code: str | None, technical_name: str | None
) -> tuple[str | None, str | None]:
    """Resolve ``(interior_name, swatch_hex)`` from Lucid interior code/name."""
    clean_code = code.strip().upper() if isinstance(code, str) and code.strip() else None
    clean_name = (
        " ".join(technical_name.strip().split())
        if isinstance(technical_name, str) and technical_name.strip()
        else None
    )
    spec = INTERIOR_THEMES.get(clean_code) if clean_code else None
    if spec is not None:
        return clean_name or spec.name, spec.swatch_hex
    if clean_name:
        low = clean_name.lower()
        for prefix, swatch in _INTERIOR_FAMILY_HEX:
            if prefix in low:
                return clean_name, swatch
    return clean_name, None


def resolve_drivetrain(
    code: str | None,
    technical_name: str | None,
    *,
    variant_code: str | None = None,
) -> tuple[Drivetrain, str]:
    """Resolve canonical ``(drivetrain, label)`` from Lucid ``motorDrive`` and variant."""
    for candidate in (code, technical_name, variant_code):
        if isinstance(candidate, str) and candidate.strip():
            key = candidate.strip().upper()
            if key in DRIVETRAIN_BY_CODE:
                return DRIVETRAIN_BY_CODE[key]
    raw = (technical_name or code or "").lower()
    if "tri" in raw:
        return ("AWD", "Tri-Motor AWD")
    if "rwd" in raw or "rear" in raw:
        return ("RWD", "Single Motor RWD")
    if "awd" in raw or "dual" in raw or "all" in raw:
        return ("AWD", "Dual Motor AWD")
    return ("UNKNOWN", "Unknown")


def normalize_appearance_code(variant_code: str, appearance_code: str) -> str:
    """Normalize a Lucid exterior appearance code to the stem used in Renderchain filenames."""
    code = appearance_code.strip().upper()
    if code.endswith(("M", "G")):
        code = code[:-1]
    v = variant_code.strip().upper()
    if v == "PURE" and code == "EXT03":
        return "EXT01"
    if v == "AT":
        if code == "EXT03":
            return "EXT02"
        if code == "EXT07":
            return "EXT05"
    return code


def _sap_code(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    val = obj.get("sapCode") or obj.get("zlCode") or ""
    return val.strip().upper() if isinstance(val, str) else ""


def _tech_name(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    val = obj.get("technicalName") or ""
    return " ".join(val.strip().split()) if isinstance(val, str) else ""


def _safe_token(token: str) -> str | None:
    cleaned = token.strip()
    if not cleaned:
        return None
    return cleaned if _SAFE_TOKEN_RE.fullmatch(cleaned) else None


def build_renderchain_url(
    record: dict[str, Any],
    *,
    cam: str = "CAM_EXT_08",
    env: str = "alpha",
    width: int = 1280,
    height: int = 960,
) -> str | None:
    """Build a deterministic ``renderchain.lucidmotors.com`` WebP URL from vehicle option codes."""
    model_code = _sap_code(record.get("model"))
    if not model_code:
        return None
    model_slug = model_code.lower()
    if model_slug not in ("air", "gravity"):
        return None

    mv = record.get("modelVariant")
    variant_code = _sap_code(mv)
    tech_name = _tech_name(mv)
    if not variant_code:
        return None

    raw_year = record.get("modelYear")
    try:
        year = int(raw_year) if raw_year is not None else 2026
    except TypeError, ValueError:
        year = 2026

    if model_slug == "gravity":
        render_year = 2026
        accent = "L929S"
    else:
        render_year = 2025 if year >= 2025 else 2023
        accent = "L929" if (variant_code == "TRIMO" or tech_name.lower() == "sapphire") else "SCL0"

    if variant_code == "PURE":
        trim_dir = "pure"
    elif tech_name.upper() == "GT-S" or variant_code == "GTS":
        trim_dir = "grand_touring_s"
    elif tech_name:
        trim_dir = tech_name.lower().replace("-", "_").replace(" ", "_")
    else:
        trim_dir = variant_code.lower()

    edition = _sap_code(record.get("edition")) or "STD"
    color = _sap_code(record.get("color"))
    roof = _sap_code(record.get("roof"))
    raw_app = _sap_code(record.get("appearance")) or _sap_code(record.get("look"))
    app_norm = normalize_appearance_code(variant_code, raw_app) if raw_app else ""
    wheels = _sap_code(record.get("wheels"))
    interior = _sap_code(record.get("interior"))
    ad = _sap_code(record.get("driverAssistance"))
    region = _sap_code(record.get("region")) or "RENA"

    if not color or not wheels or not interior:
        return None

    if model_slug == "gravity":
        seating = _sap_code(record.get("seating")) or _sap_code(record.get("seatingOptions"))
        rear_seats_obj = record.get("rearSeats")
        back_seats = _sap_code(record.get("rearSeating")) or (
            str(rear_seats_obj.get("backSeatsCode") or "").strip().upper()
            if isinstance(rear_seats_obj, dict)
            else ""
        )
        dyn = _sap_code(record.get("dynamicPackage"))
        raw_tokens = [
            model_code,
            variant_code,
            edition,
            color,
            accent,
            roof,
            app_norm,
            wheels,
            interior,
            seating,
            back_seats,
            ad,
            dyn,
            region,
        ]
    else:
        raw_tokens = [
            model_code,
            variant_code,
            edition,
            color,
            accent,
            roof,
            app_norm,
            wheels,
            interior,
            ad,
            region,
        ]

    safe_parts: list[str] = []
    for tok in raw_tokens:
        if not tok:
            continue
        safe = _safe_token(tok)
        if safe is None:
            return None
        safe_parts.append(safe)

    if not safe_parts or not _safe_token(trim_dir) or not _safe_token(cam) or not _safe_token(env):
        return None

    filename = "-".join(safe_parts)
    return (
        f"{LUCID_IMAGE_HOST}/{width}x{height}/filters:format(.webp)/"
        f"filters:sharpen(1,0,false)/filters:quality(90)/renderchain/{model_slug}/"
        f"{render_year}/{trim_dir}/{cam}/{env}/3840-2880/{filename}.png"
    )
