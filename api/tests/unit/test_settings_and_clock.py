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


def test_gm_relay_settings_need_both_values_and_a_bare_https_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EVF_GM_RELAY_URL", " ")
    monkeypatch.setenv("EVF_GM_RELAY_KEY", "")
    blank = Settings(env="test", edge_auth_enabled=False)
    assert blank.gm_relay_url is None and blank.gm_relay_key is None
    blank_secret = Settings(env="test", edge_auth_enabled=False, gm_relay_key=SecretStr("  "))
    assert blank_secret.gm_relay_key is None

    key = SecretStr("relay-k3y")
    for url in ["https://gm-relay.example.workers.dev", "https://gm-relay.example.workers.dev/"]:
        ok = Settings(env="test", edge_auth_enabled=False, gm_relay_url=url, gm_relay_key=key)
        assert ok.gm_relay_url == url
        assert "relay-k3y" not in repr(ok)
    for url, k in [
        ("https://gm-relay.example.workers.dev", SecretStr("k\n")),
        ("https://gm-relay.example.workers.dev", SecretStr("a b")),
        ("https://gm-relay.example.workers.dev?", key),
        ("https://gm-relay.example.workers.dev/#", key),
        ("https://@gm-relay.example.workers.dev", key),
        ("https://gm-relay.example.workers.dev:99999", key),
        ("https://gm-relay.example.workers.dev:", key),
        ("https://gm-relay.example.workers.dev\n", key),
        ("https://gm-relay.example.workers.dev", None),
        (None, key),
        ("http://gm-relay.example.workers.dev", key),
        ("https://gm-relay.example.workers.dev/chevrolet", key),
        ("https://gm-relay.example.workers.dev/?x=1", key),
        ("https://user:pw@gm-relay.example.workers.dev", key),
        ("https://", key),
    ]:
        with pytest.raises(SettingsError):
            Settings(env="test", edge_auth_enabled=False, gm_relay_url=url, gm_relay_key=k)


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


def test_map_style_url_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Default Carto URLs are valid in local/dev/production.
    s_default = Settings(env="local", edge_auth_enabled=False)
    assert s_default.map_style_url_light.startswith("https://basemaps.cartocdn.com/")
    assert s_default.map_style_url_dark.startswith("https://basemaps.cartocdn.com/")

    # Empty and root-relative self-hosted paths are valid.
    s_empty = Settings(
        env="local", edge_auth_enabled=False, map_style_url_light="", map_style_url_dark=""
    )
    assert s_empty.map_style_url_light == ""
    s_rel = Settings(
        env="local",
        edge_auth_enabled=False,
        map_style_url_light="/tiles/light.json",
        map_style_url_dark="/tiles/dark.json",
    )
    assert s_rel.map_style_url_light == "/tiles/light.json"

    # Valid IPv4, IPv6, and explicit port URLs are accepted.
    s_ip = Settings(
        env="local",
        edge_auth_enabled=False,
        map_style_url_light="http://127.0.0.1:8080/tiles/light.json",
        map_style_url_dark="https://[::1]:8443/tiles/dark.json",
    )
    assert s_ip.map_style_url_light == "http://127.0.0.1:8080/tiles/light.json"
    assert s_ip.map_style_url_dark == "https://[::1]:8443/tiles/dark.json"

    # Unsafe schemes, protocol-relative URLs, whitespace/CR/LF, CSP delimiters (; ,),
    # userinfo (@), and malformed hosts/ports are rejected.
    for bad in (
        "javascript:alert(1)",
        "//evil.example/style.json",
        "https://a b.test/s.json",
        "https://evil.example;sandbox/style.json",
        "https://evil.example,default-src/style.json",
        "/tiles/style.json;sandbox",
        "\r\nhttps://evil.example/style.json\r\n",
        "https://evil.example/style.json\nX-Injected: 1",
        " https://evil.example/style.json ",
        "https://user:pass@evil.example/style.json",
        "https://@evil.example/style.json",
        "https://evil.example:abc/style.json",
        "https://evil.example:99999/style.json",
        "https://evil.example:0/style.json",
        "https://evil.example:/style.json",
        "https:///style.json",
        "https://-bad.example/style.json",
    ):
        with pytest.raises(SettingsError):
            Settings(env="local", edge_auth_enabled=False, map_style_url_light=bad)

    monkeypatch.setenv("EVF_ENV", "local")
    monkeypatch.setenv("EVF_EDGE_AUTH_ENABLED", "false")
    monkeypatch.setenv("EVF_MAP_STYLE_URL_LIGHT", "https://tiles.example.org/light.json")
    monkeypatch.setenv("EVF_MAP_STYLE_URL_DARK", "")
    loaded = load_settings()
    assert loaded.map_style_url_light == "https://tiles.example.org/light.json"
    assert loaded.map_style_url_dark == ""
