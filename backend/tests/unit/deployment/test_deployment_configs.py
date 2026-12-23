"""Validate Dockerfile, render.yaml, docker-compose.yml, and GitHub Actions workflows."""

from __future__ import annotations

import re
import tomllib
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


@pytest.mark.unit
def test_github_security_workflow_runs_secret_sast_dependency_and_iac_scans() -> None:
    """Verify .github/workflows/security.yml exposes independent security checks."""
    doc = _load_yaml(REPO_ROOT / ".github" / "workflows" / "security.yml")
    assert isinstance(doc, dict)

    triggers = doc.get("on") or doc.get(True)
    assert isinstance(triggers, dict)
    assert triggers["push"]["branches"] == ["main"]
    assert triggers["pull_request"]["branches"] == ["main"]
    assert triggers["schedule"] == [{"cron": "0 6 * * 1"}]
    assert "workflow_dispatch" in triggers
    assert doc["permissions"] == {"contents": "read"}

    jobs = doc["jobs"]
    expected_jobs = {
        "secret-scan",
        "bandit",
        "semgrep",
        "codeql",
        "dependency-audit",
        "iac-scan",
    }
    assert expected_jobs <= jobs.keys()
    for job_name in expected_jobs:
        assert jobs[job_name]["name"]
        assert int(jobs[job_name]["timeout-minutes"]) > 0

    secret_runs = "\n".join(str(step.get("run", "")) for step in jobs["secret-scan"]["steps"])
    assert "gitleaks_${GITLEAKS_VERSION}_checksums.txt" in secret_runs
    assert "sha256sum -c -" in secret_runs
    assert "--config .gitleaks.toml" in secret_runs
    assert "--no-git" in secret_runs

    bandit_runs = "\n".join(str(step.get("run", "")) for step in jobs["bandit"]["steps"])
    assert "bandit==1.9.4" in bandit_runs
    assert "bandit -r app" in bandit_runs

    semgrep_runs = "\n".join(str(step.get("run", "")) for step in jobs["semgrep"]["steps"])
    assert "semgrep/semgrep:1.190.0" in semgrep_runs
    assert "--config p/python" in semgrep_runs
    assert "--severity ERROR" in semgrep_runs
    assert "--error" in semgrep_runs

    codeql_job = jobs["codeql"]
    assert codeql_job["permissions"]["security-events"] == "write"
    codeql_uses = [str(step.get("uses", "")) for step in codeql_job["steps"]]
    assert any(use.startswith("github/codeql-action/init@v4") for use in codeql_uses)
    assert any(use.startswith("github/codeql-action/analyze@v4") for use in codeql_uses)
    codeql_init = next(
        step for step in codeql_job["steps"] if str(step.get("uses", "")).startswith(
            "github/codeql-action/init@v4"
        )
    )
    assert codeql_init["with"]["languages"] == "python"

    audit_runs = "\n".join(
        str(step.get("run", "")) for step in jobs["dependency-audit"]["steps"]
    )
    assert "uv export --frozen --no-dev --no-emit-project --no-hashes" in audit_runs
    assert "pip-audit==2.10.1" in audit_runs
    assert "--disable-pip" in audit_runs
    assert "--no-deps" in audit_runs
    assert "--strict" in audit_runs

    iac_steps = jobs["iac-scan"]["steps"]
    trivy_step = next(
        step
        for step in iac_steps
        if str(step.get("uses", "")).startswith("aquasecurity/trivy-action@")
    )
    assert "aquasecurity/trivy-action@v0.36.0" in trivy_step["uses"]
    assert trivy_step["with"]["scan-type"] == "fs"
    assert trivy_step["with"]["scanners"] == "misconfig"
    assert trivy_step["with"]["severity"] == "HIGH,CRITICAL"
    assert str(trivy_step["with"]["exit-code"]) == "1"


@pytest.mark.unit
def test_dependabot_config_tracks_backend_uv_docker_and_github_actions() -> None:
    """Verify .github/dependabot.yml covers Python, Docker, and Actions updates."""
    doc = _load_yaml(REPO_ROOT / ".github" / "dependabot.yml")
    assert isinstance(doc, dict)
    assert doc["version"] == 2

    updates = {item["package-ecosystem"]: item for item in doc["updates"]}
    assert set(updates) == {"uv", "docker", "github-actions"}
    assert updates["uv"]["directory"] == "/backend"
    assert updates["docker"]["directory"] == "/backend"
    assert updates["github-actions"]["directory"] == "/"
    for update in updates.values():
        assert update["schedule"]["interval"] == "weekly"
        assert update["commit-message"]["prefix"]


@pytest.mark.unit
def test_gitleaks_config_extends_defaults_with_narrow_test_fixture_allowlist() -> None:
    """Verify .gitleaks.toml keeps default rules and only allows test-prefixed JWT keys."""
    config = tomllib.loads((REPO_ROOT / ".gitleaks.toml").read_text(encoding="utf-8"))
    assert config["extend"]["useDefault"] is True

    allowlist = config["allowlist"]
    assert "paths" not in allowlist
    assert allowlist["regexTarget"] == "line"
    regexes = allowlist["regexes"]
    assert regexes

    patterns = [re.compile(pattern) for pattern in regexes]
    test_fixture_line = (
        'jwt_secret_key="test-identity-jwt-secret-key-at-least-32-chars"'
    )
    production_like_line = (
        'jwt_secret_key="prod-live-signing-key-with-high-entropy-0123456789"'
    )
    assert any(pattern.search(test_fixture_line) for pattern in patterns)
    assert not any(pattern.search(production_like_line) for pattern in patterns)
