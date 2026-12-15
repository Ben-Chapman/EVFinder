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

"""Shared offline cassette transport with fingerprinting, call counters, and fault injection.

Routes ``UpstreamRequest`` objects by ``(host, method, path, query, body)`` fingerprint or
make-registered handlers across ``api/tests/contract/cassettes/<make>/`` with zero network I/O.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from evfinder.upstream.types import (
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTimeoutError,
)

CASSETTES_ROOT = Path(__file__).resolve().parents[1] / "contract" / "cassettes"

# Synthetic challenge HTML used strictly for offline fault-injection tests (never recorded live).
CHALLENGE_403_HTML = (
    b"<!DOCTYPE html><html lang='en'><head><title>Attention Required! | Cloudflare</title></head>"
    b"<body><h1>Access Denied</h1><p>Please enable JavaScript and cookies to continue.</p></body></html>"
)

NON_JSON_200_HTML = b"<!DOCTYPE html><html><body>No inventory data available</body></html>"

RequestPredicate = Callable[[UpstreamRequest], bool]
RouteHandler = Callable[[UpstreamRequest], UpstreamResponse]
FaultKind = Literal["timeout", "status", "non_json", "challenge_403"]


@dataclass(frozen=True, slots=True)
class RequestFingerprint:
    """Canonical deterministic identity of an upstream HTTP request."""

    host: str
    method: str
    path: str
    query_hash: str
    body_hash: str


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def request_fingerprint(request: UpstreamRequest) -> RequestFingerprint:
    """Compute a stable fingerprint from host, method, path, sorted query params, and JSON body."""
    parts = urlsplit(request.url)
    host = (parts.hostname or "").lower()
    method = request.method.upper()
    path = parts.path or "/"

    query_pairs: list[tuple[str, str]] = list(parse_qsl(parts.query, keep_blank_values=True))
    if request.params:
        for k, v in request.params.items():
            query_pairs.append((str(k), str(v)))
    query_pairs.sort()
    query_hash = hashlib.sha256(_canonical_json_bytes(query_pairs)).hexdigest()[:16]

    if request.json_body is None:
        body_hash = "none"
    else:
        body_hash = hashlib.sha256(_canonical_json_bytes(request.json_body)).hexdigest()[:16]

    return RequestFingerprint(
        host=host,
        method=method,
        path=path,
        query_hash=query_hash,
        body_hash=body_hash,
    )


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """Audit record for one request dispatched through ``CassetteTransport``."""

    request: UpstreamRequest
    fingerprint: RequestFingerprint
    host: str
    method: str
    make: str | None = None


@dataclass(slots=True)
class _CassetteEntry:
    body: bytes
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "application/json"})
    make: str | None = None


@dataclass(slots=True)
class _DynamicRoute:
    predicate: RequestPredicate
    handler: RouteHandler
    make: str | None = None


@dataclass(slots=True)
class _FaultRule:
    kind: FaultKind
    predicate: RequestPredicate
    status_code: int = 503
    as_response: bool = False
    body: bytes | None = None
    headers: dict[str, str] | None = None
    times: int | None = None
    on_call: int | None = None
    detail: str | None = None
    matched_count: int = 0
    fired_count: int = 0


def _normalize_headers(
    headers: dict[str, str] | None, *, default_content_type: str = "application/json"
) -> dict[str, str]:
    if headers is None:
        return {"content-type": default_content_type}
    return {k.lower(): v for k, v in headers.items()}


def read_cassette(make: str, filename: str, *, root: Path = CASSETTES_ROOT) -> bytes:
    """Read raw bytes of a committed cassette under ``cassettes/<make>/<filename>``."""
    return (root / make / filename).read_bytes()


class CassetteTransport:
    """Offline ``UpstreamTransport`` replaying cassettes by fingerprint or make handler."""

    def __init__(self, *, cassettes_root: Path = CASSETTES_ROOT) -> None:
        self._root = cassettes_root
        self._exact: dict[RequestFingerprint, _CassetteEntry] = {}
        self._routes: list[_DynamicRoute] = []
        self._faults: list[_FaultRule] = []
        self._calls: list[RecordedCall] = []
        self._closed = False

    @property
    def cassettes_root(self) -> Path:
        return self._root

    @property
    def calls(self) -> tuple[RecordedCall, ...]:
        return tuple(self._calls)

    def reset_counts(self) -> None:
        self._calls.clear()

    def clear_faults(self) -> None:
        self._faults.clear()

    def call_count(
        self,
        *,
        host: str | None = None,
        make: str | None = None,
        method: str | None = None,
    ) -> int:
        return len(self.requests_for(host=host, make=make, method=method))

    def requests_for(
        self,
        *,
        host: str | None = None,
        make: str | None = None,
        method: str | None = None,
    ) -> list[UpstreamRequest]:
        host_l = host.lower() if host else None
        make_l = make.lower() if make else None
        method_u = method.upper() if method else None
        out: list[UpstreamRequest] = []
        for rec in self._calls:
            if host_l and rec.host != host_l:
                continue
            if make_l and (rec.make or "").lower() != make_l:
                continue
            if method_u and rec.method != method_u:
                continue
            out.append(rec.request)
        return out

    def register_cassette(
        self,
        request_or_fp: UpstreamRequest | RequestFingerprint,
        payload: Path | bytes | str | dict[str, Any],
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        make: str | None = None,
    ) -> RequestFingerprint:
        """Bind a cassette payload to an exact request fingerprint."""
        fp = (
            request_or_fp
            if isinstance(request_or_fp, RequestFingerprint)
            else request_fingerprint(request_or_fp)
        )
        if isinstance(payload, Path):
            raw = payload.read_bytes()
        elif isinstance(payload, bytes):
            raw = payload
        elif isinstance(payload, str):
            raw = payload.encode("utf-8")
        else:
            raw = json.dumps(payload).encode("utf-8")
        hdrs = _normalize_headers(headers)
        self._exact[fp] = _CassetteEntry(body=raw, status_code=status_code, headers=hdrs, make=make)
        return fp

    def register_handler(
        self,
        host_or_predicate: str | RequestPredicate,
        handler: RouteHandler,
        *,
        make: str | None = None,
    ) -> None:
        """Register a dynamic handler matched by hostname (exact/suffix) or custom predicate."""
        if isinstance(host_or_predicate, str):
            target = host_or_predicate.lower()

            def _match_host(req: UpstreamRequest) -> bool:
                h = (urlsplit(req.url).hostname or "").lower()
                return h == target or h.endswith(f".{target}")

            pred: RequestPredicate = _match_host
        else:
            pred = host_or_predicate
        self._routes.append(_DynamicRoute(predicate=pred, handler=handler, make=make))

    def register_make_directory(
        self,
        make: str,
        *,
        directory: Path | None = None,
    ) -> Path:
        """Load optional ``<make>/index.json`` cassette routes into this transport."""
        make_dir = directory or (self._root / make)
        manifest = make_dir / "index.json"
        if manifest.is_file():
            entries = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(entries, dict):
                entries = entries.get("routes", [])
            if isinstance(entries, list):
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    raw_method = str(item.get("method", "GET")).upper()
                    method: Literal["GET", "POST"] = "POST" if raw_method == "POST" else "GET"
                    req = UpstreamRequest(
                        method=method,
                        url=str(item["url"]),
                        params=item.get("params") or {},
                        json_body=item.get("json_body"),
                    )
                    cassette_name = str(item.get("file") or item["cassette"])
                    cassette_file = make_dir / cassette_name
                    self.register_cassette(
                        req,
                        cassette_file,
                        status_code=int(item.get("status_code", 200)),
                        headers=item.get("headers"),
                        make=make,
                    )
        return make_dir

    def inject_fault(
        self,
        kind: FaultKind,
        *,
        host: str | None = None,
        path_contains: str | None = None,
        method: str | None = None,
        fingerprint: RequestFingerprint | None = None,
        predicate: RequestPredicate | None = None,
        status_code: int = 503,
        as_response: bool = False,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        times: int | None = None,
        on_call: int | None = None,
        detail: str | None = None,
    ) -> None:
        """Inject a deterministic upstream fault (timeout, 5xx/status, non-JSON, 403 challenge HTML)."""
        host_l = host.lower() if host else None
        method_u = method.upper() if method else None

        def _matches(req: UpstreamRequest) -> bool:
            fp = request_fingerprint(req)
            if fingerprint is not None and fp != fingerprint:
                return False
            if host_l is not None and fp.host != host_l and not fp.host.endswith(f".{host_l}"):
                return False
            if path_contains is not None and path_contains not in fp.path:
                return False
            if method_u is not None and fp.method != method_u:
                return False
            return predicate(req) if predicate is not None else True

        self._faults.append(
            _FaultRule(
                kind=kind,
                predicate=_matches,
                status_code=status_code,
                as_response=as_response,
                body=body,
                headers=headers,
                times=times,
                on_call=on_call,
                detail=detail,
            )
        )

    def _apply_fault(self, fault: _FaultRule, request: UpstreamRequest) -> UpstreamResponse:
        if fault.kind == "timeout":
            raise UpstreamTimeoutError(fault.detail or f"Injected timeout for {request.url}")
        if fault.kind == "status":
            if fault.as_response:
                return UpstreamResponse(
                    status_code=fault.status_code,
                    headers=_normalize_headers(fault.headers),
                    body=fault.body if fault.body is not None else b'{"error":"injected"}',
                    url=request.url,
                )
            raise UpstreamStatusError(
                fault.status_code,
                fault.detail or f"Injected HTTP {fault.status_code} for {request.url}",
            )
        if fault.kind == "non_json":
            return UpstreamResponse(
                status_code=200,
                headers=_normalize_headers(
                    fault.headers, default_content_type="text/html; charset=utf-8"
                ),
                body=fault.body if fault.body is not None else NON_JSON_200_HTML,
                url=request.url,
            )
        # challenge_403
        return UpstreamResponse(
            status_code=403,
            headers=_normalize_headers(
                fault.headers, default_content_type="text/html; charset=utf-8"
            ),
            body=fault.body if fault.body is not None else CHALLENGE_403_HTML,
            url=request.url,
        )

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        del read_timeout
        fp = request_fingerprint(request)

        # Infer make attribution from exact route or dynamic route before evaluating faults.
        inferred_make: str | None = None
        exact = self._exact.get(fp)
        if exact is not None:
            inferred_make = exact.make
        else:
            for route in self._routes:
                if route.predicate(request):
                    inferred_make = route.make
                    break

        self._calls.append(
            RecordedCall(
                request=request,
                fingerprint=fp,
                host=fp.host,
                method=fp.method,
                make=inferred_make,
            )
        )

        # 1. Fault injection takes precedence.
        for fault in self._faults:
            if not fault.predicate(request):
                continue
            fault.matched_count += 1
            if fault.on_call is not None and fault.matched_count != fault.on_call:
                continue
            if fault.times is not None and fault.fired_count >= fault.times:
                continue
            fault.fired_count += 1
            return self._apply_fault(fault, request)

        # 2. Exact host+method+path+query+body fingerprint cassette match.
        if exact is not None:
            return UpstreamResponse(
                status_code=exact.status_code,
                headers=dict(exact.headers),
                body=exact.body,
                url=request.url,
            )

        # 3. Dynamic per-host / per-make handler match.
        for route in self._routes:
            if route.predicate(request):
                resp = route.handler(request)
                if not resp.url:
                    return UpstreamResponse(
                        status_code=resp.status_code,
                        headers=resp.headers,
                        body=resp.body,
                        elapsed_ms=resp.elapsed_ms,
                        url=request.url,
                    )
                return resp

        raise UpstreamStatusError(
            404,
            f"No offline cassette for {fp.method} {request.url} (fp={fp.query_hash}/{fp.body_hash})",
        )

    async def close(self) -> None:
        self._closed = True

    def is_ready(self) -> bool:
        return not self._closed


# Real Akamai edge block page and headers (Honda and Nissan answer this to blocked egress).
AKAMAI_DENIED_HTML = (
    b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n \n"
    b"You don't have permission to access the requested URL on this server.\n<P>\n"
    b"Reference&#32;&#35;18&#46;1a2b3c4d&#46;1700000000&#46;abcdef\n</BODY>\n</HTML>\n"
)
AKAMAI_DENIED_HEADERS = {"server": "AkamaiGHost", "content-type": "text/html"}
