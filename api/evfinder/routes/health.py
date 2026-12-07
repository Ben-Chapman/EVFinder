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
