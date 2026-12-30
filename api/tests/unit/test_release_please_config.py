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

"""Guardrails for release-please manifest configuration and GitHub Actions workflow."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def test_release_please_manifest_tracks_root_semver() -> None:
    manifest = json.loads(
        (_REPO_ROOT / ".release-please-manifest.json").read_text(encoding="utf-8")
    )
    assert list(manifest.keys()) == ["."]
    assert _SEMVER_RE.match(manifest["."]), f"invalid semver: {manifest['.']!r}"


def test_release_please_config_unified_root_and_v2_extra_files() -> None:
    cfg: dict[str, Any] = json.loads(
        (_REPO_ROOT / "release-please-config.json").read_text(encoding="utf-8")
    )

    assert cfg["$schema"] == (
        "https://raw.githubusercontent.com/googleapis/release-please/main/schemas/config.json"
    )
    assert cfg["release-type"] == "simple"
    assert cfg["include-v-in-tag"] is True
    assert cfg["include-component-in-tag"] is False
    # Deprecated sticky config option must not be left in config; use Release-As commit footer.
    assert "release-as" not in cfg

    sections = {entry["type"]: entry for entry in cfg["changelog-sections"]}
    for visible in ("feat", "fix", "perf", "revert"):
        assert sections[visible]["hidden"] is False
    for hidden in ("chore", "docs", "style", "refactor", "test", "build", "ci"):
        assert sections[hidden]["hidden"] is True

    assert list(cfg["packages"].keys()) == ["."]
    root_pkg = cfg["packages"]["."]
    assert "release-as" not in root_pkg
    assert root_pkg["changelog-path"] == "CHANGELOG.md"

    extra_files = root_pkg["extra-files"]
    paths = [entry["path"] for entry in extra_files]
    assert "app/package.json" not in paths
    assert set(paths) == {
        "api/pyproject.toml",
        "api/uv.lock",
        "web/package.json",
        "web/package-lock.json",
    }

    for entry in extra_files:
        assert (_REPO_ROOT / entry["path"]).is_file(), f"missing extra-file: {entry['path']}"

    # Verify api/uv.lock jsonpath accounts for release-please TaggedTOMLParser (.value)
    # and matches the actual package name in api/pyproject.toml.
    pyproject = tomllib.loads((_REPO_ROOT / "api" / "pyproject.toml").read_text(encoding="utf-8"))
    pkg_name = pyproject["project"]["name"]
    uv_entries = [e for e in extra_files if e["path"] == "api/uv.lock"]
    assert len(uv_entries) == 1
    assert uv_entries[0]["type"] == "toml"
    assert f"@.name.value=='{pkg_name}'" in uv_entries[0]["jsonpath"]

    # Verify web/package-lock.json updates both root and packages[''] versions.
    lock_jsonpaths = {e["jsonpath"] for e in extra_files if e["path"] == "web/package-lock.json"}
    assert lock_jsonpaths == {"$.version", "$.packages[''].version"}


def test_release_please_workflow_manifest_mode_permissions_and_concurrency() -> None:
    wf: dict[Any, Any] = yaml.safe_load(
        (_REPO_ROOT / ".github" / "workflows" / "release-please.yml").read_text(encoding="utf-8")
    )

    # PyYAML parses unquoted `on:` as boolean True.
    triggers = wf.get("on", wf.get(True))
    assert isinstance(triggers, dict)
    assert triggers["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in triggers

    assert wf["permissions"] == {
        "contents": "write",
        "issues": "write",
        "pull-requests": "write",
    }
    assert wf["concurrency"]["group"] == "release-please-${{ github.ref }}"
    assert wf["concurrency"]["cancel-in-progress"] is False

    steps = wf["jobs"]["release-please"]["steps"]
    app_token_steps = [
        s for s in steps if str(s.get("uses", "")).startswith("actions/create-github-app-token@")
    ]
    assert len(app_token_steps) == 1
    app_token_step = app_token_steps[0]
    assert app_token_step["id"] == "app-token"
    assert app_token_step["if"] == "steps.app-auth.outputs.enabled == 'true'"
    assert app_token_step["with"] == {
        "client-id": "${{ secrets.RELEASE_PLEASE_APP_CLIENT_ID }}",
        "private-key": "${{ secrets.RELEASE_PLEASE_APP_PRIVATE_KEY }}",
    }

    rp_steps = [
        s for s in steps if str(s.get("uses", "")).startswith("googleapis/release-please-action@")
    ]
    assert len(rp_steps) == 1
    rp_step = rp_steps[0]
    with_args = rp_step["with"]
    assert with_args["token"] == "${{ steps.app-token.outputs.token || secrets.GITHUB_TOKEN }}"
    assert with_args["target-branch"] == "main"
    assert with_args["config-file"] == "release-please-config.json"
    assert with_args["manifest-file"] == ".release-please-manifest.json"
    # Manifest mode must read release-type from release-please-config.json.
    assert "release-type" not in with_args


def test_ci_workflow_runs_fast_validation_on_release_please_prs() -> None:
    wf: dict[Any, Any] = yaml.safe_load(
        (_REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    jobs = wf["jobs"]

    for fast_job in ("api", "web", "format"):
        job_if = str(jobs[fast_job]["if"])
        assert "release-please--" not in job_if, f"{fast_job} must run on release-please PRs"
        assert "chore(main): release " in job_if

    for skipped_job in ("e2e", "relay"):
        job_if = str(jobs[skipped_job]["if"])
        assert "release-please--" in job_if, f"{skipped_job} should skip release-please PRs"
        assert "chore(main): release " in job_if

    ci_ok_step = jobs["ci-ok"]["steps"][0]
    assert "IS_RELEASE_PLEASE_PR" in ci_ok_step["env"]
    assert "IS_RELEASE_PLEASE_PUSH" in ci_ok_step["env"]
