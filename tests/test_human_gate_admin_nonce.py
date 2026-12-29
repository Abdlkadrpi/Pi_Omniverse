from contextlib import closing
import gc
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import unittest
import warnings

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


def _set_payload_policy_digest(request_id: str, policy_digest: str) -> None:
    db_path = getattr(hg, "LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")
    with closing(sqlite3.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT payload_json FROM human_gate_queue WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        payload = json.loads(row[0]) if row and row[0] else {}
        payload["policy_digest"] = policy_digest
        conn.execute(
            "UPDATE human_gate_queue SET payload_json = ? WHERE request_id = ?",
            (json.dumps(payload, separators=(",", ":")), request_id),
        )
        conn.commit()


def _get_queue_status(request_id: str) -> str | None:
    db_path = getattr(hg, "LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")
    with closing(sqlite3.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT status FROM human_gate_queue WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        return row[0] if row else None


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

    def test_policy_digest_mismatch_rejected_without_sqlite_resource_warning(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)

            hg.init_sovereign_security_db()
            queued = hg.enforce_human_gate(
                "AGENT_AUTONOMOUS_DEPLOY",
                "tripoli-node-01",
                {"idempotency_key": f"ut-digest-{secrets.token_hex(4)}", "amount": 500, "asset": "OUSD"},
            )
            req_id = queued["request_id"]
            _set_payload_policy_digest(req_id, "sha256:expected-digest")

            secret = os.environ["SOVEREIGN_HMAC_SECRET"]
            gm_uid = "gm_tripoli_admin"
            body = json.dumps(
                {
                    "request_id": req_id,
                    "approve": True,
                    "policy_digest": "sha256:wrong-digest",
                },
                separators=(",", ":"),
            ).encode("utf-8")
            headers = _sign_headers(secret, gm_uid, body, secrets.token_hex(8))
            with app_mod.app.test_client() as client:
                resp = client.post("/api/v1/admin/human-gate/decide", data=body, headers=headers)

            self.assertEqual(resp.status_code, 409)
            self.assertEqual(resp.get_json()["error"], "POLICY_DIGEST_MISMATCH")
            self.assertEqual(_get_queue_status(req_id), "PENDING_GM_APPROVAL")

            gc.collect()

        sqlite_warnings = [
            w for w in caught
            if issubclass(w.category, ResourceWarning) and "sqlite3" in str(w.message).lower()
        ]
        self.assertEqual(sqlite_warnings, [])


if __name__ == "__main__":
    unittest.main()
