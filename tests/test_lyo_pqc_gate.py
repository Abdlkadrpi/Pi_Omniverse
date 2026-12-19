import base64
import hashlib
import hmac
import os
import secrets
import unittest

os.environ.setdefault("OMNIVERSE_AUTH_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("SOVEREIGN_HMAC_SECRET", secrets.token_hex(32))

from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PrivateKey

from guards.pqc_verifier import CONTEXT_DOMAIN, build_settlement_message
from routes.lyo_routes import enforce_lyo_dual_gate


class DummyReq:
    def __init__(self, headers):
        self.headers = headers


class TestLyoPqcGate(unittest.TestCase):
    def test_dual_gate_401_403_409_200(self):
        old_env = {
            k: os.environ.get(k)
            for k in (
                "SOVEREIGN_HMAC_SECRET",
                "OMNIVERSE_REQUIRE_PQC",
                "OMNIVERSE_PQC_STRICT_CRYPTO",
                "OMNIVERSE_PQC_PUBLIC_KEY_B64",
            )
        }
        try:
            secret = secrets.token_hex(32)
            priv = MLDSA65PrivateKey.generate()
            pub_b64 = base64.b64encode(priv.public_key().public_bytes_raw()).decode("ascii")

            os.environ["SOVEREIGN_HMAC_SECRET"] = secret
            os.environ["OMNIVERSE_REQUIRE_PQC"] = "true"
            os.environ["OMNIVERSE_PQC_STRICT_CRYPTO"] = "true"
            os.environ["OMNIVERSE_PQC_PUBLIC_KEY_B64"] = pub_b64

            sha256_hex = hashlib.sha256(b"lyo-tx-1").hexdigest()
            payload = {"sha256": sha256_hex}
            ref = "APR-TRIPOLI-9001"
            valid_hmac = hmac.new(
                secret.encode("utf-8"),
                f"{sha256_hex}:{ref}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            sig_b64 = base64.b64encode(
                priv.sign(build_settlement_message(sha256_hex, ref), context=CONTEXT_DOMAIN)
            ).decode("ascii")

            seen = set()

            def consume_once(r, h):
                key = (r, h)
                if key in seen:
                    return False, "approval_ref_replayed"
                seen.add(key)
                return True, "consumed"

            body, code = enforce_lyo_dual_gate(DummyReq({}), payload, ref, consume_once)
            self.assertEqual((code, body["error"]), (401, "founder_auth_required"))

            body, code = enforce_lyo_dual_gate(
                DummyReq({"X-Omniverse-Founder-Sig": valid_hmac}),
                payload,
                ref,
                consume_once,
            )
            self.assertEqual((code, body["error"]), (403, "pqc_verification_failed"))

            headers_ok = {
                "X-Omniverse-Founder-Sig": valid_hmac,
                "X-Omniverse-PQC-Scheme": "ML-DSA-65",
                "X-Omniverse-PQC-Proof": sig_b64,
            }
            body, code = enforce_lyo_dual_gate(DummyReq(headers_ok), payload, ref, consume_once)
            self.assertEqual((code, body), (200, None))

            body, code = enforce_lyo_dual_gate(DummyReq(headers_ok), payload, ref, consume_once)
            self.assertEqual((code, body["error"]), (409, "approval_ref_replayed"))
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
