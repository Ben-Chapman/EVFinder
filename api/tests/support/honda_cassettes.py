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

"""Offline cassette routing for Honda (``automobiles.honda.com`` inventoryAndDealers).

Shared by the integration tests and the offline E2E fixture server. 90210 replays the recorded
2026 and 2025 Prologue stock; any other ZIP replays the recorded empty (Alaska, one far dealer)
answer.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from evfinder.upstream.types import UpstreamRequest, UpstreamResponse
from tests.support.cassettes import CassetteTransport, read_cassette
from tests.support.euro_cassettes import json_response

HONDA_HOST = "automobiles.honda.com"
#: ZIP whose inventoryAndDealers GET returns a deterministic upstream 503 (E2E outage sentinel).
#: 99950 is kept for Honda's recorded empty-state cassette (``prologue_2026_99950_empty.json``).
HONDA_OUTAGE_ZIP = "99929"
_STOCK_90210 = {"2026": "prologue_2026_90210.json", "2025": "prologue_2025_90210.json"}
_EMPTY = "prologue_2026_99950_empty.json"


def register_honda_routes(transport: CassetteTransport) -> None:
    """Route Honda inventoryAndDealers GETs to the scrubbed Honda cassettes."""

    def handler(req: UpstreamRequest) -> UpstreamResponse:
        path = urlsplit(req.url).path
        if not path.endswith("/platform/api/v3/inventoryAndDealers"):
            raise ValueError(f"Unexpected Honda route: {path}")
        params = req.params or {}
        if params.get("zipCode") != "90210":
            return json_response(read_cassette("honda", _EMPTY))
        name = _STOCK_90210.get(params.get("modelYear", ""))
        if name is None:
            return json_response(read_cassette("honda", _EMPTY))
        return json_response(read_cassette("honda", name))

    transport.register_handler(HONDA_HOST, handler, make="honda")


def register_honda_e2e_routes(transport: CassetteTransport) -> None:
    """E2E fixture-server registrar for Honda (see ``E2E_ROUTE_REGISTRARS``)."""
    # Deterministic E2E outage sentinel (ZIP 99929 inventory 503).
    transport.inject_fault(
        "status",
        host=HONDA_HOST,
        path_contains="/platform/api/v3/inventoryAndDealers",
        status_code=503,
        predicate=lambda req: str((req.params or {}).get("zipCode") or "") == HONDA_OUTAGE_ZIP,
        detail="Simulated Honda upstream outage for E2E",
    )
    register_honda_routes(transport)
