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

"""ASGI app/client builders for the European-make integration tests (default registry wiring)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
from fastapi import FastAPI

from evfinder.app import create_app
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import Catalog
from evfinder.clock import FixedClock
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamTransport

REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG_DIR = REPO_ROOT / "catalog"
FIXED_NOW = datetime(2026, 12, 7, 18, 0, 0, tzinfo=UTC)

_SHELL = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8" /><!--evf:head--></head>'
    "<body></body></html>"
)


def enable_makes(catalog: Catalog, *slugs: str) -> Catalog:
    """Enable ``slugs`` and every non-retired model of them (ignores "Coming soon" gating)."""
    wanted = set(slugs)
    makes = tuple(
        replace(
            m,
            enabled=True,
            notice=None,
            models=tuple(replace(mod, enabled=True, notice=None) for mod in m.models),
        )
        if m.slug in wanted
        else m
        for m in catalog.makes
    )
    return replace(catalog, makes=makes)


def make_web_dir(tmp_path: Path) -> Path:
    """Minimal static bundle so the pages router (and its CSP header) is mounted."""
    web = tmp_path / "web_build"
    web.mkdir()
    (web / "200.html").write_text(_SHELL, encoding="utf-8")
    (web / "index.html").write_text(_SHELL, encoding="utf-8")
    return web


def build_app(
    *,
    transport: UpstreamTransport,
    clock: FixedClock | None = None,
    enable: Iterable[str] = (),
    web_dir: Path | None = None,
    **settings_overrides: Any,
) -> FastAPI:
    """Real ``create_app`` with the default adapter registry, a fixed clock and ``transport``."""
    settings = Settings(
        env="test",
        version="2.0.0-test",
        catalog_dir=CATALOG_DIR,
        web_dir=web_dir,
        edge_auth_enabled=False,
        rate_limit_per_minute=100_000,
        rate_limit_burst=100_000,
        **settings_overrides,
    )
    catalog = enable_makes(load_catalog(CATALOG_DIR), *enable)
    return create_app(
        settings=settings,
        catalog=catalog,
        clock=clock or FixedClock(FIXED_NOW),
        transport=transport,
    )


def asgi_client(app: FastAPI) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver")
