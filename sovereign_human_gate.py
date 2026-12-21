import os
import hmac
import hashlib
import time
import json
from contextlib import closing
import sqlite3
import secrets
from functools import wraps
from flask import request, jsonify, g

# 1. إعدادات السيادة و Zero-Trust من متغيرات البيئة (بدون أي مفاتيح مكشوفة في الكود)
OMNIVERSE_AUTH_SECRET = os.environ.get("OMNIVERSE_AUTH_SECRET", "").encode("utf-8")
ADMIN_PI_UIDS = set(filter(None, os.environ.get("ADMIN_PI_UIDS", "").split(",")))
LEDGER_DB_PATH = os.environ.get("LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")

# السقف الزمني لصلاحية التوقيع لمنع هجمات إعادة الإرسال (Replay Attacks)
MAX_SIGNATURE_AGE_SECONDS = 60

# العمليات السيادية التي تتطلب موافقة بشرية صريحة من المدير العام (Human-Gate)
HIGH_RISK_ACTIONS = {
    "MAINNET_PAYMENT_APPROVAL",
    "LYO_TREASURY_MINT_OR_TRANSFER",
    "AGENT_AUTONOMOUS_DEPLOY",
    "SOROBAN_BRIDGE_EXECUTION",
    "SYSTEM_CONFIG_OVERRIDE"
}

def init_sovereign_security_db():
    """تهيئة جداول التدقيق الأمني وبوابة الموافقة البشرية في قاعدة البيانات المحلية."""
    with closing(sqlite3.connect(LEDGER_DB_PATH)) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS human_gate_queue (
                request_id TEXT PRIMARY KEY,
                action_type TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING_GM_APPROVAL',
                created_at INTEGER NOT NULL,
                decided_at INTEGER,
                decided_by TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS zero_trust_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_time INTEGER NOT NULL,
                actor_uid TEXT,
                ip_address TEXT,
                endpoint TEXT,
                crypto_suite TEXT,
                decision TEXT NOT NULL,
                reason TEXT
            )
        """)
        conn.commit()

def _log_security_event(actor_uid, endpoint, decision, reason, crypto_suite="HMAC-SHA3-512/PQ-HYBRID-READY"):
    with closing(sqlite3.connect(LEDGER_DB_PATH)) as conn:
        conn.execute(
            """INSERT INTO zero_trust_audit_log 
               (event_time, actor_uid, ip_address, endpoint, crypto_suite, decision, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (int(time.time()), actor_uid, request.remote_addr, endpoint, crypto_suite, decision, reason)
        )
        conn.commit()

def compute_pq_resilient_digest(data_bytes: bytes) -> str:
    """
    توليد بصمة تجزئة مقاومة للحوسبة الكمية (SHA3-512 يوفر أماناً بمستوى 256-بت ضد خوارزمية Grover).
    جاهز للدمج الهجين مع توقيعات ML-DSA (Dilithium) عند تفعيلها على مستوى الشبكة.
    """
    return hashlib.sha3_512(data_bytes).hexdigest()

def verify_zero_trust_request(f):
    """
    حارس Zero-Trust:
    - يتحقق من وجود هوية Pi موثقة.
    - يتحقق من توقيع HMAC-SHA3-512 والختم الزمني.
    - يرفض أي طلب غير موثق فوراً ويسجله.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        if not OMNIVERSE_AUTH_SECRET:
            return jsonify({"error": "SECURITY_MISCONFIGURED: Missing sovereign secret"}), 503

        pi_uid = request.headers.get("X-Pi-UID", "").strip()
        timestamp_str = request.headers.get("X-Omniverse-Timestamp", "").strip()
        provided_sig = request.headers.get("X-Omniverse-Signature", "").strip()
        kyc_verified = request.headers.get("X-Pi-KYC-Verified", "false").lower() == "true"

        if not pi_uid or not timestamp_str or not provided_sig:
            _log_security_event(pi_uid or "ANONYMOUS", request.path, "DENIED", "Missing Zero-Trust headers")
            return jsonify({"error": "Zero-Trust Violation: Missing authentication headers"}), 401

        # التوافق مع سياسة Pi Network: حظر أي تفاعل مالي أو حوكمي لحساب غير موثق KYC
        if not kyc_verified and pi_uid not in ADMIN_PI_UIDS:
            _log_security_event(pi_uid, request.path, "DENIED", "Pi KYC verification required")
            return jsonify({"error": "Compliance Block: Pi Network KYC verification required"}), 403

        try:
            req_ts = int(timestamp_str)
        except ValueError:
            _log_security_event(pi_uid, request.path, "DENIED", "Invalid timestamp format")
            return jsonify({"error": "Invalid timestamp"}), 400

        if abs(int(time.time()) - req_ts) > MAX_SIGNATURE_AGE_SECONDS:
            _log_security_event(pi_uid, request.path, "DENIED", "Expired signature timestamp")
            return jsonify({"error": "Request expired"}), 401

        raw_body = request.get_data() or b""
        canonical_message = f"{pi_uid}:{req_ts}:{request.method}:{request.path}:".encode("utf-8") + raw_body
        expected_sig = hmac.new(OMNIVERSE_AUTH_SECRET, canonical_message, hashlib.sha3_512).hexdigest()

        if not hmac.compare_digest(expected_sig, provided_sig):
            _log_security_event(pi_uid, request.path, "DENIED", "Signature mismatch")
            return jsonify({"error": "Zero-Trust Violation: Invalid cryptographic signature"}), 403

        g.pi_uid = pi_uid
        g.is_general_manager = pi_uid in ADMIN_PI_UIDS
        _log_security_event(pi_uid, request.path, "ALLOWED", "Verified Zero-Trust session")
        return f(*args, **kwargs)
    return decorated

def enforce_human_gate(action_type: str, agent_id: str, payload: dict):
    """
    بوابة السيطرة البشرية (Human-in-the-Loop):
    توقف أي إجراء عالي الحساسية وتضعه في طابور انتظار المدير العام، ولا يُنفذ إلا بتوقيعك الشخصي.
    """
    if action_type not in HIGH_RISK_ACTIONS:
        return {"status": "AUTO_APPROVED_LOW_RISK", "executed": True}

    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    payload_hash = compute_pq_resilient_digest(serialized)
    request_id = f"HG-{secrets.token_hex(8).upper()}"

    with closing(sqlite3.connect(LEDGER_DB_PATH)) as conn:
        conn.execute(
            """INSERT INTO human_gate_queue 
               (request_id, action_type, agent_id, payload_hash, payload_json, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'PENDING_GM_APPROVAL', ?)""",
            (request_id, action_type, agent_id, payload_hash, serialized.decode("utf-8"), int(time.time()))
        )
        conn.commit()

    return {
        "status": "HOLD_FOR_HUMAN_GATE",
        "executed": False,
        "request_id": request_id,
        "action_type": action_type,
        "payload_sha3_512": payload_hash,
        "message": "تم إيقاف التنفيذ التلقائي. العملية بانتظار الاعتماد المباشر من المدير العام."
    }

def gm_decide_human_gate(request_id: str, approve: bool):
    """وظيفة حصرية للمدير العام لاعتماد أو رفض العمليات المعلقة."""
    if not getattr(g, "is_general_manager", False):
        _log_security_event(getattr(g, "pi_uid", "UNKNOWN"), "GM_GATE_DECISION", "DENIED", "Non-GM attempted approval")
        return {"error": "Sovereign Violation: Only General Manager can authorize Human-Gate"}, 403

    new_status = "APPROVED_BY_GM" if approve else "REJECTED_BY_GM"
    with closing(sqlite3.connect(LEDGER_DB_PATH)) as conn:
        cur = conn.execute(
            """UPDATE human_gate_queue 
               SET status = ?, decided_at = ?, decided_by = ?
               WHERE request_id = ? AND status = 'PENDING_GM_APPROVAL'""",
            (new_status, int(time.time()), g.pi_uid, request_id)
        )
        conn.commit()
        if cur.rowcount == 0:
            return {"error": "Request not found or already decided"}, 404

    _log_security_event(g.pi_uid, "GM_GATE_DECISION", new_status, f"Request {request_id}")
    return {"request_id": request_id, "status": new_status}, 200
