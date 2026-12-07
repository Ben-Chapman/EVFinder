"""Canonical exterior color-family classifier (RES-001)."""

from __future__ import annotations

import re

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
