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

"""Transport-agnostic upstream request/response types and error hierarchy (UPS-001, UPS-002)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

TrafficPriority = Literal["user", "probe", "panel"]


@dataclass(frozen=True, slots=True)
class UpstreamRequest:
    method: Literal["GET", "POST"]
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] | None = None
    json_body: dict[str, Any] | None = None
    idempotent: bool = True
    fallback_user_agent: str | None = None
    # §9 Q42: send the visitor's User-Agent (or the configured browser UA when no visitor is
    # behind the request) in place of any adapter UA. Only adapters whose TermsPolicy declares
    # ``forward_user_agent`` may set it.
    forward_user_agent: bool = False
    max_retries: int = 1
    priority: TrafficPriority = "user"

    def __post_init__(self) -> None:
        if self.forward_user_agent and self.fallback_user_agent is not None:
            raise ValueError(
                "UpstreamRequest.forward_user_agent and fallback_user_agent are exclusive: a "
                "forwarding request already sends a browser UA from the first attempt."
            )


@dataclass(frozen=True, slots=True)
class UpstreamResponse:
    status_code: int
    headers: dict[str, str]
    body: bytes
    elapsed_ms: float = 0.0
    url: str = ""

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpstreamPayloadError("Upstream returned invalid JSON.") from exc

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class UpstreamError(Exception):
    """Base error for outbound upstream failures."""


class UpstreamTimeoutError(UpstreamError):
    """Raised on connect, read, write, or pool timeout (maps to 504)."""


class UpstreamStatusError(UpstreamError):
    """Raised when an upstream returns an unexpected HTTP status (maps to 502)."""

    def __init__(self, status_code: int, message: str | None = None) -> None:
        self.status_code = status_code
        super().__init__(message or f"Upstream returned HTTP {status_code}.")


class UpstreamPayloadError(UpstreamError):
    """Raised when an upstream response body cannot be parsed or fails schema checks (502)."""


class UpstreamResponseTooLargeError(UpstreamError):
    """Raised when an upstream response exceeds the configured byte cap (502)."""


class CircuitOpenError(UpstreamError):
    """Raised when an adapter's circuit breaker is open (maps to 503)."""


@runtime_checkable
class UpstreamTransport(Protocol):
    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse: ...

    async def close(self) -> None: ...

    def is_ready(self) -> bool: ...
