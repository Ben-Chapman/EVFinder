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

"""Unit tests for the Cloud Run Job egress probe (Gates 1 and 2)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from evfinder.adapters.base import (
    AdapterCapabilities,
    AdapterQuery,
    AdapterRegistry,
    ParsedDetail,
    ParsedInventory,
    TermsPolicy,
)
from evfinder.adapters.hyundai import HyundaiAdapter
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import Clock, FixedClock
from evfinder.jobs import probe_egress
from evfinder.settings import Settings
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

    # 3 UA profiles * 2 rounds * 2 endpoints = 12 Ford requests + 17 makes = 29 total.
    assert len(transport.requests) == 29
    assert len(sleeps) == 29
    assert report["gate1_ford_ua"]["recommendation"] == "use_httpx2_default_ua"
    assert report["summary"]["fordGatePassed"] is True
    assert report["summary"]["legacyMakesTotal"] == 17
    assert report["summary"]["legacyMakesPassed"] == 17
    assert report["summary"]["legacyMakesFailed"] == []

    # Verify real Gate 2 upstream probe contracts across makes.
    by_make = dict(probe_egress.build_legacy_make_probes())
    assert len(by_make) == 17

    # Hyundai probe comes directly from HyundaiAdapter.build_requests (no duplicated payload).
    cfg = Settings(env="test", edge_auth_enabled=False)
    catalog = load_catalog(cfg.catalog_dir)
    hyundai_make = catalog.make("hyundai")
    assert hyundai_make is not None
    ioniq5 = hyundai_make.model("ioniq-5")
    assert ioniq5 is not None
    expected_hyundai = replace(
        HyundaiAdapter.from_settings(cfg).build_requests(
            AdapterQuery(
                model=ioniq5,
                years=catalog.years_in_window(ioniq5),
                zip="90210",
                radius_mi=25,
                geo=None,
            )
        )[0],
        max_retries=0,
    )
    assert by_make["hyundai"] == expected_hyundai

    # GM AEC makes use /aec-cp-discovery-api/p/v1/vehicles/search + required headers.
    for gm_make, prog in (("cadillac", "CADILLAC"), ("chevrolet", "CHEVROLET"), ("gmc", "GMC")):
        req = by_make[gm_make]
        assert req.url.endswith("/aec-cp-discovery-api/p/v1/vehicles/search")
        assert req.headers["oemId"] == "GM"
        assert req.headers["programId"] == prog
        assert req.headers["client"] == "T1_VSR"
        assert req.json_body is not None and "filters" in req.json_body

    # Genesis and Kia probes come from their adapters' build_requests: genuine identity only
    # (Kia's declared Referer exception applies to vinInfo detail, never to search).
    assert by_make["genesis"].url == "https://www.genesis.com/bin/api/v2/inventory/search"
    assert by_make["genesis"].headers == {"Accept": "application/json"}
    assert by_make["kia"].url == "https://www.kia.com/us/services/en/inventory/initial"
    assert by_make["kia"].headers == {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    assert by_make["kia"].json_body is not None
    # The first enabled in-window Kia model is used for the probe.
    kia_make = catalog.make("kia")
    assert kia_make is not None
    kia_model = next(
        model
        for model in kia_make.models
        if model.enabled and model.lifecycle != "retired" and catalog.years_in_window(model)
    )
    assert by_make["kia"].json_body["series"] == kia_model.upstream["series"]

    # Audi omnigraph GraphQL query uses every declared variable (no unused GraphQL vars).
    audi_body = by_make["audi"].json_body
    assert audi_body is not None
    assert by_make["audi"].url == "https://omnigraph.audi.com/graphql"
    assert "apollographql-client-name" in by_make["audi"].headers
    assert "apollographql-client-version" in by_make["audi"].headers
    for var_name in audi_body["variables"]:
        assert f"${var_name}" in audi_body["query"]
    assert "stockCarSearch(" in audi_body["query"]

    # BMW uses the registered adapter and does not forge browser origin headers.
    assert by_make["bmw"].url == "https://www.bmwusa.com/inventory/graphql"
    assert "Referer" not in by_make["bmw"].headers
    assert "Origin" not in by_make["bmw"].headers

    # Mercedes-Benz queries NAFTA combined search with BEV-only filters and no custom headers.
    mb_req = by_make["mercedes-benz"]
    assert mb_req.url == "https://nafta-service.mbusa.com/api/inv/v1/en_us/combined/vehicles/search"
    assert mb_req.params is not None
    assert mb_req.params["fuelType"] == "E"
    assert mb_req.params["stockCategory"] == "new"
    assert mb_req.params["withFilters"] == "true"
    assert mb_req.headers == {"Accept": "application/json"}

    # MINI shares the BMW Group gateway: typed variables, BEV-only model codes, no forged origin.
    mini_req = by_make["mini"]
    assert mini_req.url == (
        "https://www.miniusa.com/bin/services/gateway.inventory.json/v1/"
        "inventory-search-service/graphql"
    )
    assert not {"referer", "origin"} & {h.lower() for h in mini_req.headers}
    assert mini_req.json_body is not None
    assert "brand: MI" in mini_req.json_body["query"]
    assert mini_req.json_body["variables"]["filter"]["fuelTypes"] == ["E"]
    assert "pagination" in mini_req.json_body["variables"]

    # Nissan queries GraphQL getInventory with ZIP-resolved coordinates and modelNames.
    nissan_req = by_make["nissan"]
    assert nissan_req.method == "POST"
    assert nissan_req.url == "https://graphql.nissanusa.com/graphql"
    assert not {"referer", "origin"} & {h.lower() for h in nissan_req.headers}
    assert nissan_req.json_body is not None
    assert nissan_req.json_body["operationName"] == "getInventory"
    assert nissan_req.json_body["variables"]["modelNames"] == ["Nissan LEAF"]

    # Subaru probes only the dealer-distance lookup (one GET, no inventory POST, no forged headers).
    subaru_req = by_make["subaru"]
    assert subaru_req.method == "GET"
    assert subaru_req.url == "https://www.subaru.com/services/dealers/distances/by/zipcode"
    assert subaru_req.headers == {"Accept": "application/json"}

    # Volvo queries GraphQL stockCars with ZIP-resolved coordinates and modelKey.
    volvo_req = by_make["volvo"]
    assert volvo_req.method == "POST"
    assert volvo_req.url == "https://www.volvocars.com/api/graphql"
    assert not {"referer", "origin"} & {h.lower() for h in volvo_req.headers}
    assert volvo_req.json_body is not None
    assert volvo_req.json_body["operationName"] == "VolvoStockCarsSearch"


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


def test_gate2_probes_send_gm_through_the_relay_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Cloud Run probe job reaches GM through the relay when its env vars are set."""
    direct = dict(probe_egress.build_gate2_probes())
    monkeypatch.setenv("EVF_RELAY_URL", "https://gm-relay.example.workers.dev")
    monkeypatch.setenv("EVF_RELAY_KEY", "relay-k3y")
    relayed = dict(probe_egress.build_gate2_probes())

    assert relayed.keys() == direct.keys()
    for make, req in relayed.items():
        if make in ("chevrolet", "gmc", "cadillac"):
            assert req.url == direct[make].url.replace(
                f"https://www.{make}.com", "https://gm-relay.example.workers.dev"
            )
            assert req.headers["X-EVF-Relay-Key"] == "relay-k3y"
        elif make == "honda":
            assert req.url == direct[make].url.replace(
                "https://automobiles.honda.com", "https://gm-relay.example.workers.dev/honda"
            )
            assert req.headers["X-EVF-Relay-Key"] == "relay-k3y"
        elif make == "nissan":
            assert req.url == "https://gm-relay.example.workers.dev/nissan/graphql"
            assert req.headers["X-EVF-Relay-Key"] == "relay-k3y"
            assert req.forward_user_agent is True
        elif make == "volvo":
            assert req.url == "https://gm-relay.example.workers.dev/volvo/graphql"
            assert req.headers["X-EVF-Relay-Key"] == "relay-k3y"
        else:
            assert req == direct[make]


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


class _SyntheticProbeAdapter:
    version = "1.0"
    policy = TermsPolicy(
        max_cache_ttl=300,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=5,
        max_retries=2,
        required_disclaimers=(),
        link_policy="standard",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=True,
        terms_url=None,
        terms_reviewed_at=date(2026, 12, 8),
    )

    def __init__(self, adapter_id: str, url: str, *, needs_geo: bool = False) -> None:
        self.id = adapter_id
        self._url = url
        self.capabilities = AdapterCapabilities(
            needs_geo=needs_geo,
            image_hosts=("https://cdn.example.com",),
        )

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        params = {"zip": q.zip, "model": q.model.slug}
        if q.geo is not None:
            params["lat"] = str(q.geo.lat)
        return [
            UpstreamRequest(
                method="GET",
                url=self._url,
                params=params,
                headers={"Accept": "application/json"},
                max_retries=2,
            )
        ]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del first, q, max_pages
        return []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        del responses, q
        return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del vin, ref, model
        return None

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        del response, ref, model
        from evfinder.schemas.models import Links

        return ParsedDetail(vin=vin, model_slug=None, vehicle=None, items=(), links=Links())

    async def detail(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        transport: Any,
        clock: Clock,
        model: CatalogModel | None = None,
        read_timeout: float | None = None,
    ) -> ParsedDetail | None:
        del vin, ref, transport, clock, model, read_timeout
        return None


async def test_probe_egress_flags_nissan_empty_or_widened_result() -> None:
    def empty_nissan_handler(req: UpstreamRequest) -> UpstreamResponse:
        if "nissanusa.com" in req.url:
            body = json.dumps(
                {
                    "data": {
                        "Inventory": {
                            "getInventory": {
                                "totalMatches": 0,
                                "models": [],
                            }
                        }
                    }
                }
            ).encode("utf-8")
            return UpstreamResponse(status_code=200, headers={}, body=body)
        return UpstreamResponse(status_code=200, headers={}, body=b'{"ok":true}')

    report = await probe_egress.run_probe_egress(
        transport=_StubTransport(empty_nissan_handler),
        clock=FixedClock(datetime(2026, 12, 14, 15, 0, tzinfo=UTC)),
        ford_rounds=1,
    )
    assert report["summary"]["legacyMakesFailed"] == ["nissan"]
    nissan_entry = next(r for r in report["gate2_legacy_makes"] if r["make"] == "nissan")
    assert nissan_entry["ok"] is False
    assert nissan_entry["error"] == "NISSAN_EMPTY_OR_WIDENED_RESULT"

    def widened_nissan_handler(req: UpstreamRequest) -> UpstreamResponse:
        if "nissanusa.com" in req.url:
            body = json.dumps(
                {
                    "data": {
                        "Inventory": {
                            "getInventory": {
                                "searchRadius": 0,
                                "totalMatches": 498,
                                "models": [{"vin": "1N4CZ1CV2SC567513"}],
                            }
                        }
                    }
                }
            ).encode("utf-8")
            return UpstreamResponse(status_code=200, headers={}, body=body)
        return UpstreamResponse(status_code=200, headers={}, body=b'{"ok":true}')

    widened_report = await probe_egress.run_probe_egress(
        transport=_StubTransport(widened_nissan_handler),
        clock=FixedClock(datetime(2026, 12, 14, 15, 0, tzinfo=UTC)),
        ford_rounds=1,
    )
    assert widened_report["summary"]["legacyMakesFailed"] == ["nissan"]
    widened_entry = next(r for r in widened_report["gate2_legacy_makes"] if r["make"] == "nissan")
    assert widened_entry["error"] == "NISSAN_EMPTY_OR_WIDENED_RESULT"

    def gql_error_nissan_handler(req: UpstreamRequest) -> UpstreamResponse:
        if "nissanusa.com" in req.url:
            body = json.dumps({"errors": [{"message": "Invalid modelNames"}]}).encode("utf-8")
            return UpstreamResponse(status_code=200, headers={}, body=body)
        return UpstreamResponse(status_code=200, headers={}, body=b'{"ok":true}')

    err_report = await probe_egress.run_probe_egress(
        transport=_StubTransport(gql_error_nissan_handler),
        clock=FixedClock(datetime(2026, 12, 14, 15, 0, tzinfo=UTC)),
        ford_rounds=1,
    )
    assert err_report["summary"]["legacyMakesFailed"] == ["nissan"]
    err_entry = next(r for r in err_report["gate2_legacy_makes"] if r["make"] == "nissan")
    assert err_entry["error"] == "NISSAN_GRAPHQL_ERROR"


async def test_probe_egress_reuses_newly_registered_adapters_without_duplication() -> None:
    kia_model = CatalogModel(
        make_slug="kia",
        slug="ev6",
        display_name="EV6",
        body_style="crossover",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
        aliases=(),
        showcase=(),
        enabled=True,
        upstream={"series": "EV6"},
    )
    ford_model = CatalogModel(
        make_slug="ford",
        slug="mach-e",
        display_name="Mustang Mach-E",
        body_style="suv",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
        aliases=(),
        showcase=(),
        enabled=True,
        upstream={"nameplate": "mach-e"},
    )
    catalog = Catalog(
        year_first=2025,
        year_last=2027,
        radius_buckets=(25, 50, 100),
        max_radius=250,
        makes=(
            CatalogMake(
                slug="kia",
                name="Kia",
                adapter="kia",
                brand_color="#05141F",
                enabled=True,
                notice=None,
                models=(kia_model,),
            ),
            CatalogMake(
                slug="ford",
                name="Ford",
                adapter="ford",
                brand_color="#003478",
                enabled=True,
                notice=None,
                models=(ford_model,),
            ),
        ),
    )
    registry = AdapterRegistry(
        [
            _SyntheticProbeAdapter("kia", "https://kia.example.test/search", needs_geo=True),
            _SyntheticProbeAdapter("ford", "https://ford.example.test/vehicles"),
        ]
    )
    probes = dict(probe_egress.build_legacy_make_probes(catalog=catalog, registry=registry))
    assert probes["kia"].url == "https://kia.example.test/search"
    assert probes["kia"].max_retries == 0
    assert probes["kia"].params is not None
    assert float(probes["kia"].params["lat"]) == pytest.approx(34.10052, abs=0.01)
    assert probes["ford"].url == "https://ford.example.test/vehicles"

    # Gate 1 also picks up registered Ford adapter's build_requests automatically.
    transport = _StubTransport(
        lambda _req: UpstreamResponse(status_code=200, headers={}, body=b"{}")
    )
    await probe_egress.run_probe_egress(
        transport=transport,
        clock=FixedClock(datetime(2026, 12, 8, 15, 0, tzinfo=UTC)),
        ford_rounds=1,
        catalog=catalog,
        registry=registry,
    )
    assert any(r.url == "https://ford.example.test/vehicles" for r in transport.requests)
