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

"""GET /api/v1/vin/{make}/{vin} route (API-001, API-004, API-006)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evfinder.clock import Clock
from evfinder.core.errors import request_id_for
from evfinder.core.http_cache import cached_json_response
from evfinder.core.validation import validate_vin
from evfinder.services.vin_detail import VinDetailService


def build_vin_router(*, service: VinDetailService, clock: Clock) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/vin/{make}/{vin}")
    async def get_vin_detail(
        request: Request, make: str, vin: str, ref: str | None = None
    ) -> Response:
        service.lookup_make(make)
        normalized_vin = validate_vin(vin)
        result = await service.get_detail(
            make_slug=make,
            vin=normalized_vin,
            raw_ref=ref,
            request_id=request_id_for(request),
        )
        body = result.response.model_dump_json(by_alias=True).encode("utf-8")
        return cached_json_response(
            request=request,
            body=body,
            fetched_at=result.fetched_at,
            expires_at=result.expires_at,
            now=clock.now(),
        )

    return router
