"""AST-based Clean Architecture boundary tests for backend/app/domain."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

DOMAIN_ROOT = Path(__file__).resolve().parents[3] / "app" / "domain"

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
        "psycopg",
        "psycopg2",
        "celery",
        "httpx",
        "uvicorn",
        "argon2",
        "bcrypt",
        "passlib",
        "jose",
        "jwt",
        "webauthn",
        "structlog",
        "prometheus_client",
        "opentelemetry",
        "cachetools",
        "reportlab",
        "aiofiles",
        "slowapi",
    }
)


def _iter_domain_python_files() -> list[Path]:
    files = sorted(DOMAIN_ROOT.rglob("*.py"))
    assert files, f"No Python files found under {DOMAIN_ROOT}"
    return files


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


def test_domain_has_zero_framework_or_infrastructure_imports() -> None:
    """Every module under app/domain/ must only import Python stdlib or app.domain.*."""
    stdlib_modules = sys.stdlib_module_names
    violations: list[str] = []

    for py_file in _iter_domain_python_files():
        rel_path = py_file.relative_to(DOMAIN_ROOT.parent.parent)
        for mod_name in _extract_imported_modules(py_file):
            top_level = mod_name.split(".", 1)[0]
            if top_level in FORBIDDEN_TOP_LEVEL_MODULES:
                violations.append(f"{rel_path}: forbidden framework import {mod_name!r}")
            elif mod_name == "app" or mod_name.startswith("app."):
                if not mod_name.startswith("app.domain"):
                    violations.append(f"{rel_path}: forbidden cross-layer import {mod_name!r}")
            elif top_level not in stdlib_modules:
                violations.append(f"{rel_path}: non-stdlib import {mod_name!r}")

    assert not violations, "Clean Architecture boundary violations:\n" + "\n".join(violations)


def test_all_domain_subpackages_exist() -> None:
    """Verify expected Clean Architecture subpackages exist under app/domain/."""
    for expected in ("enums.py", "exceptions.py", "value_objects", "entities", "ports", "policies"):
        assert (DOMAIN_ROOT / expected).exists(), f"Missing domain module/package: {expected}"
