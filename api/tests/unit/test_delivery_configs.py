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

"""Delivery configuration guardrails."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import yaml
from pydantic import SecretStr

from evfinder.settings import Settings

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_yaml(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_dockerfile_multistage_nonroot_and_single_version() -> None:
    text = (_REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:22-slim AS web-builder" in text
    assert "FROM python:3.14-slim AS runtime" in text
    assert "ARG APP_VERSION=" in text
    assert "VITE_APP_VERSION=${APP_VERSION}" in text
    assert "EVF_VERSION=${APP_VERSION}" in text
    assert "EVF_CATALOG_DIR=/app/catalog" in text
    assert "EVF_GEO_DIR=/app/data/geo" in text
    assert "EVF_WEB_DIR=/app/web/build" in text
    assert "COPY data/geo ./data/geo" in text
    assert "--mount=type=cache,target=/root/.cache/uv" in text
    assert "uv sync --project /app/api --frozen --no-dev" in text
    assert "chown -R" not in text
    assert "USER evfinder" in text
    assert "evfinder.app:create_app" in text


def test_dockerfile_exec_entrypoint_and_explicit_uvicorn_deps() -> None:
    """Runtime image launches uvicorn directly via exec-form ENTRYPOINT with uvloop + httptools."""
    raw = (_REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "/bin/sh" not in raw
    assert "sh -c" not in raw

    logical_lines = re.sub(r"\\\r?\n\s*", " ", raw).splitlines()
    entrypoint_lines = [
        line.strip() for line in logical_lines if line.strip().startswith("ENTRYPOINT")
    ]
    assert len(entrypoint_lines) == 1
    assert not any(line.strip().startswith("CMD") for line in logical_lines)

    entrypoint = json.loads(entrypoint_lines[0].removeprefix("ENTRYPOINT").strip())
    assert entrypoint == [
        "/app/api/.venv/bin/uvicorn",
        "evfinder.app:create_app",
        "--factory",
        "--host",
        "0.0.0.0",
        "--port",
        "8080",
        "--loop",
        "uvloop",
        "--http",
        "httptools",
        "--ws",
        "none",
        "--timeout-keep-alive",
        "30",
    ]

    pyproject = tomllib.loads((_REPO_ROOT / "api" / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = pyproject["project"]["dependencies"]
    names = {re.split(r"[<>=\[ ]", dep, maxsplit=1)[0] for dep in dependencies}
    assert {"uvicorn", "uvloop", "httptools"} <= names
    assert not any(dep.startswith("uvicorn[") for dep in dependencies)


def test_dockerignore_and_gcloudignore_exclude_private_docs_and_local_artifacts() -> None:
    for filename in (".dockerignore", ".gcloudignore"):
        lines = {
            line.strip()
            for line in (_REPO_ROOT / filename).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for required in (
            ".git",
            ".env",
            "gha-creds-*.json",
            "paseo.json",
            "docs/",
            "deploy/",
            "api/.venv",
            "api/tests",
            "web/node_modules",
            "web/tests",
        ):
            assert required in lines, f"{required} missing from {filename}"

    gcloudignore_lines = {
        line.strip()
        for line in (_REPO_ROOT / ".gcloudignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    # .gcloudignore uses gitignore matching: unanchored `scripts/` would also exclude `web/scripts/`.
    assert "scripts/" not in gcloudignore_lines
    assert "/scripts/" in gcloudignore_lines


def test_cloudbuild_pr_never_touches_production_service_or_traffic() -> None:
    """PR build config must never deploy to, tag, or shift prod traffic."""
    raw = (_REPO_ROOT / "cloudbuild-pr.yaml").read_text(encoding="utf-8")
    cfg = _load_yaml(_REPO_ROOT / "cloudbuild-pr.yaml")

    assert cfg["options"]["logging"] == "CLOUD_LOGGING_ONLY"
    subs = cfg["substitutions"]
    assert subs["_DEV_SERVICE"] == "evfinder-dev"
    assert "_PROD_SERVICE" not in subs
    assert "evfinder-prod" not in raw
    assert "EVF_ENV=production" not in raw

    for step in cfg["steps"]:
        args = [str(a) for a in step.get("args", [])]
        assert "update-traffic" not in args
        for arg in args:
            assert arg != "--tag" and not arg.startswith("--tag=")
            assert not arg.startswith("--to-tags")
            assert not arg.startswith("--to-revisions")
            assert "canary" not in arg.lower()
        if args[:3] == ["gcloud", "run", "deploy"]:
            service_arg = args[3]
            assert service_arg != "evfinder"
            assert service_arg == "${_DEV_SERVICE}"
            assert "--set-secrets" in args


def test_cloudbuild_pr_purges_only_the_dev_hostname_after_deploy() -> None:
    """Dev builds purge dev.theevfinder.com by hostname, never the whole zone (prod's cache)."""
    cfg = _load_yaml(_REPO_ROOT / "cloudbuild-pr.yaml")
    purge = next(step for step in cfg["steps"] if step["id"] == "purge-cdn")
    script = purge["args"][-1]

    assert purge["waitFor"] == ["deploy-dev"]
    assert purge["secretEnv"] == ["CF_API_TOKEN"]
    assert cfg["substitutions"]["_DEV_HOST"] == "dev.theevfinder.com"
    assert '{"hosts":["${_DEV_HOST}"]}' in script
    assert "purge_everything" not in script
    assert {
        "versionName": "projects/${PROJECT_ID}/secrets/CFPURGE/versions/latest",
        "env": "CF_API_TOKEN",
    } in cfg["availableSecrets"]["secretManager"]


def test_cloudbuild_release_deploys_production_directly() -> None:
    """Tagged releases deploy directly to production at 100% traffic."""
    raw = (_REPO_ROOT / "cloudbuild.yaml").read_text(encoding="utf-8")
    cfg = _load_yaml(_REPO_ROOT / "cloudbuild.yaml")

    assert cfg["options"]["logging"] == "CLOUD_LOGGING_ONLY"
    assert "APP_VERSION=${TAG_NAME}" in raw
    assert "_CANARY_PERCENT" not in cfg["substitutions"]

    deploy_steps = [
        step for step in cfg["steps"] if step.get("args", [])[:3] == ["gcloud", "run", "deploy"]
    ]
    traffic_steps = [
        step for step in cfg["steps"] if "update-traffic" in [str(a) for a in step.get("args", [])]
    ]
    assert len(deploy_steps) == 1
    assert len(traffic_steps) == 0
    assert deploy_steps[0]["id"] == "deploy-prod"

    deploy_args = [str(a) for a in deploy_steps[0]["args"]]
    assert deploy_args[3] == "${_PROD_SERVICE}"
    for arg in deploy_args:
        assert arg != "--tag" and not arg.startswith("--tag=")
        assert "canary" not in arg.lower()
        assert arg != "--no-traffic"
    assert "--cpu-boost" in deploy_args
    assert "--set-secrets" in deploy_args
    assert any(
        all(
            token in arg
            for token in (
                "EVF_ENV=production",
                "EVF_VERSION=${TAG_NAME}",
                "EVF_CACHE_GCS_BUCKET=${_CACHE_GCS_BUCKET}",
                "EVF_MAX_INSTANCES=10",
            )
        )
        for arg in deploy_args
    )


def test_gcs_cache_lifecycle_and_bucket_env_vars() -> None:
    """1-day storage cleanup lifecycle rule and distinct dev/prod L2 buckets."""
    lifecycle = json.loads(
        (_REPO_ROOT / "deploy" / "gcs-cache-lifecycle.json").read_text(encoding="utf-8")
    )
    rules = lifecycle["lifecycle"]["rule"]
    assert rules == [{"action": {"type": "Delete"}, "condition": {"age": 1}}]

    pr_cfg = _load_yaml(_REPO_ROOT / "cloudbuild-pr.yaml")
    prod_cfg = _load_yaml(_REPO_ROOT / "cloudbuild.yaml")
    assert pr_cfg["substitutions"]["_CACHE_GCS_BUCKET"] == "evfinder-cache-dev"
    assert prod_cfg["substitutions"]["_CACHE_GCS_BUCKET"] == "evfinder-cache"
    assert (
        pr_cfg["substitutions"]["_CACHE_GCS_BUCKET"]
        != prod_cfg["substitutions"]["_CACHE_GCS_BUCKET"]
    )
    for cfg in (pr_cfg, prod_cfg):
        deploy_steps = [
            s for s in cfg["steps"] if s.get("args", [])[:3] == ["gcloud", "run", "deploy"]
        ]
        assert len(deploy_steps) == 1
        assert any(
            "EVF_CACHE_GCS_BUCKET=${_CACHE_GCS_BUCKET}" in str(a) for a in deploy_steps[0]["args"]
        )


def test_both_deploys_send_gm_through_the_relay() -> None:
    """Cloud Run egress gets 403 from GM, so every deploy must configure the relay."""
    for name in ("cloudbuild-pr.yaml", "cloudbuild.yaml"):
        cfg = _load_yaml(_REPO_ROOT / name)
        subs = cfg["substitutions"]
        Settings(
            env="test",
            edge_auth_enabled=False,
            relay_url=subs["_RELAY_URL"],
            relay_key=SecretStr("k"),
        )
        assert subs["_RELAY_KEY_SECRET"] == "evfinder-gm-relay-key"
        (deploy,) = [
            s for s in cfg["steps"] if s.get("args", [])[:3] == ["gcloud", "run", "deploy"]
        ]
        args = deploy["args"]
        env = args[args.index("--set-env-vars") + 1].split(",")
        secrets = args[args.index("--set-secrets") + 1].split(",")
        assert "EVF_RELAY_URL=${_RELAY_URL}" in env
        assert "EVF_RELAY_KEY=${_RELAY_KEY_SECRET}:latest" in secrets


def test_optimize_images_workflow_hardening_and_triggers() -> None:
    """Image optimizer workflow uses SHA-pinned actions, minimal perms, and safe staging."""
    workflow_path = _REPO_ROOT / ".github" / "workflows" / "optimize-images.yml"
    cfg = _load_yaml(workflow_path)

    # PyYAML 1.1 parses unquoted top-level `on:` as boolean True.
    triggers = cfg.get("on") or cfg.get(True)
    assert isinstance(triggers, dict)
    assert "pull_request" in triggers
    assert "workflow_dispatch" in triggers

    pr_trigger = triggers["pull_request"]
    assert pr_trigger["branches"] == ["main"]
    pr_paths = set(pr_trigger["paths"])
    for expected_path in (
        "**/*.jpg",
        "**/*.jpeg",
        "**/*.webp",
        "**/*.avif",
        "web/scripts/build-images.ts",
        "web/scripts/optimize-images.ts",
        "web/scripts/lib/image-optimizer.ts",
        ".github/workflows/optimize-images.yml",
    ):
        assert expected_path in pr_paths

    force_input = triggers["workflow_dispatch"]["inputs"]["force"]
    assert force_input["type"] == "boolean"
    assert force_input["default"] is False

    assert cfg["permissions"] == {"contents": "write"}

    concurrency = cfg["concurrency"]
    assert concurrency["group"].startswith("optimize-images-")
    assert "github.event_name == 'pull_request'" in str(concurrency["cancel-in-progress"])

    sha_pin_pattern = re.compile(
        r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$"
    )
    uses_refs: list[str] = []
    run_blocks: list[str] = []
    sets_threadpool = False
    has_checkout_no_persist = False

    jobs = cfg["jobs"]
    assert isinstance(jobs, dict) and jobs
    for job in jobs.values():
        assert "permissions" not in job
        for step in job["steps"]:
            if "uses" in step:
                uses = str(step["uses"])
                uses_refs.append(uses)
                assert sha_pin_pattern.fullmatch(uses), f"Action not SHA-pinned: {uses}"
                if uses.startswith("actions/checkout@"):
                    assert step.get("with", {}).get("persist-credentials") is False
                    has_checkout_no_persist = True
            if "run" in step:
                script = str(step["run"])
                run_blocks.append(script)
                assert "${{" not in script, "Never interpolate GitHub expressions inside run:"
                if "scripts/optimize-images.ts" in script:
                    env = step.get("env", {})
                    assert int(str(env.get("UV_THREADPOOL_SIZE", "0"))) >= 8
                    sets_threadpool = True

    assert len(uses_refs) >= 3
    assert has_checkout_no_persist
    assert sets_threadpool

    git_add_lines = [
        line.strip()
        for script in run_blocks
        for line in script.splitlines()
        if re.search(r"\bgit\s+add\b", line)
    ]
    assert git_add_lines, "Expected an explicit git add step for optimized outputs"
    for line in git_add_lines:
        assert "web/assets/heroes" not in line
        assert not re.search(r"\bgit\s+add\s+(?:--\s+)?(-A|--all|-u|\.)(?:\s|$)", line)
        assert "web/static/" in line
        assert "web/assets/image-manifest.json" in line

    assert any(
        "git status --porcelain" in script and "web/assets/heroes/" in script
        for script in run_blocks
    )
    assert any(
        "git fetch --no-tags origin" in script and "refs/remotes/origin/${BASE_REF}" in script
        for script in run_blocks
    )


def test_cloudbuild_release_purges_cloudflare_after_deploy() -> None:
    """Edge-cached HTML references this build's bundles, so each release purges the CDN zone."""
    cfg = _load_yaml(_REPO_ROOT / "cloudbuild.yaml")
    purge = next(step for step in cfg["steps"] if step["id"] == "purge-cdn")

    assert purge["waitFor"] == ["deploy-prod"]
    assert purge["secretEnv"] == ["CF_API_TOKEN"]
    assert '{"purge_everything":true}' in purge["args"][-1]
    assert {
        "versionName": "projects/${PROJECT_ID}/secrets/CFPURGE/versions/latest",
        "env": "CF_API_TOKEN",
    } in cfg["availableSecrets"]["secretManager"]


def test_evfinder_pr_workflow_skips_release_please_and_uses_wif() -> None:
    """PR dev deploy workflow replaces the Cloud Build GitHub trigger and skips release-please."""
    workflow_path = _REPO_ROOT / ".github" / "workflows" / "evfinder-pr.yml"
    raw = workflow_path.read_text(encoding="utf-8")
    cfg = _load_yaml(workflow_path)

    # Keep GCP project IDs, bucket names, and service account emails out of the public repository.
    assert "iam.gserviceaccount.com" not in raw
    assert not re.search(r"--project=[a-z0-9-]+", raw)
    assert not re.search(r"gs://[a-z0-9_-]+_cloudbuild", raw)

    triggers = cfg.get("on") or cfg.get(True)
    assert isinstance(triggers, dict)
    assert triggers["pull_request"]["branches"] == ["main"]
    assert "workflow_dispatch" in triggers
    assert "pull_request_target" not in triggers

    assert cfg["permissions"] == {"contents": "read", "id-token": "write"}

    concurrency = cfg["concurrency"]
    assert concurrency["group"].startswith("evfinder-pr-")
    assert "github.event_name == 'pull_request'" in str(concurrency["cancel-in-progress"])

    job = cfg["jobs"]["deploy-dev"]
    job_if = str(job["if"])
    assert "!startsWith(github.head_ref, 'release-please--')" in job_if
    assert "github.event.pull_request.head.repo.full_name == github.repository" in job_if

    sha_pin_pattern = re.compile(
        r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$"
    )
    uses_refs: list[str] = []
    run_blocks: list[str] = []
    has_checkout_no_persist = False
    has_wif_auth = False

    for step in job["steps"]:
        if "uses" in step:
            uses = str(step["uses"])
            uses_refs.append(uses)
            assert sha_pin_pattern.fullmatch(uses), f"Action not SHA-pinned: {uses}"
            if uses.startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False
                has_checkout_no_persist = True
            if uses.startswith("google-github-actions/auth@"):
                with_args = step.get("with", {})
                assert with_args["workload_identity_provider"] == (
                    "${{ secrets.GCP_WORKLOAD_IDENTITY_PROVIDER }}"
                )
                assert with_args["service_account"] == "${{ secrets.GCP_PR_BUILD_SUBMITTER_SA }}"
                has_wif_auth = True
        if "run" in step:
            script = str(step["run"])
            run_blocks.append(script)
            assert "${{" not in script, "Never interpolate GitHub expressions inside run:"
            env = step.get("env", {})
            assert env["GCP_PROJECT_ID"] == "${{ steps.auth.outputs.project_id }}"
            assert env["CLOUD_BUILD_SA"] == "${{ secrets.GCP_CLOUD_BUILD_SA }}"

    assert len(uses_refs) == 3
    assert has_checkout_no_persist
    assert has_wif_auth

    submit_script = "\n".join(run_blocks)
    assert "gcloud builds submit ." in submit_script
    assert '--project="${GCP_PROJECT_ID}"' in submit_script
    assert "--region=us-central1" in submit_script
    assert "--config=cloudbuild-pr.yaml" in submit_script
    assert '--gcs-source-staging-dir="gs://${GCP_PROJECT_ID}_cloudbuild/source"' in submit_script
    assert '--service-account="${CLOUD_BUILD_SA}"' in submit_script
    assert '--substitutions="_PR_NUMBER=${PR_NUMBER},SHORT_SHA=${SHORT_SHA}"' in submit_script


def test_playwright_workflows_use_resilient_cached_installer() -> None:
    """Playwright CI workflows use the cached, timeout-bounded, mirror-failover composite action."""
    workflows_dir = _REPO_ROOT / ".github" / "workflows"
    expected_workflows = {"ci.yml", "update-snapshots.yml", "percy-visual-tests.yml"}
    bare_install_re = re.compile(r"\bplaywright\s+(?:install(?:-deps)?)\b")
    uses_action: set[str] = set()

    for path in sorted(workflows_dir.glob("*.yml")):
        raw = path.read_text(encoding="utf-8")
        assert not bare_install_re.search(raw), (
            f"{path.name} invokes `playwright install` / `install-deps` directly; "
            "use ./.github/actions/install-playwright instead."
        )
        cfg = _load_yaml(path)
        for job in cfg.get("jobs", {}).values():
            for step in job.get("steps", []):
                if step.get("uses") == "./.github/actions/install-playwright":
                    assert step.get("with", {}).get("browser"), (
                        f"{path.name} invokes install-playwright without `with.browser`."
                    )
                    uses_action.add(path.name)

    assert uses_action == expected_workflows

    action_path = _REPO_ROOT / ".github" / "actions" / "install-playwright" / "action.yml"
    action_cfg = _load_yaml(action_path)
    sha_pin_pattern = re.compile(
        r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?@[0-9a-f]{40}$"
    )
    cache_keys: list[str] = []
    for step in action_cfg["runs"]["steps"]:
        if "uses" in step:
            uses = str(step["uses"])
            assert sha_pin_pattern.fullmatch(uses), f"Action not SHA-pinned: {uses}"
            if uses.startswith("actions/cache@"):
                cache_keys.append(str(step["with"]["key"]))
        if "run" in step:
            assert "${{" not in str(step["run"]), "Never interpolate GitHub expressions inside run:"
    assert len(cache_keys) == 2
    assert all("steps.runner-image.outputs.os" in k for k in cache_keys)

    script_path = _REPO_ROOT / ".github" / "scripts" / "install-playwright.sh"
    assert os.access(script_path, os.X_OK), "install-playwright.sh must be executable"
    syntax = subprocess.run(["bash", "-n", str(script_path)], check=False, capture_output=True)
    assert syntax.returncode == 0, syntax.stderr.decode("utf-8", errors="replace")

    script = script_path.read_text(encoding="utf-8")
    assert 'APT::Keep-Downloaded-Packages "true";' in script
    assert "timeout --kill-after=" in script
    assert "archive.ubuntu.com" in script
    assert "us.archive.ubuntu.com" in script
