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

"""Canonical exterior color-family classifier and swatch tables."""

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
            r"\b(gray|grey|charcoal|graphite|slate|ash|gun\s*metal(?:lic)?|titanium|pewter|steel|panthera|ecotronic|shooting star|gravity gold)\b"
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
        re.compile(
            r"\b(green|emerald|olive|forest|sage|moss|mint|jade|cypress|cactus|jungle|north shore)\b"
        ),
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
            r"\b(brown|beige|tan|bronze|copper|sand|taupe|khaki|cashmere|espresso|mocha|walnut|chestnut|gold|champagne|terracotta)\b"
        ),
        "BROWN",
    ),
)


def classify_color_family(
    exterior_color: str | None, *, generic_color: str | None = None
) -> ColorFamily | None:
    """Classify an exterior paint color into one of the 10 canonical color families.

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


# Representative upholstery swatch hexes keyed on interior color names.
# Ordered from distinctive hues and compound tones down to generic grays and black so
# two-tone names (e.g. "Saturn Black / Off-White" or "Black / Dark Green") resolve to
# their distinctive upholstery tone while truly unknown strings return None.
_INTERIOR_SWATCH_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(dark\s+green|forest|deep\s+green|cypress)\b"), "#2f3d34"),
    (re.compile(r"\b(olive|sage|moss|green)\b"), "#4a5c47"),
    (re.compile(r"\b(burgundy|bordeaux|merlot|oxblood|wine|dark\s+red)\b"), "#5c1f28"),
    (re.compile(r"\b(adrenaline\s+red|crimson|carmine|scarlet|red)\b"), "#8a222b"),
    (re.compile(r"\b(orange|ember|tangerine|papaya)\b"), "#c4561f"),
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
            r"\b(dark\s+gr[ae]y|charcoal|graphite|granite|anthracite|basalt|slate|titanium|gun\s*metal(?:lic)?|iron)\b"
        ),
        "#43464b",
    ),
    (
        re.compile(r"(?=.*\b(black|ebony|obsidian|onyx|jet)\b)(?=.*\b(gr[ae]y|pewter)\b)"),
        "#55575b",
    ),
    (re.compile(r"\b(gr[ae]y|pewter)\b"), "#8d9094"),
    (
        re.compile(
            r"\b(black|ebony|obsidian|onyx|noir|nero|jet|midnight|carbon|stealth|eclipse)\b"
        ),
        "#1c1d20",
    ),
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


# Exterior paint swatch hexes, scoped strictly per canonical ColorFamily. A
# WHITE-family color can only resolve to a white shade, BLACK only to a black shade, and so
# on: modifiers such as "midnight", "bright", "glacier", "pearl" or "electric" refine the
# shade *within* the color's own family and can never leak another family's hue.
_EXTERIOR_SHADE_RULES: dict[ColorFamily, tuple[tuple[re.Pattern[str], str], ...]] = {
    "WHITE": (
        (
            re.compile(r"\b(star|pearl|glacier|snow|summit|ivory|alabaster|chalk)\b"),
            "#f2f3f0",
        ),
    ),
    "BLACK": (
        (
            re.compile(r"\b(shadow|obsidian|mythos|phantom|jet|onyx|ebony|noir|abyss|charcoal)\b"),
            "#1c1e22",
        ),
    ),
    "GRAY": (
        (
            re.compile(
                r"\b(dark|charcoal|graphite|slate|daytona|magnetic|gun\s*metal(?:lic)?|anthracite|steel|iron|basalt)\b"
            ),
            "#4a5058",
        ),
        (
            re.compile(r"\b(light|cement|cyber|glacier|stone|ash|dove|pewter|cloud|mist|frost)\b"),
            "#8a9099",
        ),
    ),
    "SILVER": (
        (
            re.compile(r"\b(floret|platinum|titanium|lunar|sterling|quicksilver|argent)\b"),
            "#bfc4ca",
        ),
    ),
    "BLUE": (
        (re.compile(r"\b(midnight|navy|cosmos|moonlight|deep|dark)\b"), "#1d3557"),
        (
            re.compile(r"\b(glacier|ice|sky|pale|arctic|light)\s+blue\b|\bpowder\s+blue\b"),
            "#6b93b8",
        ),
        (
            re.compile(
                r"\b(velocity|adriatic|bright|hyper|electric|lucid|pacific|ocean|denim|sapphire|cobalt|azure|indigo|cerulean)\b"
            ),
            "#2563a8",
        ),
        (re.compile(r"\b(teal|lagoon)\b"), "#2d6a6a"),
    ),
    "RED": (
        (re.compile(r"\b(ruby|burgundy|maroon|garnet|infrared|bordeaux|merlot)\b"), "#6e1d2a"),
        (re.compile(r"\b(race|crimson|scarlet|cherry|cardinal|fiery|soul|red)\b"), "#b3262e"),
    ),
    "GREEN": (
        (re.compile(r"\b(eruption|forest|district|cypress|jungle|cactus|emerald)\b"), "#3b5d44"),
        (re.compile(r"\b(sage|mint|olive|moss|jade|north shore)\b"), "#6e856d"),
    ),
    "BROWN": (
        (
            re.compile(
                r"\b(desert|sand|beige|tan|champagne|cashmere|dune|khaki|taupe|parchment)\b"
            ),
            "#bfb49f",
        ),
        (re.compile(r"\b(bronze|copper|espresso|mocha|walnut|chestnut|cognac|brown)\b"), "#6e4e37"),
    ),
    "ORANGE_YELLOW": (
        (re.compile(r"\b(orange|tangerine|papaya|amber|solar|sunburst|terracotta)\b"), "#d96b27"),
        (re.compile(r"\b(yellow|volt|citrus|gold|mustard|acid)\b"), "#d9b326"),
    ),
}

# Canonical swatch for each family when no shade rule inside it matches.
_FAMILY_DEFAULT_SWATCH: dict[ColorFamily, str] = {
    "WHITE": "#f2f3f0",
    "BLACK": "#1c1e22",
    "GRAY": "#4a5058",
    "SILVER": "#bfc4ca",
    "BLUE": "#2563a8",
    "RED": "#b3262e",
    "GREEN": "#3b5d44",
    "BROWN": "#6e4e37",
    "ORANGE_YELLOW": "#d96b27",
}

# Concrete base-color nouns only, never finishes/modifiers ("midnight", "bright", "pearl",
# "glacier", "electric", ...). The first matching rule wins, so a compound name such as
# "Sapphire Black" or "Midnight Silver" keys on its actual paint color, not its finish word.
_HUE_NOUN_RULES: tuple[tuple[re.Pattern[str], ColorFamily], ...] = (
    (re.compile(r"\b(white|ivory|cream|alabaster|chalk)\b"), "WHITE"),
    (re.compile(r"\b(black|ebony|onyx|noir)\b"), "BLACK"),
    (re.compile(r"\b(silver)\b"), "SILVER"),
    (re.compile(r"\b(gr[ae]y)\b"), "GRAY"),
    (
        re.compile(r"\b(blue|navy|azure|cobalt|cyan|aqua|turquoise|sapphire|indigo|cerulean)\b"),
        "BLUE",
    ),
    (re.compile(r"\b(teal)\b"), "BLUE"),
    (re.compile(r"\b(green|olive|lime|emerald|mint|jade|sage)\b"), "GREEN"),
    (
        re.compile(
            r"\b(red|crimson|scarlet|maroon|burgundy|ruby|cherry|cardinal|garnet|infrared)\b"
        ),
        "RED",
    ),
    (re.compile(r"\b(brown|beige|tan|bronze|sand|copper|khaki|taupe|chestnut)\b"), "BROWN"),
    (re.compile(r"\b(orange|amber|tangerine|papaya)\b"), "ORANGE_YELLOW"),
    (re.compile(r"\b(yellow|gold|citrus|mustard|volt)\b"), "ORANGE_YELLOW"),
)

# Unambiguous concrete hue nouns with no canonical ColorFamily (purple). Only these may
# resolve a name whose family is unknown/OTHER; bare modifiers never do.
_OTHER_SHADE_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(purple|violet|plum|amethyst|grape|magenta)\b"), "#5b3a70"),
)


def _hue_noun_family(exterior_color: str) -> ColorFamily | None:
    """Return the family of the first concrete hue noun in ``exterior_color``, else ``None``."""
    lower = exterior_color.strip().lower()
    for pattern, family in _HUE_NOUN_RULES:
        if pattern.search(lower):
            return family
    return None


def resolve_exterior_swatch_hex(
    exterior_color: str | None,
    *,
    family: ColorFamily | None = None,
    upstream_hex: str | None = None,
) -> str | None:
    """Resolve an exterior paint color to a normalized ``#rrggbb`` swatch hex.

    Prefers an upstream-provided hex (exact OEM swatch from Hyundai/Kia or any adapter that
    supplies one). Otherwise resolves the color's family — a concrete hue noun in the paint
    name outranks the caller-supplied ``family``, which is itself derived from the same
    modifier-heavy names — and matches shade rules scoped strictly inside that family, so a
    color can never resolve to another family's hue. Returns ``None`` when no color is
    provided, or when the name matches no family and no unambiguous hue noun.
    """
    direct = normalize_hex_color(upstream_hex)
    if direct:
        return direct
    if not exterior_color or not exterior_color.strip():
        return None
    lower = exterior_color.strip().lower()
    effective: ColorFamily | None = (
        family if family is not None else classify_color_family(exterior_color)
    )
    hue_family = _hue_noun_family(exterior_color)
    if hue_family is not None:
        effective = hue_family
    if effective is None or effective == "OTHER":
        for pattern, hex_val in _OTHER_SHADE_RULES:
            if pattern.search(lower):
                return hex_val
        return None
    for pattern, hex_val in _EXTERIOR_SHADE_RULES[effective]:
        if pattern.search(lower):
            return hex_val
    return _FAMILY_DEFAULT_SWATCH[effective]
