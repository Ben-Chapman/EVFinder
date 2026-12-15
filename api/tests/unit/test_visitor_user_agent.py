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

"""Visitor User-Agent forwarding for opted-in adapters ([UPS-002])."""

from __future__ import annotations

import asyncio
import json

import httpx2
import pytest
from starlette.types import Receive, Scope, Send

from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.core.visitor_context import VisitorUserAgentMiddleware
from evfinder.settings import Settings, SettingsError
from evfinder.upstream.client import Httpx2Transport
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from evfinder.upstream.visitor import (
    DEFAULT_BROWSER_USER_AGENT,
    bind_visitor_user_agent,
    visitor_user_agent,
)
from tests.conftest import RecordingTransport, json_upstream_response, make_test_settings

VISITOR_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15"
CONFIGURED_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/160.0.0.0 Safari/537.36"


class _Upstream:
    """Mock upstream recording every header it receives."""

    def __init__(self) -> None:
        self.seen: list[httpx2.Headers] = []

    def handler(self, req: httpx2.Request) -> httpx2.Response:
        self.seen.append(req.headers)
        return httpx2.Response(200, content=b"{}")

    def transport(self, clock: FixedClock) -> Httpx2Transport:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler))
        return Httpx2Transport(
            clock=clock, version="2.0.0", client=client, browser_user_agent=CONFIGURED_UA
        )


def _req(*, forward: bool, headers: dict[str, str] | None = None) -> UpstreamRequest:
    return UpstreamRequest(
        method="GET",
        url="https://inventory.example.invalid/v1",
        headers=headers or {},
        forward_user_agent=forward,
    )


async def test_opted_in_requests_send_the_visitor_ua_and_others_keep_python_httpx2(
    fixed_clock: FixedClock,
) -> None:
    upstream = _Upstream()
    transport = upstream.transport(fixed_clock)
    with bind_visitor_user_agent(VISITOR_UA):
        await transport.send(_req(forward=True, headers={"user-agent": "python-httpx2/0"}))
        await transport.send(_req(forward=False))
    assert upstream.seen[0].get_list("user-agent") == [VISITOR_UA]
    assert upstream.seen[1]["user-agent"].startswith("python-httpx2/")


async def test_opted_in_requests_without_a_visitor_send_the_configured_browser_ua(
    fixed_clock: FixedClock,
) -> None:
    upstream = _Upstream()
    transport = upstream.transport(fixed_clock)
    await transport.send(_req(forward=True))
    # Unusable visitor values (control characters, oversize, blank) fall back too.
    for raw in ["Mozilla/5.0\r\nX-Injected: 1", "M" * 513, "   ", None]:
        with bind_visitor_user_agent(raw):
            await transport.send(_req(forward=True))
    assert [h["user-agent"] for h in upstream.seen] == [CONFIGURED_UA] * 5


async def test_middleware_forwards_only_the_incoming_user_agent(fixed_clock: FixedClock) -> None:
    upstream = _Upstream()
    transport = upstream.transport(fixed_clock)

    async def endpoint(scope: Scope, receive: Receive, send: Send) -> None:
        del scope, receive
        # A task spawned by the handler (fan-out, single-flight) inherits the visitor.
        await asyncio.create_task(transport.send(_req(forward=True)))
        body = json.dumps({"bound": visitor_user_agent()}).encode()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": body})

    client = httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=VisitorUserAgentMiddleware(endpoint)),
        base_url="http://testserver",
    )
    resp = await client.get(
        "/api/inventory",
        headers={
            "User-Agent": VISITOR_UA,
            "Cookie": "session=secret",
            "X-Forwarded-For": "203.0.113.9",
            "Accept-Language": "en-GB",
        },
    )
    await client.aclose()
    assert resp.json() == {"bound": VISITOR_UA}
    sent = upstream.seen[0]
    assert sent["user-agent"] == VISITOR_UA
    assert "cookie" not in sent and "x-forwarded-for" not in sent
    assert "accept-language" not in sent
    # The binding ends with the request: later background work sees no visitor.
    assert visitor_user_agent() is None


async def test_a_refused_visitor_ua_retries_once_with_the_configured_ua(
    fixed_clock: FixedClock,
) -> None:
    """A non-browser visitor UA must not fail the make (or trip its breaker) for other visitors."""
    seen: list[str] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(req.headers["user-agent"])
        return httpx2.Response(403 if req.headers["user-agent"].startswith("curl/") else 200)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    transport = Httpx2Transport(
        clock=fixed_clock, version="2.0.0", client=client, browser_user_agent=CONFIGURED_UA
    )
    post = UpstreamRequest(
        method="POST",
        url="https://inventory.example.invalid/graphql",
        json_body={},
        idempotent=False,
        forward_user_agent=True,
    )
    with bind_visitor_user_agent("curl/8.5.0"):
        assert (await transport.send(post)).status_code == 200
    assert seen == ["curl/8.5.0", CONFIGURED_UA]

    # The configured UA refused too is a genuine 403: no further attempts.
    seen.clear()
    refusing = Httpx2Transport(
        clock=fixed_clock, version="2.0.0", client=client, browser_user_agent="curl/configured"
    )
    with bind_visitor_user_agent("curl/8.5.0"):
        assert (await refusing.send(post)).status_code == 403
    assert seen == ["curl/8.5.0", "curl/configured"]

    with pytest.raises(ValueError, match="exclusive"):
        UpstreamRequest(
            method="GET",
            url="https://inventory.example.invalid/v1",
            forward_user_agent=True,
            fallback_user_agent="EVFinder/2.0",
        )


async def test_the_app_binds_each_concurrent_visitor_to_its_own_upstream_calls(
    fixed_clock: FixedClock,
) -> None:
    """create_app wires the binding; overlapping requests never see each other's UA."""
    gate = asyncio.Event()
    both_in_flight = asyncio.Event()
    seen: list[str | None] = []

    async def handler(_req: UpstreamRequest, _t: float | None) -> UpstreamResponse:
        seen.append(visitor_user_agent())
        if len(seen) == 2:
            both_in_flight.set()
        await gate.wait()
        return json_upstream_response(
            {"data": {"page": 1, "pageSize": 24, "total": 0, "totalPages": 1, "items": []}}
        )

    app = create_app(
        settings=make_test_settings(), clock=fixed_clock, transport=RecordingTransport(handler)
    )
    other_ua = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Mobile/15E148"
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        tasks = [
            asyncio.create_task(
                client.get(
                    f"/api/v1/inventory/hyundai/ioniq-5?zip={zip_code}&radius=30",
                    headers={"User-Agent": ua},
                )
            )
            for zip_code, ua in [("90210", VISITOR_UA), ("10001", other_ua)]
        ]
        await asyncio.wait_for(both_in_flight.wait(), timeout=5)
        gate.set()
        resps = await asyncio.gather(*tasks)
    assert [r.status_code for r in resps] == [200, 200]
    assert sorted(ua or "" for ua in seen) == sorted([VISITOR_UA, other_ua])


def test_browser_user_agent_setting_defaults_to_desktop_chrome_and_rejects_unsendable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert Settings(env="test", edge_auth_enabled=False).browser_user_agent == (
        DEFAULT_BROWSER_USER_AGENT
    )
    monkeypatch.setenv("EVF_BROWSER_USER_AGENT", CONFIGURED_UA)
    assert Settings(env="test", edge_auth_enabled=False).browser_user_agent == CONFIGURED_UA
    for bad in ["", " Mozilla/5.0", "Mozilla/5.0\n", "M" * 513, "Mozilla/5.0 ☃"]:
        with pytest.raises(SettingsError, match="EVF_BROWSER_USER_AGENT"):
            Settings(env="test", edge_auth_enabled=False, browser_user_agent=bad)
