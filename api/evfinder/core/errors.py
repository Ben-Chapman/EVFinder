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

"""Standard API error envelope and FastAPI exception handlers (API-005)."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from evfinder.schemas.models import ErrorBody, ErrorEnvelope

_log = logging.getLogger("evfinder.errors")

_STATUS_CODES: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "The request is malformed."),
    403: ("FORBIDDEN", "Access is forbidden."),
    404: ("NOT_FOUND", "The requested resource was not found."),
    405: ("METHOD_NOT_ALLOWED", "The HTTP method is not allowed for this route."),
    413: ("PAYLOAD_TOO_LARGE", "The request body exceeds the maximum allowed size."),
    422: ("VALIDATION_ERROR", "One or more request parameters are invalid."),
    429: ("RATE_LIMITED", "Too many requests. Please try again shortly."),
    502: ("UPSTREAM_ERROR", "The manufacturer inventory service returned an error."),
    503: ("SERVICE_UNAVAILABLE", "This service is temporarily unavailable."),
    504: ("UPSTREAM_TIMEOUT", "The manufacturer inventory service timed out."),
}


class ApiError(Exception):
    """Domain error mapped directly to an API-005 error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        detail: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail
        self.headers = headers


def request_id_for(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    return str(rid) if rid else "unknown"


def make_error_response(
    *,
    request_id: str,
    status_code: int,
    code: str,
    message: str,
    detail: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = ErrorEnvelope(
        error=ErrorBody(code=code, message=message, detail=detail, request_id=request_id)
    ).model_dump(by_alias=True)
    merged_headers = {"Cache-Control": "no-store", "X-Request-Id": request_id}
    if headers:
        merged_headers.update(headers)
    return JSONResponse(status_code=status_code, content=body, headers=merged_headers)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return make_error_response(
            request_id=request_id_for(request),
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            detail=exc.detail,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {
                "field": ".".join(str(part) for part in err.get("loc", ())),
                "message": str(err.get("msg", "Invalid value")),
            }
            for err in exc.errors()
        ]
        return make_error_response(
            request_id=request_id_for(request),
            status_code=422,
            code="VALIDATION_ERROR",
            message="One or more request parameters are invalid.",
            detail={"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, default_message = _STATUS_CODES.get(
            exc.status_code, ("HTTP_ERROR", "The request could not be completed.")
        )
        return make_error_response(
            request_id=request_id_for(request),
            status_code=exc.status_code,
            code=code,
            message=default_message,
            headers=dict(exc.headers) if exc.headers else None,
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        rid = request_id_for(request)
        _log.exception("unhandled_exception request_id=%s", rid, exc_info=exc)
        return make_error_response(
            request_id=rid,
            status_code=500,
            code="INTERNAL_ERROR",
            message="An unexpected error occurred.",
        )
