"""Authentication, rotating refresh token, password reset, and WebAuthn passkey use cases."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from uuid import UUID, uuid4

from app.application.dto.auth import (
    AuthenticatedUserDTO,
    AuthSessionDTO,
    LoginCommand,
    LogoutCommand,
    PasskeyCredentialDTO,
    PasskeyLoginOptionsCommand,
    PasskeyLoginOptionsDTO,
    PasskeyLoginVerifyCommand,
    PasskeyRegistrationOptionsDTO,
    PasskeyRegistrationVerifyCommand,
    PasswordResetConfirmCommand,
    PasswordResetRequestCommand,
    PasswordResetRequestResultDTO,
    RefreshTokenCommand,
)
from app.application.services.audit_service import AuditService
from app.domain.entities import (
    PasswordResetToken,
    RefreshToken,
    User,
    WebAuthnCredential,
)
from app.domain.enums import Permission, RoleName, SystemAction
from app.domain.exceptions import (
    AuthenticationError,
    BusinessRuleViolationError,
    NotFoundError,
)
from app.domain.policies import (
    ActorContext,
    CentralAuthorizationPolicy,
    PolicyAction,
    PolicyResource,
)
from app.domain.ports import (
    AuthUnitOfWork,
    ChallengeStorePort,
    ClockPort,
    EmailMessage,
    MailerPort,
    PasskeyProviderPort,
    PasswordHasherPort,
    TokenProviderPort,
)
from app.domain.value_objects import AuditContext

# Pre-computed Argon2id hash (matches Argon2PasswordHasher defaults) verified whenever a
# login target is missing/inactive so password timing does not reveal account existence.
_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=2$"
    "Epr7gkYSjEdjZuO7kvKJZw$n2/qLrfLA8DdOyfZ3YZkksfZAf37D07Bkgm4th/7KqU"
)
_DEFAULT_ACCESS_TTL_SECONDS = 15 * 60
_DEFAULT_REFRESH_TTL_DAYS = 7
_DEFAULT_RESET_TTL_MINUTES = 30
_DEFAULT_CHALLENGE_TTL_SECONDS = 300


class AuthService:
    """Application service orchestrating authentication, sessions, reset, and passkeys."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], AuthUnitOfWork],
        password_hasher: PasswordHasherPort,
        token_provider: TokenProviderPort,
        clock: ClockPort,
        audit_service: AuditService,
        mailer: MailerPort | None = None,
        passkey_provider: PasskeyProviderPort | None = None,
        challenge_store: ChallengeStorePort | None = None,
        policy: CentralAuthorizationPolicy | None = None,
        access_token_ttl_seconds: int = _DEFAULT_ACCESS_TTL_SECONDS,
        refresh_token_ttl_days: int = _DEFAULT_REFRESH_TTL_DAYS,
        password_reset_ttl_minutes: int = _DEFAULT_RESET_TTL_MINUTES,
        challenge_ttl_seconds: int = _DEFAULT_CHALLENGE_TTL_SECONDS,
        reset_url_template: str = "/reset-password?token={token}",
    ) -> None:
        self._uow_factory = uow_factory
        self._hasher = password_hasher
        self._tokens = token_provider
        self._clock = clock
        self._audit = audit_service
        self._mailer = mailer
        self._passkeys = passkey_provider
        self._challenges = challenge_store
        self._policy = policy or CentralAuthorizationPolicy()
        self._access_ttl_seconds = access_token_ttl_seconds
        self._refresh_ttl_days = refresh_token_ttl_days
        self._reset_ttl_minutes = password_reset_ttl_minutes
        self._challenge_ttl_seconds = challenge_ttl_seconds
        self._reset_url_template = reset_url_template

    def _verify_dummy_password(self, password: str) -> None:
        """Run a real hash verification to equalize timing for unknown/inactive accounts."""
        self._hasher.verify(password, _DUMMY_PASSWORD_HASH)

    # ------------------------------------------------------------------
    # Actor & Profile Resolution
    # ------------------------------------------------------------------

    async def build_actor_context(
        self,
        uow: AuthUnitOfWork,
        *,
        tenant_id: UUID,
        user_id: int,
    ) -> ActorContext:
        """Load roles, permissions, and direct subordinates for an authenticated user."""
        roles, permissions = await self._resolve_roles_and_permissions(
            uow,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        subordinate_ids = await uow.employee_hierarchy.get_subordinate_ids(tenant_id, user_id)
        return ActorContext(
            user_id=user_id,
            tenant_id=tenant_id,
            roles=frozenset(roles),
            permissions=frozenset(permissions),
            subordinate_ids=subordinate_ids,
        )

    async def get_current_user_profile(
        self,
        actor: ActorContext,
    ) -> AuthenticatedUserDTO:
        """Return the authenticated user's profile and effective RBAC grants."""
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, actor.user_id)
            if user is None or not user.is_active:
                raise AuthenticationError("Authenticated user account is inactive or missing")
            roles, permissions = await self._resolve_roles_and_permissions(
                uow,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
            )
            return self._to_authenticated_user_dto(user, roles, permissions)

    # ------------------------------------------------------------------
    # Password Login, Refresh Rotation, and Logout
    # ------------------------------------------------------------------

    async def login(
        self,
        command: LoginCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        """Authenticate with email + password, transparently upgrading legacy bcrypt hashes."""
        async with self._uow_factory() as uow:
            tenant_id = await self._resolve_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            )
            if tenant_id is None:
                self._verify_dummy_password(command.password)
                raise AuthenticationError("Invalid email or password")

            await uow.set_tenant_context(tenant_id)
            user = await uow.users.get_by_email(tenant_id, command.email)
            if user is None or not user.is_active or user.user_id is None:
                self._verify_dummy_password(command.password)
                raise AuthenticationError("Invalid email or password")

            if not self._hasher.verify(command.password, user.password_hash):
                raise AuthenticationError("Invalid email or password")

            now = self._clock.now()
            rehashed = False
            if self._hasher.needs_rehash(user.password_hash):
                user.password_hash = self._hasher.hash(command.password)
                rehashed = True

            user.record_login(now)
            await uow.users.update(user)
            await uow.set_tenant_context(tenant_id, user_id=user.user_id)

            session = await self._issue_session(
                uow,
                user=user,
                family_id=uuid4(),
                audit_context=audit_context,
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=tenant_id,
                user_id=user.user_id,
                action=SystemAction.LOGIN,
                table_affected="users",
                record_id=user.user_id,
                new_values={"method": "password", "password_rehashed": rehashed},
                audit_context=audit_context,
            )
            await uow.commit()
            return session

    async def refresh(
        self,
        command: RefreshTokenCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        """Rotate a refresh token; reuse of a previously rotated token revokes its entire family."""
        token_hash = self._tokens.hash_opaque_token(command.refresh_token)
        now = self._clock.now()

        async with self._uow_factory() as uow:
            hint_tenant_id = await self._resolve_optional_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            ) or self._extract_tenant_id_from_token(command.refresh_token)
            if hint_tenant_id is not None:
                await uow.set_tenant_context(hint_tenant_id)

            stored = await uow.refresh_tokens.get_by_token_hash(token_hash)
            if stored is None:
                raise AuthenticationError("Invalid or expired refresh token")

            await uow.set_tenant_context(stored.tenant_id, user_id=stored.user_id)

            if stored.is_revoked:
                # Reuse detection: revoke every active token in the compromised family.
                revoked_count = await uow.refresh_tokens.revoke_family(
                    stored.tenant_id,
                    stored.family_id,
                    now,
                )
                await self._audit.record(
                    uow.system_logs,
                    tenant_id=stored.tenant_id,
                    user_id=stored.user_id,
                    action=SystemAction.TOKEN_REVOKE,
                    table_affected="refresh_tokens",
                    record_id=stored.token_id,
                    new_values={
                        "reason": "refresh_token_reuse_detected",
                        "family_id": stored.family_id,
                        "revoked_count": revoked_count,
                    },
                    audit_context=audit_context,
                )
                await uow.commit()
                raise AuthenticationError(
                    "Refresh token reuse detected; session family revoked",
                    code="refresh_token_reuse",
                )

            if stored.is_expired(now):
                raise AuthenticationError("Invalid or expired refresh token")

            user = await uow.users.get_by_id(stored.tenant_id, stored.user_id)
            if user is None or not user.is_active or user.user_id is None:
                await uow.refresh_tokens.revoke_family(stored.tenant_id, stored.family_id, now)
                await uow.commit()
                raise AuthenticationError("User account is inactive")

            new_token_id = uuid4()
            session = await self._issue_session(
                uow,
                user=user,
                family_id=stored.family_id,
                token_id=new_token_id,
                audit_context=audit_context,
            )
            await uow.refresh_tokens.revoke_token(
                stored.tenant_id,
                stored.token_id,
                now,
                replaced_by=new_token_id,
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=stored.tenant_id,
                user_id=user.user_id,
                action=SystemAction.TOKEN_REFRESH,
                table_affected="refresh_tokens",
                record_id=new_token_id,
                new_values={"family_id": stored.family_id},
                audit_context=audit_context,
            )
            await uow.commit()
            return session

    async def logout(
        self,
        actor: ActorContext,
        command: LogoutCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        """Revoke the active refresh token (or all sessions) and write a LOGOUT audit entry."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            revoked_count = 0
            if command.revoke_all_sessions:
                revoked_count = await uow.refresh_tokens.revoke_all_for_user(
                    actor.tenant_id,
                    actor.user_id,
                    now,
                )
            elif command.refresh_token is not None:
                token_hash = self._tokens.hash_opaque_token(command.refresh_token)
                stored = await uow.refresh_tokens.get_by_token_hash(token_hash)
                if (
                    stored is not None
                    and stored.tenant_id == actor.tenant_id
                    and stored.user_id == actor.user_id
                    and not stored.is_revoked
                ):
                    await uow.refresh_tokens.revoke_token(
                        actor.tenant_id,
                        stored.token_id,
                        now,
                    )
                    revoked_count = 1

            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.LOGOUT,
                table_affected="refresh_tokens",
                record_id=actor.user_id,
                new_values={
                    "revoke_all_sessions": command.revoke_all_sessions,
                    "revoked_count": revoked_count,
                },
                audit_context=audit_context,
            )
            await uow.commit()

    # ------------------------------------------------------------------
    # Password Reset Flow
    # ------------------------------------------------------------------

    async def request_password_reset(
        self,
        command: PasswordResetRequestCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> tuple[PasswordResetRequestResultDTO, str | None]:
        """Generate a single-use hashed reset token and dispatch email without leaking existence.

        Returns ``(public_result, raw_token_or_none)`` where ``raw_token_or_none`` is
        intended only for mailer dispatch / testing and must never be exposed in HTTP responses.
        """
        raw_token: str | None = None
        async with self._uow_factory() as uow:
            tenant_id = await self._resolve_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            )
            if tenant_id is None:
                return PasswordResetRequestResultDTO(), None

            await uow.set_tenant_context(tenant_id)
            user = await uow.users.get_by_email(tenant_id, command.email)
            if user is None or not user.is_active or user.user_id is None:
                return PasswordResetRequestResultDTO(), None

            now = self._clock.now()
            raw_token = self._format_tenant_token(
                tenant_id,
                self._tokens.generate_opaque_token(nbytes=32),
            )
            token_hash = self._tokens.hash_opaque_token(raw_token)
            reset_record = PasswordResetToken(
                tenant_id=tenant_id,
                reset_id=uuid4(),
                user_id=user.user_id,
                token_hash=token_hash,
                expires_at=now + timedelta(minutes=self._reset_ttl_minutes),
                ip_address=audit_context.ip_address if audit_context is not None else None,
                created_at=now,
            )
            await uow.set_tenant_context(tenant_id, user_id=user.user_id)
            await uow.password_reset_tokens.create(reset_record)
            await self._audit.record(
                uow.system_logs,
                tenant_id=tenant_id,
                user_id=user.user_id,
                action=SystemAction.PASSWORD_RESET_REQUEST,
                table_affected="password_reset_tokens",
                record_id=reset_record.reset_id,
                audit_context=audit_context,
            )
            await uow.commit()

            if self._mailer is not None:
                reset_link = self._reset_url_template.format(token=raw_token)
                await self._mailer.send(
                    EmailMessage(
                        to=(user.email,),
                        subject="Password Reset Request",
                        text_body=(
                            f"Hi {user.first_name},\n\n"
                            f"Use this link to reset your password (valid for "
                            f"{self._reset_ttl_minutes} minutes): {reset_link}\n"
                        ),
                    )
                )

        return PasswordResetRequestResultDTO(), raw_token

    async def confirm_password_reset(
        self,
        command: PasswordResetConfirmCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> None:
        """Redeem a single-use reset token, update Argon2id hash, and revoke all active sessions."""
        token_hash = self._tokens.hash_opaque_token(command.token)
        now = self._clock.now()

        async with self._uow_factory() as uow:
            hint_tenant_id = await self._resolve_optional_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            ) or self._extract_tenant_id_from_token(command.token)
            if hint_tenant_id is not None:
                await uow.set_tenant_context(hint_tenant_id)

            reset_record = await uow.password_reset_tokens.get_by_token_hash(token_hash)
            if reset_record is None or not reset_record.is_usable(now):
                raise AuthenticationError("Invalid or expired password reset token")

            await uow.set_tenant_context(reset_record.tenant_id, user_id=reset_record.user_id)
            user = await uow.users.get_by_id(reset_record.tenant_id, reset_record.user_id)
            if user is None or not user.is_active or user.user_id is None:
                raise AuthenticationError("User account is inactive")

            reset_record.mark_used(now)
            await uow.password_reset_tokens.mark_used(
                reset_record.tenant_id,
                reset_record.reset_id,
                now,
            )

            user.password_hash = self._hasher.hash(command.new_password)
            user.updated_at = now
            await uow.users.update(user)

            revoked_sessions = await uow.refresh_tokens.revoke_all_for_user(
                reset_record.tenant_id,
                user.user_id,
                now,
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=reset_record.tenant_id,
                user_id=user.user_id,
                action=SystemAction.PASSWORD_RESET_COMPLETE,
                table_affected="users",
                record_id=user.user_id,
                new_values={"revoked_sessions": revoked_sessions},
                audit_context=audit_context,
            )
            await uow.commit()

    # ------------------------------------------------------------------
    # WebAuthn / Passkey Registration & Authentication
    # ------------------------------------------------------------------

    async def begin_passkey_registration(
        self,
        actor: ActorContext,
    ) -> PasskeyRegistrationOptionsDTO:
        """Generate WebAuthn registration options and persist a single-use challenge."""
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.PASSKEY,
            target_user_id=actor.user_id,
            target_tenant_id=actor.tenant_id,
        )
        passkeys, challenges = self._require_passkey_ports()

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            user = await uow.users.get_by_id(actor.tenant_id, actor.user_id)
            if user is None or not user.is_active or user.user_id is None:
                raise NotFoundError(resource="User", identifier=actor.user_id)

            existing = await uow.webauthn_credentials.list_active_for_user(
                actor.tenant_id,
                user.user_id,
            )
            options = passkeys.generate_registration_options(
                user_id=user.user_id,
                username=user.email,
                display_name=user.full_name,
                existing_credential_ids=[c.webauthn_credential_id for c in existing],
            )
            await challenges.store(
                self._reg_challenge_key(actor.tenant_id, user.user_id),
                options.challenge,
                ttl_seconds=self._challenge_ttl_seconds,
            )
            return PasskeyRegistrationOptionsDTO(options_json=options.options_json)

    async def verify_passkey_registration(
        self,
        actor: ActorContext,
        command: PasskeyRegistrationVerifyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> PasskeyCredentialDTO:
        """Verify WebAuthn attestation, store credential, and write PASSKEY_REGISTER audit log."""
        self._policy.authorize(
            actor,
            PolicyAction.CREATE,
            PolicyResource.PASSKEY,
            target_user_id=actor.user_id,
            target_tenant_id=actor.tenant_id,
        )
        passkeys, challenges = self._require_passkey_ports()

        expected_challenge = await challenges.pop(
            self._reg_challenge_key(actor.tenant_id, actor.user_id)
        )
        if expected_challenge is None:
            raise AuthenticationError("Passkey registration challenge expired or missing")

        verified = passkeys.verify_registration(
            credential_json=command.credential_json,
            expected_challenge=expected_challenge,
        )
        now = self._clock.now()
        credential = WebAuthnCredential(
            tenant_id=actor.tenant_id,
            credential_id=uuid4(),
            user_id=actor.user_id,
            webauthn_credential_id=verified.webauthn_credential_id,
            public_key=verified.public_key,
            sign_count=verified.sign_count,
            transports=verified.transports,
            aaguid=verified.aaguid,
            nickname=command.nickname,
            backed_up=verified.backed_up,
            created_at=now,
            updated_at=now,
        )

        async with self._uow_factory() as uow:
            await uow.set_tenant_context(actor.tenant_id, user_id=actor.user_id)
            saved = await uow.webauthn_credentials.create(credential)
            await self._audit.record(
                uow.system_logs,
                tenant_id=actor.tenant_id,
                user_id=actor.user_id,
                action=SystemAction.PASSKEY_REGISTER,
                table_affected="webauthn_credentials",
                record_id=saved.credential_id,
                new_values={
                    "nickname": saved.nickname,
                    "aaguid": saved.aaguid,
                    "backed_up": saved.backed_up,
                },
                audit_context=audit_context,
            )
            await uow.commit()

        return PasskeyCredentialDTO(
            credential_id=saved.credential_id,
            nickname=saved.nickname,
            transports=saved.transports,
            backed_up=saved.backed_up,
            created_at=saved.created_at,
            last_used_at=saved.last_used_at,
        )

    async def begin_passkey_login(
        self,
        command: PasskeyLoginOptionsCommand,
    ) -> PasskeyLoginOptionsDTO:
        """Generate WebAuthn assertion options for a tenant user's registered passkeys."""
        passkeys, challenges = self._require_passkey_ports()

        async with self._uow_factory() as uow:
            tenant_id = await self._resolve_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            )
            if tenant_id is None:
                raise AuthenticationError("No passkeys available for this account")

            await uow.set_tenant_context(tenant_id)
            user = await uow.users.get_by_email(tenant_id, command.email)
            if user is None or not user.is_active or user.user_id is None:
                raise AuthenticationError("No passkeys available for this account")

            creds = await uow.webauthn_credentials.list_active_for_user(tenant_id, user.user_id)
            if not creds:
                raise AuthenticationError("No passkeys registered for this account")

            options = passkeys.generate_authentication_options(
                allowed_credential_ids=[c.webauthn_credential_id for c in creds],
            )
            await challenges.store(
                self._auth_challenge_key(tenant_id, user.user_id),
                options.challenge,
                ttl_seconds=self._challenge_ttl_seconds,
            )
            return PasskeyLoginOptionsDTO(options_json=options.options_json)

    async def verify_passkey_login(
        self,
        command: PasskeyLoginVerifyCommand,
        *,
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        """Verify a WebAuthn assertion, advance sign_count, and issue an auth session."""
        passkeys, challenges = self._require_passkey_ports()

        async with self._uow_factory() as uow:
            tenant_id = await self._resolve_tenant_id(
                uow,
                tenant_id=command.tenant_id,
                tenant_slug=command.tenant_slug,
            )
            if tenant_id is None:
                raise AuthenticationError("Invalid passkey assertion")

            await uow.set_tenant_context(tenant_id)
            user = await uow.users.get_by_email(tenant_id, command.email)
            if user is None or not user.is_active or user.user_id is None:
                raise AuthenticationError("Invalid passkey assertion")

            expected_challenge = await challenges.pop(
                self._auth_challenge_key(tenant_id, user.user_id)
            )
            if expected_challenge is None:
                raise AuthenticationError("Passkey login challenge expired or missing")

            creds = await uow.webauthn_credentials.list_active_for_user(tenant_id, user.user_id)
            if not creds:
                raise AuthenticationError("No active passkeys registered for this account")

            matched_cred: WebAuthnCredential | None = None
            verified = None
            last_error: Exception | None = None
            for cred in creds:
                try:
                    verified = passkeys.verify_authentication(
                        credential_json=command.credential_json,
                        expected_challenge=expected_challenge,
                        credential_public_key=cred.public_key,
                        current_sign_count=cred.sign_count,
                    )
                    if verified.webauthn_credential_id == cred.webauthn_credential_id:
                        matched_cred = cred
                        break
                except AuthenticationError as exc:
                    last_error = exc
                    continue

            if matched_cred is None or verified is None:
                if last_error is not None:
                    raise last_error
                raise AuthenticationError("Passkey assertion verification failed")

            now = self._clock.now()
            matched_cred.record_assertion(verified.new_sign_count, now)
            matched_cred.backed_up = verified.backed_up
            await uow.webauthn_credentials.update(matched_cred)

            user.record_login(now)
            await uow.users.update(user)
            await uow.set_tenant_context(tenant_id, user_id=user.user_id)

            session = await self._issue_session(
                uow,
                user=user,
                family_id=uuid4(),
                audit_context=audit_context,
            )
            await self._audit.record(
                uow.system_logs,
                tenant_id=tenant_id,
                user_id=user.user_id,
                action=SystemAction.PASSKEY_LOGIN,
                table_affected="webauthn_credentials",
                record_id=matched_cred.credential_id,
                new_values={"sign_count": matched_cred.sign_count},
                audit_context=audit_context,
            )
            await uow.commit()
            return session

    # ------------------------------------------------------------------
    # Internal Helpers
    # ------------------------------------------------------------------

    def _require_passkey_ports(self) -> tuple[PasskeyProviderPort, ChallengeStorePort]:
        if self._passkeys is None or self._challenges is None:
            raise BusinessRuleViolationError("Passkey authentication is not configured")
        return self._passkeys, self._challenges

    @staticmethod
    def _reg_challenge_key(tenant_id: UUID, user_id: int) -> str:
        return f"webauthn:reg:{tenant_id}:{user_id}"

    @staticmethod
    def _auth_challenge_key(tenant_id: UUID, user_id: int) -> str:
        return f"webauthn:auth:{tenant_id}:{user_id}"

    async def _resolve_tenant_id(
        self,
        uow: AuthUnitOfWork,
        *,
        tenant_id: UUID | None,
        tenant_slug: str | None,
    ) -> UUID | None:
        if tenant_id is not None:
            tenant = await uow.tenants.get_by_id(tenant_id)
            return tenant.tenant_id if tenant is not None and tenant.is_active else None
        if tenant_slug is not None:
            tenant = await uow.tenants.get_by_slug(tenant_slug)
            return tenant.tenant_id if tenant is not None and tenant.is_active else None
        return None

    @staticmethod
    def _format_tenant_token(tenant_id: UUID, opaque_secret: str) -> str:
        """Prefix an opaque token with tenant_id so RLS context can be bound pre-lookup."""
        return f"{tenant_id}.{opaque_secret}"

    @staticmethod
    def _extract_tenant_id_from_token(raw_token: str) -> UUID | None:
        """Extract the public tenant UUID prefix from a formatted opaque token if present."""
        prefix, sep, _ = raw_token.partition(".")
        if not sep:
            return None
        try:
            return UUID(prefix)
        except ValueError:
            return None

    async def _resolve_optional_tenant_id(
        self,
        uow: AuthUnitOfWork,
        *,
        tenant_id: UUID | None,
        tenant_slug: str | None,
    ) -> UUID | None:
        if tenant_id is None and tenant_slug is None:
            return None
        return await self._resolve_tenant_id(uow, tenant_id=tenant_id, tenant_slug=tenant_slug)

    async def _resolve_roles_and_permissions(
        self,
        uow: AuthUnitOfWork,
        *,
        tenant_id: UUID,
        user_id: int,
    ) -> tuple[tuple[RoleName, ...], tuple[Permission, ...]]:
        assignments = await uow.user_roles.list_for_user(tenant_id, user_id)
        active_role_ids = {a.role_id for a in assignments if a.is_active}
        if not active_role_ids:
            return (), ()

        all_roles = await uow.roles.list_active(tenant_id)
        role_names: list[RoleName] = []
        perm_set: set[Permission] = set()
        for role in all_roles:
            if role.role_id in active_role_ids and role.is_active:
                role_names.append(role.role_name)
                perm_set.update(role.enabled_permissions())

        role_names.sort(key=lambda r: r.value)
        perms = tuple(sorted(perm_set, key=lambda p: p.value))
        return tuple(role_names), perms

    async def _issue_session(
        self,
        uow: AuthUnitOfWork,
        *,
        user: User,
        family_id: UUID,
        token_id: UUID | None = None,
        audit_context: AuditContext | None = None,
    ) -> AuthSessionDTO:
        assert user.user_id is not None
        roles, permissions = await self._resolve_roles_and_permissions(
            uow,
            tenant_id=user.tenant_id,
            user_id=user.user_id,
        )
        access_token, payload = self._tokens.create_access_token(
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            roles=tuple(r.value for r in roles),
        )
        now = self._clock.now()
        raw_refresh = self._format_tenant_token(
            user.tenant_id,
            self._tokens.generate_opaque_token(nbytes=48),
        )
        refresh_hash = self._tokens.hash_opaque_token(raw_refresh)
        refresh_ttl = timedelta(days=self._refresh_ttl_days)
        refresh_entity = RefreshToken(
            tenant_id=user.tenant_id,
            token_id=token_id or uuid4(),
            user_id=user.user_id,
            family_id=family_id,
            token_hash=refresh_hash,
            expires_at=now + refresh_ttl,
            ip_address=audit_context.ip_address if audit_context is not None else None,
            user_agent=audit_context.user_agent if audit_context is not None else None,
            created_at=now,
        )
        await uow.refresh_tokens.create(refresh_entity)

        expires_in = max(
            1,
            int((payload.expires_at - payload.issued_at).total_seconds()),
        )
        return AuthSessionDTO(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=raw_refresh,
            refresh_expires_in=int(refresh_ttl.total_seconds()),
            user=self._to_authenticated_user_dto(user, roles, permissions),
        )

    @staticmethod
    def _to_authenticated_user_dto(
        user: User,
        roles: tuple[RoleName, ...],
        permissions: tuple[Permission, ...],
    ) -> AuthenticatedUserDTO:
        assert user.user_id is not None
        return AuthenticatedUserDTO(
            user_id=user.user_id,
            tenant_id=user.tenant_id,
            employee_id=user.employee_id,
            email=user.email,
            first_name=user.first_name,
            last_name=user.last_name,
            full_name=user.full_name,
            job_title=user.job_title,
            department_id=user.department_id,
            roles=roles,
            permissions=permissions,
        )
