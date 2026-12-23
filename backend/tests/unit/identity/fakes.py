"""In-memory test doubles for identity, access policy, and audit service unit tests."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from types import TracebackType
from typing import Any, Self
from uuid import UUID, uuid4

from app.domain.entities import (
    EmployeeHierarchy,
    PasswordResetToken,
    RefreshToken,
    Role,
    SystemLog,
    Tenant,
    User,
    UserRole,
    WebAuthnCredential,
)
from app.domain.enums import RoleName, SystemAction
from app.domain.exceptions import AuthenticationError
from app.domain.ports import (
    EmailMessage,
    TokenPayload,
    WebAuthnAuthenticationOptions,
    WebAuthnRegistrationOptions,
    WebAuthnVerifiedAuthentication,
    WebAuthnVerifiedRegistration,
)


class FakeClock:
    def __init__(self, current: datetime | None = None) -> None:
        self._now = current or datetime(2026, 7, 1, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.date()

    def advance(self, delta: timedelta) -> datetime:
        self._now += delta
        return self._now


class FakePasswordHasher:
    """Simulates Argon2id primary hashing + legacy bcrypt verification & rehash detection."""

    def __init__(self) -> None:
        self.verify_calls: list[tuple[str, str]] = []

    def hash(self, plain_password: str) -> str:
        return f"argon2id${plain_password}"

    def verify(self, plain_password: str, password_hash: str) -> bool:
        self.verify_calls.append((plain_password, password_hash))
        return password_hash in {f"argon2id${plain_password}", f"$2b$legacy${plain_password}"}

    def needs_rehash(self, password_hash: str) -> bool:
        return password_hash.startswith("$2b$")


class FakeTokenProvider:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock

    def create_access_token(
        self,
        *,
        tenant_id: UUID,
        user_id: int,
        roles: tuple[str, ...] = (),
    ) -> tuple[str, TokenPayload]:
        now = self._clock.now()
        exp = now + timedelta(minutes=15)
        jti = str(uuid4())
        payload = TokenPayload(
            subject=str(user_id),
            tenant_id=tenant_id,
            user_id=user_id,
            jti=jti,
            issued_at=now,
            expires_at=exp,
            roles=roles,
        )
        return f"jwt:{tenant_id}:{user_id}:{jti}", payload

    def decode_access_token(self, token: str) -> TokenPayload:
        parts = token.split(":")
        if len(parts) != 4 or parts[0] != "jwt":
            raise AuthenticationError("Invalid token")
        now = self._clock.now()
        return TokenPayload(
            subject=parts[2],
            tenant_id=UUID(parts[1]),
            user_id=int(parts[2]),
            jti=parts[3],
            issued_at=now,
            expires_at=now + timedelta(minutes=15),
        )

    def generate_opaque_token(self, *, nbytes: int = 32) -> str:
        return secrets.token_urlsafe(nbytes)

    def hash_opaque_token(self, raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


class FakeChallengeStore:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self._data: dict[str, tuple[bytes, datetime]] = {}

    async def store(self, key: str, challenge: bytes, *, ttl_seconds: int = 300) -> None:
        self._data[key] = (challenge, self._clock.now() + timedelta(seconds=ttl_seconds))

    async def pop(self, key: str) -> bytes | None:
        entry = self._data.pop(key, None)
        if entry is None:
            return None
        challenge, expires_at = entry
        if self._clock.now() >= expires_at:
            return None
        return challenge

    async def close(self) -> None:
        self._data.clear()


class FakePasskeyProvider:
    def __init__(self) -> None:
        self.next_sign_count: int = 1
        self.force_fail: bool = False

    def generate_registration_options(
        self,
        *,
        user_id: int,
        username: str,
        display_name: str,
        existing_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnRegistrationOptions:
        _ = (user_id, display_name, existing_credential_ids)
        return WebAuthnRegistrationOptions(
            challenge=b"reg-challenge-bytes",
            options_json=f'{{"rp":{{"id":"localhost"}},"user":{{"name":"{username}"}}}}',
        )

    def verify_registration(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
    ) -> WebAuthnVerifiedRegistration:
        if self.force_fail or expected_challenge != b"reg-challenge-bytes":
            raise AuthenticationError("Registration verification failed")
        _ = credential_json
        return WebAuthnVerifiedRegistration(
            webauthn_credential_id=b"cred-id-001",
            public_key=b"pub-key-001",
            sign_count=0,
            aaguid="00000000-0000-0000-0000-000000000000",
            transports=("internal",),
            backed_up=True,
        )

    def generate_authentication_options(
        self,
        *,
        allowed_credential_ids: Sequence[bytes] = (),
    ) -> WebAuthnAuthenticationOptions:
        _ = allowed_credential_ids
        return WebAuthnAuthenticationOptions(
            challenge=b"auth-challenge-bytes",
            options_json='{"rpId":"localhost","allowCredentials":[]}',
        )

    def verify_authentication(
        self,
        *,
        credential_json: str | dict[str, Any],
        expected_challenge: bytes,
        credential_public_key: bytes,
        current_sign_count: int,
    ) -> WebAuthnVerifiedAuthentication:
        if self.force_fail or expected_challenge != b"auth-challenge-bytes":
            raise AuthenticationError("Assertion verification failed")
        _ = (credential_json, credential_public_key, current_sign_count)
        return WebAuthnVerifiedAuthentication(
            webauthn_credential_id=b"cred-id-001",
            new_sign_count=self.next_sign_count,
            backed_up=True,
        )


class InMemoryStore:
    """Shared backing store across multiple UnitOfWork transactions in a test."""

    def __init__(self) -> None:
        self.tenants: dict[UUID, Tenant] = {}
        self.users: dict[tuple[UUID, int], User] = {}
        self.roles: dict[tuple[UUID, int], Role] = {}
        self.user_roles: list[UserRole] = []
        self.hierarchy: list[EmployeeHierarchy] = []
        self.refresh_tokens: dict[UUID, RefreshToken] = {}
        self.password_reset_tokens: dict[UUID, PasswordResetToken] = {}
        self.webauthn_credentials: dict[UUID, WebAuthnCredential] = {}
        self.system_logs: list[SystemLog] = []
        self._next_log_id = 1


class _InMemoryTenantRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_id(self, tenant_id: UUID) -> Tenant | None:
        return self._store.tenants.get(tenant_id)

    async def get_by_slug(self, slug: str) -> Tenant | None:
        for t in self._store.tenants.values():
            if t.slug == slug:
                return t
        return None

    async def create(self, tenant: Tenant) -> Tenant:
        self._store.tenants[tenant.tenant_id] = tenant
        return tenant

    async def update(self, tenant: Tenant) -> Tenant:
        self._store.tenants[tenant.tenant_id] = tenant
        return tenant


class _InMemoryUserRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_id(self, tenant_id: UUID, user_id: int) -> User | None:
        return self._store.users.get((tenant_id, user_id))

    async def get_by_email(self, tenant_id: UUID, email: str) -> User | None:
        for (tid, _), u in self._store.users.items():
            if tid == tenant_id and u.email == email:
                return u
        return None

    async def get_by_employee_id(self, tenant_id: UUID, employee_id: str) -> User | None:
        for (tid, _), u in self._store.users.items():
            if tid == tenant_id and u.employee_id == employee_id:
                return u
        return None

    async def list_active(
        self,
        tenant_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
        department_id: int | None = None,
    ) -> Sequence[User]:
        items = [
            u
            for (tid, _), u in self._store.users.items()
            if tid == tenant_id
            and u.is_active
            and (department_id is None or u.department_id == department_id)
        ]
        return items[offset : offset + limit]

    async def list_by_supervisor(self, tenant_id: UUID, supervisor_id: int) -> Sequence[User]:
        return [
            u
            for (tid, _), u in self._store.users.items()
            if tid == tenant_id and u.supervisor_id == supervisor_id and u.is_active
        ]

    async def create(self, user: User) -> User:
        assert user.user_id is not None
        self._store.users[(user.tenant_id, user.user_id)] = user
        return user

    async def update(self, user: User) -> User:
        assert user.user_id is not None
        self._store.users[(user.tenant_id, user.user_id)] = user
        return user


class _InMemoryRoleRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_id(self, tenant_id: UUID, role_id: int) -> Role | None:
        return self._store.roles.get((tenant_id, role_id))

    async def get_by_name(self, tenant_id: UUID, role_name: RoleName) -> Role | None:
        for (tid, _), r in self._store.roles.items():
            if tid == tenant_id and r.role_name == role_name:
                return r
        return None

    async def list_active(self, tenant_id: UUID) -> Sequence[Role]:
        return [r for (tid, _), r in self._store.roles.items() if tid == tenant_id and r.is_active]

    async def create(self, role: Role) -> Role:
        assert role.role_id is not None
        self._store.roles[(role.tenant_id, role.role_id)] = role
        return role

    async def update(self, role: Role) -> Role:
        assert role.role_id is not None
        self._store.roles[(role.tenant_id, role.role_id)] = role
        return role


class _InMemoryUserRoleRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def list_for_user(self, tenant_id: UUID, user_id: int) -> Sequence[UserRole]:
        return [
            ur
            for ur in self._store.user_roles
            if ur.tenant_id == tenant_id and ur.user_id == user_id and ur.is_active
        ]

    async def list_for_role(self, tenant_id: UUID, role_id: int) -> Sequence[UserRole]:
        return [
            ur
            for ur in self._store.user_roles
            if ur.tenant_id == tenant_id and ur.role_id == role_id and ur.is_active
        ]

    async def create(self, assignment: UserRole) -> UserRole:
        self._store.user_roles.append(assignment)
        return assignment

    async def update(self, assignment: UserRole) -> UserRole:
        return assignment


class _InMemoryHierarchyRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_id(self, tenant_id: UUID, hierarchy_id: int) -> EmployeeHierarchy | None:
        for h in self._store.hierarchy:
            if h.tenant_id == tenant_id and h.hierarchy_id == hierarchy_id:
                return h
        return None

    async def list_supervisors(
        self,
        tenant_id: UUID,
        employee_id: int,
    ) -> Sequence[EmployeeHierarchy]:
        return [
            h
            for h in self._store.hierarchy
            if h.tenant_id == tenant_id and h.employee_id == employee_id and h.is_active
        ]

    async def list_subordinates(
        self,
        tenant_id: UUID,
        supervisor_id: int,
    ) -> Sequence[EmployeeHierarchy]:
        return [
            h
            for h in self._store.hierarchy
            if h.tenant_id == tenant_id and h.supervisor_id == supervisor_id and h.is_active
        ]

    async def get_subordinate_ids(self, tenant_id: UUID, supervisor_id: int) -> frozenset[int]:
        return frozenset(
            h.employee_id
            for h in self._store.hierarchy
            if h.tenant_id == tenant_id and h.supervisor_id == supervisor_id and h.is_active
        )

    async def create(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        self._store.hierarchy.append(hierarchy)
        return hierarchy

    async def update(self, hierarchy: EmployeeHierarchy) -> EmployeeHierarchy:
        return hierarchy


class _InMemoryRefreshTokenRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_token_hash(self, token_hash: str) -> RefreshToken | None:
        for tok in self._store.refresh_tokens.values():
            if tok.token_hash == token_hash:
                return tok
        return None

    async def create(self, token: RefreshToken) -> RefreshToken:
        self._store.refresh_tokens[token.token_id] = token
        return token

    async def revoke_token(
        self,
        tenant_id: UUID,
        token_id: UUID,
        revoked_at: datetime,
        *,
        replaced_by: UUID | None = None,
    ) -> None:
        tok = self._store.refresh_tokens.get(token_id)
        if tok is not None and tok.tenant_id == tenant_id:
            tok.revoke(revoked_at, replaced_by=replaced_by)

    async def revoke_family(self, tenant_id: UUID, family_id: UUID, revoked_at: datetime) -> int:
        count = 0
        for tok in self._store.refresh_tokens.values():
            if tok.tenant_id == tenant_id and tok.family_id == family_id and not tok.is_revoked:
                tok.revoke(revoked_at)
                count += 1
        return count

    async def revoke_all_for_user(self, tenant_id: UUID, user_id: int, revoked_at: datetime) -> int:
        count = 0
        for tok in self._store.refresh_tokens.values():
            if tok.tenant_id == tenant_id and tok.user_id == user_id and not tok.is_revoked:
                tok.revoke(revoked_at)
                count += 1
        return count


class _InMemoryPasswordResetRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_token_hash(self, token_hash: str) -> PasswordResetToken | None:
        for tok in self._store.password_reset_tokens.values():
            if tok.token_hash == token_hash:
                return tok
        return None

    async def create(self, token: PasswordResetToken) -> PasswordResetToken:
        self._store.password_reset_tokens[token.reset_id] = token
        return token

    async def mark_used(self, tenant_id: UUID, reset_id: UUID, used_at: datetime) -> None:
        tok = self._store.password_reset_tokens.get(reset_id)
        if tok is not None and tok.tenant_id == tenant_id:
            tok.used_at = used_at


class _InMemoryWebAuthnRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def get_by_id(self, tenant_id: UUID, credential_id: UUID) -> WebAuthnCredential | None:
        cred = self._store.webauthn_credentials.get(credential_id)
        if cred is not None and cred.tenant_id == tenant_id:
            return cred
        return None

    async def get_by_webauthn_id(self, webauthn_credential_id: bytes) -> WebAuthnCredential | None:
        for cred in self._store.webauthn_credentials.values():
            if cred.webauthn_credential_id == webauthn_credential_id:
                return cred
        return None

    async def list_active_for_user(
        self,
        tenant_id: UUID,
        user_id: int,
    ) -> Sequence[WebAuthnCredential]:
        return [
            c
            for c in self._store.webauthn_credentials.values()
            if c.tenant_id == tenant_id and c.user_id == user_id and c.is_active
        ]

    async def create(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        self._store.webauthn_credentials[credential.credential_id] = credential
        return credential

    async def update(self, credential: WebAuthnCredential) -> WebAuthnCredential:
        self._store.webauthn_credentials[credential.credential_id] = credential
        return credential


class _InMemorySystemLogRepo:
    def __init__(self, store: InMemoryStore) -> None:
        self._store = store

    async def create(self, log: SystemLog) -> SystemLog:
        log.log_id = self._store._next_log_id
        self._store._next_log_id += 1
        self._store.system_logs.append(log)
        return log

    async def list_logs(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
        action: SystemAction | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Sequence[SystemLog]:
        items = [
            entry
            for entry in self._store.system_logs
            if entry.tenant_id == tenant_id
            and (user_id is None or entry.user_id == user_id)
            and (action is None or entry.action == action)
            and (
                start_time is None
                or (entry.timestamp is not None and entry.timestamp >= start_time)
            )
            and (end_time is None or (entry.timestamp is not None and entry.timestamp <= end_time))
        ]
        return items[offset : offset + limit]


class InMemoryAuthUnitOfWork:
    """In-memory implementation of :class:`AuthUnitOfWork` for fast unit tests."""

    def __init__(self, store: InMemoryStore) -> None:
        self.tenants = _InMemoryTenantRepo(store)
        self.users = _InMemoryUserRepo(store)
        self.roles = _InMemoryRoleRepo(store)
        self.user_roles = _InMemoryUserRoleRepo(store)
        self.employee_hierarchy = _InMemoryHierarchyRepo(store)
        self.refresh_tokens = _InMemoryRefreshTokenRepo(store)
        self.password_reset_tokens = _InMemoryPasswordResetRepo(store)
        self.webauthn_credentials = _InMemoryWebAuthnRepo(store)
        self.system_logs = _InMemorySystemLogRepo(store)
        self.committed = False
        self.rolled_back = False
        self.rls_calls: list[tuple[UUID, int | None]] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if exc_type is not None or not self.committed:
            self.rolled_back = True

    async def set_tenant_context(
        self,
        tenant_id: UUID,
        *,
        user_id: int | None = None,
    ) -> None:
        self.rls_calls.append((tenant_id, user_id))

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.committed = True

    async def rollback(self) -> None:
        self.rolled_back = True
