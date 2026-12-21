import hashlib
import hmac
import json
import os
import secrets
import time
import unittest

os.environ.setdefault("OMNIVERSE_AUTH_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("OMNIVERSE_GATE_HMAC_SECRET", secrets.token_urlsafe(48))
os.environ.setdefault("SOVEREIGN_HMAC_SECRET", secrets.token_urlsafe(48))

import app as app_mod
import sovereign_human_gate as hg


def _sign_headers(secret: str, gm_uid: str, body: bytes, nonce: str, ts: int | None = None) -> dict[str, str]:
    ts_val = int(time.time()) if ts is None else ts
    body_hash = hashlib.sha256(body).hexdigest()
    canonical = f"{gm_uid}:{ts_val}:{nonce}:{body_hash}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-GM-Pi-UID": gm_uid,
        "X-GM-Timestamp": str(ts_val),
        "X-GM-Nonce": nonce,
        "X-GM-Signature": sig,
    }


class TestHumanGateAdminNonce(unittest.TestCase):
    def test_nonce_replay_and_stale_signature_rejected(self):
        hg.init_sovereign_security_db()
        queued = hg.enforce_human_gate(
            "AGENT_AUTONOMOUS_DEPLOY",
            "tripoli-node-01",
            {"idempotency_key": f"ut-{secrets.token_hex(4)}", "amount": 9999, "asset": "OUSD"},
        )
        req_id = queued["request_id"]
        secret = os.environ["SOVEREIGN_HMAC_SECRET"]
        gm_uid = "gm_tripoli_admin"
        client = app_mod.app.test_client()

        stale_body = json.dumps({"request_id": req_id, "approve": False}, separators=(",", ":")).encode("utf-8")
        stale_headers = _sign_headers(secret, gm_uid, stale_body, secrets.token_hex(8), ts=int(time.time()) - 300)
        stale_resp = client.post("/api/v1/admin/human-gate/decide", data=stale_body, headers=stale_headers)
        self.assertEqual(stale_resp.status_code, 401)
        self.assertEqual(stale_resp.get_json()["error"], "STALE_SIGNATURE")

        nonce = secrets.token_hex(8)
        body = json.dumps({"request_id": req_id, "approve": False}, separators=(",", ":")).encode("utf-8")
        headers = _sign_headers(secret, gm_uid, body, nonce)
        first_resp = client.post("/api/v1/admin/human-gate/decide", data=body, headers=headers)
        self.assertEqual(first_resp.status_code, 200)

        replay_resp = client.post("/api/v1/admin/human-gate/decide", data=body, headers=headers)
        self.assertEqual(replay_resp.status_code, 409)
        self.assertEqual(replay_resp.get_json()["error"], "NONCE_REPLAY_DETECTED")


if __name__ == "__main__":
    unittest.main()
