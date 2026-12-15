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

"""Architecture boundary and policy lint tests."""

from __future__ import annotations

import ast
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from evfinder.adapters.base import (
    Adapter,
    AdapterCapabilities,
    AdapterQuery,
    HeaderException,
    ParsedDetail,
    ParsedInventory,
    TermsPolicy,
)
from evfinder.adapters.registry import build_default_adapters
from evfinder.catalog.loader import load_catalog
from evfinder.catalog.models import CatalogModel
from evfinder.clock import Clock
from evfinder.schemas.models import Geo
from evfinder.settings import Settings
from evfinder.upstream.types import UpstreamRequest, UpstreamResponse, UpstreamTransport
from tests.support.adapter_contract import (
    assert_adapter_headers_compliant,
    assert_adapter_protocol_and_metadata,
    sample_make_and_model,
    validate_adapter_headers,
)

EVFINDER_PKG = Path(__file__).resolve().parents[2] / "evfinder"


def _imported_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_routes_never_import_adapter_internals() -> None:
    for path in (EVFINDER_PKG / "routes").glob("*.py"):
        imports = _imported_modules(path)
        bad = [m for m in imports if m.startswith("evfinder.adapters")]
        assert not bad, f"{path.name} imports adapter internals: {bad}"


def test_adapters_never_import_httpx2_directly() -> None:
    for path in (EVFINDER_PKG / "adapters").glob("*.py"):
        imports = _imported_modules(path)
        assert "httpx2" not in imports, f"{path.name} must not import httpx2 directly"
        assert "httpx" not in imports, f"{path.name} must not import httpx directly"


def test_adapters_never_read_the_visitor_user_agent_directly() -> None:
    """Only the transport reads the visitor UA, for declared opt-in requests."""
    for path in (EVFINDER_PKG / "adapters").glob("*.py"):
        imports = _imported_modules(path)
        assert "evfinder.upstream.visitor" not in imports, (
            f"{path.name} must opt in with TermsPolicy.forward_user_agent, not read the visitor UA"
        )


def test_every_adapter_implements_protocol_and_complete_terms_policy() -> None:
    adapters = build_default_adapters(Settings(env="test", edge_auth_enabled=False))
    assert len(adapters) >= 1
    for adapter in adapters:
        assert_adapter_protocol_and_metadata(adapter)


def test_registered_adapters_outbound_headers_follow_policy() -> None:
    """No adapter may forge UA/Origin/Referer without a declared exception."""
    cfg = Settings(env="test", edge_auth_enabled=False)
    catalog = load_catalog(cfg.catalog_dir)
    for adapter in build_default_adapters(cfg):
        picked = sample_make_and_model(catalog, adapter)
        assert picked is not None, f"Adapter {adapter.id!r} has no matching catalog model"
        _make, model = picked
        geo = (
            Geo(lat=34.0901, lon=-118.4065, precision="ZIP")
            if adapter.capabilities.needs_geo
            else None
        )
        query = AdapterQuery(
            model=model,
            years=catalog.years_in_window(model),
            zip="90210",
            radius_mi=25,
            geo=geo,
        )
        requests = list(adapter.build_requests(query))
        assert requests, f"Adapter {adapter.id!r} returned no inventory requests"
        detail_req = adapter.build_detail_request(
            "7YAKR4DA8VY083865",
            {"model_slug": model.slug, "model_year": model.supported_years[0]},
            model=model,
        )
        if detail_req is not None:
            requests.append(detail_req)
        assert_adapter_headers_compliant(adapter, requests)


def test_adapters_contain_no_raw_browser_ua_strings() -> None:
    """Adapters must never embed browser User-Agent strings in source code."""
    for path in (EVFINDER_PKG / "adapters").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "Mozilla/" not in text, f"Browser User-Agent literal found in {path.name}"


class _HeaderTestAdapter:
    id = "synthetic"
    version = "1.0"
    capabilities = AdapterCapabilities(image_hosts=("https://cdn.example.com",))

    def __init__(self, policy: TermsPolicy) -> None:
        self.policy = policy

    def build_requests(self, q: AdapterQuery) -> list[UpstreamRequest]:
        del q
        return []

    def next_requests(
        self, first: UpstreamResponse, q: AdapterQuery, *, max_pages: int
    ) -> list[UpstreamRequest]:
        del first, q, max_pages
        return []

    def parse(self, responses: list[UpstreamResponse], q: AdapterQuery) -> ParsedInventory:
        del responses, q
        return ParsedInventory(vehicles=(), total_reported=0, total_pages=1)

    def build_detail_request(
        self, vin: str, ref: dict[str, Any] | None, *, model: CatalogModel | None = None
    ) -> UpstreamRequest | None:
        del vin, ref, model
        return None

    def parse_detail(
        self,
        vin: str,
        response: UpstreamResponse,
        *,
        ref: dict[str, Any] | None = None,
        model: CatalogModel | None = None,
    ) -> ParsedDetail:
        del response, ref, model
        from evfinder.schemas.models import Links

        return ParsedDetail(vin=vin, model_slug=None, vehicle=None, items=(), links=Links())

    async def detail(
        self,
        vin: str,
        ref: dict[str, Any] | None,
        *,
        transport: UpstreamTransport,
        clock: Clock,
        model: CatalogModel | None = None,
        read_timeout: float | None = None,
    ) -> ParsedDetail | None:
        del vin, ref, transport, clock, model, read_timeout
        return None


def _base_policy(**overrides: Any) -> TermsPolicy:
    defaults: dict[str, Any] = {
        "max_cache_ttl": 300,
        "history_allowed": False,
        "panel_allowed": False,
        "max_requests_per_search": 5,
        "max_retries": 1,
        "required_disclaimers": (),
        "link_policy": "standard",
        "image_policy": "hotlink_only",
        "geo_registry_allowed": True,
        "totals_allowed": True,
        "terms_url": None,
        "terms_reviewed_at": date(2026, 12, 8),
    }
    defaults.update(overrides)
    return TermsPolicy(**defaults)


def test_header_exception_policy_rejects_undeclared_and_accepts_declared() -> None:
    strict_adapter = _HeaderTestAdapter(_base_policy())
    assert isinstance(strict_adapter, Adapter)

    # Undeclared Referer, Origin, browser-like UA, and non-httpx2 EVFinder/ UA must all be rejected.
    bad_reqs = [
        UpstreamRequest(
            method="GET",
            url="https://api.example.com/inv",
            headers={"Referer": "https://www.example.com/"},
        ),
        UpstreamRequest(
            method="GET",
            url="https://api.example.com/inv",
            headers={"Origin": "https://www.example.com"},
        ),
        UpstreamRequest(
            method="GET",
            url="https://api.example.com/inv",
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"},
        ),
        UpstreamRequest(
            method="GET",
            url="https://api.example.com/inv",
            headers={"User-Agent": "EVFinder/2.0 (+https://theevfinder.com)"},
        ),
        UpstreamRequest(
            method="GET",
            url="https://api.example.com/inv",
            fallback_user_agent="Mozilla/5.0 AppleWebKit/537.36",
        ),
    ]
    violations = validate_adapter_headers(strict_adapter, bad_reqs)
    assert len(violations) == 5
    assert any("Referer" in v for v in violations)
    assert any("Origin" in v for v in violations)
    assert any("browser-like User-Agent" in v for v in violations)
    assert any("non-httpx2 User-Agent" in v for v in violations)
    assert any("fallback_user_agent" in v for v in violations)

    # HeaderException requires a non-empty reason, valid prefix path, and unique names.
    with pytest.raises(ValueError, match="reason"):
        HeaderException(name="Referer", value="https://www.example.com/", reason="  ")
    with pytest.raises(ValueError, match="https://<host>/ path"):
        HeaderException(
            name="Referer",
            value="https://www.example.com",
            reason="Missing trailing slash would match evil lookalike host.",
            match="prefix",
        )
    with pytest.raises(ValueError, match="Duplicate header exception"):
        _base_policy(
            extra_headers=(
                HeaderException(name="Referer", value="https://a.example.com/", reason="r1"),
                HeaderException(name="referer", value="https://b.example.com/", reason="r2"),
            )
        )

    # Declared exception with notes passes protocol and request validation.
    declared_policy = _base_policy(
        extra_headers=(
            HeaderException(
                name="Referer",
                value="https://www.example.com/",
                reason="Endpoint returns 403 without Referer header.",
            ),
        ),
        notes="Requires Referer: https://www.example.com/ per upstream research.",
    )
    declared_adapter = _HeaderTestAdapter(declared_policy)
    assert_adapter_protocol_and_metadata(declared_adapter)
    assert_adapter_headers_compliant(
        declared_adapter,
        [
            UpstreamRequest(
                method="POST",
                url="https://api.example.com/inv",
                headers={
                    "Accept": "application/json",
                    **declared_policy.extra_header_map(),
                },
            )
        ],
    )


def test_visitor_user_agent_forwarding_needs_a_declared_opt_in() -> None:
    """Only adapters declaring forward_user_agent may send the visitor's UA."""
    forwarding = UpstreamRequest(
        method="GET", url="https://api.example.com/inv", forward_user_agent=True
    )
    violations = validate_adapter_headers(_HeaderTestAdapter(_base_policy()), [forwarding])
    assert len(violations) == 1
    assert "without declaring TermsPolicy.forward_user_agent" in violations[0]

    with pytest.raises(ValueError, match="forward_user_agent requires notes"):
        _base_policy(forward_user_agent=True)
    declared = _HeaderTestAdapter(
        _base_policy(forward_user_agent=True, notes="Akamai answers 403 to non-browser UAs.")
    )
    assert_adapter_protocol_and_metadata(declared)
    assert_adapter_headers_compliant(declared, [forwarding])


def test_no_unjustified_verify_false_in_codebase() -> None:
    for path in EVFINDER_PKG.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "verify=False" not in text, f"Unjustified verify=False found in {path}"


def test_no_private_spec_references_in_public_api_and_delivery_files() -> None:
    repo_root = EVFINDER_PKG.parents[1]
    forbidden = ("ARCHITECTURE.md", "REQUIREMENTS.md", "docs/rewrite", "docs/private")
    targets: list[Path] = [
        *EVFINDER_PKG.rglob("*.py"),
        *(repo_root / "catalog").rglob("*"),
        *(repo_root / "deploy").rglob("*"),
        repo_root / "Dockerfile",
        repo_root / ".dockerignore",
        repo_root / ".gcloudignore",
        repo_root / "cloudbuild.yaml",
        repo_root / "cloudbuild-pr.yaml",
    ]
    for path in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"Private reference {token!r} leaked in {path}"


# Requirement IDs (prefix, dash, number or make code), decision-log section marks and
# narrative about who decided what belong in the private docs, never in public sources.
_PRIVATE_DOC_CITATION = re.compile(
    r"(?<![\w-])(?:MFR-[A-Z0-9]{2,3}|(?:UPS|API|RES|NFR|UX|URL|SRCH|TST|FLT|CAT|VIEW|OPS|HIST"
    r"|DET|MSG|SEO|DOC|A11Y|ANL|SEC|PERF|CMP|BL)-\d{2,3})\b"
    "|\u00a7"
    r"|(?i:\bowner[- ](?:approved|decision|directed|accepted)\b)"
)
_SKIP_DIRS = frozenset({"node_modules", "cassettes", "__pycache__", ".venv", "dist", "build"})
_TEXT_SUFFIXES = frozenset(
    {".py", ".js", ".mjs", ".ts", ".json", ".yaml", ".yml", ".toml", ".md", ".sh", ".txt"}
)


def _public_source_files(repo_root: Path) -> list[Path]:
    roots = [
        repo_root / name
        for name in ("api/evfinder", "api/tests", "api/schema", "scripts", "relay", "catalog")
    ] + [repo_root / "deploy", repo_root / ".github"]
    files = [
        repo_root / name
        for name in (
            "Dockerfile",
            "cloudbuild.yaml",
            "cloudbuild-pr.yaml",
            "README.md",
            "api/pyproject.toml",
        )
    ]
    for root in roots:
        for path in root.rglob("*"):
            rel = path.relative_to(repo_root).parts
            if _SKIP_DIRS.intersection(rel) or not path.is_file():
                continue
            if path.suffix in _TEXT_SUFFIXES or path.name == "Dockerfile":
                files.append(path)
    return [f for f in files if f.is_file()]


def test_public_sources_carry_no_requirement_ids_or_decision_citations() -> None:
    repo_root = EVFINDER_PKG.parents[1]
    leaks = []
    for path in _public_source_files(repo_root):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if match := _PRIVATE_DOC_CITATION.search(line):
                leaks.append(f"{path.relative_to(repo_root)}:{lineno}: {match.group(0)!r}")
    assert leaks == [], "Private doc citations in public sources:\n" + "\n".join(leaks)


def test_importing_the_app_does_not_import_heavy_start_up_modules() -> None:
    """GCS client + jsonschema are lazy so they stay off the container start-up path."""
    import subprocess
    import sys

    code = (
        "import sys, evfinder.app\n"
        "heavy = [m for m in ('google.cloud.storage', 'jsonschema') if m in sys.modules]\n"
        "print(','.join(heavy))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
