"""Delivery configuration guardrails (OPS-001, OPS-003, OPS-004, NFR-003, NFR-007)."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_yaml(path: Path) -> dict[str, Any]:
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


def test_dockerfile_exec_entrypoint_and_uvicorn_standard() -> None:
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
    assert any(dep.startswith("uvicorn[standard]") for dep in dependencies)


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
            "paseo.json",
            "docs/",
            "deploy/",
            "api/.venv",
            "api/tests",
            "web/node_modules",
            "web/tests",
        ):
            assert required in lines, f"{required} missing from {filename}"


def test_cloudbuild_pr_never_touches_production_service_or_traffic() -> None:
    """OPS-003 CI lint: PR build config must never deploy to, tag, or shift prod traffic."""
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


def test_cloudbuild_release_uses_canary_and_explicit_traffic_shift() -> None:
    """OPS-001 / OPS-003: tagged releases deploy canary --no-traffic then update-traffic."""
    raw = (_REPO_ROOT / "cloudbuild.yaml").read_text(encoding="utf-8")
    cfg = _load_yaml(_REPO_ROOT / "cloudbuild.yaml")

    assert cfg["options"]["logging"] == "CLOUD_LOGGING_ONLY"
    assert "APP_VERSION=${TAG_NAME}" in raw

    deploy_steps = [
        step for step in cfg["steps"] if step.get("args", [])[:3] == ["gcloud", "run", "deploy"]
    ]
    traffic_steps = [
        step
        for step in cfg["steps"]
        if step.get("args", [])[:4] == ["gcloud", "run", "services", "update-traffic"]
    ]
    assert len(deploy_steps) == 1
    assert len(traffic_steps) == 1

    deploy_args = [str(a) for a in deploy_steps[0]["args"]]
    assert "--tag" in deploy_args
    assert "canary" in deploy_args
    assert "--no-traffic" in deploy_args
    assert "--cpu-boost" in deploy_args
    assert "--set-secrets" in deploy_args
    assert any("EVF_ENV=production" in a and "EVF_VERSION=${TAG_NAME}" in a for a in deploy_args)

    traffic_args = [str(a) for a in traffic_steps[0]["args"]]
    assert "--to-tags" in traffic_args
    assert any(a.startswith("canary=") for a in traffic_args)


def test_gcs_cache_lifecycle_and_bucket_env_vars() -> None:
    """API-006 / NFR-007: 1-day storage cleanup lifecycle rule and distinct dev/prod L2 buckets."""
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
