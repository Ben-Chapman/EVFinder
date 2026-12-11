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

"""Unit tests for HTTP caching helpers, RateLimiter, and Observability ([API-006], [NFR-003], [NFR-006], [UPS-007])."""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from evfinder.clock import FixedClock
from evfinder.core.http_cache import (
    build_cache_headers,
    compute_etag,
    format_http_date,
    matches_if_modified_since,
    matches_if_none_match,
)
from evfinder.core.observability import DriftTracker, MetricsRecorder, zip3
from evfinder.core.ratelimit import RateLimiter


def test_etag_weak_comparison_and_http_headers(fixed_clock: FixedClock) -> None:
    now = fixed_clock.now()
    fetched = now - timedelta(seconds=120)
    expires = fetched + timedelta(seconds=3600)
    etag = compute_etag(fetched, b'{"vehicles":[]}')

    assert matches_if_none_match(etag, etag)
    assert matches_if_none_match(f"W/{etag}", etag)
    assert matches_if_none_match(f'"other", W/{etag}', etag)
    assert matches_if_none_match("*", etag)
    assert not matches_if_none_match('"mismatch"', etag)
    assert not matches_if_none_match(None, etag)

    headers = build_cache_headers(fetched_at=fetched, expires_at=expires, etag=etag, now=now)
    assert headers["Cache-Control"] == "public, max-age=3480"
    assert "immutable" not in headers["Cache-Control"]
    assert headers["ETag"] == etag
    assert headers["Last-Modified"] == format_http_date(fetched)
    assert headers["Expires"] == format_http_date(expires)

    assert matches_if_modified_since(format_http_date(fetched), fetched)
    assert not matches_if_modified_since(format_http_date(fetched - timedelta(seconds=10)), fetched)
    assert not matches_if_modified_since("not-a-date", fetched)


def test_rate_limiter_burst_refill_and_retry_after(fixed_clock: FixedClock) -> None:
    limiter = RateLimiter(rate_per_minute=60, burst=2, clock=fixed_clock)
    assert limiter.allow("client-a") == (True, 0)
    assert limiter.allow("client-a") == (True, 0)
    allowed, retry_after = limiter.allow("client-a")
    assert allowed is False
    assert retry_after >= 1

    # Different client has independent bucket.
    assert limiter.allow("client-b") == (True, 0)

    # Advance 1 second -> 1 token refilled.
    fixed_clock.set(fixed_clock.now() + timedelta(seconds=1))
    assert limiter.allow("client-a") == (True, 0)


def test_drift_tracker_deduplicates_once_per_day_and_metrics(
    fixed_clock: FixedClock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="evfinder")
    tracker = DriftTracker(clock=fixed_clock, version="2.0.0")

    assert tracker.record(make="hyundai", kind="UNMAPPED_STATUS_CODE", value="ZZ") is True
    assert tracker.record(make="hyundai", kind="UNMAPPED_STATUS_CODE", value="ZZ") is False
    assert len(tracker.events) == 1

    # Next UTC day emits again.
    fixed_clock.set(fixed_clock.now() + timedelta(days=1))
    assert tracker.record(make="hyundai", kind="UNMAPPED_STATUS_CODE", value="ZZ") is True
    assert len(tracker.events) == 2

    assert zip3("90210") == "902"
    assert zip3("00501") == "005"
    assert zip3("") is None

    metrics = MetricsRecorder()
    metrics.record_vin_outcome(make="hyundai", outcome="listed", step="ref")
    metrics.record_vin_outcome(make="hyundai", outcome="not_listed", step="ref")
    metrics.record_vin_outcome(make="hyundai", outcome="unresolvable", step="index")
    metrics.record_cache("hit")
    assert metrics.vin_outcomes[("hyundai", "listed", "ref")] == 1
    assert metrics.vin_outcomes[("hyundai", "not_listed", "ref")] == 1
    assert metrics.vin_outcomes[("hyundai", "unresolvable", "index")] == 1
    assert metrics.cache_events["hit"] == 1
