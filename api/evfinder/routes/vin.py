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
