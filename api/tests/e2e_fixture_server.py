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

"""Deterministic offline fixture-backed EVFinder server for Playwright E2E tests.

Runs the real FastAPI app (serving the built web bundle + real catalog + registered adapters) backed
by the shared ``CassetteTransport`` and a fixed UTC clock, with zero live upstream requests.
Each make plugs its offline cassette handler into ``E2E_ROUTE_REGISTRARS`` in one line.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import uvicorn

_API_DIR = Path(__file__).resolve().parents[1]
if str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from evfinder.adapters.detail_ref import encode_detail_ref
from evfinder.app import create_app
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.circuit_breaker import CircuitBreaker
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.e2e_genesis import register_genesis_e2e_routes
from tests.support.e2e_kia import register_kia_e2e_routes
from tests.support.euro_cassettes import (
    register_audi_e2e_routes,
    register_bmw_e2e_routes,
    register_mercedes_benz_e2e_routes,
    register_subaru_e2e_routes,
    register_volkswagen_e2e_routes,
)
from tests.support.ford_fixture import register_ford_e2e_routes
from tests.support.gm_cassettes import (
    register_cadillac_e2e_routes,
    register_chevrolet_e2e_routes,
    register_gmc_e2e_routes,
)
from tests.support.honda_cassettes import register_honda_e2e_routes
from tests.support.lucid_cassettes import register_lucid_e2e_routes
from tests.support.mini_cassettes import register_mini_e2e_routes
from tests.support.nissan_cassettes import register_nissan_e2e_routes
from tests.support.rivian_cassettes import register_rivian_e2e_routes
from tests.support.volvo_cassettes import register_volvo_e2e_routes

_REPO_ROOT = _API_DIR.parent

FIXED_NOW = datetime(2026, 12, 7, 15, 0, 0, tzinfo=UTC)


def _synthesize_hyundai_detail(template: dict[str, Any], vin: str, item: dict[str, Any]) -> bytes:
    """Merge inventory item attributes into the scrubbed Hyundai detail template."""
    doc = copy.deepcopy(template)
    veh = doc["data"][0]["vehicle"][0]
    veh["vin"] = vin
    if item.get("modelYear"):
        veh["modelYear"] = item["modelYear"]
    if item.get("trim"):
        veh["trimDesc"] = item["trim"]
    if item.get("msrp"):
        veh["msrp"] = item["msrp"]
    if item.get("dealerInternetPrice"):
        veh["DealerPrice"] = item["dealerInternetPrice"]
    if item.get("exteriorColor"):
        veh["extColorDesc"] = item["exteriorColor"]
    if item.get("interiorColor"):
        veh["intColorDesc"] = item["interiorColor"]
    if item.get("sapModelName"):
        veh["modelNm"] = item["sapModelName"]
    if item.get("drivetrain"):
        veh["drivetrainDesc"] = item["drivetrain"]
    if item.get("dealerCode"):
        veh["dealerCd"] = item["dealerCode"]
    if item.get("inventoryStatusCode"):
        veh["inventoryStatus"] = item["inventoryStatusCode"]
    dealer = doc["data"][0]["dealer"][0]
    if item.get("dealerCode"):
        dealer["dealerCd"] = item["dealerCode"]
    if item.get("dealerName"):
        dealer["dealerNm"] = item["dealerName"]
    return json.dumps(doc).encode("utf-8")


def register_hyundai_e2e_routes(transport: CassetteTransport) -> None:
    """Register scrubbed offline Hyundai search and VIN detail cassettes on ``transport``."""
    p1_raw = read_cassette("hyundai", "ioniq5_90210_p1.json")
    p2_raw = read_cassette("hyundai", "ioniq5_90210_p2.json")
    metro_raw: dict[str, bytes] = {
        zip_code: read_cassette("hyundai", f"ioniq5_{zip_code}_p1.json")
        for zip_code in ("10001", "60601", "33101")
    }
    empty_raw = read_cassette("hyundai", "ioniq5_empty.json")
    vin_template: dict[str, Any] = json.loads(
        read_cassette("hyundai", "ioniq5_vin_detail.json").decode("utf-8")
    )
    vin_not_found_raw = read_cassette("hyundai", "ioniq5_vin_not_found.json")
    ioniq9_template: dict[str, Any] = json.loads(
        read_cassette("hyundai", "ioniq9_vin_detail.json").decode("utf-8")
    )
    ioniq5n_raw = read_cassette("hyundai", "ioniq5n_10001_p1.json")
    ioniq9_pages: dict[str, tuple[bytes, ...]] = {
        "90210": (
            read_cassette("hyundai", "ioniq9_90210_p1.json"),
            read_cassette("hyundai", "ioniq9_90210_p2.json"),
        ),
        **{
            zip_code: (read_cassette("hyundai", f"ioniq9_{zip_code}_p1.json"),)
            for zip_code in ("10001", "60601", "33101")
        },
    }

    by_vin: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for template, raws in (
        (vin_template, (p1_raw, p2_raw, *metro_raw.values(), ioniq5n_raw)),
        (ioniq9_template, tuple(page for pages in ioniq9_pages.values() for page in pages)),
    ):
        for raw in raws:
            parsed = json.loads(raw.decode("utf-8"))
            for item in parsed.get("data", {}).get("items", []):
                vin = str(item.get("vin") or "").upper()
                if vin:
                    by_vin[vin] = (item, template)

    # Deterministic E2E outage sentinels (ZIP 99950 inventory 503, VIN KM8KRDDF0SU000503 detail 503).
    transport.inject_fault(
        "status",
        host="papp-bsi-api.hyundaiusa.com",
        status_code=503,
        predicate=lambda req: str((req.json_body or {}).get("zipCode") or "") == "99950",
        detail="Simulated upstream outage for E2E",
    )
    transport.inject_fault(
        "status",
        host="www.hyundaiusa.com",
        path_contains="vehicleDetails.vin.json",
        status_code=503,
        predicate=lambda req: (
            str((req.params or {}).get("vin") or "").upper() == "KM8KRDDF0SU000503"
        ),
        detail="Simulated VIN detail outage",
    )

    def _hyundai_search(request: UpstreamRequest) -> UpstreamResponse:
        body = request.json_body or {}
        zip_code = str(body.get("zipCode") or "")
        page = int(body.get("page") or 1)
        models = body.get("modelName")
        model_code = (
            str(models[0].get("code") or "")
            if isinstance(models, list) and models and isinstance(models[0], dict)
            else ""
        )
        if zip_code == "00501" or (model_code and model_code not in ("5004", "5008", "7004")):
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=empty_raw,
            )
        # IONIQ 5 N (5008): the single recorded MY2026 unit near New York only.
        # IONIQ 9 (7004): recorded metros; 90210 spans two result pages.
        if model_code in ("5008", "7004"):
            if model_code == "5008":
                pages: tuple[bytes, ...] = (ioniq5n_raw,) if zip_code == "10001" else ()
            else:
                pages = ioniq9_pages.get(zip_code, ())
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=pages[page - 1] if 1 <= page <= len(pages) else empty_raw,
            )
        if zip_code in metro_raw:
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=metro_raw[zip_code],
            )
        raw = p2_raw if page >= 2 else p1_raw
        return UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=raw,
        )

    def _hyundai_detail(request: UpstreamRequest) -> UpstreamResponse:
        params = request.params or {}
        if not request.headers.get("Referer", "").startswith(
            "https://www.hyundaiusa.com/us/en/inventory-search/details?"
        ):
            # Upstream rejects detail lookups lacking the declared details-page Referer.
            return UpstreamResponse(
                status_code=403,
                headers={"content-type": "text/html; charset=UTF-8"},
                body=b"<html><head><title>Access Denied</title></head><body>403</body></html>",
            )
        vin = str(params.get("vin") or "").upper()
        recorded = {"7YAKR4DA8VY083865": vin_template, "7YAMTFS35TY009911": ioniq9_template}.get(
            vin
        )
        if recorded is not None:
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=json.dumps(recorded).encode("utf-8"),
            )
        inv_entry = by_vin.get(vin)
        if inv_entry is not None:
            inv_item, inv_template = inv_entry
            return UpstreamResponse(
                status_code=200,
                headers={"content-type": "application/json"},
                body=_synthesize_hyundai_detail(inv_template, vin, inv_item),
            )
        return UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=vin_not_found_raw,
        )

    transport.register_handler("papp-bsi-api.hyundaiusa.com", _hyundai_search, make="hyundai")
    transport.register_handler(
        lambda req: "vehicleDetails.vin.json" in req.url,
        _hyundai_detail,
        make="hyundai",
    )


# Each make appends its `register_<make>_e2e_routes` function here.
E2E_ROUTE_REGISTRARS: tuple[Callable[[CassetteTransport], None], ...] = (
    register_audi_e2e_routes,
    register_bmw_e2e_routes,
    register_cadillac_e2e_routes,
    register_chevrolet_e2e_routes,
    register_ford_e2e_routes,
    register_genesis_e2e_routes,
    register_gmc_e2e_routes,
    register_honda_e2e_routes,
    register_hyundai_e2e_routes,
    register_kia_e2e_routes,
    register_lucid_e2e_routes,
    register_mercedes_benz_e2e_routes,
    register_mini_e2e_routes,
    register_nissan_e2e_routes,
    register_rivian_e2e_routes,
    register_subaru_e2e_routes,
    register_volkswagen_e2e_routes,
    register_volvo_e2e_routes,
)


def build_fixture_transport() -> CassetteTransport:
    """Build the shared offline ``CassetteTransport`` wired with every registered E2E make."""
    transport = CassetteTransport()
    for registrar in E2E_ROUTE_REGISTRARS:
        registrar(transport)
    return transport


def build_fixture_app(host: str = "127.0.0.1", port: int = 18765):
    web_dir = _REPO_ROOT / "web" / "build"
    if not (web_dir / "index.html").is_file():
        raise FileNotFoundError(
            f"Built web bundle not found at {web_dir / 'index.html'}. "
            "Run `cd web && npm run build` before starting the E2E fixture server."
        )
    settings = Settings(
        env="test",
        version="2.0.0-e2e",
        catalog_dir=_REPO_ROOT / "catalog",
        web_dir=web_dir,
        edge_auth_enabled=False,
        site_origin=f"http://{host}:{port}",
        analytics_host="https://plausible.io",
        rate_limit_per_minute=100_000,
        rate_limit_burst=100_000,
    )
    clock = FixedClock(FIXED_NOW)
    app = create_app(
        settings=settings,
        clock=clock,
        transport=build_fixture_transport(),
    )
    # FixedClock never advances past the 60s recovery window, so 5 outage-sentinel requests across
    # parallel workers or --repeat-each runs would permanently wedge a make's circuit breaker.
    for make in app.state.container.catalog.makes:
        app.state.container.breakers[make.slug] = CircuitBreaker(
            clock=clock,
            failure_threshold=100_000,
        )
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run offline E2E fixture server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18765)
    args = parser.parse_args()
    app = build_fixture_app(host=args.host, port=args.port)
    # Pre-cache the cold standalone Window Sticker VIN before any parallel worker runs an inventory
    # search, keeping visual.spec.ts deterministic regardless of Playwright worker ordering.
    standalone_ref = encode_detail_ref(model_slug="ioniq-5", model_year=2027, dealer_code="CA393")
    asyncio.run(
        app.state.container.vin_detail_service.get_detail(
            make_slug="hyundai",
            vin="7YAKR4DA8VY083865",
            raw_ref=standalone_ref,
            request_id="e2e-standalone-prewarm",
        )
    )
    uvicorn.run(app, host=args.host, port=args.port, ws="none", log_level="warning")


if __name__ == "__main__":
    main()
