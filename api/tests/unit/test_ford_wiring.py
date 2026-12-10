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

"""Ford adapter registry wiring and cursor-window behaviour ([MFR-FRD], [UPS-001], [NFR-007])."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

from evfinder.adapters.base import AdapterQuery
from evfinder.adapters.ford import FordAdapter
from evfinder.adapters.registry import build_default_registry
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock, SystemClock
from evfinder.settings import Settings, SettingsError
from evfinder.upstream.token_bucket import HostBudgetRegistry
from tests.conftest import json_upstream_response
from tests.support.ford_fixture import make_ford_search_vehicle


def _query(catalog: Catalog) -> AdapterQuery:
    ford = catalog.make("ford")
    assert ford is not None
    model = ford.model("e-transit")
    assert model is not None
    return AdapterQuery(model=model, years=(2026, 2027), zip="90210", radius_mi=250)


def test_ford_is_registered_and_reads_page_size_from_settings(catalog: Catalog) -> None:
    default = build_default_registry(Settings(env="test", edge_auth_enabled=False))
    tuned = build_default_registry(
        Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"Ford": 10})
    )
    q = _query(catalog)

    ford_default, ford_tuned = default.get("ford"), tuned.get("ford")
    assert isinstance(ford_default, FordAdapter) and isinstance(ford_tuned, FordAdapter)
    assert (ford_default.build_requests(q)[0].params or {})["pageSize"] == "50"
    assert (ford_tuned.build_requests(q)[0].params or {})["pageSize"] == "10"
    assert "https://build.ford.com" in default.image_hosts()


def test_page_size_above_the_fifty_vehicle_window_is_rejected_at_startup() -> None:
    with pytest.raises(ValueError, match="between 1 and 50"):
        build_default_registry(
            Settings(env="test", edge_auth_enabled=False, adapter_page_sizes={"ford": 51})
        )


def test_unfetched_cursor_on_last_page_is_reported_as_window_cap(catalog: Catalog) -> None:
    """Cursors are sequential and the service follows one: leftovers must not look like a full list."""
    adapter = FordAdapter(page_size=10)
    q = _query(catalog)

    def page(*vins: str, next_cursor: str | None, total: int = 25):
        return json_upstream_response(
            {
                "pagination": {"totalResults": total, "pageSize": 10, "nextCursor": next_cursor},
                "vehicles": [
                    make_ford_search_vehicle(vin=vin, nameplate="e-transit", year=2026)
                    for vin in vins
                ],
            }
        )

    first = ("1FTBW3XM5VKA00001", "1FTBW3XM5VKA00002")
    second = ("1FTBW3XM5VKA00003",)

    truncated = adapter.parse(
        [page(*first, next_cursor="MTA="), page(*second, next_cursor="MjA=")], q
    )
    assert len(truncated.vehicles) == 3
    assert truncated.window_capped is True

    exhausted = adapter.parse(
        [page(*first, next_cursor="MTA="), page(*second, next_cursor=None)], q
    )
    assert len(exhausted.vehicles) == 3
    assert exhausted.window_capped is False


def test_ford_host_gets_its_published_budget_divided_across_instances() -> None:
    """UPS-009: Ford allows 40 requests/min per egress; each instance gets 40 // max_instances."""
    default = Settings(env="test", edge_auth_enabled=False)
    assert default.host_rates_per_instance() == {"www.ford.com": 4}  # 40 // 10 instances
    scaled = Settings(env="test", edge_auth_enabled=False, max_instances=2)
    assert scaled.host_rates_per_instance() == {"www.ford.com": 20}
    boundary = Settings(env="test", edge_auth_enabled=False, max_instances=40)
    assert boundary.host_rates_per_instance() == {"www.ford.com": 1}
    with pytest.raises(SettingsError, match="EVF_MAX_INSTANCES cannot exceed"):
        Settings(env="test", edge_auth_enabled=False, max_instances=41)
    with pytest.raises(SettingsError, match="EVF_MAX_INSTANCES cannot exceed"):
        Settings(env="test", edge_auth_enabled=False, max_instances=1000)


def test_ford_host_budget_reaches_the_transport_bucket() -> None:
    cfg = Settings(env="test", edge_auth_enabled=False)
    registry = HostBudgetRegistry(
        default_rate_per_minute=cfg.upstream_requests_per_minute,
        per_host_rates=cfg.host_rates_per_instance(),
        clock=SystemClock(),
    )
    assert registry.for_host("WWW.Ford.com").rate_per_minute == 4
    assert registry.for_host("papp-bsi-api.hyundaiusa.com").rate_per_minute == 120


@pytest.mark.parametrize("max_instances", [2, 10, 40])
async def test_ford_budget_spaces_requests_across_the_minute(
    fixed_clock: FixedClock, max_instances: int
) -> None:
    cfg = Settings(env="test", edge_auth_enabled=False, max_instances=max_instances)

    async def fake_sleep(seconds: float) -> None:
        fixed_clock.set(fixed_clock.now() + timedelta(seconds=seconds))

    registry = HostBudgetRegistry(
        default_rate_per_minute=cfg.upstream_requests_per_minute,
        per_host_rates=cfg.host_rates_per_instance(),
        clock=fixed_clock,
        sleep=fake_sleep,
    )
    bucket = registry.for_host("www.ford.com")
    started_at = fixed_clock.now()
    for _ in range(bucket.rate_per_minute + 1):
        await bucket.acquire()
    # The next request is not available until the minute has elapsed, so synchronized
    # instances cannot exceed 40 requests within the same half-open minute.
    assert (fixed_clock.now() - started_at).total_seconds() == pytest.approx(60)


_REPO_ROOT = Path(__file__).resolve().parents[3]


def _flag_value(args: list[str], flag: str) -> str | None:
    for index, token in enumerate(args):
        if token == flag:
            return args[index + 1] if index + 1 < len(args) else None
        if token.startswith(f"{flag}="):
            return token.split("=", 1)[1]
    return None


def _env_vars(args: list[str]) -> dict[str, str]:
    raw = _flag_value(args, "--set-env-vars") or ""
    return dict(item.split("=", 1) for item in raw.split(",") if "=" in item)


@pytest.mark.parametrize("filename", ["cloudbuild.yaml", "cloudbuild-pr.yaml"])
def test_cloud_run_deploy_pairs_max_instances_with_the_app_env(filename: str) -> None:
    """UPS-009: the exported EVF_MAX_INSTANCES must match the Cloud Run --max-instances ceiling."""
    config: dict[str, Any] = yaml.safe_load((_REPO_ROOT / filename).read_text(encoding="utf-8"))
    steps = [step for step in config["steps"] if "--max-instances" in step.get("args", [])]
    assert steps, f"{filename}: no Cloud Run deploy step sets --max-instances"

    for step in steps:
        args = step["args"]
        max_instances = _flag_value(args, "--max-instances")
        assert _env_vars(args).get("EVF_MAX_INSTANCES") == max_instances, (
            f"{filename}: --max-instances {max_instances} must pair with EVF_MAX_INSTANCES"
        )
