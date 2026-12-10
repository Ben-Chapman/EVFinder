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

"""HTTP caching headers and conditional-request handling (API-006)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from email.utils import format_datetime, parsedate_to_datetime

from fastapi import Request, Response


def compute_etag(fetched_at: datetime, body: bytes) -> str:
    """Derive a strong ETag from the upstream fetch time and exact serialized body."""
    h = hashlib.sha256()
    h.update(fetched_at.astimezone(UTC).isoformat().encode("ascii"))
    h.update(b"\n")
    h.update(body)
    return f'"{h.hexdigest()[:24]}"'


def _strip_weak(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith(("W/", "w/")):
        cleaned = cleaned[2:].strip()
    return cleaned


def matches_if_none_match(header: str | None, current_etag: str) -> bool:
    """RFC 9110 weak comparison for ``If-None-Match``."""
    if not header:
        return False
    target = _strip_weak(current_etag)
    for part in header.split(","):
        candidate = part.strip()
        if not candidate:
            continue
        if candidate == "*":
            return True
        if _strip_weak(candidate) == target:
            return True
    return False


def matches_if_modified_since(header: str | None, fetched_at: datetime) -> bool:
    """RFC 9110 ``If-Modified-Since`` check truncated to whole seconds."""
    if not header:
        return False
    try:
        ims = parsedate_to_datetime(header)
    except TypeError, ValueError:
        return False
    if ims.tzinfo is None:
        ims = ims.replace(tzinfo=UTC)
    modified = fetched_at.astimezone(UTC).replace(microsecond=0)
    return modified <= ims.astimezone(UTC).replace(microsecond=0)


def format_http_date(dt: datetime) -> str:
    return format_datetime(dt.astimezone(UTC), usegmt=True)


def build_cache_headers(
    *,
    fetched_at: datetime,
    expires_at: datetime,
    etag: str,
    now: datetime,
) -> dict[str, str]:
    remaining = max(0, int((expires_at.astimezone(UTC) - now.astimezone(UTC)).total_seconds()))
    return {
        "Cache-Control": f"public, max-age={remaining}",
        "Expires": format_http_date(expires_at),
        "ETag": etag,
        "Last-Modified": format_http_date(fetched_at),
    }


def cached_json_response(
    *,
    request: Request,
    body: bytes,
    fetched_at: datetime,
    expires_at: datetime,
    now: datetime,
) -> Response:
    """Return 304 when conditional headers match a fresh entry, else 200 with cache headers."""
    etag = compute_etag(fetched_at, body)
    headers = build_cache_headers(
        fetched_at=fetched_at,
        expires_at=expires_at,
        etag=etag,
        now=now,
    )
    inm = request.headers.get("if-none-match")
    if inm is not None:
        if matches_if_none_match(inm, etag):
            return Response(status_code=304, headers=headers)
    else:
        ims = request.headers.get("if-modified-since")
        if matches_if_modified_since(ims, fetched_at):
            return Response(status_code=304, headers=headers)
    return Response(
        status_code=200,
        content=body,
        media_type="application/json",
        headers=headers,
    )
