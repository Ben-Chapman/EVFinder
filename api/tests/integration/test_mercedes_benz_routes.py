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

"""Mercedes-Benz ASGI integration tests over offline scrubbed cassettes (CAT-007, UPS-001/003/010)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from evfinder.adapters.mercedes_benz import MercedesBenzAdapter
from evfinder.app import create_app
from evfinder.catalog.loader import load_catalog
from evfinder.clock import FixedClock
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamTimeoutError
from tests.conftest import CATALOG_DIR, make_test_settings
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.catalog_overrides import with_model_disabled
from tests.support.euro_app import FIXED_NOW, asgi_client, build_app, make_web_dir
from tests.support.euro_cassettes import (
    MERCEDES_BENZ_DETAIL_VIN,
    MERCEDES_BENZ_HOST,
    json_response,
    register_mercedes_benz_routes,
)

CLA_90210 = "/api/v1/inventory/mercedes-benz/cla-electric?zip=90210&radius=50"
GLC_90210 = "/api/v1/inventory/mercedes-benz/glc-electric?zip=90210&radius=50"
G580_90210 = "/api/v1/inventory/mercedes-benz/g-580-eq?zip=90210&radius=50"
EQS_90210 = "/api/v1/inventory/mercedes-benz/eqs-sedan?zip=90210&radius=50"
CLA_99701 = "/api/v1/inventory/mercedes-benz/cla-electric?zip=99701&radius=50"

_RECORDER_PATH = Path(__file__).resolve().parents[3] / "scripts" / "record_cassette.py"


def _mb_transport(*, preserve_p2_token: bool = False) -> CassetteTransport:
    transport = CassetteTransport()
    register_mercedes_benz_routes(transport, preserve_p2_token=preserve_p2_token)
    return transport


def _mb_app(transport: CassetteTransport, **kwargs: Any) -> Any:
    return build_app(transport=transport, enable=["mercedes-benz"], **kwargs)


async def test_cursor_pagination_cache_ttl_disclaimer_and_totals_policy() -> None:
    transport = _mb_transport()
    clock = FixedClock(FIXED_NOW)
    app = _mb_app(transport, clock=clock)

    async with asgi_client(app) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()

        # Sequential cursor walk: page 1 -> page 2 via nextPageToken -> 28 unique CLA vehicles.
        reqs = transport.requests_for(host=MERCEDES_BENZ_HOST)
        assert len(reqs) == 2
        assert reqs[0].params is not None and "nextPageToken" not in reqs[0].params
        assert reqs[1].params is not None and "nextPageToken" in reqs[1].params
        assert all(
            (r.params or {}).get("fuelType") == "E"
            and (r.params or {}).get("stockCategory") == "new"
            for r in reqs
        )
        assert all(not {"origin", "referer"} & {h.lower() for h in r.headers} for r in reqs)

        assert body["meta"]["returned"] == len(body["vehicles"]) == 28
        assert body["meta"]["totalsAllowed"] is False
        assert body["meta"]["totalReported"] is None
        assert body["meta"]["disclaimers"] == list(MercedesBenzAdapter.policy.required_disclaimers)
        # 286 total reported at limit=50 -> 6 pages > max_requests_per_search (5) -> PAGE_CAP warning
        assert body["meta"]["complete"] is False
        assert any(w["code"] == "PAGE_CAP" for w in body["meta"]["warnings"])
        assert {v["modelSlug"] for v in body["vehicles"]} == {"cla-electric"}
        assert all(v["attribution"]["disclaimer"] for v in body["vehicles"])
        assert all(v["exteriorSwatchHex"] for v in body["vehicles"] if v["exteriorColor"])
        assert all(v["interiorSwatchHex"] for v in body["vehicles"] if v["interiorColor"])
        assert all(
            v["links"]["dealerVehiclePage"].startswith("https://www.mbusa.com/en/inventory/")
            for v in body["vehicles"]
        )

        # Strict TermsPolicy max_cache_ttl = 900s (15 min)
        assert res.headers["cache-control"] == "public, max-age=900"

        # Same search and smaller radius inside the 50 mi bucket served from cache.
        assert (await client.get(CLA_90210)).status_code == 200
        assert (await client.get(CLA_90210.replace("radius=50", "radius=40"))).status_code == 200
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == 2

        # 901 seconds later re-fetches both pages.
        clock.set(FIXED_NOW + timedelta(seconds=901))
        assert (await client.get(CLA_90210)).status_code == 200
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == 4


async def test_other_recorded_models_empty_search_and_exact_dealer_coords() -> None:
    transport = _mb_transport()
    app = _mb_app(transport)

    async with asgi_client(app) as client:
        for url, expected_slug in (
            (GLC_90210, "glc-electric"),
            (G580_90210, "g-580-eq"),
            (EQS_90210, "eqs-sedan"),
        ):
            res = await client.get(url)
            assert res.status_code == 200, url
            body = res.json()
            assert body["meta"]["returned"] == 14, url
            assert {v["modelSlug"] for v in body["vehicles"]} == {expected_slug}
            # Every vehicle has MSRP populated (including G 580 contactDealerForPrice rows via inventoryPrice fallback)
            assert all(v["msrp"] and v["msrp"] > 0 for v in body["vehicles"]), url
            assert all(v["pricing"]["advertised"] is None for v in body["vehicles"]), url
            for dealer in body["dealers"].values():
                assert dealer["geo"]["precision"] == "EXACT", dealer
                assert dealer["city"] and dealer["state"]
            assert all(
                v["distanceMiles"] is not None and v["distanceMiles"] >= 0 for v in body["vehicles"]
            ), url

        # G 580 cassette spans MY2025, MY2026, MY2027.
        g_body = (await client.get(G580_90210)).json()
        assert {v["modelYear"] for v in g_body["vehicles"]} == {2025, 2026, 2027}

        # Empty 99701 search returns 200 with 0 vehicles.
        empty_res = await client.get(CLA_99701)
        assert empty_res.status_code == 200
        empty_body = empty_res.json()
        assert empty_body["vehicles"] == []
        assert empty_body["meta"]["returned"] == 0
        assert empty_body["meta"]["complete"] is True


async def test_page_two_failure_and_timeout_return_partial_results_with_short_ttl() -> None:
    # 1. HTTP 503 on page 2
    transport_503 = _mb_transport()
    transport_503.inject_fault(
        "status",
        host=MERCEDES_BENZ_HOST,
        status_code=503,
        predicate=lambda r: "nextPageToken" in (r.params or {}),
    )
    app_503 = _mb_app(transport_503)
    async with asgi_client(app_503) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        assert body["meta"]["returned"] == 14
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"

    # 2. Timeout on page 2 counts as failedPages (consistent with _fetch_extra_pages).
    transport_to = _mb_transport()
    orig_send = transport_to.send

    async def _timeout_p2(
        req: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        if "nextPageToken" in (req.params or {}):
            raise UpstreamTimeoutError("Simulated p2 timeout")
        return await orig_send(req, read_timeout=read_timeout)

    transport_to.send = _timeout_p2  # type: ignore[method-assign]
    app_to = _mb_app(transport_to)
    async with asgi_client(app_to) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()
        assert body["meta"]["complete"] is False
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"


async def test_cursor_pagination_5_page_cap_deadline_cancellation_and_p3_payload_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p1_doc = json.loads(read_cassette("mercedes-benz", "cla_electric_90210_p1.json"))
    template_rec = p1_doc["result"]["pagedVehicles"]["records"][0]

    def _page_bytes(page_num: int, next_token: str | None) -> bytes:
        rec = json.loads(json.dumps(template_rec))
        rec["vin"] = f"W1KFJ1DB4VJ09487{page_num}"
        return json.dumps(
            {
                "success": True,
                "status": {"code": 200, "ok": True},
                "result": {
                    "pagedVehicles": {
                        "records": [rec],
                        "paging": {
                            "totalCount": 300,
                            "currentCount": 1,
                            "nextPageToken": next_token,
                        },
                    }
                },
            }
        ).encode("utf-8")

    # 1. 5-page cursor cap (max_requests_per_search = 5) stops at 5 pages and emits PAGE_CAP.
    cap_transport = CassetteTransport()

    def _six_page_handler(req: UpstreamRequest) -> UpstreamResponse:
        tok = (req.params or {}).get("nextPageToken")
        page_num = int(tok.removeprefix("tok-")) if tok else 1
        return json_response(_page_bytes(page_num, f"tok-{page_num + 1}"))

    cap_transport.register_handler(MERCEDES_BENZ_HOST, _six_page_handler, make="mercedes-benz")
    cap_app = _mb_app(cap_transport)
    async with asgi_client(cap_app) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()
        assert cap_transport.call_count(host=MERCEDES_BENZ_HOST) == 5
        assert body["meta"]["returned"] == 5
        assert body["meta"]["complete"] is False
        assert any(w["code"] == "PAGE_CAP" for w in body["meta"]["warnings"])

    # 2. Mid-walk search deadline expiry marks unfetchedPages=1 with short TTL and stops paging.
    deadline_transport = CassetteTransport()
    deadline_transport.register_handler(MERCEDES_BENZ_HOST, _six_page_handler, make="mercedes-benz")
    orig_deadline_send = deadline_transport.send
    loop = asyncio.get_running_loop()
    orig_loop_time = loop.time
    clock_offset = 0.0
    monkeypatch.setattr(loop, "time", lambda: orig_loop_time() + clock_offset)

    async def _deadline_after_p1(
        req: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        nonlocal clock_offset
        resp = await orig_deadline_send(req, read_timeout=read_timeout)
        if "nextPageToken" not in (req.params or {}):
            # Advance monotonic clock past the search deadline as page 1 completes so the cursor
            # walk deterministically hits `remaining <= 0` before sending page 2.
            clock_offset = 5.0
        return resp

    deadline_transport.send = _deadline_after_p1  # type: ignore[method-assign]
    deadline_app = _mb_app(deadline_transport, search_deadline_seconds=1.0)
    async with asgi_client(deadline_app) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()
        assert deadline_transport.call_count(host=MERCEDES_BENZ_HOST) == 1
        assert body["meta"]["complete"] is False
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["unfetchedPages"] == 1
        assert res.headers["cache-control"] == "public, max-age=300"
    monkeypatch.undo()

    # 3. Page 2 HTTP 200 malformed body causes page 3 next_page_request UpstreamPayloadError -> PARTIAL_RESULTS.
    p3_err_transport = CassetteTransport()

    def _malformed_p2_handler(req: UpstreamRequest) -> UpstreamResponse:
        if "nextPageToken" in (req.params or {}):
            return json_response(b"{}")
        return json_response(_page_bytes(1, "tok-2"))

    p3_err_transport.register_handler(
        MERCEDES_BENZ_HOST, _malformed_p2_handler, make="mercedes-benz"
    )
    p3_err_app = _mb_app(p3_err_transport)
    async with asgi_client(p3_err_app) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        body = res.json()
        assert p3_err_transport.call_count(host=MERCEDES_BENZ_HOST) == 2
        assert body["meta"]["returned"] == 1
        assert body["meta"]["complete"] is False
        warning = next(w for w in body["meta"]["warnings"] if w["code"] == "PARTIAL_RESULTS")
        assert warning["params"]["failedPages"] >= 1
        assert res.headers["cache-control"] == "public, max-age=300"

    # 4. Task cancellation during cursor walk propagates CancelledError and releases circuit breaker.
    cancel_transport = CassetteTransport()
    cancel_transport.register_handler(MERCEDES_BENZ_HOST, _six_page_handler, make="mercedes-benz")
    p2_started = asyncio.Event()
    orig_cancel_send = cancel_transport.send

    async def _blocking_p2(
        req: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        if "nextPageToken" in (req.params or {}):
            p2_started.set()
            await asyncio.sleep(10.0)
        return await orig_cancel_send(req, read_timeout=read_timeout)

    cancel_transport.send = _blocking_p2  # type: ignore[method-assign]
    cancel_app = _mb_app(cancel_transport)
    inv_service = cancel_app.state.container.inventory_service
    task = asyncio.create_task(
        inv_service.search(
            make_slug="mercedes-benz",
            model_slug="cla-electric",
            zip_code="90210",
            radius=50,
            request_id="req-cancel-cursor",
        )
    )
    await asyncio.wait_for(p2_started.wait(), timeout=2.0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    breaker = inv_service.breaker_for("mercedes-benz")
    assert breaker.allow_request() is True


async def test_duplicate_cursor_token_breaks_loop_without_exceeding_budget() -> None:
    p1_raw = read_cassette("mercedes-benz", "cla_electric_90210_p1.json")
    transport = CassetteTransport()
    # Always returns page 1 with the exact same nextPageToken (simulates buggy upstream cursor echo).
    transport.register_handler(
        MERCEDES_BENZ_HOST, lambda _r: json_response(p1_raw), make="mercedes-benz"
    )
    app = _mb_app(transport)
    async with asgi_client(app) as client:
        res = await client.get(CLA_90210)
        assert res.status_code == 200
        # Page 1 + page 2 (same token seen on page 2 -> loop breaks instead of spinning to 5 calls!)
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == 2


async def test_phev_rejected_and_maybach_vs_eqs_suv_split_over_route() -> None:
    p1 = json.loads(read_cassette("mercedes-benz", "glc_electric_90210_p1.json"))
    bev_rec = p1["result"]["pagedVehicles"]["records"][0]
    phev_rec = json.loads(json.dumps(bev_rec))
    phev_rec["vin"] = "W1NKM4HB1VA999999"
    phev_rec["fuelType"] = {"id": "PH", "name": "Plug-In Hybrid"}

    eqs_suv_rec = json.loads(json.dumps(bev_rec))
    eqs_suv_rec.update(
        {
            "vin": "4JGDM2EB4VA042292",
            "year": "2027",
            "classId": "EQS",
            "bodyStyleId": "SUV",
            "modelId": "EQS400X4",
            "modelName": "EQS 400 4MATIC SUV",
            "brands": [],
        }
    )
    maybach_rec = json.loads(json.dumps(eqs_suv_rec))
    maybach_rec.update(
        {
            "vin": "4JGDX5FBXSA036466",
            "year": "2025",
            "modelId": "EQS680Z4",
            "modelName": "Mercedes-Maybach EQS 680 SUV",
            "brands": ["MAYBACH"],
        }
    )

    def _handler(req: UpstreamRequest) -> UpstreamResponse:
        params = req.params or {}
        mb_class = params.get("class")
        if mb_class == "GLC":
            recs = [bev_rec, phev_rec]
        elif mb_class == "EQS":
            recs = [eqs_suv_rec, maybach_rec]
        else:
            recs = []
        return json_response(
            json.dumps(
                {
                    "success": True,
                    "status": {"code": 200, "ok": True},
                    "result": {
                        "pagedVehicles": {
                            "records": recs,
                            "paging": {"totalCount": len(recs), "nextPageToken": None},
                        }
                    },
                }
            ).encode("utf-8")
        )

    transport = CassetteTransport()
    transport.register_handler(MERCEDES_BENZ_HOST, _handler, make="mercedes-benz")
    app = _mb_app(transport)

    async with asgi_client(app) as client:
        glc_body = (await client.get(GLC_90210)).json()
        assert [v["vin"] for v in glc_body["vehicles"]] == [bev_rec["vin"]]

        eqs_suv_body = (
            await client.get("/api/v1/inventory/mercedes-benz/eqs-suv?zip=90210&radius=50")
        ).json()
        assert [v["vin"] for v in eqs_suv_body["vehicles"]] == ["4JGDM2EB4VA042292"]

        maybach_body = (
            await client.get("/api/v1/inventory/mercedes-benz/maybach-eqs-suv?zip=90210&radius=50")
        ).json()
        assert [v["vin"] for v in maybach_body["vehicles"]] == ["4JGDX5FBXSA036466"]
        maybach_req = transport.requests_for(host=MERCEDES_BENZ_HOST)[-1]
        assert (maybach_req.params or {}).get("brands") == "MAYBACH"


async def test_challenge_html_and_upstream_error_are_502_and_never_cached() -> None:
    transport = _mb_transport()
    transport.inject_fault("challenge_403", host=MERCEDES_BENZ_HOST, times=1)
    app = _mb_app(transport)

    async with asgi_client(app) as client:
        blocked = await client.get(CLA_90210)
        assert blocked.status_code == 502
        assert blocked.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert "Access Denied" not in blocked.text

        recovered = await client.get(CLA_90210)
        assert recovered.status_code == 200
        assert recovered.json()["meta"]["returned"] == 28

    # Upstream 500 JSON error on search -> 502 no-store
    err_transport = CassetteTransport()
    err_transport.register_handler(
        MERCEDES_BENZ_HOST,
        lambda _r: json_response(
            read_cassette("mercedes-benz", "upstream_error.json"), status_code=500
        ),
        make="mercedes-benz",
    )
    err_app = _mb_app(err_transport)
    async with asgi_client(err_app) as client:
        broken = await client.get(CLA_90210)
        assert broken.status_code == 502
        assert broken.json()["error"]["code"] == "UPSTREAM_ERROR"
        assert broken.headers["cache-control"] == "no-store"


async def test_vin_only_detail_unlisted_404_and_invalid_vin() -> None:
    transport = _mb_transport()
    app = _mb_app(transport)

    async with asgi_client(app) as client:
        res = await client.get(f"/api/v1/vin/mercedes-benz/{MERCEDES_BENZ_DETAIL_VIN}")
        assert res.status_code == 200
        body = res.json()
        assert body["listing"]["modelSlug"] == "cla-electric"
        assert body["listing"]["attribution"]["disclaimer"]
        assert "IMGT=P27" in body["media"]["primary"]["url"]
        assert res.headers["cache-control"] == "public, max-age=900"
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == 1

        # Cached on second call
        assert (
            await client.get(f"/api/v1/vin/mercedes-benz/{MERCEDES_BENZ_DETAIL_VIN}")
        ).status_code == 200
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == 1

        # Unlisted VIN returns 404 VIN_NOT_LISTED (translated from MBUSA's HTTP 500 JSON envelope)
        unlisted = await client.get("/api/v1/vin/mercedes-benz/W1KFJ1DBXVJ999999")
        assert unlisted.status_code == 404
        assert unlisted.json()["error"]["code"] == "VIN_NOT_LISTED"
        assert unlisted.headers["cache-control"] == "no-store"

        # Invalid VIN rejected at 422 before hitting upstream
        calls = transport.call_count(host=MERCEDES_BENZ_HOST)
        assert (await client.get("/api/v1/vin/mercedes-benz/SHORTVIN")).status_code == 422
        assert transport.call_count(host=MERCEDES_BENZ_HOST) == calls


async def test_csp_includes_mercedes_media_host_and_disabled_model_is_503(tmp_path: Path) -> None:
    transport = _mb_transport()
    app = build_app(transport=transport, web_dir=make_web_dir(tmp_path))

    async with asgi_client(app) as client:
        csp = (await client.get("/")).headers["content-security-policy"]
        img_src = next(p for p in csp.split("; ") if p.startswith("img-src ")).split()[1:]
        assert "https://media.oneweb.mercedes-benz.com" in img_src

    disabled_cat = with_model_disabled(load_catalog(CATALOG_DIR), "mercedes-benz", "glb-electric")
    disabled_app = create_app(
        settings=make_test_settings(),
        catalog=disabled_cat,
        clock=FixedClock(FIXED_NOW),
        transport=transport,
    )
    async with asgi_client(disabled_app) as client:
        res = await client.get("/api/v1/inventory/mercedes-benz/glb-electric?zip=90210&radius=25")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "MODEL_DISABLED"
        assert transport.call_count() == 0


async def test_record_cassette_cursor_pages_for_mercedes_benz(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("record_cassette_mb_test", _RECORDER_PATH)
    assert spec is not None and spec.loader is not None
    rec = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rec
    spec.loader.exec_module(rec)

    transport = _mb_transport()
    adapter = MercedesBenzAdapter()
    cat = load_catalog(CATALOG_DIR)
    model = cat.model("mercedes-benz", "cla-electric")
    assert model is not None
    reqs = rec.build_adapter_record_requests(
        adapter=adapter,
        make_slug="mercedes-benz",
        model_slug="cla-electric",
        zip_code="90210",
        radius_mi=50,
        catalog_dir=CATALOG_DIR,
    )
    assert len(reqs) == 1

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    from evfinder.adapters.base import AdapterQuery

    query = AdapterQuery(model=model, years=cat.years_in_window(model), zip="90210", radius_mi=50)
    written = await rec.record_cursor_pages(
        transport=transport,
        adapter=adapter,
        query=query,
        first_request=reqs[0],
        out_path=tmp_path / "cla_electric_90210.json",
        max_pages=3,
        spacing_seconds=2.5,
        sleep_fn=fake_sleep,
        now_fn=lambda: 1000.0,
    )
    assert [p.name for p in written] == [
        "cla_electric_90210_p1.json",
        "cla_electric_90210_p2.json",
    ]
    assert sleeps == [2.5]
    p1_saved = json.loads(written[0].read_text(encoding="utf-8"))
    assert p1_saved["result"]["pagedVehicles"]["paging"]["nextPageToken"]
