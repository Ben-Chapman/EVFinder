"""Non-production fault-injection route (API-010)."""

from __future__ import annotations

from fastapi import APIRouter

from evfinder.core.errors import ApiError


def build_faults_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/test/error/{status_code}")
    async def test_error(status_code: int) -> None:
        if not 400 <= status_code <= 599:
            raise ApiError(422, "VALIDATION_ERROR", "Status code must be between 400 and 599.")
        raise ApiError(
            status_code,
            f"TEST_ERROR_{status_code}",
            f"Simulated HTTP {status_code} error.",
        )

    return router
