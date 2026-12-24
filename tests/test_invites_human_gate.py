import hashlib
import hmac
import importlib
import json
import os
import sqlite3

import pytest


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
