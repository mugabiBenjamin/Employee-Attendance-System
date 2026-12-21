"""Provider-side OpenAPI 3.1 contract & breaking-change detection tests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.domain.enums import (
    AttendanceStatus,
    CorrectionStatus,
    EmployeeType,
    InvitationStatus,
    LeaveRequestStatus,
    LeaveType,
    OvertimeStatus,
    Permission,
    PermissionGroup,
    RoleName,
    ShiftType,
    SystemAction,
    TenantPlan,
)
from app.presentation.main import create_app
from fastapi.routing import APIRoute

SNAPSHOT_PATH = Path(__file__).resolve().parent / "openapi_snapshot.json"
_PARAM_SEGMENT = re.compile(r"^\{[^/]+\}$")
_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})


def _load_snapshot() -> dict[str, Any]:
    assert SNAPSHOT_PATH.exists(), f"Missing canonical OpenAPI snapshot at {SNAPSHOT_PATH}"
    data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _resolve_ref(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    if "$ref" not in schema:
        return schema
    ref: str = schema["$ref"]
    assert ref.startswith("#/"), f"Unsupported external $ref: {ref}"
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part]
    assert isinstance(node, dict)
    return node


def _validate_value_against_schema(
    value: Any,
    schema: dict[str, Any],
    root: dict[str, Any],
    *,
    path: str = "$",
) -> None:
    """Lightweight recursive OpenAPI 3.1 / JSON Schema validator for contract responses."""
    resolved = _resolve_ref(schema, root)

    if "anyOf" in resolved:
        errors: list[str] = []
        for branch in resolved["anyOf"]:
            try:
                _validate_value_against_schema(value, branch, root, path=path)
                return
            except AssertionError as exc:
                errors.append(str(exc))
        raise AssertionError(f"{path}: value {value!r} matched none of anyOf: {errors}")

    expected_type = resolved.get("type")
    if expected_type == "null":
        assert value is None, f"{path}: expected null, got {type(value).__name__}"
        return
    if expected_type == "boolean":
        assert isinstance(value, bool), f"{path}: expected bool, got {type(value).__name__}"
        return
    if expected_type == "integer":
        assert isinstance(value, int) and not isinstance(value, bool), (
            f"{path}: expected int, got {type(value).__name__}"
        )
        return
    if expected_type == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool), (
            f"{path}: expected number, got {type(value).__name__}"
        )
        return
    if expected_type == "string":
        assert isinstance(value, str), f"{path}: expected str, got {type(value).__name__}"
        if "enum" in resolved:
            assert value in resolved["enum"], f"{path}: {value!r} not in enum {resolved['enum']}"
        return
    if expected_type == "array":
        assert isinstance(value, list), f"{path}: expected list, got {type(value).__name__}"
        item_schema = resolved.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _validate_value_against_schema(item, item_schema, root, path=f"{path}[{idx}]")
        return
    if expected_type == "object":
        assert isinstance(value, dict), f"{path}: expected object, got {type(value).__name__}"
        for req in resolved.get("required", ()):
            assert req in value, f"{path}: missing required property {req!r}"
        props = resolved.get("properties", {})
        for key, prop_schema in props.items():
            if key in value:
                _validate_value_against_schema(value[key], prop_schema, root, path=f"{path}.{key}")
        addl = resolved.get("additionalProperties")
        if isinstance(addl, dict):
            for key, item_val in value.items():
                if key not in props:
                    _validate_value_against_schema(item_val, addl, root, path=f"{path}.{key}")


@pytest.mark.contract
def test_live_openapi_matches_canonical_snapshot() -> None:
    """Detect any accidental breaking change or unreviewed drift in the OpenAPI 3.1 contract."""
    live = create_app().openapi()
    snapshot = _load_snapshot()

    assert live["openapi"].startswith("3.1.")
    assert set(live["paths"].keys()) == set(snapshot["paths"].keys()), (
        f"Path drift detected! Added: {set(live['paths']) - set(snapshot['paths'])}, "
        f"Removed: {set(snapshot['paths']) - set(live['paths'])}"
    )
    assert live == snapshot, (
        "Live OpenAPI schema diverged from tests/contract/openapi_snapshot.json. "
        "Review changes for backward compatibility before intentionally updating the snapshot."
    )


@pytest.mark.contract
def test_no_route_shadowing_on_dynamic_path_parameters() -> None:
    """Static subpaths (e.g. /team, /me/profile, /my/shifts) must precede /{id} routes."""
    app = create_app()
    seen_dynamic_by_prefix_method: dict[tuple[str, str], str] = {}

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        segments = [seg for seg in route.path.split("/") if seg]
        if not segments:
            continue
        last_seg = segments[-1]
        prefix = "/" + "/".join(segments[:-1])
        methods = route.methods or set()

        for method in methods:
            key = (method, prefix)
            if _PARAM_SEGMENT.match(last_seg):
                seen_dynamic_by_prefix_method.setdefault(key, route.path)
            elif key in seen_dynamic_by_prefix_method:
                raise AssertionError(
                    f"Route shadowing detected: static route {method} {route.path} "
                    f"is registered AFTER dynamic route {seen_dynamic_by_prefix_method[key]}"
                )


@pytest.mark.contract
def test_all_api_v1_operations_declare_explicit_success_schemas() -> None:
    """Every /api/v1/* operation must define explicit response metadata (no untyped 200s)."""
    spec = create_app().openapi()
    v1_paths = {p: item for p, item in spec["paths"].items() if p.startswith("/api/v1/")}
    assert len(v1_paths) >= 70

    for path, path_item in v1_paths.items():
        for method, operation in path_item.items():
            if method.lower() not in _HTTP_METHODS:
                continue
            responses = operation.get("responses", {})
            success_codes = [code for code in responses if str(code).startswith("2")]
            assert success_codes, f"{method.upper()} {path} declares no 2xx response"
            for code in success_codes:
                if str(code) == "204":
                    continue
                content = responses[code].get("content", {})
                assert "application/json" in content, (
                    f"{method.upper()} {path} ({code}) missing application/json response schema"
                )
                assert "schema" in content["application/json"], (
                    f"{method.upper()} {path} ({code}) missing OpenAPI schema"
                )


@pytest.mark.contract
async def test_live_responses_validate_against_openapi_and_rfc7807_contract() -> None:
    """Verify key live responses validate against OpenAPI schemas and RFC 7807 Problem Details."""
    app = create_app()
    spec = app.openapi()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://contract.test") as client:
        # 1. /health/live validates against its OpenAPI 200 schema
        live_resp = await client.get("/health/live")
        assert live_resp.status_code == 200
        live_schema = spec["paths"]["/health/live"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        _validate_value_against_schema(live_resp.json(), live_schema, spec, path="/health/live")

        # 2. /api/v1/enums validates against OpenAPI schema and includes all domain enums
        enums_resp = await client.get("/api/v1/enums")
        assert enums_resp.status_code == 200
        enums_schema = spec["paths"]["/api/v1/enums"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        enums_body = enums_resp.json()
        _validate_value_against_schema(enums_body, enums_schema, spec, path="/api/v1/enums")
        assert set(enums_body["attendance_statuses"]) == {e.value for e in AttendanceStatus}
        assert set(enums_body["leave_request_statuses"]) == {e.value for e in LeaveRequestStatus}
        assert set(enums_body["leave_types"]) == {e.value for e in LeaveType}
        assert set(enums_body["correction_statuses"]) == {e.value for e in CorrectionStatus}
        assert set(enums_body["overtime_statuses"]) == {e.value for e in OvertimeStatus}
        assert set(enums_body["employee_types"]) == {e.value for e in EmployeeType}
        assert set(enums_body["shift_types"]) == {e.value for e in ShiftType}
        assert set(enums_body["invitation_statuses"]) == {e.value for e in InvitationStatus}
        assert set(enums_body["tenant_plans"]) == {e.value for e in TenantPlan}
        assert set(enums_body["role_names"]) == {e.value for e in RoleName}
        assert set(enums_body["permission_groups"]) == {e.value for e in PermissionGroup}
        assert set(enums_body["permissions"]) == {e.value for e in Permission}
        assert set(enums_body["system_actions"]) == {e.value for e in SystemAction}

        # 2b. Spot-check individual enum endpoint against its OpenAPI schema
        roles_enum_resp = await client.get("/api/v1/enums/role-names")
        assert roles_enum_resp.status_code == 200
        roles_enum_schema = spec["paths"]["/api/v1/enums/role-names"]["get"]["responses"]["200"][
            "content"
        ]["application/json"]["schema"]
        _validate_value_against_schema(
            roles_enum_resp.json(),
            roles_enum_schema,
            spec,
            path="/api/v1/enums/role-names",
        )

        # 3. 401 Unauthorized returns RFC 7807 application/problem+json
        unauth_resp = await client.get("/api/v1/auth/me")
        assert unauth_resp.status_code == 401
        assert unauth_resp.headers["content-type"].startswith("application/problem+json")
        problem_401 = unauth_resp.json()
        for field in ("type", "title", "status", "detail", "instance", "code", "request_id"):
            assert field in problem_401, f"Missing RFC 7807 field {field!r} on 401 response"
        assert problem_401["status"] == 401

        # 4. 422 Request validation error (extra='forbid' / invalid body) returns RFC 7807
        bad_resp = await client.post(
            "/api/v1/auth/login",
            json={"email": "not-an-email", "unexpected_field": True},
        )
        assert bad_resp.status_code == 422
        assert bad_resp.headers["content-type"].startswith("application/problem+json")
        problem_422 = bad_resp.json()
        for field in ("type", "title", "status", "detail", "instance", "code", "request_id"):
            assert field in problem_422, f"Missing RFC 7807 field {field!r} on 422 response"
        assert problem_422["status"] == 422
        assert "errors" in problem_422

        # 5. 404 Not Found on unknown route returns RFC 7807
        missing_resp = await client.get("/api/v1/does-not-exist-endpoint")
        assert missing_resp.status_code == 404
        assert missing_resp.headers["content-type"].startswith("application/problem+json")
        problem_404 = missing_resp.json()
        assert problem_404["status"] == 404
        assert "request_id" in problem_404
