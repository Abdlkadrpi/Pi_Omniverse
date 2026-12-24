import hashlib
import hmac
import json
import os
import sqlite3
import tempfile
from pathlib import Path

os.environ["OMNIVERSE_INVITE_HMAC_KEY"] = "test_hmac_secret_key_for_verification_only"
os.environ["PQC_VERIFIER_READY"] = "0"

with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
    tmp_db = Path(tmp.name)

os.environ["OMNIVERSE_LEDGER_DB"] = str(tmp_db)

from app import app  # noqa: E402

client = app.test_client()


def sign_hmac(raw_bytes: bytes) -> str:
    secret = os.environ["OMNIVERSE_INVITE_HMAC_KEY"].encode("utf-8")
    return hmac.new(secret, raw_bytes, hashlib.sha256).hexdigest()


# 1) 401 - بدون توقيع HMAC
r_401 = client.post("/api/v1/invites/ingest", data="{}", content_type="application/json")
assert r_401.status_code == 401, f"Expected 401, got {r_401.status_code}"
print("[PASS] 401 HMAC_INVALID")

# 2) 400 - توقيع صحيح لكن الحقول ناقصة
body_missing = json.dumps({"inviter_pi_uid": "pi_u1"}).encode("utf-8")
r_400 = client.post(
    "/api/v1/invites/ingest",
    data=body_missing,
    content_type="application/json",
    headers={"X-Omniverse-HMAC": sign_hmac(body_missing)},
)
assert r_400.status_code == 400, f"Expected 400, got {r_400.status_code}"
print("[PASS] 400 MISSING_REQUIRED_FIELDS")

# 3) 403 - فشل التحقق PQC (PQC_VERIFIER_READY=0)
payload_valid = {
    "inviter_pi_uid": "pi_inviter_001",
    "invitee_pi_uid": "pi_invitee_002",
    "nonce": "nonce_unique_001",
    "pqc_sig_b64": "c2lnX2Jhc2U2NA==",
    "pqc_pubkey_b64": "cHVia2V5X2Jhc2U2NA==",
    "mainnet_verified": 1,
}
body_valid = json.dumps(payload_valid).encode("utf-8")
r_403 = client.post(
    "/api/v1/invites/ingest",
    data=body_valid,
    content_type="application/json",
    headers={"X-Omniverse-HMAC": sign_hmac(body_valid)},
)
assert r_403.status_code == 403, f"Expected 403, got {r_403.status_code}"
print("[PASS] 403 PQC_VERIFICATION_FAILED")

# 4) 202 و 409 - تفعيل PQC للتحقق من التخزين، ثم اختبار تكرار nonce
os.environ["PQC_VERIFIER_READY"] = "1"
r_202 = client.post(
    "/api/v1/invites/ingest",
    data=body_valid,
    content_type="application/json",
    headers={"X-Omniverse-HMAC": sign_hmac(body_valid)},
)
assert r_202.status_code == 202, f"Expected 202, got {r_202.status_code}: {r_202.data}"
data_202 = r_202.get_json()
assert data_202.get("status") == "PENDING_HUMAN_GATE"
assert data_202.get("lyo_auto_settlement") is False
print("[PASS] 202 PENDING_HUMAN_GATE (lyo_auto_settlement=False)")

r_409 = client.post(
    "/api/v1/invites/ingest",
    data=body_valid,
    content_type="application/json",
    headers={"X-Omniverse-HMAC": sign_hmac(body_valid)},
)
assert r_409.status_code == 409, f"Expected 409, got {r_409.status_code}"
print("[PASS] 409 DUPLICATE_NONCE")

with sqlite3.connect(tmp_db) as conn:
    rows = conn.execute(
        "SELECT inviter_pi_uid, invitee_pi_uid, status FROM invites_pqc_gate"
    ).fetchall()
assert len(rows) == 1 and rows[0][2] == "PENDING_HUMAN_GATE"
print("[PASS] SQLite ledger integrity verified")

try:
    tmp_db.unlink(missing_ok=True)
except PermissionError:
    pass

print("[ALL PASSED] PQC Invite Gate security matrix verified.")
