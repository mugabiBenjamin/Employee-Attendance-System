"""AST Clean Architecture boundary tests for backend/app/application."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

APPLICATION_ROOT = Path(__file__).resolve().parents[3] / "app" / "application"

FORBIDDEN_TOP_LEVEL_MODULES = frozenset(
    {
        "fastapi",
        "starlette",
        "sqlalchemy",
        "alembic",
        "pydantic",
        "pydantic_settings",
        "redis",
        "asyncpg",
        "httpx",
        "uvicorn",
        "argon2",
        "bcrypt",
        "jwt",
        "jose",
        "webauthn",
        "structlog",
        "prometheus_client",
        "opentelemetry",
    }
)


def _extract_imported_modules(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imports.append(node.module)
    return imports


def test_application_depends_only_on_domain_and_stdlib() -> None:
    """Ensure app/application/ imports only stdlib, app.domain.*, or app.application.*."""
    stdlib_modules = sys.stdlib_module_names
    files = sorted(APPLICATION_ROOT.rglob("*.py"))
    assert files, f"No Python files found under {APPLICATION_ROOT}"

    violations: list[str] = []
    for py_file in files:
        rel_path = py_file.relative_to(APPLICATION_ROOT.parent.parent)
        for mod_name in _extract_imported_modules(py_file):
            top_level = mod_name.split(".", 1)[0]
            if top_level in FORBIDDEN_TOP_LEVEL_MODULES:
                violations.append(f"{rel_path}: forbidden framework import {mod_name!r}")
            elif mod_name == "app" or mod_name.startswith("app."):
                if not (
                    mod_name.startswith("app.domain") or mod_name.startswith("app.application")
                ):
                    violations.append(f"{rel_path}: forbidden cross-layer import {mod_name!r}")
            elif top_level not in stdlib_modules:
                violations.append(f"{rel_path}: non-stdlib import {mod_name!r}")

    assert not violations, "Application boundary violations:\n" + "\n".join(violations)
