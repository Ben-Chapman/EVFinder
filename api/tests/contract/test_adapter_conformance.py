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

"""Parametrized adapter conformance suite covering every registered adapter."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr

from evfinder.adapters.base import Adapter, AdapterQuery
from evfinder.adapters.registry import build_default_adapters
from evfinder.catalog.loader import load_catalog
from evfinder.normalize.geo import GeoResolver
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamResponse
from tests.support.adapter_contract import (
    ADAPTER_FIXTURE_SPECS,
    AdapterFixtureSpec,
    assert_adapter_detail_consistency,
    assert_adapter_headers_compliant,
    assert_adapter_protocol_and_metadata,
    assert_adapter_rejects_challenge_html,
    assert_parsed_inventory_conformance,
    sample_make_and_model,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SCHEMA_PATH = _REPO_ROOT / "api" / "schema" / "api.schema.json"
_TEST_SETTINGS = Settings(env="test", edge_auth_enabled=False)
_DEFAULT_ADAPTERS: list[Adapter] = build_default_adapters(_TEST_SETTINGS)


@pytest.mark.parametrize("adapter", _DEFAULT_ADAPTERS, ids=lambda a: a.id)
def test_registered_adapter_protocol_headers_detail_and_challenge_guard(adapter: Adapter) -> None:
    """Every adapter in REGISTERED_ADAPTERS satisfies protocol, header, detail, and challenge checks."""
    assert_adapter_protocol_and_metadata(adapter)

    catalog = load_catalog(_REPO_ROOT / "catalog")
    pair = sample_make_and_model(catalog, adapter)
    assert pair is not None, f"No active catalog model found for registered adapter {adapter.id!r}"
    _make, model = pair

    geo_resolver = GeoResolver.from_dir(_REPO_ROOT / "data" / "geo")
    query = AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip="90210",
        radius_mi=25,
        geo=geo_resolver.lookup_zip("90210") if adapter.capabilities.needs_geo else None,
    )

    requests = adapter.build_requests(query)
    assert len(requests) >= 1, f"{adapter.id}: build_requests() returned empty list"
    assert len(requests) <= adapter.policy.max_requests_per_search
    assert_adapter_headers_compliant(adapter, requests)
    spec = next((s for s in ADAPTER_FIXTURE_SPECS if s.adapter_id == adapter.id), None)
    assert_adapter_detail_consistency(
        adapter, model, ref=spec.detail_ref if spec is not None else None
    )
    assert_adapter_rejects_challenge_html(adapter, query)


@pytest.mark.parametrize("spec", ADAPTER_FIXTURE_SPECS, ids=lambda s: s.adapter_id)
def test_registered_adapter_fixture_conformance(spec: AdapterFixtureSpec) -> None:
    """Every adapter fixture bundle parses, normalizes, and validates against api.schema.json."""
    by_id = {a.id: a for a in _DEFAULT_ADAPTERS}
    adapter = by_id[spec.adapter_id]
    catalog = load_catalog(_REPO_ROOT / "catalog")
    make = catalog.make(spec.make_slug)
    assert make is not None
    model = make.model(spec.model_slug)
    assert model is not None
    geo_resolver = GeoResolver.from_dir(_REPO_ROOT / "data" / "geo")

    query = AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip=spec.search_zip,
        radius_mi=spec.radius_mi,
        geo=geo_resolver.lookup_zip(spec.search_zip) if adapter.capabilities.needs_geo else None,
    )

    responses = [
        UpstreamResponse(
            status_code=200,
            headers={"content-type": "application/json"},
            body=path.read_bytes(),
        )
        for path in spec.search_cassettes
    ]
    parsed = adapter.parse(responses, query)
    assert_parsed_inventory_conformance(
        adapter,
        parsed,
        make=make,
        model=model,
        catalog=catalog,
        query=query,
        geo_resolver=geo_resolver,
        schema_path=_SCHEMA_PATH,
    )

    if spec.empty_cassette is not None:
        empty_resp = UpstreamResponse(
            status_code=spec.empty_status_code,
            headers={"content-type": "application/json"},
            body=spec.empty_cassette.read_bytes(),
        )
        empty_parsed = adapter.parse([empty_resp], query)
        assert empty_parsed.vehicles == ()

    if spec.detail_cassette is not None and spec.detail_vin is not None:
        detail_resp = UpstreamResponse(
            status_code=spec.detail_status_code,
            headers={"content-type": "application/json"},
            body=spec.detail_cassette.read_bytes(),
        )
        detail = adapter.parse_detail(
            spec.detail_vin,
            detail_resp,
            ref=spec.detail_ref,
            model=model,
        )
        assert (detail.listing_id or detail.vin) == spec.detail_vin
        assert not detail.not_listed
        assert detail.vehicle is not None


@pytest.mark.parametrize("adapter", _DEFAULT_ADAPTERS, ids=lambda a: a.id)
def test_adapters_routed_through_the_relay_declare_requires_relay(adapter: Adapter) -> None:
    """An adapter whose requests target the relay must declare it, so deploys fail fast without one."""
    relay_settings = Settings(
        env="test",
        edge_auth_enabled=False,
        relay_url="https://relay.example.com",
        relay_key=SecretStr("synthetic-relay-key"),
    )
    relayed = next(a for a in build_default_adapters(relay_settings) if a.id == adapter.id)
    catalog = load_catalog(_REPO_ROOT / "catalog")
    pair = sample_make_and_model(catalog, relayed)
    assert pair is not None
    _make, model = pair
    query = AdapterQuery(
        model=model,
        years=catalog.years_in_window(model),
        zip="90210",
        radius_mi=25,
        geo=GeoResolver.from_dir(_REPO_ROOT / "data" / "geo").lookup_zip("90210")
        if relayed.capabilities.needs_geo
        else None,
    )
    uses_relay = any(
        r.url.startswith("https://relay.example.com/") for r in relayed.build_requests(query)
    )
    assert relayed.capabilities.requires_relay is uses_relay
