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

"""NFR-007: environment-driven configuration. Nothing environment-specific lives in code."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from evfinder.upstream.visitor import (
    DEFAULT_BROWSER_USER_AGENT,
    MAX_USER_AGENT_LENGTH,
    sendable_user_agent,
)

_HEADER_TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_DISALLOWED_URL_CHARS_RE = re.compile(r"[\s\x00-\x1f\x7f;,]")
_DISALLOWED_HEADER_VALUE_RE = re.compile(r"[\s\x00-\x1f\x7f]")
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_REPO_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_MAP_STYLE_URL_LIGHT = "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json"
DEFAULT_MAP_STYLE_URL_DARK = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json"


def _is_valid_host(host: str) -> bool:
    if not host:
        return False
    if _HOSTNAME_RE.fullmatch(host):
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def parse_map_style_origin(raw: str) -> str | None:
    """Validate a configured map style URL and return its normalized CSP origin, or None.

    Empty strings and root-relative paths (`/tiles/...`) are valid and return None (no external
    CSP host needed). Any control/whitespace character, CSP delimiter (`;`, `,`), userinfo (`@`),
    malformed host, or invalid port raises ValueError.
    """
    if raw == "":
        return None
    if _DISALLOWED_URL_CHARS_RE.search(raw):
        raise ValueError("must not contain whitespace, control characters, ';' or ','")
    if raw.startswith("/"):
        if raw.startswith("//"):
            raise ValueError("must not be protocol-relative")
        return None
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise ValueError("must be empty, a root-relative path, or an http(s) URL")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("must not include userinfo")
    if parsed.netloc.endswith(":"):
        raise ValueError("must not have an empty port")
    host = (parsed.hostname or "").lower()
    if not _is_valid_host(host):
        raise ValueError("has an invalid hostname")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("has an invalid port") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("port must be between 1 and 65535")
    host_part = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_part}:{port}" if port is not None else f"{scheme}://{host_part}"


def _validate_map_style_url(name: str, raw: str) -> None:
    try:
        parse_map_style_origin(raw)
    except ValueError as exc:
        raise SettingsError(f"{name} {exc}.") from exc


class SettingsError(Exception):
    """Raised at start-up when the configuration is unsafe or incomplete."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EVF_", extra="ignore", frozen=True)

    # `production` is the default so that a missing variable can never weaken a deployment.
    env: Literal["local", "test", "dev", "production"] = "production"
    version: str = "0.0.0-dev"

    catalog_dir: Path = _REPO_ROOT / "catalog"
    geo_dir: Path = _REPO_ROOT / "data" / "geo"
    web_dir: Path | None = None

    # NFR-003
    edge_auth_enabled: bool = True
    edge_auth_header: str | None = None
    edge_auth_secret: SecretStr | None = None

    # API-007 / NFR-007
    cors_origins: list[str] = Field(default_factory=list)
    analytics_host: str = "https://plausible.io"
    site_origin: str = "https://theevfinder.com"
    map_style_url_light: str = DEFAULT_MAP_STYLE_URL_LIGHT
    map_style_url_dark: str = DEFAULT_MAP_STYLE_URL_DARK

    # API-006 freshness (seconds), bounded L1 cache, and optional GCS L2 cache.
    cache_ttl_seconds: int = Field(default=3600, ge=1)
    partial_ttl_seconds: int = Field(default=300, ge=1)
    cache_max_entries: int = Field(default=512, ge=1)
    vin_index_max_entries: int = Field(default=20_000, ge=1)
    cache_gcs_bucket: str | None = None
    cache_gcs_prefix: str = "cache/v1/"
    cache_gcs_timeout_seconds: float = Field(default=2.0, gt=0)

    # NFR-003 per-IP limiter on /api/v1.
    rate_limit_per_minute: int = Field(default=60, ge=1)
    rate_limit_burst: int = Field(default=10, ge=1)

    # UPS-002 / UPS-003 outbound policy.
    upstream_connect_timeout: float = Field(default=10.0, gt=0)
    upstream_read_timeout: float = Field(default=30.0, gt=0)
    search_deadline_seconds: float = Field(default=30.0, gt=0)
    upstream_concurrency: int = Field(default=4, ge=1)
    max_pages_per_search: int = Field(default=50, ge=1)
    upstream_max_response_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)
    upstream_requests_per_minute: int = Field(default=120, ge=1)
    # UPS-009: published per-egress request budgets by upstream hostname (Ford: 40/min). Token buckets
    # are per instance, so each instance gets budget // max_instances (mirrors Cloud Run --max-instances).
    upstream_host_budgets: dict[str, int] = Field(default_factory=lambda: {"www.ford.com": 40})
    max_instances: int = Field(default=10, ge=1)

    # UPS-011
    geo_distance_tolerance_miles: float = Field(default=10.0, ge=0)
    geo_distance_tolerance_ratio: float = Field(default=0.25, ge=0)

    # MFR-HYU & per-adapter overrides (NFR-007, UPS-002).
    hyundai_page_size: int = Field(default=24, ge=1, le=24)
    adapter_page_sizes: dict[str, int] = Field(default_factory=dict)
    adapter_read_timeouts: dict[str, float] = Field(default_factory=dict)

    # MFR-VW / UPS-005: GSL BFF discovery source, fallback host/key and cache TTL.
    vw_discovery_url: str = "https://www.vw.com/en/inventory.html"
    vw_bff_host: str = "v3-128-1.gsl.feature-app.io"
    vw_bff_api_key: SecretStr | None = None
    vw_config_ttl_seconds: int = Field(default=6 * 60 * 60, ge=60)

    # §9 Q41, Q43: GM, Honda and Nissan reject Google Cloud egress, so their calls go through our
    # Cloudflare Worker (relay/upstream-relay) when both are set. Unset means direct calls.
    relay_url: str | None = None
    relay_key: SecretStr | None = None

    # §9 Q42: UA sent by adapters that forward the visitor's UA when no visitor is behind the
    # request (warm-up, background refresh, probes, cassette recording).
    browser_user_agent: str = DEFAULT_BROWSER_USER_AGENT

    @field_validator("relay_url", "relay_key", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        return None if isinstance(raw, str) and not raw.strip() else value

    @field_validator("adapter_page_sizes", "adapter_read_timeouts", mode="before")
    @classmethod
    def _normalize_adapter_override_keys(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        normalized: dict[str, object] = {}
        for raw_key, item in value.items():
            key = str(raw_key).strip().lower()
            if key in normalized:
                raise SettingsError(
                    f"Duplicate adapter override key after lowercasing: {raw_key!r}."
                )
            normalized[key] = item
        return normalized

    def page_size_for(self, adapter_id: str, default: int) -> int:
        """Return the configured page size for ``adapter_id``, falling back to ``default``."""
        return self.adapter_page_sizes.get(adapter_id.lower(), default)

    def host_rates_per_instance(self) -> dict[str, int]:
        """Per-instance requests/minute for hosts with a published budget (UPS-009)."""
        return {
            host.strip().lower(): budget // self.max_instances
            for host, budget in self.upstream_host_budgets.items()
        }

    def read_timeout_for(self, adapter_id: str) -> float:
        """Return the per-adapter read timeout (seconds), falling back to ``upstream_read_timeout``."""
        return self.adapter_read_timeouts.get(adapter_id.lower(), self.upstream_read_timeout)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.edge_auth_enabled:
            header = (self.edge_auth_header or "").strip()
            secret = self.edge_auth_secret.get_secret_value() if self.edge_auth_secret else ""
            if not header or not secret:
                raise SettingsError("EVF_EDGE_AUTH_HEADER and EVF_EDGE_AUTH_SECRET are required.")
            if not _HEADER_TOKEN.fullmatch(header):
                raise SettingsError("EVF_EDGE_AUTH_HEADER is not a valid HTTP header token.")
        elif self.env not in ("local", "test"):
            raise SettingsError("EVF_EDGE_AUTH_ENABLED must be true outside local and test.")
        if self.env == "production" and self.cors_origins:
            raise SettingsError("EVF_CORS_ORIGINS cannot be set in production.")
        _validate_map_style_url("EVF_MAP_STYLE_URL_LIGHT", self.map_style_url_light)
        _validate_map_style_url("EVF_MAP_STYLE_URL_DARK", self.map_style_url_dark)
        for aid, page_size in self.adapter_page_sizes.items():
            if not aid.strip() or page_size < 1:
                raise SettingsError(f"EVF_ADAPTER_PAGE_SIZES[{aid!r}] must be >= 1.")
        for host, budget in self.upstream_host_budgets.items():
            if not host.strip() or budget < 1:
                raise SettingsError(f"EVF_UPSTREAM_HOST_BUDGETS[{host!r}] must be >= 1.")
            if budget < self.max_instances:
                raise SettingsError(
                    f"EVF_MAX_INSTANCES cannot exceed EVF_UPSTREAM_HOST_BUDGETS[{host!r}] "
                    "because each instance needs at least one request per minute."
                )
        for aid, timeout in self.adapter_read_timeouts.items():
            if not aid.strip() or timeout <= 0:
                raise SettingsError(f"EVF_ADAPTER_READ_TIMEOUTS[{aid!r}] must be > 0.")
        if (self.relay_url is None) != (self.relay_key is None):
            raise SettingsError("EVF_RELAY_URL and EVF_RELAY_KEY must be set together.")
        if self.relay_url is not None:
            bare = self.relay_url.removesuffix("/")
            try:
                origin = parse_map_style_origin(bare)
            except ValueError as exc:
                raise SettingsError(f"EVF_RELAY_URL {exc}.") from exc
            # The parsed origin drops any path, '?' or '#', so a mismatch means one was present.
            if origin is None or not origin.startswith("https://") or origin != bare.lower():
                raise SettingsError("EVF_RELAY_URL must be a bare https:// origin.")
        if self.relay_key is not None and _DISALLOWED_HEADER_VALUE_RE.search(
            self.relay_key.get_secret_value()
        ):
            raise SettingsError("EVF_RELAY_KEY must not contain whitespace or control characters.")
        if sendable_user_agent(self.browser_user_agent) != self.browser_user_agent:
            raise SettingsError(
                "EVF_BROWSER_USER_AGENT must be printable ASCII, trimmed and at most "
                f"{MAX_USER_AGENT_LENGTH} characters."
            )
        return self


def load_settings() -> Settings:
    return Settings()
