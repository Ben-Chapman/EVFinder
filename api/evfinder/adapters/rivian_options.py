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

"""Rivian option catalog, color swatches, and media compositor URL helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

RIVIAN_MEDIA_BASE = "https://media.rivian.com/rivian-main"
_COMPOSITOR_VERSION_TOKEN = "2023.1"

_EXTERIOR_PREFIXES: tuple[str, ...] = (
    "gen-",
    "pkg-",
    "exp-",
    "whl-",
    "mot-",
    "bat-",
    "actbdg-",
    "acercsb003",
    "proc36f3qd",
    "acerrtt001",
    "acerrtt002",
    "acerorb001",
)
_INTERIOR_PREFIXES: tuple[str, ...] = (
    "gen-",
    "pkg-",
    "exp-",
    "int-",
    "aud-",
    "mat-",
)
_INTERIOR_ANGLES: frozenset[str] = frozenset({"driver", "backseats"})


@dataclass(frozen=True, slots=True)
class PaintSpec:
    """Verified Rivian exterior paint metadata."""

    name: str
    generic_color: str
    swatch_hex: str


@dataclass(frozen=True, slots=True)
class InteriorSpec:
    """Verified Rivian interior trim metadata."""

    name: str
    swatch_hex: str


# Verified Rivian exterior paints (MY2025–MY2027 R1S/R1T Shop palette).
EXTERIOR_PAINTS: dict[str, PaintSpec] = {
    "EXP-BPR": PaintSpec("Borealis", "Blue", "#4a5368"),
    "EXP-CDN": PaintSpec("California Dune", "Brown", "#b9a68b"),
    "EXP-CRD": PaintSpec("Red Canyon", "Red", "#9e2d24"),
    "EXP-CYL": PaintSpec("Compass Yellow", "Yellow", "#e1a72a"),
    "EXP-ELG": PaintSpec("El Cap Granite", "Gray", "#4d5256"),
    "EXP-ESV": PaintSpec("Esker Silver", "Silver", "#b8bcc0"),
    "EXP-FGR": PaintSpec("Forest Green", "Green", "#2e4037"),
    "EXP-GWT": PaintSpec("Glacier White", "White", "#f0f2f2"),
    "EXP-HMG": PaintSpec("Half Moon Grey", "Gray", "#85898c"),
    "EXP-LGR": PaintSpec("Launch Green", "Green", "#586452"),
    "EXP-LST": PaintSpec("Limestone", "Gray", "#9da8a6"),
    "EXP-LSV": PaintSpec("LA Silver", "Silver", "#b5bac0"),
    "EXP-MDN": PaintSpec("Midnight", "Black", "#1c1e21"),
    "EXP-RBL": PaintSpec("Rivian Blue", "Blue", "#2b73b8"),
    "EXP-SBL": PaintSpec("Storm Blue", "Blue", "#586b7a"),
}

# Verified Rivian interior themes with explicit swatch hexes (prevents heuristic misclassification
# on names such as "Ocean Coast" or "Slate Sky").
INTERIOR_THEMES: dict[str, InteriorSpec] = {
    "INT-BMB": InteriorSpec("Black Mountain", "#26282a"),
    "INT-BMBW": InteriorSpec("Black Mountain + Brown Walnut", "#3a2e25"),
    "INT-BMD": InteriorSpec("Black Mountain + Dark Ash Wood", "#2b2b2c"),
    "INT-BMP": InteriorSpec("Black Mountain", "#26282a"),
    "INT-FEW": InteriorSpec("Forest Edge + Warm Ash Wood", "#4a5449"),
    "INT-GYP": InteriorSpec("Ocean Coast", "#d8d5ce"),
    "INT-OCD": InteriorSpec("Ocean Coast + Dark Ash Wood", "#d2cfc7"),
    "INT-OCDW": InteriorSpec("Ocean Coast Signature", "#d6d2c9"),
    "INT-PBMP": InteriorSpec("Black Mountain Signature", "#232527"),
    "INT-SSWW": InteriorSpec("Slate Sky Signature", "#7d8891"),
}

# Build / trim display labels (clean trim names without repeating the model name).
BUILD_TRIM_LABELS: dict[str, str] = {
    "BLD-DR1S": "Dual",
    "BLD-DR1T": "Dual",
    "BLD-DSR1S": "Dual Standard",
    "BLD-DSR1T": "Dual Standard",
    "BLD-TR1S": "Tri",
    "BLD-TR1T": "Tri",
    "BLD-QR1S": "Quad",
    "BLD-QR1T": "Quad",
}

BATTERY_SHORT_LABELS: dict[str, str] = {
    "BAT-C01": "Standard",
    "BAT-B01": "Large",
    "BAT-A01": "Max",
}

MOTOR_LABELS: dict[str, str] = {
    "MOT-201": "Dual-Motor AWD",
    "MOT-301": "Tri-Motor AWD",
    "MOT-401": "Quad-Motor AWD",
}

# Static fallback English labels for all MY2026 & MY2027 Rivian R1S / R1T ruleset options.
STATIC_OPTION_LABELS: dict[str, str] = {
    "2026": "2026",
    "2027": "2027",
    "ACERCSB003": "Cargo Crossbars (Bright)",
    "ACEREGC001": "Gear Guard Cable",
    "ACERKFS001": "Key Fob",
    "ACERKFT001": "Key Fob",
    "ACERRPC001": "Rivian Portable Charger - NACS",
    "ACERRTT001": "R1S Tent + Crossbars (Pewter)",
    "ACTBDG-BRT": "Bright Package",
    "ACTBDG-DRK": "Darkout Package",
    "ATP-001": "All-Terrain Package",
    "AUD-P01": "Rivian Premium Audio",
    "AUTO-RAP01": "Autonomy+",
    "BAT-A01": "Max battery",
    "BAT-B01": "Large battery",
    "BAT-C01": "Standard battery",
    "BLD-DR1S": "R1S Premium",
    "BLD-DR1T": "R1T Premium",
    "BLD-DSR1S": "R1S Dual Standard",
    "BLD-DSR1T": "R1T Dual Standard",
    "BLD-QR1S": "R1S Quad",
    "BLD-QR1T": "R1T Quad",
    "BLD-TR1S": "R1S Performance",
    "BLD-TR1T": "R1T Performance",
    "BUND-AR01": "Sound + Vision Package",
    "BUND-AR02": "Captain's Chairs With Sound + Vision Package",
    "BUND-SRT01": "Road Trip Package",
    "BUND-STL01": "Stealth Package",
    "CHRG-NACS01": "NACS Charging Port",
    "CONN-A01": "Connect+ Lifetime Upgrade",
    "DTN-201": "Dual-motor AWD",
    "DTN-202": "Dual-motor AWD Long Range",
    "DTN-301": "Tri-motor AWD",
    "DTN-401": "Quad-motor AWD",
    "EXP-BPR": "Borealis paint",
    "EXP-CDN": "California Dune paint",
    "EXP-CRD": "Red Canyon paint",
    "EXP-CYL": "Compass Yellow paint",
    "EXP-ELG": "El Cap Granite paint",
    "EXP-ESV": "Esker Silver paint",
    "EXP-FGR": "Forest Green paint",
    "EXP-GWT": "Glacier White paint",
    "EXP-HMG": "Half Moon Grey paint",
    "EXP-LGR": "Launch Green paint",
    "EXP-LST": "Limestone paint",
    "EXP-LSV": "LA Silver paint",
    "EXP-MDN": "Midnight paint",
    "EXP-RBL": "Rivian Blue paint",
    "EXP-SBL": "Storm Blue paint",
    "GEN-2": "Generation Two",
    "INT-BMB": "Black Mountain interior",
    "INT-BMBW": "Black Mountain + Brown Walnut interior",
    "INT-BMD": "Black Mountain + Dark Ash Wood interior",
    "INT-BMP": "Black Mountain interior",
    "INT-FEW": "Forest Edge + Warm Ash Wood interior",
    "INT-GYP": "Ocean Coast interior",
    "INT-OCD": "Ocean Coast + Dark Ash Wood interior",
    "INT-OCDW": "Ocean Coast Signature interior",
    "INT-PBMP": "Black Mountain Signature interior",
    "INT-SSWW": "Slate Sky Signature interior",
    "MOT-201": "Dual-Motor AWD",
    "MOT-301": "Tri-Motor AWD",
    "MOT-401": "Quad-Motor AWD",
    "PKG-ADV": "Adventure trim",
    "PKG-ASC": "Ascend trim",
    "PPW-FG1": "Front Paint Protection Film",
    "PPW-STL": "XPEL Stealth Paint Protection Film",
    "PROC0WQQP8": "Tailgate Pad",
    "PROC1195GT": "Center Console Organizer",
    "PROC2PCY5T": "R1T Rear Sunshade",
    "PROC36F3QD": "Cargo Crossbars (Dark)",
    "PROC40WJ94": "J1772 AC Adapter",
    "PROC7AVMF3": "Travel Kitchen",
    "PROC7DQTIG": "Combo CCS1 Adapter",
    "PROC8ADYDJ": "All-Weather Mats (R1S, Yellow)",
    "PROCC79AX5": "R1S Cargo Cover",
    "PROCDERMLE": "Seatback Device Holder",
    "PROCDPFBCD": "Key Fob",
    "PROCFTIBS9": "R1T Glass Roof Sunshade",
    "PROCGR9EN2": "Rivian Wall Charger - NACS",
    "PROCHZ5Z81": "All-Weather Mats (R1T, Yellow)",
    "PROCI6NGZX": "Kammok Crosswing Awning",
    "PROCKPHW41": "R1T Outdoor Car Cover",
    "PROCKRCVHG": "R1S All-Weather Mat Captain's Chairs",
    "PROCLD2BSW": "R1S Glass Roof Sunshades",
    "PROCLOJG0Z": "Key Fob",
    "PROCMUH5EP": "R1 Screen Protector",
    "PROCU7SP1T": "R1S Rear Sunshades",
    "PROCUG0ARL": "R1T Cargo Bed Net",
    "PROCV9QMGB": "R1S Outdoor Car Cover",
    "PROCVPNA7O": "R1 Front Sunshade",
    "PROCZ6FP9X": "R1S All-Weather Cargo Mat",
    "RGN-USA": "United States of America",
    "ROOF-DGP": "Dynamic Glass Roof",
    "ROOF-FGP": "Panoramic Glass Roof",
    "SEAT-CAPT": "Captain's Chairs",
    "SWH-CST": "Compact spare tire",
    "SWH-FSST": "Full-size spare tire",
    "SWUP-PERF01": "Power Upgrade",
    "TON-P02": "Powered Tonneau Cover",
    "UND-SH01": "Reinforced Underbody Shield",
    "UTL-S01": "Air Compressor",
    "UTL-T01": "Utility Panel",
    "WHL-0AAS": '20" Adventure All-Season wheels',
    "WHL-0AD": '20" All-Terrain Dark wheels',
    "WHL-0BS": '20" All Season wheels',
    "WHL-0DD": '20" Dune Satin Graphite All-Terrain wheels',
    "WHL-2AR": '22" Range wheels',
    "WHL-2SB": '22" Sport Burnished Bronze wheels',
    "WHL-2SD": '22" Sport Dark wheels',
    "WHL-2SP": '22" Super Sport wheels',
    "WHL-2SS": '22" Sport Bright wheels',
    "WHLPKG-0AD": '20" All-Terrain Dark Wheel Package',
    "WHLPKG-2SD": '22" Sport Dark Wheel Package',
}


def parse_ruleset_labels(payload: Any) -> dict[str, str]:
    """Extract ``{optionId: en-US fullName}`` from a Rivian ``vehicle-ruleset`` JSON payload."""
    if not isinstance(payload, dict):
        return {}
    vp = payload.get("vehicleProduct")
    if not isinstance(vp, dict):
        return {}
    ruleset = vp.get("ruleset")
    if not isinstance(ruleset, dict):
        return {}
    options = ruleset.get("options")
    if not isinstance(options, dict):
        return {}
    out: dict[str, str] = {}
    for opt_id, info in options.items():
        if not isinstance(opt_id, str) or not isinstance(info, dict):
            continue
        full_name = info.get("fullName")
        if isinstance(full_name, dict):
            en = full_name.get("en-US")
            if isinstance(en, str) and en.strip():
                out[opt_id.strip()] = " ".join(en.strip().split())
    return out


_SAFE_OPT_RE = re.compile(r"^[a-z0-9._-]+$")


def build_compositor_url(
    *,
    sku: str,
    option_ids: list[str],
    angle: str,
    width: int = 1920,
) -> str | None:
    """Build a Rivian ``media.rivian.com`` compositor URL matching Rivian Shop's render rules."""
    clean_sku = sku.strip().lower()
    if clean_sku not in ("r1s", "r1t"):
        return None
    clean_angle = angle.strip().lower()
    prefixes = _INTERIOR_PREFIXES if clean_angle in _INTERIOR_ANGLES else _EXTERIOR_PREFIXES
    filtered = [
        cleaned
        for opt in option_ids
        if isinstance(opt, str)
        and (cleaned := opt.strip().lower()).startswith(prefixes)
        and _SAFE_OPT_RE.fullmatch(cleaned) is not None
    ]
    if not filtered:
        return None
    tokens = sorted(set(filtered + [_COMPOSITOR_VERSION_TOKEN]))
    if clean_angle in ("front", "side"):
        transform = f"c_fill,w_{width}/c_crop,h_{round(width * 1100 / 1920)},g_south,y_{round(width * 178 / 1920)}"
    elif clean_angle in ("rear", "rear-alt"):
        transform = f"c_fill,w_{width}/c_crop,h_{round(width * 1330 / 1920)},g_south,y_{round(width * 69 / 1920)}"
    else:
        transform = f"c_fill,w_{width}"
    return (
        f"{RIVIAN_MEDIA_BASE}/{transform}/compositor/{clean_sku}/{clean_angle}/"
        f"{','.join(tokens)}?version=1"
    )
