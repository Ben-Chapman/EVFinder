"""Architecture boundary and policy lint tests ([CAT-004], [UPS-001], [UPS-002], [UPS-010])."""

from __future__ import annotations

import ast
from pathlib import Path

from evfinder.adapters.base import Adapter, TermsPolicy
from evfinder.adapters.hyundai import HyundaiAdapter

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


def test_every_adapter_implements_protocol_and_complete_terms_policy() -> None:
    adapters: list[Adapter] = [HyundaiAdapter()]
    for adapter in adapters:
        assert isinstance(adapter, Adapter)
        assert isinstance(adapter.policy, TermsPolicy)
        assert adapter.policy.max_cache_ttl > 0
        assert adapter.policy.max_requests_per_search >= 1
        assert adapter.policy.max_retries >= 0
        assert adapter.policy.terms_reviewed_at is not None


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
