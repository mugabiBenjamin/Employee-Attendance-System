"""Real-Postgres & cryptographic py_webauthn integration tests for Passkey registration/login."""

from __future__ import annotations

import hashlib
import json
import secrets
import struct
from typing import Any

import cbor2
import pytest
from app.domain.enums import RoleName, SystemAction
from app.infrastructure.db.session import DatabaseManager, SqlAlchemyUnitOfWork
from app.infrastructure.security import Argon2PasswordHasher
from app.presentation.api.v1.auth import REFRESH_COOKIE_NAME
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import ASGITransport, AsyncClient
from tests.integration.phase2.conftest import (
    build_phase2_test_app,
    seed_tenant_with_roles,
    seed_user_with_role,
)
from webauthn.helpers import bytes_to_base64url


class _VirtualAuthenticator:
    """Standards-compliant ECDSA P-256 virtual FIDO2 authenticator for end-to-end WebAuthn tests."""

    def __init__(self, *, rp_id: str, origin: str) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = secrets.token_bytes(32)
        self.sign_count = 0

    def _cose_public_key(self) -> bytes:
        numbers = self.private_key.public_key().public_numbers()
        x_bytes = numbers.x.to_bytes(32, "big")
        y_bytes = numbers.y.to_bytes(32, "big")
        cose_key = {
            1: 2,  # kty: EC2
            3: -7,  # alg: ES256
            -1: 1,  # crv: P-256
            -2: x_bytes,
            -3: y_bytes,
        }
        return bytes(cbor2.dumps(cose_key))

    def make_registration_credential(self, options: dict[str, Any]) -> dict[str, Any]:
        client_data = json.dumps(
            {
                "type": "webauthn.create",
                "challenge": options["challenge"],
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")

        rp_id_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        # Flags: UP (0x01) | UV (0x04) | AT (0x40) = 0x45
        flags = 0x45
        aaguid = b"\x00" * 16
        cred_id_len = struct.pack(">H", len(self.credential_id))
        cose_pub = self._cose_public_key()
        auth_data = (
            rp_id_hash
            + bytes([flags])
            + struct.pack(">I", self.sign_count)
            + aaguid
            + cred_id_len
            + self.credential_id
            + cose_pub
        )
        attestation_object = bytes(
            cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        )
        cred_id_b64 = bytes_to_base64url(self.credential_id)
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "attestationObject": bytes_to_base64url(attestation_object),
                "transports": ["internal"],
            },
        }

    def make_assertion_credential(
        self,
        options: dict[str, Any],
        *,
        sign_count: int,
    ) -> dict[str, Any]:
        self.sign_count = sign_count
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": options["challenge"],
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")

        rp_id_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        # Flags: UP (0x01) | UV (0x04) = 0x05
        auth_data = rp_id_hash + bytes([0x05]) + struct.pack(">I", sign_count)
        client_data_hash = hashlib.sha256(client_data).digest()
        signature = self.private_key.sign(auth_data + client_data_hash, ec.ECDSA(hashes.SHA256()))
        cred_id_b64 = bytes_to_base64url(self.credential_id)
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(client_data),
                "authenticatorData": bytes_to_base64url(auth_data),
                "signature": bytes_to_base64url(signature),
            },
        }


@pytest.mark.asyncio
async def test_webauthn_passkey_registration_login_and_clone_detection(
    owner_db_manager: DatabaseManager,
    app_db_manager: DatabaseManager,
) -> None:
    """Full real py_webauthn registration -> passwordless login -> sign_count clone detection."""
    seeded = await seed_tenant_with_roles(owner_db_manager, slug_prefix="passkey")
    hasher = Argon2PasswordHasher(time_cost=1, memory_cost=16384, parallelism=1)
    password = "PasskeyUser!2026"
    user = await seed_user_with_role(
        owner_db_manager,
        seeded,
        email=f"fido-{seeded.tenant_id.hex[:6]}@acme.example",
        password_hash=hasher.hash(password),
        first_name="Fido",
        last_name="Tester",
        role_name=RoleName.EMPLOYEE,
    )
    assert user.user_id is not None

    authenticator = _VirtualAuthenticator(rp_id="localhost", origin="https://localhost")
    app = build_phase2_test_app(app_db_manager)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Authenticate via password to obtain Bearer token for passkey enrollment
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={
                "email": user.email,
                "password": password,
                "tenant_slug": seeded.tenant_slug,
            },
        )
        assert login_resp.status_code == 200
        access_token = login_resp.json()["access_token"]
        auth_headers = {"Authorization": f"Bearer {access_token}"}

        # 2. Begin passkey registration
        reg_opts_resp = await client.post(
            "/api/v1/auth/passkeys/register/options",
            headers=auth_headers,
        )
        assert reg_opts_resp.status_code == 200
        reg_options = reg_opts_resp.json()["options"]
        assert reg_options["rp"]["id"] == "localhost"
        assert "challenge" in reg_options

        # 3. Verify cryptographic registration attestation & persist in Postgres
        reg_credential = authenticator.make_registration_credential(reg_options)
        reg_verify_resp = await client.post(
            "/api/v1/auth/passkeys/register/verify",
            headers=auth_headers,
            json={"credential": reg_credential, "nickname": "MacBook Touch ID"},
        )
        assert reg_verify_resp.status_code == 201
        reg_body = reg_verify_resp.json()
        assert reg_body["nickname"] == "MacBook Touch ID"
        assert reg_body["transports"] == ["internal"]

        # 4. Begin passwordless passkey login
        login_opts_resp = await client.post(
            "/api/v1/auth/passkeys/login/options",
            json={"email": user.email, "tenant_slug": seeded.tenant_slug},
        )
        assert login_opts_resp.status_code == 200
        login_options = login_opts_resp.json()["options"]
        assert login_options["rpId"] == "localhost"
        assert len(login_options["allowCredentials"]) == 1

        # 5. Verify cryptographic assertion with advancing sign_count=1 -> issues session + cookie
        assertion_1 = authenticator.make_assertion_credential(login_options, sign_count=1)
        login_verify_resp = await client.post(
            "/api/v1/auth/passkeys/login/verify",
            json={
                "email": user.email,
                "tenant_slug": seeded.tenant_slug,
                "credential": assertion_1,
            },
        )
        assert login_verify_resp.status_code == 200
        assert login_verify_resp.json()["user"]["user_id"] == user.user_id
        assert login_verify_resp.cookies.get(REFRESH_COOKIE_NAME) is not None

        # 6. Verify sign_count advanced to 1 in Postgres
        async with SqlAlchemyUnitOfWork(
            app_db_manager.session_factory,
            tenant_id=seeded.tenant_id,
        ) as uow:
            creds = await uow.webauthn_credentials.list_active_for_user(
                seeded.tenant_id, user.user_id
            )
            assert len(creds) == 1
            assert creds[0].sign_count == 1
            assert creds[0].last_used_at is not None

        # 7. Attempt cloned authenticator assertion with non-advancing sign_count=1 -> 401
        login_opts_2 = await client.post(
            "/api/v1/auth/passkeys/login/options",
            json={"email": user.email, "tenant_slug": seeded.tenant_slug},
        )
        assert login_opts_2.status_code == 200
        cloned_assertion = authenticator.make_assertion_credential(
            login_opts_2.json()["options"],
            sign_count=1,
        )
        clone_resp = await client.post(
            "/api/v1/auth/passkeys/login/verify",
            json={
                "email": user.email,
                "tenant_slug": seeded.tenant_slug,
                "credential": cloned_assertion,
            },
        )
        assert clone_resp.status_code == 401

    # Verify PASSKEY_REGISTER and PASSKEY_LOGIN audit logs recorded in Postgres
    async with SqlAlchemyUnitOfWork(
        app_db_manager.session_factory,
        tenant_id=seeded.tenant_id,
    ) as uow:
        actions = {
            log.action
            for log in await uow.system_logs.list_logs(seeded.tenant_id, user_id=user.user_id)
        }
        assert SystemAction.PASSKEY_REGISTER in actions
        assert SystemAction.PASSKEY_LOGIN in actions
