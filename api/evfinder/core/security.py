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

"""ASGI request guard middleware (NFR-003, API-007, API-008)."""

from __future__ import annotations

import hmac
import uuid
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from evfinder.core.errors import make_error_response
from evfinder.core.ratelimit import RateLimiter
from evfinder.settings import Settings

_HEALTH_EXEMPT_PATHS = frozenset({"/api/liveness", "/api/readiness"})
_ALLOWED_FETCH_SITES = frozenset({"same-origin", "none"})


def _get_header(scope: Scope, name: bytes) -> str | None:
    target = name.lower()
    for k, v in scope.get("headers", ()):
        if k.lower() == target:
            return v.decode("latin-1")
    return None


class RequestGuardMiddleware:
    """Enforces NFR-003 and API-008 checks prior to routing."""

    def __init__(self, app: ASGIApp, *, settings: Settings, rate_limiter: RateLimiter) -> None:
        self._app = app
        self._settings = settings
        self._rate_limiter = rate_limiter
        self._auth_header_bytes: bytes | None = (
            settings.edge_auth_header.strip().lower().encode("ascii")
            if settings.edge_auth_enabled and settings.edge_auth_header
            else None
        )
        self._auth_secret_bytes: bytes | None = (
            settings.edge_auth_secret.get_secret_value().encode("utf-8")
            if settings.edge_auth_enabled and settings.edge_auth_secret
            else None
        )
        # API-007: non-production configured origins are permitted cross-origin browser calls.
        self._allowed_cors_origins: frozenset[str] = (
            frozenset(o.rstrip("/") for o in settings.cors_origins)
            if settings.env != "production"
            else frozenset()
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        request_id = uuid.uuid4().hex[:16]
        state: dict[str, Any] = scope.setdefault("state", {})
        state["request_id"] = request_id
        state["edge_authenticated"] = False

        # API-008
        if path in _HEALTH_EXEMPT_PATHS:
            await self._forward_with_request_id(scope, receive, send, request_id)
            return

        # NFR-003
        if self._auth_header_bytes is not None and self._auth_secret_bytes is not None:
            provided = _get_header(scope, self._auth_header_bytes)
            if provided is None or not hmac.compare_digest(
                provided.encode("utf-8"), self._auth_secret_bytes
            ):
                await self._send_empty_403(send)
                return
            state["edge_authenticated"] = True

        # NFR-003: Sec-Fetch-Site on /api/* only (except explicitly configured non-prod CORS origins).
        if path.startswith("/api/"):
            fetch_site = _get_header(scope, b"sec-fetch-site")
            if fetch_site is not None and fetch_site.strip().lower() not in _ALLOWED_FETCH_SITES:
                origin = (_get_header(scope, b"origin") or "").strip().rstrip("/")
                if not (origin and origin in self._allowed_cors_origins):
                    response = make_error_response(
                        request_id=request_id,
                        status_code=403,
                        code="FORBIDDEN",
                        message="Cross-site API requests are not permitted.",
                    )
                    await response(scope, receive, send)
                    return

        # NFR-003: per-IP rate limit on /api/v1/*.
        if path.startswith("/api/v1/"):
            client_key = self._client_key(scope, authenticated=bool(state["edge_authenticated"]))
            allowed, retry_after = self._rate_limiter.allow(client_key)
            if not allowed:
                response = make_error_response(
                    request_id=request_id,
                    status_code=429,
                    code="RATE_LIMITED",
                    message="Too many requests. Please try again shortly.",
                    headers={"Retry-After": str(retry_after)},
                )
                await response(scope, receive, send)
                return

        await self._forward_with_request_id(scope, receive, send, request_id)

    def _client_key(self, scope: Scope, *, authenticated: bool) -> str:
        # NFR-003: trust CF-Connecting-IP only on authenticated requests.
        if authenticated:
            cf_ip = _get_header(scope, b"cf-connecting-ip")
            if cf_ip and cf_ip.strip():
                return f"cf:{cf_ip.strip()}"
        client = scope.get("client")
        host = client[0] if client else "unknown"
        return f"peer:{host}"

    async def _send_empty_403(self, send: Send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [(b"cache-control", b"no-store"), (b"content-length", b"0")],
            }
        )
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _forward_with_request_id(
        self, scope: Scope, receive: Receive, send: Send, request_id: str
    ) -> None:
        rid_bytes = request_id.encode("ascii")

        async def _send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))
                if not any(k.lower() == b"x-request-id" for k, _ in headers):
                    headers.append((b"x-request-id", rid_bytes))
                message = {**message, "headers": headers}
            await send(message)

        await self._app(scope, receive, _send)
