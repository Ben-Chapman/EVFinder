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

"""Cadillac-specific ASGI integration over offline GM AEC cassettes ([MFR-CAD], [UPS-007], [UPS-008], [CAT-001])."""

from __future__ import annotations

from typing import Any

from tests.conftest import schema_validator
from tests.support.gm_cassettes import CADILLAC_CASSETTES
from tests.support.gm_harness import body_of, gm_harness

LYRIQ_VIN = "1GYKPURK5VZ305779"
LYRIQ_V_VIN = "1GYXPZRL0VZ600297"
RECALLED_LYRIQ_V_VINS = {"1GYXPZRL4TZ601255", "1GYXPZRL8TZ600853"}


async def test_lyriq_and_lyriq_v_are_disjoint_aec_partitions(api_schema: dict[str, Any]) -> None:
    """AEC files LYRIQ-V under model `lyriq`; only the series filter separates the two slugs."""
    validator = schema_validator(api_schema, "InventoryResponse")
    async with gm_harness(CADILLAC_CASSETTES) as h:
        lyriq = (await h.client.get("/api/v1/inventory/cadillac/lyriq?zip=90210&radius=250")).json()
        lyriq_v = (
            await h.client.get("/api/v1/inventory/cadillac/lyriq-v?zip=90210&radius=250")
        ).json()
        validator.validate(lyriq)
        validator.validate(lyriq_v)
        assert {v["model"] for v in lyriq["vehicles"]} == {"LYRIQ"}
        assert {v["model"] for v in lyriq_v["vehicles"]} == {"LYRIQ-V"}
        assert not {v["vin"] for v in lyriq["vehicles"]} & {v["vin"] for v in lyriq_v["vehicles"]}

        search_filters = [
            {k: v for k, v in body_of(r)["filters"].items() if k not in {"year", "geo"}}
            for r in h.searches("cadillac")
        ]
        assert {"model": {"values": ["lyriq"]}, "vehicleCategory": {"values": ["EV"]}} in [
            {k: v for k, v in f.items() if k != "vehicleType"} for f in search_filters
        ]
        assert {
            "model": {"values": ["lyriq"]},
            "series": {"values": ["V-Series"]},
            "vehicleCategory": {"values": ["EV"]},
        } in search_filters


async def test_v_series_detail_resolves_lyriq_v_without_a_ref(api_schema: dict[str, Any]) -> None:
    """A standalone `?vin=` link names the V-Series slug from the payload, not `lyriq`."""
    async with gm_harness(CADILLAC_CASSETTES) as h:
        res = await h.client.get(f"/api/v1/vin/cadillac/{LYRIQ_V_VIN}")
        assert res.status_code == 200
        schema_validator(api_schema, "VinDetailResponse").validate(res.json())
        listing = res.json()["listing"]
        assert (listing["modelSlug"], listing["model"], listing["trim"]) == (
            "lyriq-v",
            "LYRIQ-V",
            "V-Series",
        )
        assert h.transport.call_count(make="cadillac") == 1


async def test_single_page_result_still_resolves_facet_colors(api_schema: dict[str, Any]) -> None:
    """Legacy skipped facets for <= 20 results; the adapter always fetches them."""
    async with gm_harness(CADILLAC_CASSETTES) as h:
        res = await h.client.get("/api/v1/inventory/cadillac/escalade-iql?zip=90210&radius=100")
        assert res.status_code == 200
        data = res.json()
        schema_validator(api_schema, "InventoryResponse").validate(data)
        assert len(data["vehicles"]) == data["meta"]["totalReported"] == 20
        assert all(v["exteriorColor"] and v["interiorColor"] for v in data["vehicles"])
        assert len(h.facets("cadillac")) == 1
        assert h.transport.call_count(make="cadillac") == 2


async def test_recalled_lyriq_v_units_are_served_unlabelled(api_schema: dict[str, Any]) -> None:
    """UPS-008: legacy excluded recalled units; they are now kept with no recall state."""
    async with gm_harness(CADILLAC_CASSETTES) as h:
        res = await h.client.get("/api/v1/inventory/cadillac/lyriq-v?zip=90210&radius=250")
        data = res.json()
        schema_validator(api_schema, "InventoryResponse").validate(data)
        assert {v["vin"] for v in data["vehicles"]} >= RECALLED_LYRIQ_V_VINS
        assert all(
            v["availability"]["label"] == "Check With Dealer"
            for v in data["vehicles"]
            if v["vin"] in RECALLED_LYRIQ_V_VINS
        )
        assert "recall" not in res.text.lower()
