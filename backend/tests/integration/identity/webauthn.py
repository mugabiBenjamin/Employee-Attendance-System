"""Standards-compliant virtual FIDO2 authenticator for WebAuthn integration and E2E tests."""

from __future__ import annotations

import hashlib
import json
import secrets
import struct
from typing import Any

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import bytes_to_base64url


class VirtualAuthenticator:
    """ECDSA P-256 virtual FIDO2 authenticator for WebAuthn tests."""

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
