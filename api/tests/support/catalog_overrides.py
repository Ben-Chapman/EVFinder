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
