"""Unit tests for the Cloud Run Job egress probe (Gates 1 and 2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from evfinder.clock import FixedClock
from evfinder.jobs import probe_egress
from evfinder.upstream.types import (
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTimeoutError,
)


class _StubTransport:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.requests: list[UpstreamRequest] = []
        self.closed = False

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        self.requests.append(request)
        return self._handler(request)

    async def close(self) -> None:
        self.closed = True

    def is_ready(self) -> bool:
        return not self.closed


async def test_probe_egress_all_pass_recommends_httpx2_default() -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def ok_handler(_req: UpstreamRequest) -> UpstreamResponse:
        return UpstreamResponse(status_code=200, headers={}, body=b'{"ok":true}')

    transport = _StubTransport(ok_handler)
    report = await probe_egress.run_probe_egress(
        transport=transport,
        clock=FixedClock(datetime(2026, 12, 7, 15, 0, tzinfo=UTC)),
        version="2.0.0",
        ford_rounds=2,
        delay_seconds=0.25,
        sleep_fn=fake_sleep,
    )

    # 3 UA profiles * 2 rounds * 2 endpoints = 12 Ford requests + 10 legacy makes = 22 total.
    assert len(transport.requests) == 22
    assert len(sleeps) == 22
    assert report["gate1_ford_ua"]["recommendation"] == "use_httpx2_default_ua"
    assert report["summary"]["fordGatePassed"] is True
    assert report["summary"]["legacyMakesTotal"] == 10
    assert report["summary"]["legacyMakesPassed"] == 10
    assert report["summary"]["legacyMakesFailed"] == []

    # Verify real Gate 2 upstream probe contracts across legacy makes (UPS-006).
    by_make = dict(probe_egress.build_legacy_make_probes())
    assert len(by_make) == 10

    assert by_make["hyundai"].json_body is not None
    assert by_make["hyundai"].json_body["zipCode"] == "90210"
    assert by_make["hyundai"].json_body["pageSize"] == 1

    # GM AEC makes use /aec-cp-discovery-api/p/v1/vehicles/search + required headers.
    for gm_make, prog in (("cadillac", "CADILLAC"), ("chevrolet", "CHEVROLET"), ("gmc", "GMC")):
        req = by_make[gm_make]
        assert req.url.endswith("/aec-cp-discovery-api/p/v1/vehicles/search")
        assert req.headers["oemId"] == "GM"
        assert req.headers["programId"] == prog
        assert req.headers["client"] == "T1_VSR"
        assert req.json_body is not None and "filters" in req.json_body

    # Genesis v2 inventory search endpoint + Referer.
    assert by_make["genesis"].url == "https://www.genesis.com/bin/api/v2/inventory/search"
    assert "genesis.com" in by_make["genesis"].headers["Referer"]

    # Kia initial search with Origin/Referer and three-letter series code.
    assert by_make["kia"].headers["Origin"] == "https://www.kia.com"
    assert "kia.com" in by_make["kia"].headers["Referer"]
    assert by_make["kia"].json_body is not None
    assert by_make["kia"].json_body["series"] == "NAE"

    # Audi omnigraph GraphQL query uses every declared variable (no unused GraphQL vars).
    audi_body = by_make["audi"].json_body
    assert audi_body is not None
    assert by_make["audi"].url == "https://omnigraph.audi.com/graphql"
    assert "apollographql-client-name" in by_make["audi"].headers
    assert "apollographql-client-version" in by_make["audi"].headers
    for var_name in audi_body["variables"]:
        assert f"${var_name}" in audi_body["query"]
    assert "stockCarSearch(" in audi_body["query"]

    # BMW inventory GraphQL with Referer.
    assert "bmwusa.com" in by_make["bmw"].headers["Referer"]


async def test_probe_egress_fallback_ua_recommendation_and_legacy_failure() -> None:
    def handler(req: UpstreamRequest) -> UpstreamResponse:
        ua = req.headers.get("User-Agent", "")
        if "ford.com" in req.url and ua.startswith("python-httpx2/"):
            raise UpstreamStatusError(403, "Forbidden")
        if "kia.com" in req.url:
            raise UpstreamTimeoutError("Timed out")
        return UpstreamResponse(status_code=200, headers={}, body=b"{}")

    report = await probe_egress.run_probe_egress(
        transport=_StubTransport(handler),
        clock=FixedClock(datetime(2026, 12, 7, 15, 0, tzinfo=UTC)),
        version="2.0.0",
        ford_rounds=1,
    )
    assert report["gate1_ford_ua"]["recommendation"] == "use_evfinder_fallback_ua"
    assert report["summary"]["fordGatePassed"] is True
    assert report["summary"]["legacyMakesFailed"] == ["kia"]


async def test_probe_egress_all_ford_blocked_recommends_dedicated_egress() -> None:
    def handler(req: UpstreamRequest) -> UpstreamResponse:
        if "ford.com" in req.url:
            raise UpstreamStatusError(403, "Blocked")
        return UpstreamResponse(status_code=200, headers={}, body=b"{}")

    report = await probe_egress.run_probe_egress(
        transport=_StubTransport(handler),
        clock=FixedClock(datetime(2026, 12, 7, 15, 0, tzinfo=UTC)),
        ford_rounds=1,
    )
    assert report["gate1_ford_ua"]["recommendation"] == "investigate_dedicated_egress"
    assert report["summary"]["fordGatePassed"] is False


def test_percentile_50_edge_cases() -> None:
    assert probe_egress._percentile_50([]) is None
    assert probe_egress._percentile_50([12.5]) == 12.5
    assert probe_egress._percentile_50([10.0, 20.0, 30.0, 40.0]) == 25.0


async def test_cli_async_main_strict_and_non_strict(monkeypatch, capsys) -> None:
    def blocked_ford(req: UpstreamRequest) -> UpstreamResponse:
        if "ford.com" in req.url:
            raise UpstreamStatusError(403, "Blocked")
        return UpstreamResponse(status_code=200, headers={}, body=b"{}")

    stub = _StubTransport(blocked_ford)
    monkeypatch.setattr(probe_egress, "Httpx2Transport", lambda **kwargs: stub)

    args_relaxed = probe_egress._parse_args(["--ford-rounds", "1", "--delay", "0"])
    rc_relaxed = await probe_egress._async_main(args_relaxed)
    assert rc_relaxed == 0
    assert stub.closed is True
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["summary"]["fordGatePassed"] is False

    stub2 = _StubTransport(blocked_ford)
    monkeypatch.setattr(probe_egress, "Httpx2Transport", lambda **kwargs: stub2)
    args_strict = probe_egress._parse_args(["--ford-rounds", "1", "--delay", "0", "--strict"])
    rc_strict = await probe_egress._async_main(args_strict)
    assert rc_strict == 1
    assert stub2.closed is True
