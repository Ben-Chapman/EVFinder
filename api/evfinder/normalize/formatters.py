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

"""Shared value formatters (RES-003, MFR-HYU, DET-003)."""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from urllib.parse import urlparse

_ACRONYMS: dict[str, str] = {
    "awd": "AWD",
    "rwd": "RWD",
    "fwd": "FWD",
    "4wd": "4WD",
    "2wd": "2WD",
    "ev": "EV",
    "bev": "BEV",
    "suv": "SUV",
    "amg": "AMG",
    "bmw": "BMW",
    "gmc": "GMC",
    "manufaktur": "MANUFAKTUR",
    "mb": "MB",
    "mini": "MINI",
    "all4": "ALL4",
    "jcw": "JCW",
    "vw": "VW",
    "se": "SE",
    "sel": "SEL",
    "gt": "GT",
    "xrt": "XRT",
    "n": "N",
    "n/a": "N/A",
    "evfinder": "EVFinder",
    "e-tron": "e-tron",
    "ioniq": "IONIQ",
    "epa": "EPA",
    "mpge": "MPGe",
    "mpg": "MPG",
    "msrp": "MSRP",
    "led": "LED",
    "usb": "USB",
    "ac": "AC",
    "dc": "DC",
    "us": "US",
    "usa": "USA",
    "ii": "II",
    "iii": "III",
    "iv": "IV",
    "ll": "LL",
    "llc": "LLC",
}

_WORD_SPLIT_RE = re.compile(r"([/\s]+)")
_HYPHEN_SPLIT_RE = re.compile(r"(-)")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DIGITS_RE = re.compile(r"\D+")


def _format_token(token: str) -> str:
    if not token:
        return token
    low = token.lower()
    # An acronym keeps its form when punctuation trails it ("GMC, Inc." -> "GMC, Inc.").
    word = re.match(r"[a-z0-9/-]+", low)
    if word and word.group() in _ACRONYMS:
        return _ACRONYMS[word.group()] + token[word.end() :]
    if "-" in token:
        return "".join(
            part if part == "-" else _format_token(part) for part in _HYPHEN_SPLIT_RE.split(token)
        )
    # Preserve intentional mixed-case brand/proper nouns (e.g., McDonald, iX).
    if not token.isupper() and not token.islower():
        return token
    return token[0].upper() + token[1:].lower()


def title_case(value: str | None) -> str | None:
    """Normalize ALL-CAPS or lowercase strings to clean title case while preserving acronyms."""
    if value is None:
        return None
    cleaned = " ".join(value.strip().split())
    if not cleaned:
        return None
    parts = _WORD_SPLIT_RE.split(cleaned)
    return "".join(
        part if _WORD_SPLIT_RE.fullmatch(part) else _format_token(part) for part in parts
    )


def format_currency(value: float | None) -> str | None:
    """Format a USD amount as ``$57,245`` (RES-003). Returns None for invalid/missing values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except TypeError, ValueError:
        return None
    if math.isnan(num):
        return None
    rounded = round(num)
    if rounded < 0:
        return f"-${abs(rounded):,}"
    return f"${rounded:,}"


def format_phone_e164(raw: str | None) -> str | None:
    """Normalize a 10- or 11-digit US phone string to ``+1XXXXXXXXXX``."""
    if not raw:
        return None
    digits = _DIGITS_RE.sub("", raw)
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return None


def format_phone_display(raw: str | None) -> str | None:
    """Format a US phone number as ``(310) 555-0100`` for Window Sticker display."""
    e164 = format_phone_e164(raw)
    if not e164:
        return None
    d = e164[2:]
    return f"({d[:3]}) {d[3:6]}-{d[6:]}"


_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def format_date(value: date | None) -> str | None:
    """Format a calendar date as ``MMM DD YYYY`` without timezone conversion (RES-003)."""
    if value is None:
        return None
    return f"{_MONTHS[value.month - 1]} {value.day:02d} {value.year:04d}"


def parse_iso_date(raw: str | None) -> date | None:
    """Extract a timezone-naive calendar date from upstream date/timestamp strings (RES-001)."""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    # Handle YYYY-MM-DD, YYYY-MM-DD HH:MM:SS, YYYY-MM-DDTHH:MM:SS... without timezone shift.
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            pass
    for fmt in ("%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def normalize_https_url(raw: str | None) -> str | None:
    """Normalize protocol-relative or bare host URLs to strict ``https://`` URLs (RES-001)."""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.startswith("//"):
        s = f"https:{s}"
    elif s.startswith("www."):
        s = f"https://{s}"
    parsed = urlparse(s)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return s


def normalize_hex_color(raw: str | None) -> str | None:
    """Validate and lowercase a ``#rrggbb`` swatch color."""
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not _HEX_RE.fullmatch(s):
        return None
    return s.lower()
