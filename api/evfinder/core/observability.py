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

"""Structured JSON logging, daily-deduplicated drift tracking and metrics (NFR-006, UPS-007)."""

from __future__ import annotations

import json
import logging
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import UTC
from typing import Any, Literal

from evfinder.clock import Clock

_log = logging.getLogger("evfinder")


def zip3(zip_code: str | None) -> str | None:
    """Truncate a US ZIP5 to its 3-digit prefix for logs and reports (NFR-004, NFR-006)."""
    if not zip_code or len(zip_code) < 3:
        return None
    return zip_code[:3]


def emit_event(
    event: str,
    *,
    version: str,
    severity: str = "INFO",
    logger: logging.Logger | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Emit a single-line structured JSON log record compatible with Cloud Logging."""
    record: dict[str, Any] = {
        "severity": severity,
        "event": event,
        "version": version,
        **{k: v for k, v in fields.items() if v is not None},
    }
    target = logger or _log
    level = getattr(logging, severity.upper(), logging.INFO)
    target.log(level, json.dumps(record, default=str, separators=(",", ":")))
    return record


class DriftTracker:
    """UPS-007: emit at most one drift alert per distinct (make, kind, value) per UTC day."""

    def __init__(self, *, clock: Clock, version: str) -> None:
        self._clock = clock
        self._version = version
        self._seen: set[tuple[str, str, str, str]] = set()
        self.events: list[dict[str, Any]] = []

    def record(self, *, make: str, kind: str, value: str, detail: str | None = None) -> bool:
        """Record a drift observation. Returns True when a new daily alert was emitted."""
        day = self._clock.now().astimezone(UTC).date().isoformat()
        key = (day, make, kind, value)
        if key in self._seen:
            return False
        self._seen.add(key)
        event = emit_event(
            "upstream_drift",
            version=self._version,
            severity="WARNING",
            make=make,
            driftKind=kind,
            driftValue=value,
            detail=detail,
        )
        self.events.append(event)
        return True


@dataclass
class MetricsRecorder:
    """In-process counters mirroring Cloud Monitoring log-based metrics (NFR-006)."""

    adapter_requests: Counter[str] = field(default_factory=Counter)
    adapter_errors: Counter[tuple[str, str]] = field(default_factory=Counter)
    adapter_pages: Counter[str] = field(default_factory=Counter)
    adapter_vehicles: Counter[str] = field(default_factory=Counter)
    adapter_window_caps: Counter[str] = field(default_factory=Counter)
    adapter_drift: Counter[tuple[str, str]] = field(default_factory=Counter)
    vin_outcomes: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    cache_events: Counter[str] = field(default_factory=Counter)
    l2_read_latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=1024))
    l2_write_latencies_ms: deque[float] = field(default_factory=lambda: deque(maxlen=1024))

    def record_vin_outcome(self, *, make: str, outcome: str, step: str) -> None:
        self.vin_outcomes[(make, outcome, step)] += 1

    def record_cache(self, kind: str) -> None:
        self.cache_events[kind] += 1

    def record_l2_latency(self, op: Literal["read", "write"], latency_ms: float) -> None:
        if op == "read":
            self.l2_read_latencies_ms.append(latency_ms)
        else:
            self.l2_write_latencies_ms.append(latency_ms)
