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

"""Typed, read-only catalog. Upstream codes stay server-side and are never published."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

Lifecycle = Literal["active", "winding-down", "retired"]


@dataclass(frozen=True, slots=True)
class Notice:
    title: str
    body: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class Capabilities:
    has_detail: bool = False
    has_window_sticker: bool = False
    has_dealer_vdp: bool = False
    needs_geo: bool = False
    direct_sales: bool = False


@dataclass(frozen=True, slots=True)
class Photo:
    file: str
    focus: str
    zoom: float | None = None


@dataclass(frozen=True, slots=True)
class CatalogModel:
    make_slug: str
    slug: str
    display_name: str
    body_style: str
    lifecycle: Lifecycle
    commercial: bool
    supported_years: tuple[int, ...]
    aliases: tuple[str, ...] = ()
    showcase: tuple[Photo, ...] = ()
    enabled: bool = True
    notice: Notice | None = None
    upstream: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    capabilities: Capabilities = Capabilities()


@dataclass(frozen=True, slots=True)
class CatalogMake:
    slug: str
    name: str
    brand_color: str
    adapter: str | None
    enabled: bool
    notice: Notice | None
    models: tuple[CatalogModel, ...]

    def model(self, slug: str) -> CatalogModel | None:
        return next((m for m in self.models if m.slug == slug), None)


@dataclass(frozen=True, slots=True)
class Catalog:
    year_first: int
    year_last: int
    radius_buckets: tuple[int, ...]
    max_radius: int
    makes: tuple[CatalogMake, ...]
    # (make slug, model slug) preselected on the landing page; None keeps first-selectable behaviour.
    default_model: tuple[str, str] | None = None

    def make(self, slug: str) -> CatalogMake | None:
        return next((m for m in self.makes if m.slug == slug), None)

    def model(self, make_slug: str, model_slug: str) -> CatalogModel | None:
        """Return the non-retired model ``model_slug`` of ``make_slug``, or ``None``."""
        make = self.make(make_slug)
        model = make.model(model_slug) if make else None
        return model if model is not None and model.lifecycle != "retired" else None

    def years_in_window(self, model: CatalogModel) -> tuple[int, ...]:
        return tuple(y for y in model.supported_years if self.year_first <= y <= self.year_last)

    def radius_bucket(self, radius: int, adapter_max: int | None = None) -> int:
        """Return the smallest bucket covering `radius`, capped at the adapter's maximum."""
        cap = min(self.max_radius, adapter_max) if adapter_max else self.max_radius
        for bucket in self.radius_buckets:
            if bucket >= radius:
                return min(bucket, cap)
        return cap
