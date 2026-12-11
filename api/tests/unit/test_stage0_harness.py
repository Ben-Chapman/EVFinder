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

"""Stage 0 shared framework unit and integration tests (UPS-001/002/010, TST-003)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from evfinder.adapters.base import (
    AdapterCapabilities,
    AdapterQuery,
    AdapterRegistry,
    HeaderException,
    ParsedDetail,
    ParsedInventory,
    RawDealer,
    RawVehicle,
    TermsPolicy,
)
from evfinder.adapters.registry import build_adapter, build_default_registry
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import Clock, FixedClock
from evfinder.core.cache import MemoryCache, SingleFlight, VinIndex
from evfinder.core.observability import DriftTracker, MetricsRecorder
from evfinder.normalize.geo import GeoResolver
from evfinder.schemas.models import DetailItem, Links, Media
from evfinder.services.inventory import InventoryService
from evfinder.services.vin_detail import VinDetailService
from evfinder.settings import Settings, SettingsError
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
    UpstreamTimeoutError,
    UpstreamTransport,
)
from tests.support.cassettes import (
    CHALLENGE_403_HTML,
    NON_JSON_200_HTML,
    CassetteTransport,
    request_fingerprint,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_RECORDER_PATH = _REPO_ROOT / "scripts" / "record_cassette.py"


def _load_recorder_module() -> Any:
    spec = importlib.util.spec_from_file_location("record_cassette_mod", _RECORDER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


class _TermsWave1Adapter:
    """Synthetic Wave 1 adapter exercising disclaimers, scopeLabel, window cap, and links."""

    id = "wave1demo"
    version = "1.0"
    capabilities = AdapterCapabilities(
        needs_geo=False,
        has_detail=True,
        has_window_sticker=True,
        max_radius=100,
        result_window_cap=12,
        distance_ordered=True,
        supports_vin_only_detail=True,
        image_hosts=("https://cdn.wave1.example",),
    )
    policy = TermsPolicy(
        max_cache_ttl=300,
        history_allowed=False,
        panel_allowed=False,
        max_requests_per_search=3,
        max_retries=1,
        required_disclaimers=("Dealer sets actual price. Excludes tax, title, and license.",),
        link_policy="unchanged",
        image_policy="hotlink_only",
        geo_registry_allowed=True,
        totals_allowed=False,
        terms_url="https://wave1.example/terms",
        terms_reviewed_at=date(2026, 12, 8),
        extra_headers=(
            HeaderException(
                name="Referer",
                value="https://wave1.example/",
                reason="Endpoint requires Referer header.",
            ),
        ),
        scope_label="Participating online sales dealers",
        notes="Requires Referer: https://wave1.example/.",
    )

    def __init__(self, *, page_size: int = 12) -> None:
        self.page_size = page_size

    @classmethod
    def from_settings(cls, cfg: Settings) -> _TermsWave1Adapter:
        return cls(page_size=cfg.page_size_for(cls.id, 12))

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        return [
            UpstreamRequest(
                method="GET",
                url="https://api.wave1.example/inventory",
                params={"model": q.model.slug, "zip": q.zip, "limit": str(self.page_size)},
                headers={"Accept": "application/json", **self.policy.extra_header_map()},
            )
        ]

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del first, q, max_pages
        return []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        del q
        data = json.loads(responses[0].body.decode("utf-8"))
        vehicles: list[RawVehicle] = []
        for item in data.get("vehicles", []):
            vehicles.append(
                RawVehicle(
                    vin=item["vin"],
                    model_year=int(item["year"]),
                    model_variant=None,
                    trim=item["trim"],
                    exterior_color="Glacier Blue",
                    exterior_generic_color="Blue",
                    exterior_swatch_hex="#336699",
                    interior_color="Slate",
                    drivetrain="AWD",
                    drivetrain_label="All Wheel Drive",
                    msrp=float(item["msrp"]),
                    advertised_price=None,
                    availability_status="IN_STOCK",
                    availability_label="On lot",
                    availability_date=None,
                    seller_type="DEALER",
                    dealer=RawDealer(
                        raw_code="D100",
                        name="Wave One Motors",
                        address="100 Main St",
                        city="Beverly Hills",
                        state="CA",
                        zip="90210",
                        lat=34.09,
                        lon=-118.41,
                    ),
                    distance_miles=float(item["distance"]),
                    upstream_days_on_lot=None,
                    media=Media(primary=None, hotlink_only=True, attribution=None),
                    links=Links(
                        dealer_vehicle_page=item.get("vdp"),
                        window_sticker=item.get("sticker"),
                        online_sales=item.get("online"),
                    ),
                    detail_ref=None,
                )
            )
        return ParsedInventory(
            vehicles=tuple(vehicles),
            total_reported=len(vehicles),
            total_pages=1,
            window_capped=bool(data.get("windowCapped")),
        )

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del ref, model
        return UpstreamRequest(
            method="GET",
            url=f"https://api.wave1.example/vin/{vin}",
            headers={"Accept": "application/json", **self.policy.extra_header_map()},
        )

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        del ref, model
        body = json.loads(response.body.decode("utf-8"))
        vehicle = RawVehicle(
            vin=vin,
            model_year=2026,
            model_variant=None,
            trim="Touring",
            exterior_color="Glacier Blue",
            exterior_generic_color="Blue",
            exterior_swatch_hex="#336699",
            interior_color="Slate",
            drivetrain="AWD",
            drivetrain_label="All Wheel Drive",
            msrp=49995.0,
            advertised_price=None,
            availability_status="IN_STOCK",
            availability_label="On lot",
            availability_date=None,
            seller_type="DEALER",
            dealer=RawDealer(raw_code="D100", name="Wave One Motors", zip="90210"),
            distance_miles=None,
            upstream_days_on_lot=None,
            media=Media(primary=None, hotlink_only=True, attribution=None),
            links=Links(window_sticker=body.get("sticker")),
            detail_ref=None,
        )
        return ParsedDetail(
            vin=vin,
            model_slug="wave-ev",
            vehicle=vehicle,
            items=(DetailItem(section="Pricing", label="MSRP", value="$49,995"),),
            links=Links(window_sticker=body.get("sticker")),
        )

    async def detail(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        model: CatalogModel | None = None,
        read_timeout: float | None = None,
    ) -> ParsedDetail | None:
        del clock
        req = self.build_detail_request(vin, ref, model=model)
        assert req is not None
        resp = await transport.send(req, read_timeout=read_timeout)
        return self.parse_detail(vin, resp, ref=ref, model=model)


def test_adapter_registry_and_per_adapter_settings() -> None:
    cfg = Settings(
        env="test",
        edge_auth_enabled=False,
        adapter_page_sizes={"Wave1Demo": 24},
        adapter_read_timeouts={"WAVE1DEMO": 18.5},
    )
    assert cfg.page_size_for("wave1demo", 12) == 24
    assert cfg.page_size_for("hyundai", 100) == 100
    assert cfg.read_timeout_for("wave1demo") == 18.5
    assert cfg.read_timeout_for("hyundai") == cfg.upstream_read_timeout

    with pytest.raises(SettingsError, match="Duplicate adapter override key"):
        Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"kia": 10, "KIA": 20})

    # Class with from_settings, callable factory, and duplicate-ID guard.
    adapter = build_adapter(_TermsWave1Adapter, cfg)
    assert isinstance(adapter, _TermsWave1Adapter)
    assert adapter.page_size == 24

    adapter_fn = build_adapter(lambda c: _TermsWave1Adapter(page_size=c.page_size_for("x", 7)), cfg)
    assert isinstance(adapter_fn, _TermsWave1Adapter)
    assert adapter_fn.page_size == 7

    reg = build_default_registry(cfg)
    assert reg.get("hyundai") is not None
    reg.register(adapter)
    with pytest.raises(ValueError, match="Duplicate adapter id registered"):
        reg.register(adapter)

    with pytest.raises(SettingsError, match="ADAPTER_PAGE_SIZES"):
        Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"kia": 0})
    with pytest.raises(SettingsError, match="ADAPTER_READ_TIMEOUTS"):
        Settings(env="test", edge_auth_enabled=False, adapter_read_timeouts={"kia": -1.0})


async def test_cassette_transport_fingerprinting_directory_and_fault_injection(
    tmp_path: Path,
) -> None:
    # Request fingerprint is deterministic across query param and JSON key ordering.
    req_a = UpstreamRequest(
        method="POST",
        url="https://api.example.test/v1/search?b=2&a=1",
        params={"c": "3"},
        json_body={"z": 1, "a": [2, 3]},
    )
    req_b = UpstreamRequest(
        method="POST",
        url="https://api.example.test/v1/search?a=1",
        params={"c": "3", "b": "2"},
        json_body={"a": [2, 3], "z": 1},
    )
    assert request_fingerprint(req_a) == request_fingerprint(req_b)

    # Register make directory with index.json.
    make_dir = tmp_path / "demo"
    make_dir.mkdir()
    cassette = make_dir / "search.json"
    cassette.write_text(json.dumps({"items": [1, 2]}), encoding="utf-8")
    (make_dir / "index.json").write_text(
        json.dumps(
            {
                "routes": [
                    {
                        "method": "POST",
                        "url": "https://api.example.test/v1/search?a=1&b=2&c=3",
                        "json_body": {"a": [2, 3], "z": 1},
                        "cassette": "search.json",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    transport = CassetteTransport()
    assert transport.register_make_directory("demo", directory=make_dir) == make_dir
    assert transport.is_ready() is True

    resp = await transport.send(req_a)
    assert resp.status_code == 200
    assert json.loads(resp.body) == {"items": [1, 2]}
    assert transport.call_count(host="api.example.test") == 1
    assert len(transport.requests_for(host="api.example.test")) == 1

    # Fault 1: timeout (one-shot)
    transport.inject_fault("timeout", host="api.example.test", times=1)
    with pytest.raises(UpstreamTimeoutError):
        await transport.send(req_a)
    assert (await transport.send(req_a)).status_code == 200

    # Fault 2: 503 status (raise and as_response)
    transport.inject_fault("status", host="api.example.test", status_code=503, times=1)
    with pytest.raises(UpstreamStatusError) as exc_info:
        await transport.send(req_a)
    assert exc_info.value.status_code == 503

    transport.inject_fault(
        "status", host="api.example.test", status_code=502, as_response=True, times=1
    )
    resp_502 = await transport.send(req_a)
    assert resp_502.status_code == 502

    # Fault 3: non-JSON response
    transport.inject_fault("non_json", host="api.example.test", times=1)
    resp_non_json = await transport.send(req_a)
    assert resp_non_json.status_code == 200
    assert resp_non_json.body == NON_JSON_200_HTML
    with pytest.raises(UpstreamPayloadError):
        resp_non_json.json()

    # Fault 4: 403 challenge HTML
    transport.inject_fault("challenge_403", host="api.example.test", times=1)
    resp_chal = await transport.send(req_a)
    assert resp_chal.status_code == 403
    assert resp_chal.body == CHALLENGE_403_HTML

    transport.reset_counts()
    assert transport.call_count() == 0
    await transport.close()
    assert transport.is_ready() is False


async def test_record_cassette_spacing_scrubbing_and_challenge_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _load_recorder_module()

    # Spacing < 2.0 s is rejected immediately.
    with pytest.raises(ValueError, match="spacing_seconds"):
        await rec.record_requests(
            transport=CassetteTransport(),
            requests=[],
            out_paths=[],
            spacing_seconds=1.5,
        )

    # Challenge HTML detection & refusal.
    assert rec.is_challenge_html(403, {"content-type": "text/html"}, CHALLENGE_403_HTML) is not None
    assert rec.is_challenge_html(200, {"content-type": "application/json"}, b'{"ok":true}') is None

    # Recursive scrubbing strips PII/tokens/tracking while preserving dealer & vehicle facts.
    raw = {
        "dealer": {
            "dealerCode": "CA393",
            "dealerName": "Keyes Hyundai",
            "address": "5746 Van Nuys Blvd",
            "city": "Van Nuys",
            "state": "CA",
            "zip": "91401",
            "lat": 34.17473,
            "lon": -118.44861,
            "dealerPhone": "(818) 555-0199",
            "salesEmail": "bob@dealer.example",
            "contactName": "Bob Smith",
            "apiKey": "secret-123",
            "sessionToken": "tok-abc",
            "vdpUrl": "https://dealer.example/vdp/123?vin=7YAKR4DA8VY083865&utm_source=x&gclid=999",
            "notes": "Call 310-555-0123 or email alice@example.com for financing.",
        },
        "vin": "7YAKR4DA8VY083865",
        "msrp": 52450,
    }
    scrubbed = rec.scrub_payload(raw)
    d = scrubbed["dealer"]
    assert d["dealerCode"] == "CA393"
    assert d["dealerName"] == "Keyes Hyundai"
    assert d["address"] == "5746 Van Nuys Blvd"
    assert d["lat"] == 34.17473
    assert "dealerPhone" not in d
    assert "salesEmail" not in d
    assert "contactName" not in d
    assert "apiKey" not in d
    assert "sessionToken" not in d
    assert d["vdpUrl"] == "https://dealer.example/vdp/123?vin=7YAKR4DA8VY083865"
    assert "[REDACTED_PHONE]" in d["notes"]
    assert "[REDACTED_EMAIL]" in d["notes"]
    assert "310-555-0123" not in d["notes"]
    assert "alice@example.com" not in d["notes"]

    # Polite spacing + cross-invocation per-host state file + deterministic output + max_retries=0.
    sleeps: list[float] = []
    clock_now = [1000.0]

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock_now[0] += seconds

    transport = CassetteTransport()
    seen_reqs: list[UpstreamRequest] = []

    def ok_handler(req: UpstreamRequest) -> UpstreamResponse:
        seen_reqs.append(req)
        return UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=json.dumps({"z": 1, "a": 2, "contactEmail": "x@y.com"}).encode("utf-8"),
        )

    transport.register_handler("api.wave1.example", ok_handler, make="wave1demo")
    reqs = [
        UpstreamRequest(method="GET", url="https://api.wave1.example/p1", max_retries=3),
        UpstreamRequest(method="GET", url="https://api.wave1.example/p2", max_retries=2),
    ]
    out1 = tmp_path / "p1.json"
    out2 = tmp_path / "p2.json"
    state_file = tmp_path / "host_state.json"
    written = await rec.record_requests(
        transport=transport,
        requests=reqs,
        out_paths=[out1, out2],
        spacing_seconds=2.5,
        sleep_fn=fake_sleep,
        state_file=state_file,
        now_fn=lambda: clock_now[0],
    )
    assert written == [out1, out2]
    assert sleeps == [2.5]
    assert all(r.max_retries == 0 for r in seen_reqs)
    assert out1.read_text(encoding="utf-8") == '{\n  "a": 2,\n  "z": 1\n}\n'

    # Second CLI invocation 0.5 s later sleeps the remaining 2.0 s before hitting the same host.
    clock_now[0] += 0.5
    out3 = tmp_path / "p3.json"
    await rec.record_requests(
        transport=transport,
        requests=[reqs[0]],
        out_paths=[out3],
        spacing_seconds=2.5,
        sleep_fn=fake_sleep,
        state_file=state_file,
        now_fn=lambda: clock_now[0],
    )
    assert sleeps[-1] == pytest.approx(2.0)

    # Challenge HTML, 429 Retry-After, and 403 stop politely without writing files.
    out_bad = tmp_path / "should_not_exist.json"
    transport.inject_fault("challenge_403", host="api.wave1.example", times=1)
    with pytest.raises(rec.ChallengeResponseError):
        await rec.record_requests(
            transport=transport,
            requests=[reqs[0]],
            out_paths=[out_bad],
            sleep_fn=fake_sleep,
        )
    assert not out_bad.exists()

    transport.inject_fault(
        "status",
        host="api.wave1.example",
        status_code=429,
        as_response=True,
        headers={"retry-after": "30"},
        times=1,
    )
    with pytest.raises(rec.RateLimitBlockedError, match="Retry-After=30s"):
        await rec.record_requests(
            transport=transport,
            requests=[reqs[0]],
            out_paths=[out_bad],
            sleep_fn=fake_sleep,
        )
    assert not out_bad.exists()

    transport.inject_fault(
        "status",
        host="api.wave1.example",
        status_code=403,
        as_response=True,
        times=1,
    )
    with pytest.raises(rec.RateLimitBlockedError, match="HTTP 403"):
        await rec.record_requests(
            transport=transport,
            requests=[reqs[0]],
            out_paths=[out_bad],
            sleep_fn=fake_sleep,
        )

    # CLI _async_main exercises Settings.geo_dir, polite UpstreamError handling, and isolated state file.
    cli_transport = CassetteTransport()
    cli_transport.register_handler(
        "papp-bsi-api.hyundaiusa.com",
        lambda _r: UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=b'{"data":[]}',
        ),
        make="hyundai",
    )
    monkeypatch.setattr(rec, "Httpx2Transport", lambda **kwargs: cli_transport)
    cli_out = tmp_path / "hyundai_cli.json"
    cli_state = tmp_path / "cli_state.json"
    rc = await rec._async_main(
        rec._parse_args(
            [
                "--make",
                "hyundai",
                "--model",
                "ioniq-5",
                "--zip",
                "90210",
                "--out",
                str(cli_out),
                "--state-file",
                str(cli_state),
            ]
        )
    )
    assert rc == 0
    assert cli_out.is_file()
    assert json.loads(cli_out.read_text(encoding="utf-8")) == {"data": []}

    # UpstreamError (e.g. timeout/connect error) exits politely with rc=1 instead of traceback.
    err_transport = CassetteTransport()
    err_transport.inject_fault("timeout", host="papp-bsi-api.hyundaiusa.com", times=1)
    monkeypatch.setattr(rec, "Httpx2Transport", lambda **kwargs: err_transport)
    rc_err = await rec._async_main(
        rec._parse_args(
            [
                "--make",
                "hyundai",
                "--model",
                "ioniq-5",
                "--zip",
                "90210",
                "--out",
                str(tmp_path / "err.json"),
                "--state-file",
                str(tmp_path / "err_state.json"),
            ]
        )
    )
    assert rc_err == 1


async def test_wave1_terms_fields_flow_through_inventory_and_vin_detail() -> None:
    """meta.disclaimers, meta.scopeLabel, UPSTREAM_WINDOW_CAP, windowSticker, onlineSales, timeouts."""
    clock = FixedClock(datetime(2026, 12, 8, 12, 0, tzinfo=UTC))
    model = CatalogModel(
        make_slug="wave1demo",
        slug="wave-ev",
        display_name="Wave EV",
        body_style="SUV",
        lifecycle="active",
        commercial=False,
        supported_years=(2026,),
        aliases=(),
        showcase=(),
        enabled=True,
    )
    empty_model = CatalogModel(
        make_slug="wave1demo",
        slug="legacy-ev",
        display_name="Legacy EV",
        body_style="SUV",
        lifecycle="active",
        commercial=False,
        supported_years=(2022,),
        aliases=(),
        showcase=(),
        enabled=True,
    )
    catalog = Catalog(
        year_first=2025,
        year_last=2027,
        radius_buckets=(25, 50, 100),
        max_radius=250,
        makes=(
            CatalogMake(
                slug="wave1demo",
                name="WaveOne",
                adapter="wave1demo",
                brand_color="#112233",
                enabled=True,
                notice=None,
                models=(model, empty_model),
            ),
        ),
    )
    settings = Settings(
        env="test",
        edge_auth_enabled=False,
        adapter_read_timeouts={"wave1demo": 11.0},
    )
    adapter = _TermsWave1Adapter.from_settings(settings)
    registry = AdapterRegistry([adapter])
    observed_timeouts: list[float | None] = []

    class _RecordingTransport(CassetteTransport):
        async def send(
            self, request: UpstreamRequest, *, read_timeout: float | None = None
        ) -> UpstreamResponse:
            observed_timeouts.append(read_timeout)
            return await super().send(request, read_timeout=read_timeout)

    transport = _RecordingTransport()
    transport.register_handler(
        lambda r: r.url.startswith("https://api.wave1.example/inventory"),
        lambda _r: UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=json.dumps(
                {
                    "windowCapped": True,
                    "vehicles": [
                        {
                            "vin": "1W1EV000000000001",
                            "year": 2026,
                            "trim": "Touring",
                            "msrp": 49995,
                            "distance": 4.2,
                            "vdp": "https://dealer.wave1.example/vdp/1",
                            "sticker": "https://wave1.example/stickers/1W1EV000000000001.pdf",
                            "online": "https://buy.wave1.example/checkout/1W1EV000000000001",
                        },
                        {
                            "vin": "1W1EV000000000002",
                            "year": 2026,
                            "trim": "Touring",
                            "msrp": 51995,
                            "distance": 22.0,
                            "vdp": "https://dealer.wave1.example/vdp/2",
                        },
                    ],
                }
            ).encode("utf-8"),
        ),
        make="wave1demo",
    )
    transport.register_handler(
        lambda r: r.url.startswith("https://api.wave1.example/vin/"),
        lambda _r: UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=json.dumps(
                {"sticker": "https://wave1.example/stickers/1W1EV000000000001.pdf"}
            ).encode("utf-8"),
        ),
        make="wave1demo",
    )

    cache = MemoryCache(clock=clock)
    vin_index = VinIndex(clock=clock)
    geo = GeoResolver.from_dir(_REPO_ROOT / "data" / "geo")
    drift = DriftTracker(clock=clock, version="2.0.0-test")
    metrics = MetricsRecorder()

    inv_svc = InventoryService(
        catalog=catalog,
        registry=registry,
        transport=transport,
        cache=cache,
        single_flight=SingleFlight(),
        vin_index=vin_index,
        geo_resolver=geo,
        drift=drift,
        metrics=metrics,
        clock=clock,
        settings=settings,
    )
    vin_svc = VinDetailService(
        catalog=catalog,
        registry=registry,
        transport=transport,
        cache=cache,
        single_flight=SingleFlight(),
        vin_index=vin_index,
        geo_resolver=geo,
        drift=drift,
        metrics=metrics,
        clock=clock,
        settings=settings,
    )

    # 1. Search populates meta.disclaimers, meta.scopeLabel, UPSTREAM_WINDOW_CAP, links, attribution.
    res = await inv_svc.search(
        make_slug="wave1demo",
        model_slug="wave-ev",
        zip_code="90210",
        radius=25,
        request_id="req-1",
    )
    meta = res.response.meta
    assert meta.disclaimers == ["Dealer sets actual price. Excludes tax, title, and license."]
    assert meta.scope_label == "Participating online sales dealers"
    assert meta.totals_allowed is False
    assert meta.total_reported is None
    assert len(meta.warnings) == 1
    assert meta.warnings[0].code == "UPSTREAM_WINDOW_CAP"
    assert meta.warnings[0].params == {"returned": 2, "cap": 12}

    v0 = res.response.vehicles[0]
    assert v0.links.dealer_vehicle_page == "https://dealer.wave1.example/vdp/1"
    assert v0.links.window_sticker == "https://wave1.example/stickers/1W1EV000000000001.pdf"
    assert v0.links.online_sales == "https://buy.wave1.example/checkout/1W1EV000000000001"
    assert v0.attribution is not None
    assert (
        v0.attribution.disclaimer == "Dealer sets actual price. Excludes tax, title, and license."
    )
    assert v0.attribution.source_label is None
    assert observed_timeouts[-1] == pytest.approx(11.0, abs=0.5)

    # 2. Cached radius-filtered search preserves disclaimers, scopeLabel, and synced cap count.
    res_10 = await inv_svc.search(
        make_slug="wave1demo",
        model_slug="wave-ev",
        zip_code="90210",
        radius=10,
        request_id="req-2",
    )
    assert res_10.cache_status == "L1_HIT"
    assert res_10.response.meta.disclaimers == meta.disclaimers
    assert res_10.response.meta.scope_label == meta.scope_label
    assert res_10.response.meta.warnings[0].params == {"returned": 1, "cap": 12}

    # 3. Empty-years response also carries policy disclaimers and scopeLabel with 0 upstream calls.
    res_empty = await inv_svc.search(
        make_slug="wave1demo",
        model_slug="legacy-ev",
        zip_code="90210",
        radius=25,
        request_id="req-3",
    )
    assert res_empty.response.meta.disclaimers == meta.disclaimers
    assert res_empty.response.meta.scope_label == meta.scope_label

    # 4. VIN detail preserves policy attribution and merges windowSticker + dealerVehiclePage + onlineSales.
    detail = await vin_svc.get_detail(
        make_slug="wave1demo",
        vin="1W1EV000000000001",
        raw_ref=None,
        request_id="req-4",
    )
    assert (
        detail.response.links.window_sticker
        == "https://wave1.example/stickers/1W1EV000000000001.pdf"
    )
    assert detail.response.links.dealer_vehicle_page == "https://dealer.wave1.example/vdp/1"
    assert (
        detail.response.links.online_sales == "https://buy.wave1.example/checkout/1W1EV000000000001"
    )
    assert detail.response.listing.attribution is not None
    assert (
        detail.response.listing.attribution.disclaimer
        == "Dealer sets actual price. Excludes tax, title, and license."
    )
    assert detail.response.listing.attribution.source_label is None
    assert observed_timeouts[-1] == 11.0
