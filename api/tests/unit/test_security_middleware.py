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

"""Unit tests for RequestGuardMiddleware ([NFR-003], [API-008])."""

from __future__ import annotations

import httpx2
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from evfinder.clock import FixedClock
from evfinder.core.ratelimit import RateLimiter
from evfinder.core.security import RequestGuardMiddleware
from tests.conftest import make_test_settings

HEADER = "X-Test-Gate"
TOKEN = "guard-token"


async def test_sec_fetch_site_blocks_api_but_allows_page_navigations(
    fixed_clock: FixedClock,
) -> None:
    async def ok(_req: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    inner = Starlette(
        routes=[
            Route("/", ok),
            Route("/inventory/hyundai/ioniq-5", ok),
            Route("/api/v1/catalog", ok),
            Route("/api/liveness", ok),
        ]
    )
    cfg = make_test_settings(
        env="production",
        edge_auth_enabled=True,
        edge_auth_header=HEADER,
        edge_auth_secret=TOKEN,
    )
    limiter = RateLimiter(rate_per_minute=60, burst=10, clock=fixed_clock)
    wrapped = RequestGuardMiddleware(inner, settings=cfg, rate_limiter=limiter)

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=wrapped), base_url="http://testserver"
    ) as client:
        auth = {HEADER: TOKEN}
        # Page navigations with Sec-Fetch-Site: cross-site succeed (shared links open).
        r_page = await client.get(
            "/inventory/hyundai/ioniq-5",
            headers={**auth, "Sec-Fetch-Site": "cross-site"},
        )
        assert r_page.status_code == 200

        # API routes reject Sec-Fetch-Site: cross-site and same-site.
        r_api_cross = await client.get(
            "/api/v1/catalog",
            headers={**auth, "Sec-Fetch-Site": "cross-site"},
        )
        assert r_api_cross.status_code == 403
        r_api_same_site = await client.get(
            "/api/v1/catalog",
            headers={**auth, "Sec-Fetch-Site": "same-site"},
        )
        assert r_api_same_site.status_code == 403

        # Page navigation without auth header still gets 403 empty body.
        r_no_auth = await client.get("/")
        assert r_no_auth.status_code == 403
        assert r_no_auth.content == b""

        # Unauthenticated spoofed CF-Connecting-IP in local/test mode (auth disabled) is NOT trusted.
        cfg_local = make_test_settings(env="test", edge_auth_enabled=False, rate_limit_burst=1)
        limiter_local = RateLimiter(rate_per_minute=60, burst=1, clock=fixed_clock)
        wrapped_local = RequestGuardMiddleware(
            inner, settings=cfg_local, rate_limiter=limiter_local
        )

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=wrapped_local), base_url="http://testserver"
    ) as client:
        # Different spoofed CF-Connecting-IP values still share the peer bucket when unauthenticated.
        r1 = await client.get("/api/v1/catalog", headers={"CF-Connecting-IP": "1.1.1.1"})
        r2 = await client.get("/api/v1/catalog", headers={"CF-Connecting-IP": "2.2.2.2"})
        assert r1.status_code == 200
        assert r2.status_code == 429
