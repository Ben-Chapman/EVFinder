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

"""ASGI + ``CassetteTransport`` harness and wire assertions for GM AEC integration tests.

Shared by the Chevrolet, GMC and Cadillac route tests (MFR-CHE, MFR-GMC, MFR-CAD, UPS-002/003/011).
The app is built through ``create_app`` with the default registry, so the tests also prove that the
adapters are wired into ``REGISTERED_ADAPTERS`` and that the catalog enables each make.
"""

from __future__ import annotations

import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2
from fastapi import FastAPI
from jsonschema import Draft202012Validator

from evfinder.app import create_app
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.normalize.geo import GeoResolver
from evfinder.upstream.types import UpstreamRequest
from tests.conftest import make_test_settings
from tests.support.cassettes import CassetteTransport
from tests.support.gm_cassettes import GmMakeCassettes, register_gm_make_routes

FIXED_NOW = datetime(2026, 12, 7, 18, 0, 0, tzinfo=UTC)
INVENTORY = "/api/v1/inventory"
VIN = "/api/v1/vin"

# No GM brand has an Overture/override dealer registry yet (scripts/geo/makes.json include=false),
# so AEC dealers (which carry only a ZIP+4) resolve at ZIP-centroid precision (UPS-011).
GM_DEALER_PRECISION = "ZIP"

_FIVE_DIGITS = re.compile(r"\d{5}")
_SHELL = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8" /><!--evf:head--></head>'
    "<body><div></div></body></html>"
)


@dataclass(slots=True)
class GmHarness:
    app: FastAPI
    client: httpx2.AsyncClient
    transport: CassetteTransport
    clock: FixedClock

    def requests(self, make: str, suffix: str) -> list[UpstreamRequest]:
        """Recorded upstream requests for ``make`` whose URL ends with ``suffix`` (call order)."""
        return [r for r in self.transport.requests_for(make=make) if r.url.endswith(suffix)]

    def searches(self, make: str) -> list[UpstreamRequest]:
        return self.requests(make, "/vehicles/search")

    def facets(self, make: str) -> list[UpstreamRequest]:
        return self.requests(make, "/vehicles/facets")

    def details(self, make: str) -> list[UpstreamRequest]:
        return self.requests(make, "/vehicles/detail")


@asynccontextmanager
async def gm_harness(
    *bundles: GmMakeCassettes,
    catalog: Catalog | None = None,
    web_dir: Path | None = None,
    **settings_overrides: Any,
) -> AsyncGenerator[GmHarness]:
    """Build the real app over strict offline cassette routes for ``bundles``."""
    transport = CassetteTransport()
    for bundle in bundles:
        register_gm_make_routes(transport, bundle)
    clock = FixedClock(FIXED_NOW)
    if web_dir is not None:
        settings_overrides["web_dir"] = web_dir
    app = create_app(
        settings=make_test_settings(**settings_overrides),
        catalog=catalog,
        clock=clock,
        transport=transport,
    )
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield GmHarness(app=app, client=client, transport=transport, clock=clock)


def make_web_dir(tmp_path: Path) -> Path:
    """Minimal built-web directory so ``GET /`` serves the SPA shell with the strict CSP."""
    web = tmp_path / "web_build"
    web.mkdir()
    (web / "200.html").write_text(_SHELL, encoding="utf-8")
    (web / "index.html").write_text(_SHELL, encoding="utf-8")
    return web


def assert_aec_request_contract(req: UpstreamRequest, *, program_id: str, client: str) -> None:
    """UPS-002: GM AEC needs its five custom headers and nothing browser-forged."""
    assert req.method == "POST"
    assert urlsplit(req.url).scheme == "https"
    assert req.headers["oemId"] == "GM"
    assert req.headers["programId"] == program_id
    assert req.headers["tenantId"] == "0"
    assert req.headers["dealerId"] == "0"
    assert req.headers["client"] == client
    assert not {k.lower() for k in req.headers} & {
        "user-agent",
        "origin",
        "referer",
        "cookie",
        "authorization",
    }
    assert req.fallback_user_agent is None


def body_of(req: UpstreamRequest) -> dict[str, Any]:
    """The JSON body of a recorded request (all AEC calls are JSON POSTs)."""
    assert req.json_body is not None
    return req.json_body


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def assert_inventory_wire(
    data: dict[str, Any],
    validator: Draft202012Validator,
    *,
    image_hosts: tuple[str, ...],
    geo: GeoResolver,
) -> None:
    """Schema + invariants every GM inventory response must satisfy."""
    validator.validate(data)
    vehicles = data["vehicles"]
    vins = [v["vin"] for v in vehicles]
    assert len(vins) == len(set(vins)), "duplicate VINs across pages"
    assert data["meta"]["returned"] == len(vehicles)
    for v in vehicles:
        assert v["seller"]["type"] == "DEALER"
        assert v["modelYear"] in data["meta"]["years"]
        if v["dealerCode"] is None:
            # CentralStock "Ready To Ship To Dealer" units carry no dealer yet (UI: "Dealer not listed").
            assert v["availability"]["status"] == "IN_TRANSIT"
        else:
            assert v["dealerCode"] in data["dealers"]
        assert v["media"]["hotlinkOnly"] is True
        primary = v["media"]["primary"]
        if primary is not None:
            assert primary["kind"] == "RENDER"
            assert origin_of(primary["url"]) in image_hosts
    for code, dealer in data["dealers"].items():
        assert _FIVE_DIGITS.fullmatch(dealer["zip"]), f"{code}: dealer ZIP must be 5 digits"
        assert dealer.get("address") is None
        centroid = geo.lookup_zip(dealer["zip"])
        assert centroid is not None
        assert dealer["geo"]["precision"] == GM_DEALER_PRECISION
        assert dealer["geo"]["lat"] == centroid.lat
        assert dealer["geo"]["lon"] == centroid.lon
