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

"""Out-of-band cache warming for adapters that opt in via ``BackgroundRefreshable`` (MFR-FRD /colors).

Refreshes run only here (application start-up and a timer), never inside a user request, so a slow
or failing upstream cannot delay or fail an inventory search (UPS-003, NFR-001).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable

from evfinder.adapters.base import Adapter, BackgroundRefreshable
from evfinder.core.observability import emit_event
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamTransport

Sleep = Callable[[float], Awaitable[None]]

DEFAULT_WARMUP_TIMEOUT_SECONDS = 0.0
DEFAULT_RETRY_DELAY_SECONDS = 60.0


class BackgroundRefresher:
    """Runs every registered ``BackgroundRefreshable`` adapter's refresh on its own interval."""

    def __init__(
        self,
        *,
        adapters: Iterable[Adapter],
        transport: UpstreamTransport,
        settings: Settings,
        sleep: Sleep = asyncio.sleep,
        retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
    ) -> None:
        self._targets: list[tuple[str, BackgroundRefreshable]] = [
            (a.id, a) for a in adapters if isinstance(a, BackgroundRefreshable)
        ]
        self._transport = transport
        self._settings = settings
        self._sleep = sleep
        self._retry_delay = retry_delay_seconds
        self._tasks: list[asyncio.Task[None]] = []
        self._first_attempts: list[asyncio.Event] = []

    async def start(self, *, warmup_timeout: float = DEFAULT_WARMUP_TIMEOUT_SECONDS) -> None:
        """Launch the refresh loops; optionally wait (bounded) for each adapter's first attempt.

        By default (``warmup_timeout <= 0``) this returns immediately so the server binds its port
        without blocking on upstream network calls; caches warm in the background. A positive
        timeout waits up to that long for every adapter's first attempt.
        """
        for adapter_id, adapter in self._targets:
            first_attempt = asyncio.Event()
            self._first_attempts.append(first_attempt)
            self._tasks.append(asyncio.create_task(self._run(adapter_id, adapter, first_attempt)))
        if warmup_timeout <= 0 or not self._first_attempts:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(
                asyncio.gather(*(event.wait() for event in self._first_attempts)),
                timeout=warmup_timeout,
            )

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks.clear()
        self._first_attempts.clear()

    async def _run(
        self, adapter_id: str, adapter: BackgroundRefreshable, first_attempt: asyncio.Event
    ) -> None:
        delay = 0.0
        while True:
            if delay > 0:
                await self._sleep(delay)
            try:
                await adapter.refresh_background(
                    transport=self._transport,
                    read_timeout=self._settings.read_timeout_for(adapter_id),
                )
                delay = adapter.refresh_interval_seconds
            except Exception as exc:  # noqa: BLE001 - the loop must survive any adapter failure.
                emit_event(
                    "background_refresh_failed",
                    version=self._settings.version,
                    severity="WARNING",
                    adapter=adapter_id,
                    error=type(exc).__name__,
                )
                delay = self._retry_delay
            finally:
                first_attempt.set()
