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

"""Shared test fixtures and cassette replay helpers."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import SecretStr

from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse

REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = REPO_ROOT / "catalog"
SCHEMA_PATH = REPO_ROOT / "api" / "schema" / "api.schema.json"
VECTORS_PATH = CATALOG_DIR / "validation-vectors.json"
CASSETTES_DIR = Path(__file__).resolve().parent / "contract" / "cassettes"


@pytest.fixture
def fixed_clock() -> FixedClock:
    return FixedClock(datetime(2026, 12, 7, 18, 0, 0, tzinfo=UTC))


@pytest.fixture
def catalog() -> Catalog:
    return load_catalog(CATALOG_DIR)


@pytest.fixture
def api_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def validation_vectors() -> dict[str, Any]:
    return json.loads(VECTORS_PATH.read_text(encoding="utf-8"))


def schema_validator(api_schema: dict[str, Any], root_name: str) -> Draft202012Validator:
    return Draft202012Validator({"$ref": f"#/$defs/{root_name}", "$defs": api_schema["$defs"]})


def make_test_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "env": "test",
        "version": "2.0.0-test",
        "catalog_dir": CATALOG_DIR,
        "edge_auth_enabled": False,
        "edge_auth_header": None,
        "edge_auth_secret": None,
        "rate_limit_per_minute": 600,
        "rate_limit_burst": 100,
    }
    defaults.update(overrides)
    if isinstance(defaults.get("edge_auth_secret"), str):
        defaults["edge_auth_secret"] = SecretStr(defaults["edge_auth_secret"])
    return Settings(**defaults)


class RecordingTransport:
    """Offline UpstreamTransport backed by a handler callable for unit and contract tests."""

    def __init__(
        self,
        handler: Callable[[UpstreamRequest, float | None], Any],
        *,
        ready: bool = True,
    ) -> None:
        self._handler = handler
        self._ready = ready
        self.calls: list[UpstreamRequest] = []

    async def send(
        self, request: UpstreamRequest, *, read_timeout: float | None = None
    ) -> UpstreamResponse:
        self.calls.append(request)
        outcome = self._handler(request, read_timeout)
        if hasattr(outcome, "__await__"):
            return await outcome
        return outcome

    async def close(self) -> None:
        self._ready = False

    def is_ready(self) -> bool:
        return self._ready


def load_cassette_bytes(rel_path: str) -> bytes:
    return (CASSETTES_DIR / rel_path).read_bytes()


def json_upstream_response(
    payload: Any, *, status_code: int = 200, headers: dict[str, str] | None = None
) -> UpstreamResponse:
    return UpstreamResponse(
        status_code=status_code,
        headers=headers or {"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


# Fake relay pair for tests that build a deployed-env (dev/production) app, which refuses to start
# without a relay for relay-only makes.
FAKE_RELAY_SETTINGS: dict[str, str] = {
    "relay_url": "https://relay.example.com",
    "relay_key": "synthetic-relay-key",
}
