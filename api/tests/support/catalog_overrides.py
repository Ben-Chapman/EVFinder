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
        replace(make, enabled=False) if make.slug == make_slug else make
        for make in catalog.makes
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
