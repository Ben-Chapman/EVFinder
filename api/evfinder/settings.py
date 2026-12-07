"""NFR-007: environment-driven configuration. Nothing environment-specific lives in code."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_HEADER_TOKEN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
_REPO_ROOT = Path(__file__).resolve().parents[2]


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

    # API-007
    cors_origins: list[str] = Field(default_factory=list)
    analytics_host: str = "https://plausible.io"
    site_origin: str = "https://theevfinder.com"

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

    # UPS-011
    geo_distance_tolerance_miles: float = Field(default=10.0, ge=0)
    geo_distance_tolerance_ratio: float = Field(default=0.25, ge=0)

    # MFR-HYU
    hyundai_page_size: int = Field(default=24, ge=1, le=24)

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
        return self


def load_settings() -> Settings:
    return Settings()
