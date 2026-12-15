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

"""Relay-only makes refuse to start in deployed envs without a relay (§9 Q41, Q43)."""

from __future__ import annotations

import pytest

from evfinder.app import create_app
from evfinder.settings import SettingsError
from tests.conftest import make_test_settings
from tests.support.cassettes import CassetteTransport

_PROD = {
    "env": "production",
    "edge_auth_enabled": True,
    "edge_auth_header": "X-Test-Edge",
    "edge_auth_secret": "synthetic-test-value",
}
_RELAY = {"relay_url": "https://relay.example.com", "relay_key": "synthetic-relay-key"}


@pytest.mark.parametrize("env", ["production", "dev"])
def test_deployed_env_without_relay_fails_naming_makes_and_env_vars(env: str) -> None:
    cfg = make_test_settings(**{**_PROD, "env": env})
    with pytest.raises(SettingsError) as exc:
        create_app(settings=cfg, transport=CassetteTransport())
    message = str(exc.value)
    for make in ("honda", "nissan", "chevrolet", "gmc", "cadillac"):
        assert make in message
    assert "EVF_RELAY_URL" in message
    assert "EVF_RELAY_KEY" in message


def test_deployed_env_with_relay_starts() -> None:
    create_app(settings=make_test_settings(**_PROD, **_RELAY), transport=CassetteTransport())


@pytest.mark.parametrize("env", ["test", "local"])
def test_local_and_test_env_start_without_relay(env: str) -> None:
    create_app(settings=make_test_settings(env=env), transport=CassetteTransport())
