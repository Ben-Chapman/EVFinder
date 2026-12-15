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
"""Honda Prologue inventory routes through the real ASGI app and recorded cassettes."""

from __future__ import annotations

from typing import Any

from evfinder.adapters.honda import HondaAdapter
from evfinder.upstream.types import UpstreamRequest
from tests.support.cassettes import CassetteTransport
from tests.support.euro_app import asgi_client, build_app
from tests.support.honda_cassettes import HONDA_HOST, register_honda_routes

PROLOGUE_25 = "/api/v1/inventory/honda/prologue?zip=90210&radius=25"
PROLOGUE_100 = "/api/v1/inventory/honda/prologue?zip=90210&radius=100"
PROLOGUE_99950 = "/api/v1/inventory/honda/prologue?zip=99950&radius=25"


def _transport() -> CassetteTransport:
    transport = CassetteTransport()
    register_honda_routes(transport)
    return transport


def _app(transport: CassetteTransport) -> Any:
    return build_app(transport=transport, enable=["honda"])


def _year(req: UpstreamRequest) -> str:
    return (req.params or {}).get("modelYear", "")


def _fail_year(transport: CassetteTransport, year: str) -> None:
    transport.inject_fault(
        "status",
        host=HONDA_HOST,
        status_code=500,
        as_response=True,
        predicate=lambda r: _year(r) == year,
    )


async def test_search_fans_out_per_model_year_and_enforces_policy() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        res = await client.get(PROLOGUE_25)
    assert res.status_code == 200
    body = res.json()
    reqs = transport.requests_for(host=HONDA_HOST)
    assert [_year(r) for r in reqs] == ["2026", "2025"]
    assert all(r.method == "GET" and r.forward_user_agent is True for r in reqs)
    assert all(not {"origin", "referer"} & {h.lower() for h in r.headers} for r in reqs)
    meta = body["meta"]
    assert meta["disclaimers"] == list(HondaAdapter.policy.required_disclaimers)
    assert meta["returned"] == len(body["vehicles"]) > 0
    assert meta["totalsAllowed"] is True
    assert res.headers["cache-control"] == "public, max-age=3600"
    assert {v["modelSlug"] for v in body["vehicles"]} == {"prologue"}
    assert all(v["media"]["hotlinkOnly"] for v in body["vehicles"])
    assert all(v["distanceMiles"] <= 25 for v in body["vehicles"])


async def test_uncapped_radius_is_window_capped_without_a_total() -> None:
    async with asgi_client(_app(_transport())) as client:
        near = (await client.get(PROLOGUE_25)).json()
        wide = (await client.get(PROLOGUE_100)).json()
    assert not [w for w in near["meta"]["warnings"] if w["code"] == "UPSTREAM_WINDOW_CAP"]
    assert near["meta"]["totalReported"] == near["meta"]["returned"]
    assert [w["code"] for w in wide["meta"]["warnings"]] == ["UPSTREAM_WINDOW_CAP"]
    assert wide["meta"]["totalReported"] is None
    assert wide["meta"]["complete"] is False


async def test_a_failing_later_year_is_a_partial_result() -> None:
    transport = _transport()
    _fail_year(transport, "2025")
    async with asgi_client(_app(transport)) as client:
        res = await client.get(PROLOGUE_25)
    assert res.status_code == 200
    body = res.json()
    assert body["vehicles"]
    assert "PARTIAL_RESULTS" in [w["code"] for w in body["meta"]["warnings"]]
    assert body["meta"]["complete"] is False


async def test_a_failing_first_year_is_a_502_and_is_not_cached() -> None:
    transport = _transport()
    _fail_year(transport, "2026")
    async with asgi_client(_app(transport)) as client:
        res = await client.get(PROLOGUE_25)
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"
        await client.get(PROLOGUE_25)
    assert len([r for r in transport.requests_for(host=HONDA_HOST) if _year(r) == "2026"]) >= 2


async def test_a_zip_with_no_dealer_in_range_is_an_empty_200() -> None:
    async with asgi_client(_app(_transport())) as client:
        res = await client.get(PROLOGUE_99950)
    assert res.status_code == 200
    body = res.json()
    assert body["vehicles"] == []
    assert body["meta"]["returned"] == 0


async def test_vin_page_is_answered_only_from_the_search_snapshot() -> None:
    transport = _transport()
    async with asgi_client(_app(transport)) as client:
        cold = await client.get("/api/v1/vin/honda/3GPKHWRM6TS516580")
        assert cold.status_code == 404
        assert cold.json()["error"]["code"] == "VIN_UNRESOLVABLE"
        assert transport.call_count(host=HONDA_HOST) == 0

        vin = (await client.get(PROLOGUE_25)).json()["vehicles"][0]["vin"]
        calls = transport.call_count(host=HONDA_HOST)
        warm = await client.get(f"/api/v1/vin/honda/{vin}")
        assert warm.status_code == 200
        assert warm.json()["listing"]["vin"] == vin
        assert transport.call_count(host=HONDA_HOST) == calls

        assert (await client.get("/api/v1/vin/honda/SHORTVIN")).status_code == 422
        assert transport.call_count(host=HONDA_HOST) == calls


async def test_akamai_block_page_is_a_502_and_is_not_cached() -> None:
    transport = _transport()
    transport.inject_fault(
        "challenge_403",
        host=HONDA_HOST,
        body=(
            b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n \n"
            b"You don't have permission to access the requested URL on this server.\n<P>\n"
            b"Reference&#32;&#35;18&#46;1a2b3c4d&#46;1700000000&#46;abcdef\n</BODY>\n</HTML>\n"
        ),
        headers={"server": "AkamaiGHost", "content-type": "text/html"},
    )
    async with asgi_client(_app(transport)) as client:
        res = await client.get(PROLOGUE_25)
        assert res.status_code == 502
        assert res.headers["cache-control"] == "no-store"
        body = res.json()
        assert body["error"]["code"] == "UPSTREAM_ERROR"
        assert "vehicles" not in body
        calls = transport.call_count(host=HONDA_HOST)
        assert (await client.get(PROLOGUE_25)).status_code == 502
    assert transport.call_count(host=HONDA_HOST) > calls
