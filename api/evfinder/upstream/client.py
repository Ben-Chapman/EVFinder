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

"""Unified httpx2 outbound transport enforcing UPS-002 and UPS-009."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

import httpx2

from evfinder.clock import Clock
from evfinder.core.observability import emit_event
from evfinder.upstream.token_bucket import HostBudgetRegistry, parse_retry_after
from evfinder.upstream.types import (
    UpstreamError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamResponseTooLargeError,
    UpstreamTimeoutError,
)
from evfinder.upstream.visitor import DEFAULT_BROWSER_USER_AGENT, visitor_user_agent

_RETRYABLE_STATUSES = frozenset({502, 503, 504})
_FALLBACK_TTL_SECONDS = 3600.0


class Httpx2Transport:
    """Single outbound HTTP client policy using ``httpx2.AsyncClient(http2=True)``."""

    def __init__(
        self,
        *,
        clock: Clock,
        version: str,
        connect_timeout: float = 10.0,
        read_timeout: float = 30.0,
        max_response_bytes: int = 20 * 1024 * 1024,
        budgets: HostBudgetRegistry | None = None,
        client: httpx2.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[], float] | None = None,
        browser_user_agent: str = DEFAULT_BROWSER_USER_AGENT,
    ) -> None:
        self._clock = clock
        self._browser_user_agent = browser_user_agent
        self._version = version
        self._connect_timeout = connect_timeout
        self._read_timeout = read_timeout
        self._max_response_bytes = max_response_bytes
        self._budgets = budgets or HostBudgetRegistry(
            default_rate_per_minute=120,
            clock=clock,
            sleep=sleep,
        )
        self._sleep = sleep
        self._jitter = jitter or (lambda: random.uniform(0.05, 0.25))
        self._owns_client = client is None
        self._client = client or httpx2.AsyncClient(
            http2=True,
            verify=True,
            timeout=httpx2.Timeout(
                connect=connect_timeout,
                read=read_timeout,
                write=10.0,
                pool=10.0,
            ),
            follow_redirects=False,
        )
        self._closed = False
        # host -> (fallback_ua, expires_at_ts)
        self._sticky_ua: dict[str, tuple[str, float]] = {}

    def is_ready(self) -> bool:
        return not self._closed

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._owns_client:
                await self._client.aclose()

    def _active_fallback_ua(self, host: str) -> str | None:
        entry = self._sticky_ua.get(host)
        if entry is None:
            return None
        ua, expires_at = entry
        if self._clock.now().timestamp() >= expires_at:
            self._sticky_ua.pop(host, None)
            return None
        return ua

    def _build_headers(
        self, request: UpstreamRequest, *, host: str, visitor_refused: bool = False
    ) -> tuple[dict[str, str], bool, bool]:
        """Return ``(headers, using_fallback, sent_visitor_ua)``."""
        headers = {k: v for k, v in request.headers.items() if v is not None}
        if request.forward_user_agent:
            # §9 Q42: the visitor's UA replaces any adapter UA; no visitor (or one the upstream
            # already refused for this request) means the configured browser UA.
            headers = {k: v for k, v in headers.items() if k.lower() != "user-agent"}
            visitor = None if visitor_refused else visitor_user_agent()
            headers["User-Agent"] = visitor or self._browser_user_agent
            return headers, False, visitor is not None
        has_explicit_ua = any(k.lower() == "user-agent" for k in headers)
        sticky = self._active_fallback_ua(host)
        using_fallback = False
        if not has_explicit_ua and sticky:
            headers["User-Agent"] = sticky
            using_fallback = True
        return headers, using_fallback, False

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        if self._closed:
            raise UpstreamError("Outbound HTTP transport is closed.")

        host = (urlparse(request.url).hostname or "").lower()
        bucket = self._budgets.for_host(host)
        max_retries = max(0, request.max_retries) if request.idempotent else 0
        retries_used = 0
        visitor_refused = False
        req_timeout = (
            httpx2.Timeout(
                connect=min(self._connect_timeout, read_timeout),
                read=read_timeout,
                write=min(10.0, read_timeout),
                pool=min(10.0, read_timeout),
            )
            if read_timeout is not None
            else None
        )

        while True:
            await bucket.acquire(request.priority)
            headers, using_fallback, sent_visitor_ua = self._build_headers(
                request, host=host, visitor_refused=visitor_refused
            )
            start = self._clock.now().timestamp()
            try:
                response = await self._send_once(request, headers=headers, req_timeout=req_timeout)
            except (httpx2.ConnectTimeout, httpx2.ConnectError) as exc:
                # UPS-002: bounded retry on connect errors only (never on ReadTimeout).
                if retries_used < max_retries:
                    retries_used += 1
                    await self._sleep(self._jitter())
                    continue
                if isinstance(exc, httpx2.ConnectTimeout):
                    raise UpstreamTimeoutError("Upstream connection timed out.") from exc
                raise UpstreamError(f"Upstream connect error: {type(exc).__name__}") from exc
            except httpx2.TimeoutException as exc:
                raise UpstreamTimeoutError("Upstream request timed out.") from exc
            except httpx2.TransportError as exc:
                raise UpstreamError(f"Upstream transport error: {type(exc).__name__}") from exc

            elapsed_ms = max(0.0, (self._clock.now().timestamp() - start) * 1000.0)

            if response.status_code == 429:
                delay = parse_retry_after(
                    response.headers.get("retry-after"), now=self._clock.now()
                )
                if delay is not None:
                    bucket.pause_for(delay)

            # §9 Q42: a 403 to the visitor's UA (a non-browser client, say) gets exactly one more
            # attempt with the configured browser UA, outside the retry budget, so one visitor's
            # UA cannot fail the make, or trip its shared circuit breaker, for everyone else.
            if response.status_code == 403 and sent_visitor_ua:
                visitor_refused = True
                emit_event(
                    "upstream_visitor_ua_refused",
                    version=self._version,
                    severity="INFO",
                    host=host,
                )
                continue

            # UPS-002 automatic UA fallback on 403 when configured (genuine-UA requests only).
            if (
                response.status_code == 403
                and not request.forward_user_agent
                and not using_fallback
                and request.fallback_user_agent
                and retries_used < max_retries
            ):
                self._sticky_ua[host] = (
                    request.fallback_user_agent,
                    self._clock.now().timestamp() + _FALLBACK_TTL_SECONDS,
                )
                emit_event(
                    "upstream_ua_fallback",
                    version=self._version,
                    severity="WARNING",
                    host=host,
                    fallbackUserAgent=request.fallback_user_agent,
                    ttlSeconds=int(_FALLBACK_TTL_SECONDS),
                )
                retries_used += 1
                continue

            if response.status_code in _RETRYABLE_STATUSES and retries_used < max_retries:
                retries_used += 1
                await self._sleep(self._jitter())
                continue

            return UpstreamResponse(
                status_code=response.status_code,
                headers=response.headers,
                body=response.body,
                elapsed_ms=elapsed_ms,
                url=request.url,
            )

    async def _send_once(
        self,
        request: UpstreamRequest,
        *,
        headers: dict[str, str],
        req_timeout: httpx2.Timeout | None,
    ) -> UpstreamResponse:
        kwargs: dict[str, object] = {
            "method": request.method,
            "url": request.url,
            "headers": headers,
        }
        if request.params:
            kwargs["params"] = request.params
        if request.json_body is not None:
            kwargs["json"] = request.json_body
        if req_timeout is not None:
            kwargs["timeout"] = req_timeout

        async with self._client.stream(**kwargs) as resp:  # type: ignore[arg-type]
            cl = resp.headers.get("content-length")
            if cl is not None:
                try:
                    if int(cl) > self._max_response_bytes:
                        raise UpstreamResponseTooLargeError(
                            "Upstream response Content-Length exceeds byte cap."
                        )
                except ValueError:
                    pass

            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes():
                total += len(chunk)
                if total > self._max_response_bytes:
                    raise UpstreamResponseTooLargeError(
                        "Upstream response body exceeds configured byte cap."
                    )
                chunks.append(chunk)

            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return UpstreamResponse(
                status_code=resp.status_code,
                headers=resp_headers,
                body=b"".join(chunks),
                url=str(resp.url),
            )
