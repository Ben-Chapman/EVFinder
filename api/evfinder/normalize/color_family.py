"""Canonical exterior color-family classifier and interior upholstery swatch table (RES-001)."""

from __future__ import annotations

import re

from evfinder.normalize.formatters import normalize_hex_color
from evfinder.schemas.models import ColorFamily

_GENERIC_MAP: dict[str, ColorFamily] = {
    "white": "WHITE",
    "pearl": "WHITE",
    "ivory": "WHITE",
    "cream": "WHITE",
    "off-white": "WHITE",
    "black": "BLACK",
    "ebony": "BLACK",
    "obsidian": "BLACK",
    "gray": "GRAY",
    "grey": "GRAY",
    "charcoal": "GRAY",
    "graphite": "GRAY",
    "slate": "GRAY",
    "silver": "SILVER",
    "platinum": "SILVER",
    "titanium": "SILVER",
    "blue": "BLUE",
    "teal": "BLUE",
    "navy": "BLUE",
    "aqua": "BLUE",
    "cyan": "BLUE",
    "red": "RED",
    "maroon": "RED",
    "burgundy": "RED",
    "crimson": "RED",
    "ruby": "RED",
    "orange": "ORANGE_YELLOW",
    "yellow": "ORANGE_YELLOW",
    "amber": "ORANGE_YELLOW",
    "lime": "ORANGE_YELLOW",
    "green": "GREEN",
    "olive": "GREEN",
    "emerald": "GREEN",
    "sage": "GREEN",
    "brown": "BROWN",
    "beige": "BROWN",
    "tan": "BROWN",
    "bronze": "BROWN",
    "copper": "BROWN",
    "gold": "BROWN",
    "sand": "BROWN",
    "taupe": "BROWN",
    "khaki": "BROWN",
}

_NAME_RULES: tuple[tuple[re.Pattern[str], ColorFamily], ...] = (
    (
        re.compile(r"\b(white|ivory|alabaster|snow|chalk|glacier|cream|pearl white|serenity)\b"),
        "WHITE",
    ),
    (
        re.compile(r"\b(black|abyss|ebony|obsidian|onyx|midnight|jet|phantom|noir|shadow)\b"),
        "BLACK",
    ),
    (
        re.compile(r"\b(silver|metallic silver|sterling|argent|platinum|lunar|quicksilver)\b"),
        "SILVER",
    ),
    (
        re.compile(
            r"\b(gray|grey|charcoal|graphite|slate|ash|gunmetal|titanium|pewter|steel|ecotronic|shooting star|gravity gold)\b"
        ),
        "GRAY",
    ),
    (
        re.compile(
            r"\b(teal|blue|navy|sapphire|cobalt|azure|indigo|cerulean|lucid|hyper|pacific|ocean|denim|iceberg|sky)\b"
        ),
        "BLUE",
    ),
    (
        re.compile(
            r"\b(red|crimson|scarlet|ruby|burgundy|maroon|cherry|garnet|infrared|soul|ultimate red|fiery|cardinal)\b"
        ),
        "RED",
    ),
    (
        re.compile(r"\b(green|emerald|olive|forest|sage|moss|mint|jade|cypress|cactus|jungle)\b"),
        "GREEN",
    ),
    (
        re.compile(
            r"\b(orange|yellow|amber|citrus|solar|tangerine|papaya|mustard|sunburst|volt|cyber yellow|acid)\b"
        ),
        "ORANGE_YELLOW",
    ),
    (
        re.compile(
            r"\b(brown|beige|tan|bronze|copper|sand|taupe|khaki|espresso|mocha|walnut|chestnut|gold|champagne|terracotta)\b"
        ),
        "BROWN",
    ),
)


def classify_color_family(
    exterior_color: str | None, *, generic_color: str | None = None
) -> ColorFamily | None:
    """Classify an exterior paint color into one of the 10 canonical RES-001 families.

    Returns ``None`` when ``exterior_color`` is ``None`` or blank. Prefers the upstream's
    coarse ``generic_color`` when provided, then falls back to marketing-name keyword matching,
    and finally ``"OTHER"``.
    """
    if not exterior_color or not exterior_color.strip():
        return None

    if generic_color:
        gen = generic_color.strip().lower()
        if gen in _GENERIC_MAP:
            return _GENERIC_MAP[gen]
        for token in re.split(r"[\s/_-]+", gen):
            if token in _GENERIC_MAP:
                return _GENERIC_MAP[token]

    lower = exterior_color.strip().lower()
    for pattern, family in _NAME_RULES:
        if pattern.search(lower):
            return family

    return "OTHER"


# Representative upholstery swatch hexes keyed on interior color names (RES-001).
# Ordered from distinctive hues and compound tones down to generic grays and black so
# two-tone names (e.g. "Saturn Black / Off-White" or "Black / Dark Green") resolve to
# their distinctive upholstery tone while truly unknown strings return None.
_INTERIOR_SWATCH_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(dark\s+green|forest\s+green|deep\s+green|cypress)\b"), "#2f3d34"),
    (re.compile(r"\b(olive|sage|moss|green)\b"), "#4a5c47"),
    (re.compile(r"\b(burgundy|bordeaux|merlot|oxblood|wine|dark\s+red)\b"), "#5c1f28"),
    (re.compile(r"\b(adrenaline\s+red|crimson|carmine|scarlet|red)\b"), "#8a222b"),
    (re.compile(r"\b(navy|midnight\s+blue|dark\s+blue|indigo)\b"), "#24344d"),
    (re.compile(r"\b(blue|petrol|denim|lagoon|teal)\b"), "#375375"),
    (re.compile(r"\b(espresso|dark\s+brown|mocha|java|truffle|cocoa)\b"), "#4e392d"),
    (
        re.compile(
            r"\b(cognac|saddle|castanea|terracotta|camel|caramel|toffee|amber|tan|pecan|chestnut|walnut|nougat|okapi|brown)\b"
        ),
        "#7a5338",
    ),
    (
        re.compile(
            r"\b(beige|sand|macchiato|cashmere|parchment|linen|taupe|khaki|ecru|dune|champagne)\b"
        ),
        "#c7b89e",
    ),
    (
        re.compile(
            r"\b(off[\s-]?white|ivory|cream|oyster|alabaster|chalk|vanilla|ceramic|white|snow|pearl)\b"
        ),
        "#e5e1d8",
    ),
    (
        re.compile(r"\b(light\s+gr[ae]y|stone|ash|dove|silver|frost|cloud|mist|lunar\s+gr[ae]y)\b"),
        "#b2b5b8",
    ),
    (
        re.compile(
            r"\b(dark\s+gr[ae]y|charcoal|graphite|anthracite|basalt|slate|titanium|gunmetal|iron)\b"
        ),
        "#43464b",
    ),
    (
        re.compile(r"(?=.*\b(black|ebony|obsidian|onyx|jet)\b)(?=.*\b(gr[ae]y|pewter)\b)"),
        "#55575b",
    ),
    (re.compile(r"\b(gr[ae]y|pewter)\b"), "#8d9094"),
    (re.compile(r"\b(black|ebony|obsidian|onyx|noir|nero|jet|midnight|carbon)\b"), "#1c1d20"),
)


def resolve_interior_swatch_hex(
    interior_color: str | None, *, upstream_hex: str | None = None
) -> str | None:
    """Resolve an interior upholstery color to a normalized ``#rrggbb`` swatch hex.

    Prefers an upstream-provided hex when valid. Otherwise matches ``interior_color`` against
    the canonical interior swatch table. Returns ``None`` only when no color is provided or the
    label cannot be mapped to a known upholstery color family.
    """
    direct = normalize_hex_color(upstream_hex)
    if direct:
        return direct
    if not interior_color or not interior_color.strip():
        return None
    lower = interior_color.strip().lower()
    for pattern, hex_val in _INTERIOR_SWATCH_RULES:
        if pattern.search(lower):
            return hex_val
    return None
