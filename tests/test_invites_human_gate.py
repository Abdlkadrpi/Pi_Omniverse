import hashlib
import hmac
import importlib
import json
import os
import sqlite3

import pytest
from contextlib import closing


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


@pytest.fixture
def client(tmp_path, monkeypatch):
    secret = "test_hmac_secret_tripoli_063"
    db_file = tmp_path / "omniverse_tripoli_ledger.db"

    monkeypatch.setenv("OMNIVERSE_INVITE_HMAC_KEY", secret)
    monkeypatch.setenv("OMNIVERSE_LEDGER_DB", str(db_file))
    monkeypatch.setenv("PQC_VERIFIER_READY", "0")
    monkeypatch.setenv("LYO_AUTO_SETTLEMENT", "false")

    import blueprints.invites_gate_bp as ig
    import blueprints.human_gate_invites_bp as hg

    importlib.reload(ig)
    importlib.reload(hg)

    from app import app

    app.config["TESTING"] = True
    return app.test_client(), secret, db_file


def test_pending_returns_200_when_table_missing(client):
    test_client, secret, db_file = client
    sqlite3.connect(db_file).close()  # ملف قاعدة بيانات موجود بدون جدول invites_pqc_gate

    res = test_client.get(
        "/api/v1/human-gate/invites/pending",
        headers={"X-Omniverse-HMAC": _sign(secret, b"")},
    )
    assert res.status_code == 200
    assert res.get_json() == {"ok": True, "items": []}


def test_ingest_rejects_invalid_hmac_with_401(client):
    test_client, _, _ = client
    body = json.dumps(
        {
            "inviter_pi_uid": "pi_a",
            "invitee_pi_uid": "pi_b",
            "nonce": "nonce-401",
            "pqc_sig_b64": "c2ln",
            "pqc_pubkey_b64": "cHVi",
        },
        separators=(",", ":"),
    ).encode("utf-8")

    res = test_client.post(
        "/api/v1/invites/ingest",
        data=body,
        headers={"Content-Type": "application/json", "X-Omniverse-HMAC": "bad"},
    )
    assert res.status_code == 401
    assert res.get_json()["error"] == "HMAC_INVALID"


def test_ingest_blocks_when_pqc_not_ready_with_403(client):
    test_client, secret, _ = client
    body = json.dumps(
        {
            "inviter_pi_uid": "pi_a",
            "invitee_pi_uid": "pi_b",
            "nonce": "nonce-403",
            "pqc_sig_b64": "c2ln",
            "pqc_pubkey_b64": "cHVi",
        },
        separators=(",", ":"),
    ).encode("utf-8")

    res = test_client.post(
        "/api/v1/invites/ingest",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Omniverse-HMAC": _sign(secret, body),
        },
    )
    assert res.status_code == 403
    assert res.get_json()["error"] == "PQC_VERIFICATION_FAILED"
    assert os.environ["LYO_AUTO_SETTLEMENT"].lower() == "false"


def _seed_invite(db_file, nonce: str, status: str, mainnet_verified: int) -> int:
    with closing(sqlite3.connect(db_file)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS invites_pqc_gate (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    inviter_pi_uid TEXT NOT NULL,
                    invitee_pi_uid TEXT NOT NULL,
                    mainnet_verified INTEGER NOT NULL DEFAULT 0,
                    pqc_alg TEXT NOT NULL DEFAULT 'ML-DSA-65',
                    nonce TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'PENDING_HUMAN_GATE',
                    risk_score REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    approved_by TEXT,
                    approved_at TEXT
                )
                """
            )
            cur = conn.execute(
                """
                INSERT INTO invites_pqc_gate (
                    inviter_pi_uid, invitee_pi_uid, mainnet_verified,
                    pqc_alg, nonce, status, risk_score, created_at
                ) VALUES (?, ?, ?, 'ML-DSA-65', ?, ?, 0.1, '2026-12-24T15:00:00+00:00')
                """,
                ("pi_inv_1", "pi_inv_2", mainnet_verified, nonce, status),
            )
            conn.commit()
            return int(cur.lastrowid)
def test_decide_rejects_unverified_mainnet_with_412(client):
    test_client, secret, db_file = client
    invite_id = _seed_invite(db_file, "nonce-412", "PENDING_HUMAN_GATE", 0)
    body = json.dumps({"decision": "APPROVED"}, separators=(",", ":")).encode("utf-8")

    res = test_client.post(
        f"/api/v1/human-gate/invites/{invite_id}/decide",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Omniverse-HMAC": _sign(secret, body),
            "X-Operator-Id": "founder_tripoli",
        },
    )
    assert res.status_code == 412
    assert res.get_json()["error"] == "MAINNET_NOT_VERIFIED"
    assert os.environ["LYO_AUTO_SETTLEMENT"].lower() == "false"


def test_decide_rejects_already_finalized_with_409(client):
    test_client, secret, db_file = client
    invite_id = _seed_invite(db_file, "nonce-409", "REJECTED", 1)
    body = json.dumps({"decision": "APPROVED"}, separators=(",", ":")).encode("utf-8")

    res = test_client.post(
        f"/api/v1/human-gate/invites/{invite_id}/decide",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Omniverse-HMAC": _sign(secret, body),
            "X-Operator-Id": "founder_tripoli",
        },
    )
    assert res.status_code == 409
    assert res.get_json()["error"] == "ALREADY_FINALIZED"


def test_legacy_human_gate_pending_with_hmac_and_settlement_guard(client):
    test_client, secret, _ = client
    res = test_client.get(
        "/api/v1/human-gate/pending",
        headers={"X-Omniverse-HMAC": _sign(secret, b"")},
    )
    assert res.status_code == 401
    payload = res.get_json() or {}
    assert payload.get("lyo_auto_settlement") is not True
    assert os.environ["LYO_AUTO_SETTLEMENT"].lower() == "false"
    assert os.environ["PQC_VERIFIER_READY"] == "0"


def test_zero_trust_session_pending_handles_corrupt_payload(client, monkeypatch):
    test_client, _, db_file = client
    with closing(sqlite3.connect(db_file)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS human_gate_approvals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    approval_id TEXT,
                    agent_name TEXT,
                    action_type TEXT,
                    payload TEXT,
                    timestamp TEXT,
                    status TEXT
                )
                """
            )
            conn.execute(
                """
                INSERT INTO human_gate_approvals
                    (approval_id, agent_name, action_type, payload, timestamp, status)
                VALUES (?, ?, ?, ?, ?, 'PENDING')
                """,
                ("apr-1", "tripoli-agent", "INVITE_REVIEW", "{corrupt-json", "2026-12-24T17:00:00+00:00"),
            )
            conn.commit()
    import app as app_mod
    monkeypatch.setattr(app_mod, "DB_PATH", str(db_file), raising=False)

    res = test_client.get("/api/v1/human-gate/pending")
    assert res.status_code in (200, 401, 403)
    body = res.get_json() or {}
    assert body.get("lyo_auto_settlement") is not True
    if res.status_code == 200:
        assert body.get("total_pending") == 1
        assert body["pending_approvals"][0]["payload"]["_raw"] == "{corrupt-json"
    assert os.environ["LYO_AUTO_SETTLEMENT"].lower() == "false"
    assert os.environ["PQC_VERIFIER_READY"] == "0"
