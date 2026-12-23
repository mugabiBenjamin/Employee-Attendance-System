"""Validate Dockerfile, render.yaml, docker-compose.yml, and GitHub Actions workflows."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

BACKEND_DIR = Path(__file__).resolve().parents[3]
REPO_ROOT = BACKEND_DIR.parent


def _load_yaml(path: Path) -> Any:
    assert path.exists(), f"Missing expected config file: {path}"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.unit
def test_render_yaml_blueprint_is_valid_and_production_hardened() -> None:
    """Verify render.yaml deploys backend/ with Docker, Neon SSL, and /health/ready."""
    doc = _load_yaml(REPO_ROOT / "render.yaml")
    assert isinstance(doc, dict)
    services = doc.get("services")
    assert isinstance(services, list) and len(services) == 1

    svc = services[0]
    assert svc["type"] == "web"
    assert svc["runtime"] == "docker"
    assert svc["rootDir"] == "backend"
    assert svc["healthCheckPath"] == "/health/ready"
    assert "alembic upgrade head" in svc["preDeployCommand"]

    env_map = {item["key"]: item for item in svc["envVars"]}
    assert env_map["ENVIRONMENT"]["value"] == "production"
    assert str(env_map["DEBUG"]["value"]).lower() == "false"
    assert env_map["DATABASE_SSL_MODE"]["value"] == "require"
    assert env_map["SECRET_KEY"]["generateValue"] is True
    assert env_map["JWT_SECRET_KEY"]["generateValue"] is True
    assert env_map["TRUSTED_PROXY_HOPS"]["value"] == "1"
    for required_secret_key in (
        "DATABASE_URL",
        "REDIS_URL",
        "WEBAUTHN_RP_ID",
        "WEBAUTHN_ORIGIN",
        "SMTP_HOST",
    ):
        assert required_secret_key in env_map


@pytest.mark.unit
def test_dockerfile_and_dockerignore_use_python_314_uv_non_root_and_healthcheck() -> None:
    """Verify backend/Dockerfile is multi-stage Python 3.14 + uv + non-root + HEALTHCHECK."""
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM python:3.14-slim AS builder" in dockerfile
    assert "FROM python:3.14-slim AS runtime" in dockerfile
    assert "ghcr.io/astral-sh/uv" in dockerfile
    assert "uv sync --frozen --no-dev" in dockerfile
    assert "USER appuser" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/health/live" in dockerfile
    assert "app.main:app" in dockerfile
    assert "${PORT:-8000}" in dockerfile

    dockerignore = (BACKEND_DIR / ".dockerignore").read_text(encoding="utf-8")
    assert ".venv/" in dockerignore
    assert ".env" in dockerignore
    assert "tests/" in dockerignore


@pytest.mark.unit
def test_docker_compose_yaml_parses_cleanly_with_postgres_and_redis() -> None:
    """Verify backend/docker-compose.yml is valid YAML with PostgreSQL 16 and Redis 7."""
    doc = _load_yaml(BACKEND_DIR / "docker-compose.yml")
    assert isinstance(doc, dict)
    services = doc.get("services", {})
    assert "postgres" in services
    assert "redis" in services
    assert "postgres:16" in services["postgres"]["image"]
    assert "redis:7" in services["redis"]["image"]


@pytest.mark.unit
def test_github_ci_workflow_splits_jobs_and_gates_full_test_pyramid() -> None:
    """Verify .github/workflows/ci.yml exposes each check as its own job."""
    doc = _load_yaml(REPO_ROOT / ".github" / "workflows" / "ci.yml")
    assert isinstance(doc, dict)
    # PyYAML 1.1 parses bare `on:` as boolean True
    triggers = doc.get("on") or doc.get(True)
    assert isinstance(triggers, dict)
    assert triggers["push"]["branches"] == ["main"]
    assert triggers["pull_request"]["branches"] == ["main"]
    assert "paths" not in triggers["pull_request"]

    jobs = doc["jobs"]
    expected_jobs = {
        "lint",
        "typecheck",
        "migrations",
        "unit-tests",
        "contract-tests",
        "integration-tests",
        "e2e-tests",
        "failure-tests",
        "load-tests",
        "coverage-gate",
    }
    assert expected_jobs <= jobs.keys()
    for job_name in expected_jobs:
        assert jobs[job_name]["name"]

    step_runs = "\n".join(str(step.get("run", "")) for step in jobs["lint"]["steps"])
    assert "ruff check" in step_runs

    step_runs = "\n".join(str(step.get("run", "")) for step in jobs["typecheck"]["steps"])
    assert "mypy app" in step_runs

    step_runs = "\n".join(str(step.get("run", "")) for step in jobs["migrations"]["steps"])
    assert "alembic downgrade base" in step_runs
    assert "alembic upgrade head" in step_runs

    for job_name, marker in (
        ("unit-tests", "unit"),
        ("contract-tests", "contract"),
        ("integration-tests", "integration"),
        ("e2e-tests", "e2e"),
        ("failure-tests", "failure"),
        ("load-tests", "load"),
    ):
        step_runs = "\n".join(str(step.get("run", "")) for step in jobs[job_name]["steps"])
        assert f"-m {marker}" in step_runs

    step_runs = "\n".join(str(step.get("run", "")) for step in jobs["coverage-gate"]["steps"])
    assert "--cov-fail-under=80" in step_runs

    db_jobs = (
        "migrations",
        "integration-tests",
        "e2e-tests",
        "failure-tests",
        "load-tests",
        "coverage-gate",
    )
    for job_name in db_jobs:
        job = jobs[job_name]
        assert "postgres" in job["services"]
        uses = [str(step.get("uses", "")) for step in job["steps"]]
        assert "./.github/actions/provision-database" in uses
    for job_name in db_jobs[1:]:
        assert "redis" in jobs[job_name]["services"]

    setup_action = _load_yaml(REPO_ROOT / ".github" / "actions" / "setup-backend" / "action.yml")
    setup_runs = "\n".join(str(step.get("run", "")) for step in setup_action["runs"]["steps"])
    assert "3.14" in setup_runs
    assert "uv sync --frozen" in setup_runs

    provision_action = _load_yaml(
        REPO_ROOT / ".github" / "actions" / "provision-database" / "action.yml"
    )
    provision_runs = "\n".join(
        str(step.get("run", "")) for step in provision_action["runs"]["steps"]
    )
    assert "eas_app" in provision_runs
    assert "alembic upgrade head" in provision_runs


@pytest.mark.unit
def test_github_keep_warm_workflow_pings_health_ready_every_14_minutes() -> None:
    """Verify .github/workflows/keep-warm.yml uses */14 * * * * cron -> /health/ready."""
    doc = _load_yaml(REPO_ROOT / ".github" / "workflows" / "keep-warm.yml")
    assert isinstance(doc, dict)
    triggers = doc.get("on") or doc.get(True)
    assert isinstance(triggers, dict)
    assert triggers["schedule"] == [{"cron": "*/14 * * * *"}]
    assert "workflow_dispatch" in triggers

    steps = doc["jobs"]["ping-readiness"]["steps"]
    run_script = "\n".join(str(s.get("run", "")) for s in steps)
    assert "/health/ready" in run_script
    assert "curl --fail --silent --show-error --max-time 30 --retry 2" in run_script
    assert "RENDER_API_URL" in run_script
