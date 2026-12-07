"""Unit tests for clock.py and settings.py ([NFR-003], [NFR-007])."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import SecretStr

from evfinder.clock import FixedClock, SystemClock
from evfinder.settings import Settings, SettingsError, load_settings


def test_system_and_fixed_clock() -> None:
    sys_now = SystemClock().now()
    assert sys_now.tzinfo is not None

    t0 = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 12, 7, 12, 5, 0, tzinfo=UTC)
    clk = FixedClock(t0)
    assert clk.now() == t0
    clk.set(t1)
    assert clk.now() == t1


def test_production_requires_edge_auth_env_vars() -> None:
    with pytest.raises(SettingsError):
        Settings(env="production", edge_auth_enabled=True)

    with pytest.raises(SettingsError):
        Settings(env="production", edge_auth_enabled=False)

    with pytest.raises(SettingsError):
        Settings(env="dev", edge_auth_enabled=False)


def test_invalid_header_token_rejected() -> None:
    with pytest.raises(SettingsError):
        Settings(
            env="production",
            edge_auth_enabled=True,
            edge_auth_header="Bad Header:Name",
            edge_auth_secret=SecretStr("test-secret"),
        )


def test_production_forbids_cors_origins() -> None:
    with pytest.raises(SettingsError):
        Settings(
            env="production",
            edge_auth_enabled=True,
            edge_auth_header="X-Test-Gate",
            edge_auth_secret=SecretStr("test-secret"),
            cors_origins=["http://localhost:5180"],
        )


def test_local_and_test_allow_disabling_edge_auth() -> None:
    s_local = Settings(env="local", edge_auth_enabled=False, cors_origins=["http://localhost:5180"])
    assert s_local.env == "local"
    assert not s_local.edge_auth_enabled

    s_test = Settings(env="test", edge_auth_enabled=False)
    assert s_test.env == "test"


def test_load_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVF_ENV", "production")
    monkeypatch.setenv("EVF_VERSION", "2.0.0")
    monkeypatch.setenv("EVF_EDGE_AUTH_HEADER", "X-Test-Gate")
    monkeypatch.setenv("EVF_EDGE_AUTH_SECRET", "token-value")
    cfg = load_settings()
    assert cfg.env == "production"
    assert cfg.version == "2.0.0"
    assert cfg.edge_auth_header == "X-Test-Gate"
    assert cfg.edge_auth_secret is not None
    assert cfg.edge_auth_secret.get_secret_value() == "token-value"
