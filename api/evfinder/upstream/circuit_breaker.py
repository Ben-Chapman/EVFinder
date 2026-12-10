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

"""Per-adapter circuit breaker with injected Clock (NFR-002)."""

from __future__ import annotations

from collections import deque
from typing import Literal

from evfinder.clock import Clock

CircuitState = Literal["closed", "open", "half_open"]


class CircuitBreaker:
    """Opens after ``failure_threshold`` consecutive failures within ``window_seconds``.

    Transitions to ``half_open`` after ``recovery_seconds`` to permit a single probe request:
    success closes the breaker, failure re-opens it immediately.
    """

    def __init__(
        self,
        *,
        clock: Clock,
        failure_threshold: int = 5,
        window_seconds: float = 60.0,
        recovery_seconds: float = 60.0,
    ) -> None:
        self._clock = clock
        self._failure_threshold = failure_threshold
        self._window_seconds = window_seconds
        self._recovery_seconds = recovery_seconds
        self._failures: deque[float] = deque()
        self._opened_at: float | None = None
        self._half_open_in_flight = False

    @property
    def state(self) -> CircuitState:
        if self._opened_at is None:
            return "closed"
        elapsed = self._clock.now().timestamp() - self._opened_at
        if elapsed >= self._recovery_seconds:
            return "half_open"
        return "open"

    def allow_request(self) -> bool:
        current = self.state
        if current == "closed":
            return True
        if current == "half_open":
            if self._half_open_in_flight:
                return False
            self._half_open_in_flight = True
            return True
        return False

    def release_half_open(self) -> None:
        """Release an unused or cancelled half-open probe slot so the breaker never wedges."""
        self._half_open_in_flight = False

    def record_success(self) -> None:
        self._failures.clear()
        self._opened_at = None
        self._half_open_in_flight = False

    def record_failure(self) -> None:
        now = self._clock.now().timestamp()
        if self._opened_at is not None:
            # Probe failed during half-open; re-open for another recovery window.
            self._opened_at = now
            self._half_open_in_flight = False
            return

        cutoff = now - self._window_seconds
        while self._failures and self._failures[0] < cutoff:
            self._failures.popleft()
        self._failures.append(now)

        if len(self._failures) >= self._failure_threshold:
            self._opened_at = now
            self._failures.clear()
