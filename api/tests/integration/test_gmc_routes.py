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

"""GMC-specific ASGI integration over offline GM AEC cassettes ([MFR-GMC], [UPS-007], [UPS-008], [RES-003])."""

from __future__ import annotations

from typing import Any

from tests.conftest import schema_validator
from tests.support.gm_cassettes import GMC_CASSETTES
from tests.support.gm_harness import body_of, gm_harness

HUMMER_VIN = "1GT4EBDD5TU601848"
RECALLED_SIERRA_VIN = "1GT1ETED6TU409961"


async def test_recalled_sierra_ev_is_served_unlabelled_as_check_with_dealer(
    api_schema: dict[str, Any],
) -> None:
    """UPS-008: a recalled unit stays in the results and carries no recall state."""
    async with gm_harness(GMC_CASSETTES) as h:
        res = await h.client.get("/api/v1/inventory/gmc/sierra-ev?zip=33101&radius=100")
        assert res.status_code == 200
        schema_validator(api_schema, "InventoryResponse").validate(res.json())
        [recalled] = [v for v in res.json()["vehicles"] if v["vin"] == RECALLED_SIERRA_VIN]
        assert recalled["availability"] == {
            "status": "UNKNOWN",
            "label": "Check With Dealer",
            "date": None,
        }
        assert "recall" not in res.text.lower()
        assert "temporarily unavailable" not in res.text.lower()


async def test_hummer_ev_pickup_reports_transit_dates_and_keeps_gmc_in_dealer_names(
    api_schema: dict[str, Any],
) -> None:
    detail_validator = schema_validator(api_schema, "VinDetailResponse")
    async with gm_harness(GMC_CASSETTES) as h:
        data = (
            await h.client.get("/api/v1/inventory/gmc/hummer-ev-pickup?zip=90210&radius=100")
        ).json()
        in_transit = [v for v in data["vehicles"] if v["availability"]["status"] == "IN_TRANSIT"]
        assert len(in_transit) == 10
        assert all(v["availability"]["date"] is not None for v in in_transit)
        assert {v["availability"]["date"] for v in in_transit} <= {
            f"2026-12-{day:02d}" for day in (10, 12, 14, 15, 16, 19, 21, 22)
        }
        # Interior colors come from the year-less facets call, not the static trim table.
        assert {v["interiorColor"] for v in data["vehicles"]} <= {
            "Granite Drift",
            "Stealth Eclipse",
        }
        names = {d["name"] for d in data["dealers"].values()}
        assert "Santa Monica GMC" in names
        assert all("Gmc" not in name for name in names), names

        # Detail is served by AEC on the brand host (legacy cws.gm.com is gone).
        detail = (await h.client.get(f"/api/v1/vin/gmc/{HUMMER_VIN}")).json()
        detail_validator.validate(detail)
        assert detail["listing"]["dealer"]["name"] == "Santa Monica GMC"
        items = {(i["section"], i["label"]): i["value"] for i in detail["items"]}
        assert items[("Drivetrain & range", "EPA Est. Range")] == "318 miles"
        assert items[("Drivetrain & range", "EPA Est. Combined")] == "53 MPGe"
        [request] = h.details("gmc")
        assert body_of(request) == {"vin": HUMMER_VIN, "pricing": {"paymentTypes": ["CASH"]}}
        assert h.transport.call_count(host=GMC_CASSETTES.host) == h.transport.call_count(make="gmc")
