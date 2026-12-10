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
