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

"""Test-only catalog overrides shared by integration and contract suites."""

from __future__ import annotations

from dataclasses import replace

from evfinder.catalog.models import Catalog


def with_model_enabled(catalog: Catalog, make_slug: str, model_slug: str) -> Catalog:
    """Return ``catalog`` with one model forced enabled (e.g. a model shipped "Coming soon")."""
    makes = tuple(
        replace(
            make,
            models=tuple(
                replace(model, enabled=True) if model.slug == model_slug else model
                for model in make.models
            ),
        )
        if make.slug == make_slug
        else make
        for make in catalog.makes
    )
    return replace(catalog, makes=makes)


def with_make_disabled(catalog: Catalog, make_slug: str) -> Catalog:
    """Return ``catalog`` with one make forced disabled (the CAT-005 gated path).

    Keeps the disabled-make contract covered once every shipped make is enabled.
    """
    makes = tuple(
        replace(make, enabled=False) if make.slug == make_slug else make for make in catalog.makes
    )
    return replace(catalog, makes=makes)


def with_model_disabled(catalog: Catalog, make_slug: str, model_slug: str) -> Catalog:
    """Return ``catalog`` with one model forced disabled (the CAT-005 gated path).

    Keeps the disabled-model contract covered for makes whose whole catalog is now searchable.
    """
    makes = tuple(
        replace(
            make,
            models=tuple(
                replace(model, enabled=False) if model.slug == model_slug else model
                for model in make.models
            ),
        )
        if make.slug == make_slug
        else make
        for make in catalog.makes
    )
    return replace(catalog, makes=makes)
