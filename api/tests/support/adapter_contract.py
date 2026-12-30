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

"""Shared parametrized adapter conformance assertions.

Every adapter registered in ``evfinder.adapters.registry.REGISTERED_ADAPTERS`` is verified by
``api/tests/contract/test_adapter_conformance.py`` using the helpers below. Each adapter appends an
``AdapterFixtureSpec`` to ``ADAPTER_FIXTURE_SPECS`` so its recorded cassettes automatically run
through schema, normalization, empty-response, detail, and challenge-rejection checks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import jsonschema

from evfinder.adapters.base import (
    Adapter,
    AdapterCapabilities,
    AdapterQuery,
    HeaderException,
    ParsedInventory,
    TermsPolicy,
)
from evfinder.catalog.models import Catalog, CatalogMake, CatalogModel
from evfinder.clock import FixedClock
from evfinder.core.observability import DriftTracker
from evfinder.core.validation import normalize_listing_id
from evfinder.normalize.geo import GeoResolver
from evfinder.normalize.pipeline import normalize_inventory
from evfinder.schemas.models import Links, Media
from evfinder.upstream.types import (
    UpstreamPayloadError,
    UpstreamRequest,
    UpstreamResponse,
    UpstreamStatusError,
)
from tests.support.cassettes import CASSETTES_ROOT, CHALLENGE_403_HTML

_BROWSER_UA_TOKENS_RE = re.compile(
    r"(Mozilla/|Chrome/|Safari/|AppleWebKit/|Firefox/|Gecko/|Edg/|Opera/)",
    re.IGNORECASE,
)
_PROTECTED_ORIGIN_HEADERS = frozenset({"origin", "referer"})
_VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_SAMPLE_VIN = "7YAKR4DA8VY083865"
_SAMPLE_HEX32 = "945da45599a047cbd4a0c7144fa2b497"


@dataclass(frozen=True, slots=True)
class AdapterFixtureSpec:
    """Offline fixture bundle for one registered adapter's conformance checks."""

    adapter_id: str
    make_slug: str
    model_slug: str
    search_zip: str
    radius_mi: int
    search_cassettes: tuple[Path, ...]
    empty_cassette: Path | None = None
    empty_status_code: int = 200
    detail_vin: str | None = None
    detail_ref: dict[str, Any] | None = None
    detail_cassette: Path | None = None
    detail_status_code: int = 200


# Each registered adapter appends its AdapterFixtureSpec here.
ADAPTER_FIXTURE_SPECS: tuple[AdapterFixtureSpec, ...] = (
    AdapterFixtureSpec(
        adapter_id="audi",
        make_slug="audi",
        model_slug="q6-etron",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "audi" / "q6etron_90210_p1.json",
            CASSETTES_ROOT / "audi" / "q6etron_90210_p2.json",
            CASSETTES_ROOT / "audi" / "q6etron_90210_p3.json",
        ),
        empty_cassette=CASSETTES_ROOT / "audi" / "q6etron_99701_empty.json",
        detail_vin="WA1D4BGF1VA002329",
        detail_cassette=CASSETTES_ROOT / "audi" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="bmw",
        make_slug="bmw",
        model_slug="i5",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "bmw" / "i5_90210_p1.json",
            CASSETTES_ROOT / "bmw" / "i5_90210_p2.json",
            CASSETTES_ROOT / "bmw" / "i5_90210_p3.json",
        ),
        empty_cassette=CASSETTES_ROOT / "bmw" / "i5_99701_empty.json",
        detail_vin="WBY63HG07VCY49603",
        detail_cassette=CASSETTES_ROOT / "bmw" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="cadillac",
        make_slug="cadillac",
        model_slug="lyriq",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "cadillac" / "lyriq_90210_p1.json",
            CASSETTES_ROOT / "cadillac" / "lyriq_90210_facets.json",
        ),
        empty_cassette=CASSETTES_ROOT / "cadillac" / "lyriq_empty_99701.json",
        detail_vin="1GYKPURK5VZ305779",
        detail_ref={"model_slug": "lyriq", "model_year": 2027},
        detail_cassette=CASSETTES_ROOT / "cadillac" / "lyriq_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="chevrolet",
        make_slug="chevrolet",
        model_slug="equinox-ev",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "chevrolet" / "equinox_ev_90210_p1.json",
            CASSETTES_ROOT / "chevrolet" / "equinox_ev_90210_p2.json",
            CASSETTES_ROOT / "chevrolet" / "equinox_ev_90210_facets.json",
        ),
        empty_cassette=CASSETTES_ROOT / "chevrolet" / "equinox_ev_empty_99701.json",
        detail_vin="3GN7DMRP0TS193541",
        detail_ref={"model_slug": "equinox-ev", "model_year": 2026},
        detail_cassette=CASSETTES_ROOT / "chevrolet" / "equinox_ev_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="ford",
        make_slug="ford",
        model_slug="mustang-mach-e",
        search_zip="90210",
        radius_mi=50,
        search_cassettes=(CASSETTES_ROOT / "ford" / "mache_90210_r50.json",),
        empty_cassette=CASSETTES_ROOT / "ford" / "mache_empty.json",
        detail_vin="3FMTK3R77TMA11633",
        detail_ref={"model_slug": "mustang-mach-e", "model_year": 2026},
        detail_cassette=CASSETTES_ROOT / "ford" / "mache_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="genesis",
        make_slug="genesis",
        model_slug="gv60",
        search_zip="90210",
        radius_mi=100,
        search_cassettes=(
            CASSETTES_ROOT / "genesis" / "gv60_90210.json",
            CASSETTES_ROOT / "genesis" / "gv60_magma_90210.json",
        ),
        empty_cassette=CASSETTES_ROOT / "genesis" / "gv60_empty.json",
        detail_vin="KMUKB4SA8VU034801",
        detail_ref={"model_slug": "gv60", "model_year": 2027, "dealer_zip": "90404"},
        detail_cassette=CASSETTES_ROOT / "genesis" / "gv60_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="gmc",
        make_slug="gmc",
        model_slug="hummer-ev-pickup",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "gmc" / "hummer_ev_pickup_90210_p1.json",
            CASSETTES_ROOT / "gmc" / "hummer_ev_pickup_90210_p2.json",
            CASSETTES_ROOT / "gmc" / "hummer_ev_pickup_90210_p3.json",
            CASSETTES_ROOT / "gmc" / "hummer_ev_pickup_90210_facets.json",
        ),
        empty_cassette=CASSETTES_ROOT / "gmc" / "sierra_ev_empty_99701.json",
        detail_vin="1GT4EBDD5TU601848",
        detail_ref={"model_slug": "hummer-ev-pickup", "model_year": 2026},
        detail_cassette=CASSETTES_ROOT / "gmc" / "hummer_ev_pickup_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="honda",
        make_slug="honda",
        model_slug="prologue",
        search_zip="90210",
        radius_mi=50,
        search_cassettes=(
            CASSETTES_ROOT / "honda" / "prologue_2026_90210.json",
            CASSETTES_ROOT / "honda" / "prologue_2025_90210.json",
        ),
        empty_cassette=CASSETTES_ROOT / "honda" / "prologue_2026_99950_empty.json",
    ),
    AdapterFixtureSpec(
        adapter_id="hyundai",
        make_slug="hyundai",
        model_slug="ioniq-5",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "hyundai" / "ioniq5_90210_p1.json",
            CASSETTES_ROOT / "hyundai" / "ioniq5_90210_p2.json",
        ),
        empty_cassette=CASSETTES_ROOT / "hyundai" / "ioniq5_empty.json",
        detail_vin="7YAKR4DA8VY083865",
        detail_ref={"model_slug": "ioniq-5", "model_year": 2027},
        detail_cassette=CASSETTES_ROOT / "hyundai" / "ioniq5_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="hyundai",
        make_slug="hyundai",
        model_slug="ioniq-9",
        search_zip="90210",
        radius_mi=50,
        search_cassettes=(
            CASSETTES_ROOT / "hyundai" / "ioniq9_90210_p1.json",
            CASSETTES_ROOT / "hyundai" / "ioniq9_90210_p2.json",
        ),
        empty_cassette=CASSETTES_ROOT / "hyundai" / "ioniq6_90210_empty.json",
        detail_vin="7YAMTFS35TY009911",
        detail_ref={"model_slug": "ioniq-9", "model_year": 2026},
        detail_cassette=CASSETTES_ROOT / "hyundai" / "ioniq9_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="kia",
        make_slug="kia",
        model_slug="ev6",
        search_zip="90210",
        radius_mi=100,
        search_cassettes=(
            CASSETTES_ROOT / "kia" / "ev6_90210_2025.json",
            CASSETTES_ROOT / "kia" / "ev6_90210_2026.json",
            CASSETTES_ROOT / "kia" / "ev6_90210_2027.json",
        ),
        empty_cassette=CASSETTES_ROOT / "kia" / "kia_empty_no_dealers.json",
        detail_vin="5XYC3DJC6TG016805",
        detail_ref={"model_slug": "ev6", "model_year": 2026, "dealer_zip": "90404"},
        detail_cassette=CASSETTES_ROOT / "kia" / "ev6_vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="lucid",
        make_slug="lucid",
        model_slug="air",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(CASSETTES_ROOT / "lucid" / "air_90210.json",),
        empty_cassette=CASSETTES_ROOT / "lucid" / "air_empty.json",
        detail_vin="50EA1PGA7VA027833",
        detail_ref={
            "model_slug": "air",
            "model_year": 2027,
            "dealer_code": "6ab6ac265c6347150a72b2dc.IFBRGT",
        },
        detail_cassette=CASSETTES_ROOT / "lucid" / "air_detail.json",
        detail_status_code=201,
    ),
    AdapterFixtureSpec(
        adapter_id="lucid",
        make_slug="lucid",
        model_slug="gravity",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(CASSETTES_ROOT / "lucid" / "gravity_90210.json",),
        empty_cassette=CASSETTES_ROOT / "lucid" / "air_empty.json",
        detail_vin="7UUG1TJK0VA009201",
        detail_ref={
            "model_slug": "gravity",
            "model_year": 2027,
            "dealer_code": "69c9275ac2cd6e8f4b38a5ad.2VEYS1",
        },
        detail_cassette=CASSETTES_ROOT / "lucid" / "gravity_detail.json",
        detail_status_code=201,
    ),
    AdapterFixtureSpec(
        adapter_id="mercedes-benz",
        make_slug="mercedes-benz",
        model_slug="cla-electric",
        search_zip="90210",
        radius_mi=50,
        search_cassettes=(
            CASSETTES_ROOT / "mercedes-benz" / "cla_electric_90210_p1.json",
            CASSETTES_ROOT / "mercedes-benz" / "cla_electric_90210_p2.json",
        ),
        empty_cassette=CASSETTES_ROOT / "mercedes-benz" / "cla_electric_99701_empty.json",
        detail_vin="W1KFJ1DB4VJ094870",
        detail_cassette=CASSETTES_ROOT / "mercedes-benz" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="mini",
        make_slug="mini",
        model_slug="countryman-se-all4",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=tuple(
            CASSETTES_ROOT / "mini" / f"countryman_se_all4_90210_p{n}.json" for n in (1, 2)
        ),
        empty_cassette=CASSETTES_ROOT / "mini" / "countryman_se_all4_99701_empty.json",
        detail_vin="WMZ53GA09S7R64823",
        detail_cassette=CASSETTES_ROOT / "mini" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="nissan",
        make_slug="nissan",
        model_slug="leaf",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "nissan" / "leaf_90210_p1.json",
            CASSETTES_ROOT / "nissan" / "leaf_90210_p2.json",
        ),
        empty_cassette=CASSETTES_ROOT / "nissan" / "leaf_99701_widened.json",
        detail_vin="JN1AZ2CA8TM302856",
        detail_cassette=CASSETTES_ROOT / "nissan" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="rivian",
        make_slug="rivian",
        model_slug="r1s",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(CASSETTES_ROOT / "rivian" / "r1s_90210.json",),
        empty_cassette=CASSETTES_ROOT / "rivian" / "r1s_99701_no_dc.json",
        empty_status_code=400,
        detail_vin="945da45599a047cbd4a0c7144fa2b497",
        detail_ref={"model_slug": "r1s", "model_year": 2026},
        detail_cassette=CASSETTES_ROOT / "rivian" / "r1s_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="subaru",
        make_slug="subaru",
        model_slug="solterra",
        search_zip="90210",
        radius_mi=50,
        search_cassettes=(
            CASSETTES_ROOT / "subaru" / "dealers_90210_r50.json",
            CASSETTES_ROOT / "subaru" / "solterra_90210_r50_inventory.json",
        ),
        empty_cassette=CASSETTES_ROOT / "subaru" / "dealers_99950_r25_empty.json",
        detail_vin="JTMBEAGC6VA001543",
        detail_ref={"model_slug": "solterra", "model_year": 2027, "dealer_code": "406037"},
        detail_cassette=CASSETTES_ROOT / "subaru" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="volkswagen",
        make_slug="volkswagen",
        model_slug="id.4",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=tuple(
            CASSETTES_ROOT / "volkswagen" / f"id4_90210_p{page}.json" for page in range(1, 6)
        ),
        empty_cassette=CASSETTES_ROOT / "volkswagen" / "id4_99701_empty.json",
        detail_vin="1V2CRPE80TC001130",
        detail_ref={"model_slug": "id.4", "model_year": 2026, "dealer_code": "USA22507VW260090"},
        detail_cassette=CASSETTES_ROOT / "volkswagen" / "vin_detail.json",
    ),
    AdapterFixtureSpec(
        adapter_id="volvo",
        make_slug="volvo",
        model_slug="ex30",
        search_zip="90210",
        radius_mi=25,
        search_cassettes=(
            CASSETTES_ROOT / "volvo" / "ex30_90210_p1.json",
            CASSETTES_ROOT / "volvo" / "ex30_90210_p2.json",
        ),
        empty_cassette=CASSETTES_ROOT / "volvo" / "ex90_99701_empty.json",
        detail_vin="7JDDD3VK0TG060655",
        detail_cassette=CASSETTES_ROOT / "volvo" / "vin_detail.json",
    ),
)


def sample_make_and_model(
    catalog: Catalog, adapter: Adapter
) -> tuple[CatalogMake, CatalogModel] | None:
    """Return the first non-retired catalog (make, model) matching ``adapter.id``."""
    for make in catalog.makes:
        if make.adapter != adapter.id:
            continue
        for model in make.models:
            if model.lifecycle != "retired" and catalog.years_in_window(model):
                return make, model
    return None


def assert_adapter_protocol_and_metadata(adapter: Adapter) -> None:
    """Verify adapter protocol shape, version, capabilities, image_hosts, and TermsPolicy."""
    assert isinstance(adapter, Adapter), f"{adapter!r} does not satisfy Adapter protocol"
    assert isinstance(adapter.id, str) and _VALID_SLUG_RE.fullmatch(adapter.id), (
        f"Invalid adapter.id: {adapter.id!r}"
    )
    assert isinstance(adapter.version, str) and adapter.version.strip(), (
        f"{adapter.id}: adapter.version must be non-empty"
    )
    assert isinstance(adapter.capabilities, AdapterCapabilities)
    assert isinstance(adapter.policy, TermsPolicy)

    policy = adapter.policy
    assert policy.max_cache_ttl > 0, f"{adapter.id}: max_cache_ttl must be > 0"
    assert policy.max_requests_per_search >= 1, f"{adapter.id}: max_requests_per_search >= 1"
    assert policy.max_retries >= 0, f"{adapter.id}: max_retries >= 0"
    assert policy.terms_reviewed_at is not None, f"{adapter.id}: terms_reviewed_at required"

    if policy.extra_headers:
        assert policy.notes and policy.notes.strip(), (
            f"{adapter.id}: TermsPolicy.notes must document declared extra_headers exceptions"
        )
        for exc in policy.extra_headers:
            assert isinstance(exc, HeaderException)
            assert exc.name.strip() and exc.value.strip() and exc.reason.strip()

    caps = adapter.capabilities
    assert caps.max_radius >= 1
    assert len(caps.allowed_transports) >= 1
    assert len(caps.image_hosts) >= 1, f"{adapter.id}: capabilities.image_hosts must be declared"
    for origin in caps.image_hosts:
        parsed = urlsplit(origin)
        assert parsed.scheme == "https" and parsed.netloc and parsed.path == "", (
            f"{adapter.id}: invalid image_host origin {origin!r} (expected https://<host>)"
        )
        assert "*" not in origin, f"{adapter.id}: wildcard not allowed in image_hosts: {origin!r}"


def validate_adapter_headers(adapter: Adapter, requests: Sequence[UpstreamRequest]) -> list[str]:
    """Return a list of outbound header policy violations for ``requests``."""
    violations: list[str] = []
    declared: dict[str, list[HeaderException]] = {}
    for exc in adapter.policy.extra_headers:
        declared.setdefault(exc.name.strip().lower(), []).append(exc)

    def _is_declared(header_name_lower: str, val: str) -> bool:
        return any(exc.matches(val) for exc in declared.get(header_name_lower, ()))

    for req in requests:
        if not req.url.startswith("https://"):
            violations.append(f"{adapter.id}: non-HTTPS upstream URL {req.url!r}")
        if req.method.upper() not in ("GET", "POST"):
            violations.append(f"{adapter.id}: unsupported HTTP method {req.method!r}")

        for raw_name, raw_val in req.headers.items():
            if raw_val is None:  # pyright: ignore[reportUnnecessaryComparison]
                violations.append(f"{adapter.id}: None header value for {raw_name!r}")
                continue
            name_l = raw_name.strip().lower()
            val_s = raw_val.strip()

            if name_l in _PROTECTED_ORIGIN_HEADERS:
                if not _is_declared(name_l, val_s):
                    violations.append(
                        f"{adapter.id}: undeclared {raw_name!r} header ({val_s!r}) — "
                        "must be declared in TermsPolicy.extra_headers with a reason"
                    )
            elif name_l == "user-agent":
                if _BROWSER_UA_TOKENS_RE.search(val_s):
                    if not _is_declared("user-agent", val_s):
                        violations.append(
                            f"{adapter.id}: undeclared browser-like User-Agent ({val_s!r}) — "
                            "must use genuine python-httpx2/<ver> default or a declared HeaderException"
                        )
                elif not val_s.startswith("python-httpx2/") and not _is_declared(
                    "user-agent", val_s
                ):
                    violations.append(
                        f"{adapter.id}: undeclared non-httpx2 User-Agent ({val_s!r}) — "
                        "must use genuine python-httpx2/<ver> default or a declared HeaderException"
                    )

        if req.fallback_user_agent and _BROWSER_UA_TOKENS_RE.search(req.fallback_user_agent):
            violations.append(
                f"{adapter.id}: fallback_user_agent must never be browser-like ({req.fallback_user_agent!r})"
            )
        if req.forward_user_agent and not adapter.policy.forward_user_agent:
            violations.append(
                f"{adapter.id}: forwards the visitor User-Agent without declaring "
                "TermsPolicy.forward_user_agent"
            )

    return violations


def assert_adapter_headers_compliant(adapter: Adapter, requests: Sequence[UpstreamRequest]) -> None:
    """Assert every built request satisfies the outbound headers policy."""
    violations = validate_adapter_headers(adapter, requests)
    assert not violations, "Outbound header policy violations:\n" + "\n".join(violations)


def assert_adapter_detail_consistency(
    adapter: Adapter, model: CatalogModel, *, ref: dict[str, Any] | None = None
) -> None:
    """Verify ``capabilities.has_detail`` agrees with ``build_detail_request``.

    ``ref`` is the make's recorded detail ref. Adapters that cannot build a detail request from a
    VIN alone (``supports_vin_only_detail=False``, e.g. Volkswagen needs its car ID key) must be
    exercised with that recorded ref; without one, the generic model slug/year ref must not
    fabricate a request.
    """
    sample_ref: dict[str, Any] | None = (
        dict(ref)
        if ref
        else {
            "model_slug": model.slug,
            "model_year": model.supported_years[0],
        }
    )
    sample_id = _SAMPLE_HEX32 if adapter.capabilities.listing_id_format == "hex32" else _SAMPLE_VIN
    req = adapter.build_detail_request(sample_id, sample_ref, model=model)
    if ref is None and not adapter.capabilities.supports_vin_only_detail:
        assert req is None, (
            f"{adapter.id}: build_detail_request fabricated a request without a recorded detail ref"
        )
        return
    if adapter.capabilities.has_detail:
        assert req is not None, (
            f"{adapter.id}: has_detail=True but build_detail_request returned None"
        )
        assert_adapter_headers_compliant(adapter, [req])
    else:
        assert req is None, (
            f"{adapter.id}: has_detail=False but build_detail_request returned a request"
        )


def assert_adapter_rejects_challenge_html(adapter: Adapter, query: AdapterQuery) -> None:
    """Assert 403 HTML anti-bot challenge responses raise UpstreamPayloadError/UpstreamStatusError."""
    challenge = UpstreamResponse(
        status_code=403,
        headers={"content-type": "text/html; charset=utf-8"},
        body=CHALLENGE_403_HTML,
    )
    raised = False
    try:
        adapter.parse([challenge], query)
    except UpstreamPayloadError, UpstreamStatusError:
        raised = True
    assert raised, f"{adapter.id}: parse() did not reject 403 challenge HTML with an UpstreamError"


def assert_parsed_inventory_conformance(
    adapter: Adapter,
    parsed: ParsedInventory,
    *,
    make: CatalogMake,
    model: CatalogModel,
    catalog: Catalog,
    query: AdapterQuery,
    geo_resolver: GeoResolver,
    schema_path: Path,
) -> None:
    """Verify parsed vehicles normalize cleanly, leak no raw fields, and pass JSON Schema."""
    assert len(parsed.vehicles) >= 1, f"{adapter.id}: fixture produced 0 vehicles"
    id_fmt = adapter.capabilities.listing_id_format
    for rv in parsed.vehicles:
        raw_id = rv.listing_id if rv.listing_id is not None else rv.vin
        assert normalize_listing_id(raw_id, fmt=id_fmt) is not None, (
            f"{adapter.id}: invalid listing id {raw_id!r} for format {id_fmt!r}"
        )
        assert rv.model_year >= 2000, f"{adapter.id}: invalid model_year {rv.model_year}"
        assert isinstance(rv.media, Media)
        if adapter.policy.image_policy == "hotlink_only":
            assert rv.media.hotlink_only is True
        assert isinstance(rv.links, Links)
        if rv.seller_type == "DEALER":
            assert rv.dealer is not None and (rv.dealer.raw_code or rv.dealer.name), (
                f"{adapter.id}: DEALER vehicle missing dealer identity"
            )

    clock = FixedClock(datetime(2026, 12, 7, 15, 0, tzinfo=UTC))
    drift = DriftTracker(clock=clock, version="2.0.0-test")
    resp = normalize_inventory(
        parsed=parsed,
        catalog=catalog,
        make=make,
        model=model,
        adapter=adapter,
        query=query,
        geo_resolver=geo_resolver,
        drift=drift,
        fetched_at=clock.now(),
        complete=True,
        warnings=[],
    )
    wire = json.loads(resp.model_dump_json(by_alias=True))

    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator_schema = {
        "$schema": schema["$schema"],
        "$defs": schema["$defs"],
        "$ref": "#/$defs/InventoryResponse",
    }
    jsonschema.validate(instance=wire, schema=validator_schema)

    assert len(wire["vehicles"]) >= 1
    for v in wire["vehicles"]:
        assert isinstance(v["modelYear"], int)
        assert v["media"] is not None
        if v["seller"]["type"] == "DEALER":
            assert v["dealerCode"], f"{adapter.id}: normalized DEALER vehicle missing dealerCode"
            assert v["dealerCode"] in wire["dealers"]
    assert wire["meta"]["disclaimers"] == list(adapter.policy.required_disclaimers)
    if adapter.policy.scope_label is not None:
        assert wire["meta"]["scopeLabel"] == adapter.policy.scope_label
    else:
        assert "scopeLabel" not in wire["meta"]
