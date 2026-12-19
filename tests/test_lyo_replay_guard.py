import hashlib
import hmac
import sqlite3
import tempfile
import unittest
from pathlib import Path


class _IsolatedReplayGuardLedger:
    def __init__(self, db_path: Path, hmac_secret: bytes) -> None:
        self._hmac_secret = hmac_secret
        self._conn = sqlite3.connect(db_path)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS audited_quarantine ("
            "sha256 TEXT PRIMARY KEY, status TEXT)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS settlement_replays ("
            "approval_ref TEXT PRIMARY KEY, sha256 TEXT NOT NULL, status INTEGER NOT NULL)"
        )
        self._conn.commit()

    def seed_audited_sample(self, sha256_hex: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO audited_quarantine (sha256, status) VALUES (?, 'audited')",
            (sha256_hex,),
        )
        self._conn.commit()

    def sign(self, sha256_hex: str, approval_ref: str) -> str:
        msg = f"{sha256_hex}:{approval_ref}".encode("utf-8")
        return hmac.new(self._hmac_secret, msg, hashlib.sha256).hexdigest()

    def evaluate_settlement(self, payload: dict, founder_sig: str) -> tuple[int, dict]:
        sha256_hex = payload.get("sha256", "")
        approval_ref = payload.get("human_approval_ref", "")
        expected = self.sign(sha256_hex, approval_ref)

        if not founder_sig or not hmac.compare_digest(expected, founder_sig):
            return 401, {"error": "founder_auth_required", "settled": False}

        audited = self._conn.execute(
            "SELECT status FROM audited_quarantine WHERE sha256 = ?",
            (sha256_hex,),
        ).fetchone()
        if not audited:
            return 403, {"error": "sample_not_in_audited_quarantine", "settled": False}

        already_seen = self._conn.execute(
            "SELECT 1 FROM settlement_replays WHERE approval_ref = ?",
            (approval_ref,),
        ).fetchone()
        if already_seen:
            return 409, {"error": "replay_detected", "settled": False}

        self._conn.execute(
            "INSERT INTO settlement_replays (approval_ref, sha256, status) VALUES (?, ?, 200)",
            (approval_ref, sha256_hex),
        )
        self._conn.commit()
        return 200, {"settled": True, "approval_ref": approval_ref}

    def close(self) -> None:
        self._conn.close()


class TestLyoReplayGuardIsolated(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self._tmp.name)
        self.db_path = tmp_path / "isolated_replay_ledger.db"
        self.ledger = _IsolatedReplayGuardLedger(
            db_path=self.db_path,
            hmac_secret=b"unit-test-only-hmac-key",
        )
        self.audited_sha = hashlib.sha256(b"audited-sample-v1").hexdigest()
        self.ledger.seed_audited_sample(self.audited_sha)

    def tearDown(self) -> None:
        self.ledger.close()
        self._tmp.cleanup()

    def test_first_settlement_200_then_replay_409(self) -> None:
        ref = "APR-REPLAY-01"
        payload = {"sha256": self.audited_sha, "human_approval_ref": ref}
        sig = self.ledger.sign(self.audited_sha, ref)

        status_1, body_1 = self.ledger.evaluate_settlement(payload, sig)
        self.assertEqual(status_1, 200)
        self.assertTrue(body_1["settled"])

        status_2, body_2 = self.ledger.evaluate_settlement(payload, sig)
        self.assertEqual(status_2, 409)
        self.assertEqual(body_2["error"], "replay_detected")
        self.assertFalse(body_2["settled"])

    def test_invalid_hmac_returns_401_before_replay_check(self) -> None:
        ref = "APR-REPLAY-02"
        payload = {"sha256": self.audited_sha, "human_approval_ref": ref}

        status, body = self.ledger.evaluate_settlement(payload, "invalid-sig")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "founder_auth_required")

    def test_unaudited_sample_returns_403_before_replay_check(self) -> None:
        unknown_sha = hashlib.sha256(b"unapproved-sample").hexdigest()
        ref = "APR-REPLAY-03"
        payload = {"sha256": unknown_sha, "human_approval_ref": ref}
        sig = self.ledger.sign(unknown_sha, ref)

        status, body = self.ledger.evaluate_settlement(payload, sig)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "sample_not_in_audited_quarantine")


if __name__ == "__main__":
    unittest.main()
