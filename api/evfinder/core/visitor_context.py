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

"""ASGI middleware binding the visitor's User-Agent for opted-in adapters (UPS-002, §9 Q42)."""

from __future__ import annotations

from starlette.types import ASGIApp, Receive, Scope, Send

from evfinder.upstream.visitor import bind_visitor_user_agent


class VisitorUserAgentMiddleware:
    """Binds only the incoming ``User-Agent`` header; no other request data is captured."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = next((v for k, v in scope.get("headers", ()) if k.lower() == b"user-agent"), None)
        with bind_visitor_user_agent(None if raw is None else raw.decode("latin-1")):
            await self.app(scope, receive, send)
