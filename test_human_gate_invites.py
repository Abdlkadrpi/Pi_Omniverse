import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
from pathlib import Path

HMAC_KEY = "test_human_gate_secret_key_for_verification_only"
os.environ["OMNIVERSE_INVITE_HMAC_KEY"] = HMAC_KEY

with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
    tmp_db = Path(tmp.name)

os.environ["OMNIVERSE_LEDGER_DB"] = str(tmp_db)

with sqlite3.connect(tmp_db) as conn:
    conn.execute(
        """
        CREATE TABLE invites_pqc_gate (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inviter_pi_uid TEXT NOT NULL,
            invitee_pi_uid TEXT NOT NULL,
            mainnet_verified INTEGER NOT NULL DEFAULT 0,
            pqc_alg TEXT NOT NULL DEFAULT 'ML-DSA',
            pqc_sig_b64 TEXT NOT NULL,
            hmac_digest TEXT NOT NULL,
            nonce TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'PENDING_HUMAN_GATE',
            risk_score INTEGER NOT NULL DEFAULT 100,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            approved_by TEXT,
            approved_at TEXT
        )
        """
    )
    conn.execute(
        """
        INSERT INTO invites_pqc_gate
            (inviter_pi_uid, invitee_pi_uid, mainnet_verified, pqc_sig_b64, hmac_digest, nonce, status, risk_score)
        VALUES
            ('pi_inv_1', 'pi_u_unverified', 0, 'sig1', 'h1', 'nonce_hg_1', 'PENDING_HUMAN_GATE', 90),
            ('pi_inv_2', 'pi_u_verified',   1, 'sig2', 'h2', 'nonce_hg_2', 'PENDING_HUMAN_GATE', 20)
        """
    )
    conn.commit()

from app import app  # noqa: E402

client = app.test_client()


def sign(raw: bytes) -> str:
    return hmac.new(HMAC_KEY.encode("utf-8"), raw, hashlib.sha256).hexdigest()


# 1) 401 بدون توقيع
r_401 = client.get("/api/v1/human-gate/invites/pending")
assert r_401.status_code == 401, f"Expected 401, got {r_401.status_code}"
print("[PASS] 401 GET /pending without HMAC")

# 2) 200 قائمة الطلبات المعلقة
r_list = client.get(
    "/api/v1/human-gate/invites/pending",
    headers={"X-Omniverse-HMAC": sign(b"")},
)
assert r_list.status_code == 200, f"Expected 200, got {r_list.status_code}: {r_list.data}"
items = r_list.get_json()["items"]
assert len(items) == 2
print("[PASS] 200 GET /pending returned 2 items")

# 3) 412 منع اعتماد حساب غير موثق على Mainnet
body_app = json.dumps({"decision": "APPROVED", "approver_id": "founder_tripoli"}).encode("utf-8")
r_412 = client.post(
    "/api/v1/human-gate/invites/1/decide",
    data=body_app,
    content_type="application/json",
    headers={
        "X-Omniverse-HMAC": sign(body_app),
        "X-Operator-Id": "founder_tripoli",
    },
)
assert r_412.status_code == 412, f"Expected 412, got {r_412.status_code}: {r_412.data}"
print("[PASS] 412 MAINNET_NOT_VERIFIED blocked")

# 4) 200 اعتماد حساب موثق مع الحفاظ على lyo_auto_settlement=False
r_200 = client.post(
    "/api/v1/human-gate/invites/2/decide",
    data=body_app,
    content_type="application/json",
    headers={
        "X-Omniverse-HMAC": sign(body_app),
        "X-Operator-Id": "founder_tripoli",
    },
)
assert r_200.status_code == 200, f"Expected 200, got {r_200.status_code}: {r_200.data}"
res_200 = r_200.get_json()
assert res_200["status"] == "APPROVED" and res_200["lyo_auto_settlement"] is False
print("[PASS] 200 APPROVED (lyo_auto_settlement=False)")

# 5) 409 منع إعادة حسم طلب تم اعتماده
r_409 = client.post(
    "/api/v1/human-gate/invites/2/decide",
    data=body_app,
    content_type="application/json",
    headers={
        "X-Omniverse-HMAC": sign(body_app),
        "X-Operator-Id": "founder_tripoli",
    },
)
assert r_409.status_code == 409, f"Expected 409, got {r_409.status_code}: {r_409.data}"
print("[PASS] 409 ALREADY_FINALIZED blocked")

try:
    tmp_db.unlink(missing_ok=True)
except PermissionError:
    pass

print("[ALL PASSED] Human-Gate Invites matrix verified.")
