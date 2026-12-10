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

"""Health and version routes (API-008, OPS-001)."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from evfinder.schemas.models import VersionResponse
from evfinder.upstream.types import UpstreamTransport


def build_health_router(*, version: str, transport: UpstreamTransport) -> APIRouter:
    router = APIRouter()

    @router.get("/api/liveness")
    async def liveness() -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content={"status": "ok"},
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/api/readiness")
    async def readiness() -> JSONResponse:
        if not transport.is_ready():
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable"},
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            status_code=200,
            content={"status": "ok"},
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/api/version")
    async def api_version() -> JSONResponse:
        return JSONResponse(
            status_code=200,
            content=VersionResponse(api_version=version).model_dump(by_alias=True),
            headers={"Cache-Control": "no-store"},
        )

    return router
