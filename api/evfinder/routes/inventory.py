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

"""GET /api/v1/inventory/{make}/{model} route (API-001, API-002, API-003, API-006)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from evfinder.clock import Clock
from evfinder.core.errors import request_id_for
from evfinder.core.http_cache import cached_json_response
from evfinder.core.validation import validate_radius, validate_zip
from evfinder.services.inventory import InventoryService


def build_inventory_router(
    *, service: InventoryService, clock: Clock, max_radius: int
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/v1/inventory/{make}/{model}")
    async def get_inventory(request: Request, make: str, model: str) -> Response:
        # API-002: reject unknown/cross-make/retired models with 404 before query validation.
        service.lookup_make_model(make, model)
        raw_zip = request.query_params.get("zip")
        raw_radius = request.query_params.get("radius")
        zip_code = validate_zip(raw_zip)
        radius = validate_radius(raw_radius, max_radius=max_radius)

        result = await service.search(
            make_slug=make,
            model_slug=model,
            zip_code=zip_code,
            radius=radius,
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
