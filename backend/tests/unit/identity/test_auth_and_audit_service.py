"""Unit tests for AuthService and AuditService using fast in-memory doubles."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from app.application.dto.auth import (
    LoginCommand,
    LogoutCommand,
    PasskeyLoginOptionsCommand,
    PasskeyLoginVerifyCommand,
    PasskeyRegistrationVerifyCommand,
    PasswordResetConfirmCommand,
    PasswordResetRequestCommand,
    RefreshTokenCommand,
)
from app.application.services import AuditService, AuthService
from app.application.services.audit_service import sanitize_audit_payload
from app.domain.entities import (
    EmployeeHierarchy,
    Role,
    Tenant,
    User,
    UserRole,
)
from app.domain.enums import (
    Permission,
    RoleName,
    SystemAction,
    get_default_role_permissions_map,
)
from app.domain.exceptions import AuthenticationError, AuthorizationError, ValidationError
from app.domain.policies import ActorContext
from app.domain.value_objects import AuditContext
from tests.unit.identity.fakes import (
    FakeChallengeStore,
    FakeClock,
    FakeMailer,
    FakePasskeyProvider,
    FakePasswordHasher,
    FakeTokenProvider,
    InMemoryAuthUnitOfWork,
    InMemoryStore,
)


def _seed_env(
    *,
    password_hash: str = "argon2id$SecretPass123!",
    role_name: RoleName = RoleName.EMPLOYEE,
    hasher: FakePasswordHasher | None = None,
) -> tuple[
    InMemoryStore,
    FakeClock,
    FakeMailer,
    FakePasskeyProvider,
    AuthService,
    UUID,
    User,
]:
    store = InMemoryStore()
    clock = FakeClock()
    mailer = FakeMailer()
    passkeys = FakePasskeyProvider()
    challenges = FakeChallengeStore(clock)

    tid = uuid4()
    store.tenants[tid] = Tenant(tenant_id=tid, slug="acme", name="Acme Corp")
    role = Role(
        tenant_id=tid,
        role_id=1,
        role_name=role_name,
        permissions=get_default_role_permissions_map(role_name),
    )
    store.roles[(tid, 1)] = role

    user = User(
        tenant_id=tid,
        user_id=10,
        employee_id="EMP000010",
        email="alice@acme.com",
        password_hash=password_hash,
        first_name="Alice",
        last_name="Anderson",
        hire_date=date(2025, 1, 10),
    )
    store.users[(tid, 10)] = user
    store.user_roles.append(UserRole(tenant_id=tid, user_id=10, role_id=1))
    store.hierarchy.append(
        EmployeeHierarchy(
            tenant_id=tid,
            hierarchy_id=1,
            employee_id=20,
            supervisor_id=10,
            effective_from=date(2025, 1, 10),
        )
    )

    active_hasher = hasher or FakePasswordHasher()
    service = AuthService(
        uow_factory=lambda: InMemoryAuthUnitOfWork(store),
        password_hasher=active_hasher,
        token_provider=FakeTokenProvider(clock),
        clock=clock,
        audit_service=AuditService(clock),
        mailer=mailer,
        passkey_provider=passkeys,
        challenge_store=challenges,
    )
    return store, clock, mailer, passkeys, service, tid, user


async def test_login_transparently_rehashes_legacy_bcrypt_and_audits() -> None:
    store, clock, _, _, service, tid, user = _seed_env(password_hash="$2b$legacy$SecretPass123!")
    ctx = AuditContext(request_id="req-login-1", ip_address="203.0.113.5", user_agent="pytest")

    session = await service.login(
        LoginCommand(email="ALICE@acme.com", password="SecretPass123!", tenant_slug="ACME"),
        audit_context=ctx,
    )

    assert session.access_token.startswith(f"jwt:{tid}:10:")
    assert session.user.email == "alice@acme.com"
    assert session.user.roles == (RoleName.EMPLOYEE,)
    # Legacy bcrypt hash transparently upgraded to Argon2id
    assert user.password_hash == "argon2id$SecretPass123!"
    assert user.last_login == clock.now()

    assert len(store.system_logs) == 1
    log = store.system_logs[0]
    assert log.action == SystemAction.LOGIN
    assert log.new_values == {"method": "password", "password_rehashed": True}
    assert log.request_id == "req-login-1"


async def test_login_rejects_wrong_password_and_unknown_tenant() -> None:
    _, _, _, _, service, _, _ = _seed_env()

    with pytest.raises(AuthenticationError):
        await service.login(
            LoginCommand(email="alice@acme.com", password="WrongPassword", tenant_slug="acme")
        )
    with pytest.raises(AuthenticationError):
        await service.login(
            LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="ghost")
        )


async def test_login_unknown_or_inactive_accounts_still_run_password_verification() -> None:
    """Unknown tenant/user and inactive accounts must perform dummy hash verification."""
    hasher = FakePasswordHasher()
    store, _, _, _, service, tid, user = _seed_env(hasher=hasher)

    cases = [
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="ghost"),
        LoginCommand(email="nobody@acme.com", password="SecretPass123!", tenant_slug="acme"),
    ]
    user.is_active = False
    cases.append(
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="acme")
    )

    for command in cases:
        hasher.verify_calls.clear()
        with pytest.raises(AuthenticationError, match="Invalid email or password"):
            await service.login(command)
        assert len(hasher.verify_calls) == 1
        assert hasher.verify_calls[0][1].startswith("$argon2id$")
        assert hasher.verify_calls[0][1] != user.password_hash

    # Sanity check: tenant/user identifiers were not mutated by failed attempts.
    assert tid in store.tenants


async def test_refresh_rotation_and_reuse_revokes_entire_family() -> None:
    store, clock, _, _, service, _, _ = _seed_env()

    session1 = await service.login(
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="acme")
    )
    clock.advance(timedelta(minutes=5))

    session2 = await service.refresh(RefreshTokenCommand(refresh_token=session1.refresh_token))
    assert session2.refresh_token != session1.refresh_token
    assert len(store.refresh_tokens) == 2

    # Reusing already-rotated session1 token must revoke the ENTIRE family (including session2)
    clock.advance(timedelta(minutes=1))
    with pytest.raises(AuthenticationError) as exc_info:
        await service.refresh(RefreshTokenCommand(refresh_token=session1.refresh_token))
    assert exc_info.value.code == "refresh_token_reuse"

    assert all(tok.is_revoked for tok in store.refresh_tokens.values())
    assert any(log.action == SystemAction.TOKEN_REVOKE for log in store.system_logs)

    # Consequently, session2's refresh token is now also revoked
    with pytest.raises(AuthenticationError):
        await service.refresh(RefreshTokenCommand(refresh_token=session2.refresh_token))


async def test_logout_revokes_refresh_token_and_records_audit() -> None:
    store, _, _, _, service, tid, _ = _seed_env()
    session = await service.login(
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="acme")
    )
    actor = ActorContext(user_id=10, tenant_id=tid, permissions=frozenset({Permission.CLOCK_IN}))

    await service.logout(actor, LogoutCommand(refresh_token=session.refresh_token))

    assert all(tok.is_revoked for tok in store.refresh_tokens.values())
    assert store.system_logs[-1].action == SystemAction.LOGOUT
    with pytest.raises(AuthenticationError):
        await service.refresh(RefreshTokenCommand(refresh_token=session.refresh_token))


async def test_password_reset_flow_is_single_use_and_revokes_all_sessions() -> None:
    store, clock, mailer, _, service, _, user = _seed_env()

    # Create two active sessions before resetting password
    session_a = await service.login(
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="acme")
    )
    _session_b = await service.login(
        LoginCommand(email="alice@acme.com", password="SecretPass123!", tenant_slug="acme")
    )

    result, raw_token = await service.request_password_reset(
        PasswordResetRequestCommand(email="alice@acme.com", tenant_slug="acme")
    )
    assert result.accepted is True
    assert raw_token is not None
    assert len(mailer.sent) == 1
    assert raw_token in mailer.sent[0].text_body

    # Unknown email still returns identical anti-enumeration response without sending email
    unknown_res, unknown_tok = await service.request_password_reset(
        PasswordResetRequestCommand(email="nobody@acme.com", tenant_slug="acme")
    )
    assert unknown_res.accepted is True
    assert unknown_tok is None
    assert len(mailer.sent) == 1

    # Confirm reset: updates password hash, revokes all sessions, audits
    clock.advance(timedelta(minutes=5))
    await service.confirm_password_reset(
        PasswordResetConfirmCommand(token=raw_token, new_password="BrandNewPassword99!")
    )
    assert user.password_hash == "argon2id$BrandNewPassword99!"
    assert all(tok.is_revoked for tok in store.refresh_tokens.values())
    assert store.system_logs[-1].action == SystemAction.PASSWORD_RESET_COMPLETE

    # Replay of same reset token fails
    with pytest.raises(AuthenticationError):
        await service.confirm_password_reset(
            PasswordResetConfirmCommand(token=raw_token, new_password="AnotherPassword99!")
        )

    # Prior refresh token is revoked
    with pytest.raises(AuthenticationError):
        await service.refresh(RefreshTokenCommand(refresh_token=session_a.refresh_token))

    # Login succeeds with the new password
    new_session = await service.login(
        LoginCommand(email="alice@acme.com", password="BrandNewPassword99!", tenant_slug="acme")
    )
    assert new_session.user.user_id == 10


async def test_passkey_registration_and_login_with_clone_detection() -> None:
    store, _, _, passkeys, service, tid, _ = _seed_env()

    uow = InMemoryAuthUnitOfWork(store)
    actor = await service.build_actor_context(uow, tenant_id=tid, user_id=10)
    assert actor.subordinate_ids == frozenset({20})

    # Registration options + verify
    reg_opts = await service.begin_passkey_registration(actor)
    assert "alice@acme.com" in reg_opts.options_json

    cred_dto = await service.verify_passkey_registration(
        actor,
        PasskeyRegistrationVerifyCommand(
            credential_json='{"id":"cred"}', nickname="MacBook TouchID"
        ),
    )
    assert cred_dto.nickname == "MacBook TouchID"
    assert store.system_logs[-1].action == SystemAction.PASSKEY_REGISTER

    # Passkey login options + verify advances sign_count
    passkeys.next_sign_count = 3
    login_opts = await service.begin_passkey_login(
        PasskeyLoginOptionsCommand(email="alice@acme.com", tenant_slug="acme")
    )
    assert "localhost" in login_opts.options_json

    session = await service.verify_passkey_login(
        PasskeyLoginVerifyCommand(
            email="alice@acme.com",
            credential_json='{"id":"cred"}',
            tenant_slug="acme",
        )
    )
    assert session.user.user_id == 10
    assert store.system_logs[-1].action == SystemAction.PASSKEY_LOGIN

    # Cloned authenticator (non-advancing sign_count) must be rejected
    await service.begin_passkey_login(
        PasskeyLoginOptionsCommand(email="alice@acme.com", tenant_slug="acme")
    )
    passkeys.next_sign_count = 3
    with pytest.raises(AuthenticationError) as clone_err:
        await service.verify_passkey_login(
            PasskeyLoginVerifyCommand(
                email="alice@acme.com",
                credential_json='{"id":"cred"}',
                tenant_slug="acme",
            )
        )
    assert clone_err.value.code == "webauthn_cloned_authenticator"


async def test_passkey_registration_requires_permission() -> None:
    _, _, _, _, service, tid, _ = _seed_env()
    unprivileged = ActorContext(user_id=10, tenant_id=tid, permissions=frozenset())

    with pytest.raises(AuthorizationError):
        await service.begin_passkey_registration(unprivileged)


def test_audit_payload_sanitization_and_dto_validation() -> None:
    tid = uuid4()
    sanitized = sanitize_audit_payload(
        {
            "password": "secret",
            "token_hash": "abc",
            "tenant_id": tid,
            "amount": Decimal("12.50"),
            "action": SystemAction.LOGIN,
            "nested": {"refresh_token": "tok", "ok": 1},
        }
    )
    assert sanitized == {
        "password": "[REDACTED]",
        "token_hash": "[REDACTED]",
        "tenant_id": str(tid),
        "amount": "12.50",
        "action": "LOGIN",
        "nested": {"refresh_token": "[REDACTED]", "ok": 1},
    }

    with pytest.raises(ValidationError):
        LoginCommand(email="alice@acme.com", password="pw")
    with pytest.raises(ValidationError):
        PasswordResetConfirmCommand(token="abc", new_password="short")
