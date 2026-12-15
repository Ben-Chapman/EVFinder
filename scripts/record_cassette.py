#!/usr/bin/env python3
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

"""Polite offline-friendly cassette recorder for Wave 1 manufacturer adapters (UPS-002, TST-003).

Run via `uv run --project api python scripts/record_cassette.py ...`:
- Enforces >= 2.0 s spacing between upstream requests.
- Sends the genuine `python-httpx2/<ver>` User-Agent unless an adapter declares a typed
  `HeaderException` in `TermsPolicy.extra_headers`.
- Honours HTTP 429 + `Retry-After` and stops politely on 403/429.
- Refuses to save anti-bot/CAPTCHA challenge HTML pages (Cloudflare, Akamai, Turnstile, etc.).
- Recursively scrubs dealer phone numbers, emails, personal names, tokens, API keys, cookies,
  and tracking IDs while preserving business name, code, street/city/state/ZIP, coordinates,
  VINs, and prices.
- Writes deterministic sorted JSON suitable for `api/tests/contract/cassettes/<make>/`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_DIR = _REPO_ROOT / "api"
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from evfinder.adapters.base import Adapter, AdapterQuery, CursorPaginated
from evfinder.adapters.registry import build_default_registry
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog, CatalogMake
from evfinder.clock import SystemClock
from evfinder.normalize.geo import GeoResolver
from evfinder.settings import Settings, SettingsError
from evfinder.upstream.client import Httpx2Transport
from evfinder.upstream.token_bucket import HostBudgetRegistry, parse_retry_after
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamTransport,
)

MIN_SPACING_SECONDS = 2.0
CASSETTES_DIR = _REPO_ROOT / "api" / "tests" / "contract" / "cassettes"
DEFAULT_STATE_FILE = Path(tempfile.gettempdir()) / "evfinder_record_cassette_state.json"

SleepFn = Callable[[float], Awaitable[None]]
TimeFn = Callable[[], float]

# Keys whose values are redacted/dropped during cassette scrubbing (case-insensitive substring match).
_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "phone",
    "telephone",
    "fax",
    "email",
    "e_mail",
    "contactname",
    "contact_name",
    "salesperson",
    "managername",
    "manager_name",
    "generalmanager",
    "principal",
    "firstname",
    "first_name",
    "lastname",
    "last_name",
    "token",
    "apikey",
    "api_key",
    "secret",
    "cookie",
    "authorization",
    "sessionid",
    "session_id",
    "tracking",
    "fbclid",
    "gclid",
    "signature",
)
_EXACT_SENSITIVE_KEYS: frozenset[str] = frozenset({"tel", "auth", "jwt", "csrf", "xsrf"})
# Opaque pagination cursors (GM AEC `pagination.nextPageToken`, Mercedes-Benz
# `pagedVehicles.paging.nextPageToken`) are not credentials and are needed to replay multi-page
# sequences; exact-key allowlist so the broad "token" substring still scrubs secrets.
_NON_SENSITIVE_EXACT_KEYS: frozenset[str] = frozenset({"nextpagetoken"})
_TRACKING_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "token",
        "apikey",
        "api_key",
        "sessionid",
        "session_id",
        "trackingid",
        "tracking_id",
    }
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_US_PHONE_RE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
_HTML_TAG_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<head\b|<body\b)", re.IGNORECASE)

_CHALLENGE_MARKERS: tuple[tuple[str, str], ...] = (
    ("attention required", "Cloudflare Attention Required challenge"),
    ("cf-browser-verification", "Cloudflare browser verification challenge"),
    ("just a moment...", "Cloudflare interstitial challenge"),
    ("__cf_chl_", "Cloudflare challenge token"),
    ("challenges.cloudflare.com", "Cloudflare Turnstile challenge"),
    ("cf-turnstile", "Cloudflare Turnstile widget"),
    ("g-recaptcha", "reCAPTCHA challenge"),
    ("h-captcha", "hCaptcha challenge"),
    ("access denied", "WAF Access Denied HTML page"),
    ("ak_bmsc", "Akamai Bot Manager challenge"),
    ("akamai", "Akamai anti-bot challenge HTML"),
    ("verify you are human", "Anti-bot human verification page"),
)


class ChallengeResponseError(RuntimeError):
    """Raised when an upstream responds with an anti-bot or CAPTCHA challenge page."""


class RateLimitBlockedError(RuntimeError):
    """Raised when an upstream returns HTTP 429 or 403 so the recorder stops politely."""


def is_challenge_html(status_code: int, headers: dict[str, str], body: bytes) -> str | None:
    """Return a non-empty reason if the response looks like an anti-bot/CAPTCHA HTML challenge."""
    content_type = ""
    for k, v in headers.items():
        if k.lower() == "content-type":
            content_type = v.lower()
            break

    text = body[:16_384].decode("utf-8", errors="ignore")
    lower = text.lower()
    looks_html = "text/html" in content_type or bool(_HTML_TAG_RE.search(text))

    if looks_html:
        for marker, reason in _CHALLENGE_MARKERS:
            if marker in lower:
                return reason
        if status_code in (403, 429, 503):
            return f"HTTP {status_code} HTML error/challenge page"
    return None


def _is_sensitive_key(key: str) -> bool:
    norm = key.strip().lower()
    if norm in _NON_SENSITIVE_EXACT_KEYS:
        return False
    if norm in _EXACT_SENSITIVE_KEYS:
        return True
    if norm.startswith("utm_"):
        return True
    return any(tok in norm for tok in _SENSITIVE_KEY_TOKENS)


def _scrub_url(raw: str) -> str:
    parsed = urlsplit(raw)
    if not parsed.query:
        return raw
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_QUERY_KEYS
    ]
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(kept, doseq=True),
            parsed.fragment,
        )
    )


def _scrub_string(value: str) -> str:
    if value.startswith(("https://", "http://")):
        return _scrub_url(value)
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", value)
    cleaned = _US_PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    return cleaned


def scrub_payload(data: Any) -> Any:
    """Recursively scrub PII, credentials, and tracking params while preserving vehicle/dealer facts."""
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                continue
            out[key_str] = scrub_payload(v)
        return out
    if isinstance(data, list):
        return [scrub_payload(item) for item in data]
    if isinstance(data, str):
        return _scrub_string(data)
    return data


def format_deterministic_json(payload: Any) -> str:
    """Serialize scrubbed JSON deterministically with sorted keys and trailing newline."""
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def validate_and_scrub_response(response: UpstreamResponse) -> Any:
    """Reject challenge/403/429/non-JSON responses and return the scrubbed JSON object."""
    challenge = is_challenge_html(response.status_code, response.headers, response.body)
    if challenge is not None:
        raise ChallengeResponseError(
            f"Refusing to save challenge HTML ({challenge}, HTTP {response.status_code})."
        )
    if response.status_code == 429:
        retry_after = response.headers.get("retry-after")
        delay = parse_retry_after(retry_after, now=datetime.now(UTC))
        msg = (
            f"Upstream returned HTTP 429 (Retry-After={delay:.0f}s); stopping politely."
            if delay is not None
            else "Upstream returned HTTP 429; stopping politely."
        )
        raise RateLimitBlockedError(msg)
    if response.status_code == 403:
        raise RateLimitBlockedError(
            "Upstream returned HTTP 403; stopping politely without bypassing."
        )
    if not (200 <= response.status_code < 300):
        raise RuntimeError(f"Upstream returned HTTP {response.status_code}; refusing to save.")

    try:
        parsed = json.loads(response.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Upstream response is not valid UTF-8 JSON; refusing to save.") from exc
    return scrub_payload(parsed)


def _load_host_timestamps(state_file: Path | None) -> dict[str, float]:
    if state_file is None or not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in data.items():
        if isinstance(k, str) and isinstance(v, (int, float)):
            out[k.lower()] = float(v)
    return out


def _save_host_timestamps(state_file: Path | None, timestamps: dict[str, float]) -> None:
    if state_file is None:
        return
    try:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(timestamps, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def _default_recorder_settings() -> Settings:
    """Use environment Settings when configured, falling back to local mode for offline dev runs."""
    try:
        return Settings()
    except SettingsError:
        return Settings(env="local", edge_auth_enabled=False)


async def _wait_for_host_spacing(
    *,
    host: str,
    idx: int,
    spacing_seconds: float,
    last_by_host: dict[str, float],
    sleep_fn: SleepFn,
    now_fn: TimeFn,
    state_file: Path | None,
) -> None:
    now = now_fn()
    wait_needed = 0.0
    if host and host in last_by_host:
        elapsed = now - last_by_host[host]
        if elapsed < spacing_seconds:
            wait_needed = spacing_seconds - elapsed
    elif idx > 0:
        wait_needed = spacing_seconds
    if wait_needed > 0:
        await sleep_fn(wait_needed)
    if host:
        last_by_host[host] = now_fn()
        _save_host_timestamps(state_file, last_by_host)


async def record_requests(
    *,
    transport: UpstreamTransport,
    requests: list[UpstreamRequest],
    out_paths: list[Path],
    spacing_seconds: float = MIN_SPACING_SECONDS,
    read_timeout: float = 30.0,
    sleep_fn: SleepFn = asyncio.sleep,
    state_file: Path | None = None,
    now_fn: TimeFn = time.time,
) -> list[Path]:
    """Execute ``requests`` politely (>= 2 s per-host spacing), scrub responses, and write cassettes."""
    if spacing_seconds < MIN_SPACING_SECONDS:
        raise ValueError(f"spacing_seconds must be >= {MIN_SPACING_SECONDS}s (polite rate limit).")
    if len(requests) != len(out_paths):
        raise ValueError("requests and out_paths must have identical lengths.")

    last_by_host = _load_host_timestamps(state_file)
    written: list[Path] = []
    for idx, (req, dest) in enumerate(zip(requests, out_paths, strict=True)):
        host = (urlsplit(req.url).hostname or "").lower()
        await _wait_for_host_spacing(
            host=host,
            idx=idx,
            spacing_seconds=spacing_seconds,
            last_by_host=last_by_host,
            sleep_fn=sleep_fn,
            now_fn=now_fn,
            state_file=state_file,
        )
        resp = await transport.send(replace(req, max_retries=0), read_timeout=read_timeout)
        scrubbed = validate_and_scrub_response(resp)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(format_deterministic_json(scrubbed), encoding="utf-8")
        written.append(dest)
    return written


async def record_cursor_pages(
    *,
    transport: UpstreamTransport,
    adapter: CursorPaginated,
    query: AdapterQuery,
    first_request: UpstreamRequest,
    out_path: Path,
    max_pages: int,
    spacing_seconds: float = MIN_SPACING_SECONDS,
    read_timeout: float = 30.0,
    sleep_fn: SleepFn = asyncio.sleep,
    state_file: Path | None = None,
    now_fn: TimeFn = time.time,
) -> list[Path]:
    """Politely record up to ``max_pages`` sequential cursor pages via ``next_page_request``."""
    if spacing_seconds < MIN_SPACING_SECONDS:
        raise ValueError(f"spacing_seconds must be >= {MIN_SPACING_SECONDS}s (polite rate limit).")
    if max_pages < 1:
        raise ValueError("max_pages must be >= 1.")

    last_by_host = _load_host_timestamps(state_file)
    written: list[Path] = []
    req: UpstreamRequest | None = first_request
    for page_num in range(1, max_pages + 1):
        if req is None:
            break
        host = (urlsplit(req.url).hostname or "").lower()
        await _wait_for_host_spacing(
            host=host,
            idx=page_num - 1,
            spacing_seconds=spacing_seconds,
            last_by_host=last_by_host,
            sleep_fn=sleep_fn,
            now_fn=now_fn,
            state_file=state_file,
        )
        resp = await transport.send(replace(req, max_retries=0), read_timeout=read_timeout)
        scrubbed = validate_and_scrub_response(resp)
        dest = (
            out_path
            if max_pages == 1
            else out_path.with_name(f"{out_path.stem}_p{page_num}{out_path.suffix}")
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(format_deterministic_json(scrubbed), encoding="utf-8")
        written.append(dest)
        if page_num < max_pages:
            req = adapter.next_page_request(resp, query, page_index=page_num + 1)
    return written


async def record_follow_up_requests(
    *,
    transport: UpstreamTransport,
    adapter: Adapter,
    make_obj: CatalogMake,
    args: argparse.Namespace,
    cat: Catalog,
    geo_dir: Path | None,
    first_path: Path,
) -> list[Path]:
    """Record the dependent second request of a two-step adapter (Subaru dealer lookup then inventory).

    The follow-up is derived from the already scrubbed first cassette, never from the raw response,
    so the recorded pair is exactly what offline replay will see.
    """
    model_obj = make_obj.model(args.model)
    if model_obj is None:
        raise RuntimeError(f"Unknown catalog model {args.model!r} for make {args.make!r}.")
    query = AdapterQuery(
        model=model_obj,
        years=cat.years_in_window(model_obj),
        zip=args.zip_code,
        radius_mi=args.radius,
        geo=(
            GeoResolver.from_dir(geo_dir or (_REPO_ROOT / "data" / "geo")).lookup_zip(args.zip_code)
            if adapter.capabilities.needs_geo
            else None
        ),
    )
    first = UpstreamResponse(status_code=200, headers={}, body=await asyncio.to_thread(first_path.read_bytes))
    follow_ups = adapter.next_requests(first, query, max_pages=1)
    if not follow_ups:
        return []
    out_paths = [
        first_path.with_name(f"{first_path.stem}_req{i + 2}{first_path.suffix}")
        for i in range(len(follow_ups))
    ]
    return await record_requests(
        transport=transport,
        requests=follow_ups,
        out_paths=out_paths,
        spacing_seconds=args.spacing,
        read_timeout=args.timeout,
        state_file=args.state_file,
    )


def build_adapter_record_requests(
    *,
    adapter: Adapter,
    make_slug: str,
    model_slug: str,
    zip_code: str,
    radius_mi: int,
    detail_vin: str | None = None,
    detail_ref: dict[str, Any] | None = None,
    catalog_dir: Path | None = None,
    geo_dir: Path | None = None,
) -> list[UpstreamRequest]:
    """Build inventory or VIN-detail requests via the adapter's own request builders."""
    cat = load_catalog(catalog_dir or (_REPO_ROOT / "catalog"))
    make = cat.make(make_slug)
    if make is None:
        raise ValueError(f"Unknown catalog make {make_slug!r}.")
    model = make.model(model_slug)
    if model is None:
        raise ValueError(f"Unknown catalog model {model_slug!r} for make {make_slug!r}.")

    if detail_vin:
        req = adapter.build_detail_request(detail_vin.upper(), detail_ref, model=model)
        if req is None:
            raise ValueError(
                f"Adapter {adapter.id!r} cannot build a detail request for {detail_vin!r}."
            )
        return [req]

    geo_resolver = GeoResolver.from_dir(geo_dir or (_REPO_ROOT / "data" / "geo"))
    query = AdapterQuery(
        model=model,
        years=cat.years_in_window(model),
        zip=zip_code,
        radius_mi=radius_mi,
        geo=geo_resolver.lookup_zip(zip_code) if adapter.capabilities.needs_geo else None,
    )
    return adapter.build_requests(query)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Politely record and scrub manufacturer cassettes (>= 2 s spacing, genuine UA)."
    )
    parser.add_argument(
        "--make", required=True, help="Catalog make slug (e.g. hyundai, kia, ford, mercedes-benz)."
    )
    parser.add_argument("--model", help="Catalog model slug (required in adapter mode).")
    parser.add_argument("--zip", dest="zip_code", default="90210", help="5-digit US search ZIP.")
    parser.add_argument("--radius", type=int, default=25, help="Search radius in miles.")
    parser.add_argument("--detail-vin", help="Record VIN detail instead of inventory search.")
    parser.add_argument("--detail-ref-json", help="Optional JSON dict for adapter detail_ref.")
    parser.add_argument("--url", help="Raw URL mode (for pre-adapter research recording).")
    parser.add_argument(
        "--method",
        default="GET",
        choices=("GET", "POST"),
        help="HTTP method in raw mode.",
    )
    parser.add_argument("--body-file", type=Path, help="Optional JSON body file in raw mode.")
    parser.add_argument(
        "--out",
        required=True,
        type=Path,
        help="Output cassette path (e.g. api/tests/contract/cassettes/hyundai/ioniq5_90210_p1.json).",
    )
    parser.add_argument(
        "--spacing",
        type=float,
        default=MIN_SPACING_SECONDS,
        help="Delay in seconds between upstream requests (minimum 2.0).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=1,
        help="Pages to record in adapter mode for cursor-paginated adapters (default 1).",
    )
    parser.add_argument(
        "--follow-up",
        action="store_true",
        help="Also record the dependent second request of a TwoStepSearch adapter (e.g. Subaru).",
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="Read timeout in seconds.")
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help="Per-host timestamp file enforcing >= 2 s spacing across repeated CLI invocations.",
    )
    return parser.parse_args(argv)


async def _async_main(args: argparse.Namespace) -> int:
    if args.spacing < MIN_SPACING_SECONDS:
        print(f"ERROR: --spacing must be >= {MIN_SPACING_SECONDS}s.", file=sys.stderr)
        return 2

    cfg = _default_recorder_settings()
    registry = build_default_registry(cfg)
    clock = SystemClock()
    transport = Httpx2Transport(
        clock=clock,
        version=cfg.version,
        connect_timeout=10.0,
        read_timeout=args.timeout,
        budgets=HostBudgetRegistry(default_rate_per_minute=20, clock=clock),
        browser_user_agent=cfg.browser_user_agent,
    )

    follow_up_ctx: tuple[Adapter, CatalogMake, Catalog] | None = None
    try:
        if args.url:
            headers: dict[str, str] = {"Accept": "application/json"}
            adapter = registry.get(args.make)
            if adapter is not None:
                headers.update(adapter.policy.extra_header_map())
            body_obj = (
                json.loads(args.body_file.read_text(encoding="utf-8"))
                if args.body_file is not None
                else None
            )
            if body_obj is not None:
                headers.setdefault("Content-Type", "application/json")
            requests = [
                UpstreamRequest(
                    method=args.method,
                    url=args.url,
                    headers=headers,
                    json_body=body_obj,
                    max_retries=0,
                    forward_user_agent=adapter is not None and adapter.policy.forward_user_agent,
                )
            ]
        else:
            if not args.model:
                print(
                    "ERROR: --model is required unless --url is provided.",
                    file=sys.stderr,
                )
                return 2
            cat = load_catalog(cfg.catalog_dir)
            make_obj = cat.make(args.make)
            if make_obj is None:
                print(f"ERROR: unknown make {args.make!r}.", file=sys.stderr)
                return 2
            adapter = registry.get(make_obj.adapter)
            if adapter is None:
                print(
                    f"ERROR: no registered adapter for make {args.make!r} ({make_obj.adapter!r}).",
                    file=sys.stderr,
                )
                return 2
            ref_dict = json.loads(args.detail_ref_json) if args.detail_ref_json else None
            requests = build_adapter_record_requests(
                adapter=adapter,
                make_slug=args.make,
                model_slug=args.model,
                zip_code=args.zip_code,
                radius_mi=args.radius,
                detail_vin=args.detail_vin,
                detail_ref=ref_dict,
                catalog_dir=cfg.catalog_dir,
                geo_dir=cfg.geo_dir,
            )
            if args.follow_up:
                if args.detail_vin or len(requests) != 1:
                    print(
                        "ERROR: --follow-up needs a single-request adapter search (no --detail-vin).",
                        file=sys.stderr,
                    )
                    return 2
                follow_up_ctx = (adapter, make_obj, cat)
            if (
                args.max_pages > 1
                and not args.detail_vin
                and len(requests) == 1
                and isinstance(adapter, CursorPaginated)
            ):
                model_obj = make_obj.model(args.model)
                if model_obj is None:
                    raise RuntimeError(
                        f"Unknown catalog model {args.model!r} for make {args.make!r}."
                    )
                geo_resolver = GeoResolver.from_dir(cfg.geo_dir)
                query = AdapterQuery(
                    model=model_obj,
                    years=cat.years_in_window(model_obj),
                    zip=args.zip_code,
                    radius_mi=args.radius,
                    geo=(
                        geo_resolver.lookup_zip(args.zip_code)
                        if adapter.capabilities.needs_geo
                        else None
                    ),
                )
                written = await record_cursor_pages(
                    transport=transport,
                    adapter=adapter,
                    query=query,
                    first_request=requests[0],
                    out_path=args.out,
                    max_pages=args.max_pages,
                    spacing_seconds=args.spacing,
                    read_timeout=args.timeout,
                    state_file=args.state_file,
                )
                for path in written:
                    print(f"Recorded scrubbed cassette: {path}")
                return 0

        out_paths = [
            args.out
            if len(requests) == 1
            else args.out.with_name(f"{args.out.stem}_req{i + 1}{args.out.suffix}")
            for i in range(len(requests))
        ]
        written = await record_requests(
            transport=transport,
            requests=requests,
            out_paths=out_paths,
            spacing_seconds=args.spacing,
            read_timeout=args.timeout,
            state_file=args.state_file,
        )
        for path in written:
            print(f"Recorded scrubbed cassette: {path}")
        if follow_up_ctx is not None:
            fu_adapter, fu_make, fu_cat = follow_up_ctx
            written_more = await record_follow_up_requests(
                transport=transport,
                adapter=fu_adapter,
                make_obj=fu_make,
                args=args,
                cat=fu_cat,
                geo_dir=cfg.geo_dir,
                first_path=written[0],
            )
            for path in written_more:
                print(f"Recorded scrubbed cassette: {path}")
        return 0
    except (
        ChallengeResponseError,
        RateLimitBlockedError,
        UpstreamError,
        RuntimeError,
        ValueError,
    ) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        await transport.close()


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_async_main(_parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
