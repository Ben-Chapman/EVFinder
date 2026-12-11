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

"""POST /api/v1/client-errors ingestion route (API-009, MSG-003, NFR-004)."""

from __future__ import annotations

import inspect
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from evfinder.core.errors import ApiError, request_id_for
from evfinder.core.observability import emit_event
from evfinder.schemas.models import ClientErrorAccepted, ClientErrorIn

_log = logging.getLogger("evfinder.client_errors")
MAX_BODY_BYTES = 8 * 1024
_ZIP_PARAM_RE = re.compile(r"(\bzip(?:code)?=)(\d{3})\d{2}\b", re.IGNORECASE)

ErrorSink = Callable[[dict[str, Any]], Any | Awaitable[Any]]


def scrub_zip_in_text(text: str) -> str:
    """NFR-004: strip full ZIP codes to ZIP3 prefixes in client error payloads."""
    return _ZIP_PARAM_RE.sub(r"\g<1>\g<2>xx", text)


async def _forward_safely(sink: ErrorSink, payload: dict[str, Any], *, version: str) -> None:
    try:
        outcome = sink(payload)
        if inspect.isawaitable(outcome):
            await outcome
    except Exception as exc:  # noqa: BLE001 - API-009: sink failure must never fail request
        emit_event(
            "client_error_sink_failed",
            version=version,
            severity="WARNING",
            logger=_log,
            error=type(exc).__name__,
        )


def build_client_errors_router(*, version: str, sink: ErrorSink | None = None) -> APIRouter:
    router = APIRouter()

    def _default_sink(record: dict[str, Any]) -> None:
        emit_event(
            "client_error",
            version=version,
            severity="ERROR",
            logger=_log,
            **record,
        )

    active_sink = sink or _default_sink

    @router.post("/api/v1/client-errors", status_code=202)
    async def post_client_error(request: Request, background: BackgroundTasks) -> JSONResponse:
        # API-009 / NFR-002: enforce 8 KB cap incrementally without buffering unbounded bodies.
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > MAX_BODY_BYTES:
                    raise ApiError(
                        413,
                        "PAYLOAD_TOO_LARGE",
                        "Client error payload exceeds the 8 KB limit.",
                    )
            except ValueError:
                pass

        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > MAX_BODY_BYTES:
                raise ApiError(
                    413,
                    "PAYLOAD_TOO_LARGE",
                    "Client error payload exceeds the 8 KB limit.",
                )
        raw = bytes(buf)
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "BAD_REQUEST", "Request body must be valid UTF-8 JSON.") from exc

        try:
            parsed = ClientErrorIn.model_validate(decoded)
        except ValidationError as exc:
            fields = [
                {
                    "field": ".".join(str(p) for p in err.get("loc", ())),
                    "message": str(err.get("msg", "Invalid value")),
                }
                for err in exc.errors()
            ]
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Client error payload is missing required fields.",
                detail={"fields": fields},
            ) from exc

        record = {
            "requestId": request_id_for(request),
            "errorMessage": scrub_zip_in_text(parsed.error_message),
            "userAgent": parsed.user_agent,
            "appVersion": parsed.app_version,
        }
        background.add_task(_forward_safely, active_sink, record, version=version)
        return JSONResponse(
            status_code=202,
            content=ClientErrorAccepted().model_dump(by_alias=True),
            headers={"Cache-Control": "no-store"},
        )

    return router
