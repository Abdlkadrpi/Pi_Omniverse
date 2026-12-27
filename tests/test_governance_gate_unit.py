import hashlib
import hmac
import importlib.util
import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from flask import Flask, jsonify

GATE_FILE = Path("C:/Users/الريادة للحاسبات/Desktop/Omniverse_Agent_System/security/governance_gate.py")
TEST_SECRET = "unit-test-hmac-secret-key-2026"


def _load_governance_module():
    spec = importlib.util.spec_from_file_location("governance_gate_unit", str(GATE_FILE))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load module from {GATE_FILE}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sign(raw_body: bytes, ts: str, nonce: str, secret: str) -> str:
    msg = ts.encode("utf-8") + b"." + nonce.encode("utf-8") + b"." + raw_body
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


class GovernanceGateUnitTests(unittest.TestCase):
    def setUp(self):
        self.mod = _load_governance_module()
        fd, self.db_path = tempfile.mkstemp(prefix="gov_gate_", suffix=".db")
        os.close(fd)

        self.orig_db = self.mod.DEFAULT_DB_PATH
        self.orig_skew = self.mod.MAX_SKEW_SECONDS
        self.orig_ttl = self.mod.NONCE_TTL_SECONDS

        self.mod.DEFAULT_DB_PATH = self.db_path
        self.mod.MAX_SKEW_SECONDS = 60
        self.mod.NONCE_TTL_SECONDS = 300

        app = Flask(__name__)
        app.config["TESTING"] = True

        @app.route("/api/v1/lyo/execute-task", methods=["POST"])
        @self.mod.require_governance_gate("L3", TEST_SECRET)
        def execute_task():
            return jsonify({"status": "accepted"}), 202

        self.client = app.test_client()

    def tearDown(self):
        self.mod.DEFAULT_DB_PATH = self.orig_db
        self.mod.MAX_SKEW_SECONDS = self.orig_skew
        self.mod.NONCE_TTL_SECONDS = self.orig_ttl
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_invalid_timestamp_denied_403(self):
        body = json.dumps({"task": "unit-check"}).encode("utf-8")
        nonce = uuid.uuid4().hex
        headers = {
            "Content-Type": "application/json",
            "X-Omniverse-Timestamp": "not-a-timestamp",
            "X-Omniverse-Nonce": nonce,
            "X-Omniverse-Signature": _sign(body, "not-a-timestamp", nonce, TEST_SECRET),
        }
        resp = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(resp.status_code, 403)
        payload = resp.get_json()
        self.assertEqual(payload.get("reason"), "invalid_timestamp")

    def test_expired_request_denied_403(self):
        body = json.dumps({"task": "unit-check"}).encode("utf-8")
        expired_ts = str(int(time.time()) - 120)
        nonce = uuid.uuid4().hex
        headers = {
            "Content-Type": "application/json",
            "X-Omniverse-Timestamp": expired_ts,
            "X-Omniverse-Nonce": nonce,
            "X-Omniverse-Signature": _sign(body, expired_ts, nonce, TEST_SECRET),
        }
        resp = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(resp.status_code, 403)
        payload = resp.get_json()
        self.assertEqual(payload.get("reason"), "expired_request")

    def test_invalid_hmac_denied_403(self):
        body = json.dumps({"task": "unit-check"}).encode("utf-8")
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex
        headers = {
            "Content-Type": "application/json",
            "X-Omniverse-Timestamp": ts,
            "X-Omniverse-Nonce": nonce,
            "X-Omniverse-Signature": _sign(body, ts, nonce, "wrong-secret"),
        }
        resp = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(resp.status_code, 403)
        payload = resp.get_json()
        self.assertEqual(payload.get("reason"), "invalid_hmac")

    def test_valid_request_then_replay_detected_403(self):
        body = json.dumps({"task": "unit-check"}).encode("utf-8")
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex
        sig = _sign(body, ts, nonce, TEST_SECRET)
        headers = {
            "Content-Type": "application/json",
            "X-Omniverse-Timestamp": ts,
            "X-Omniverse-Nonce": nonce,
            "X-Omniverse-Signature": sig,
        }

        first = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.get_json().get("status"), "accepted")

        replay = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(replay.status_code, 403)
        self.assertEqual(replay.get_json().get("reason"), "replay_detected")


    def test_sqlite_error_fails_closed_403(self):
        body = json.dumps({"task": "unit-check"}).encode("utf-8")
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex
        sig = _sign(body, ts, nonce, TEST_SECRET)
        headers = {
            "Content-Type": "application/json",
            "X-Omniverse-Timestamp": ts,
            "X-Omniverse-Nonce": nonce,
            "X-Omniverse-Signature": sig,
        }

        # توجيه قاعدة البيانات إلى مسار غير صالح لإجبار sqlite3.Error
        self.mod.DEFAULT_DB_PATH = os.path.join(self.db_path, "impossible_subdir", "fail.db")
        resp = self.client.post("/api/v1/lyo/execute-task", data=body, headers=headers)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.get_json().get("reason"), "replay_detected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
