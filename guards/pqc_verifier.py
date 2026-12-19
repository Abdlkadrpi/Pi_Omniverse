import base64
import hashlib
import os
from dataclasses import dataclass
from typing import Optional

from cryptography.exceptions import InvalidSignature

try:
    from cryptography.hazmat.primitives.asymmetric.mldsa import (
        MLDSA44PublicKey,
        MLDSA65PublicKey,
        MLDSA87PublicKey,
    )
    _MLDSA_AVAILABLE = True
except ImportError:  # pragma: no cover
    MLDSA44PublicKey = None
    MLDSA65PublicKey = None
    MLDSA87PublicKey = None
    _MLDSA_AVAILABLE = False

ALLOWED_SCHEMES = {
    "ML-DSA-44": 44,
    "ML-DSA-65": 65,
    "ML-DSA-87": 87,
}

CONTEXT_DOMAIN = b"omniverse:lyo:settlement:v1"


@dataclass(frozen=True)
class PQCVerifyResult:
    ok: bool
    reason: str
    scheme: str


def build_settlement_message(sha256_hex: str, human_approval_ref: str) -> bytes:
    canonical = f"{sha256_hex.strip().lower()}:{human_approval_ref.strip()}".encode("utf-8")
    return hashlib.sha256(canonical).digest()


def _decode_b64_or_hex(value: str) -> Optional[bytes]:
    val = (value or "").strip()
    if not val:
        return None
    try:
        if all(c in "0123456789abcdefABCDEF" for c in val) and len(val) % 2 == 0:
            return bytes.fromhex(val)
        padded = val + "=" * (-len(val) % 4)
        return base64.b64decode(padded, validate=True)
    except Exception:
        return None


def _load_public_key(scheme: str, raw_key: bytes):
    if not _MLDSA_AVAILABLE:
        return None
    if scheme == "ML-DSA-44":
        return MLDSA44PublicKey.from_public_bytes(raw_key)
    if scheme == "ML-DSA-65":
        return MLDSA65PublicKey.from_public_bytes(raw_key)
    if scheme == "ML-DSA-87":
        return MLDSA87PublicKey.from_public_bytes(raw_key)
    return None


def verify_mldsa_settlement_proof(
    scheme: str,
    proof_b64_or_hex: str,
    sha256_hex: str,
    human_approval_ref: str,
) -> PQCVerifyResult:
    normalized_scheme = (scheme or "").strip().upper()
    if normalized_scheme not in ALLOWED_SCHEMES:
        return PQCVerifyResult(False, "unsupported_pqc_scheme", normalized_scheme)

    signature = _decode_b64_or_hex(proof_b64_or_hex)
    if not signature:
        return PQCVerifyResult(False, "invalid_pqc_proof_encoding", normalized_scheme)

    strict_crypto = os.getenv("OMNIVERSE_PQC_STRICT_CRYPTO", "true").strip().lower() == "true"
    pub_key_env = os.getenv("OMNIVERSE_PQC_PUBLIC_KEY_B64", "").strip()

    if not pub_key_env:
        if strict_crypto:
            return PQCVerifyResult(False, "pqc_public_key_missing", normalized_scheme)
        return PQCVerifyResult(len(signature) >= 64, "transition_length_check", normalized_scheme)

    pub_bytes = _decode_b64_or_hex(pub_key_env)
    if not pub_bytes:
        return PQCVerifyResult(False, "invalid_pqc_public_key", normalized_scheme)

    public_key = _load_public_key(normalized_scheme, pub_bytes)
    if public_key is None:
        return PQCVerifyResult(False, "mldsa_backend_unavailable", normalized_scheme)

    message = build_settlement_message(sha256_hex, human_approval_ref)
    try:
        public_key.verify(signature, message, context=CONTEXT_DOMAIN)
    except InvalidSignature:
        return PQCVerifyResult(False, "mldsa_signature_invalid", normalized_scheme)
    except Exception:
        return PQCVerifyResult(False, "mldsa_verify_error", normalized_scheme)

    return PQCVerifyResult(True, "verified", normalized_scheme)
