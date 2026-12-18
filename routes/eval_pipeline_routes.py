import os
import hmac
import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone
from functools import wraps
from flask import Blueprint, request, jsonify

eval_bp = Blueprint("eval_pipeline", __name__, url_prefix="/api/v1/eval")

DB_PATH = os.getenv("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")
NODE_HMAC_SECRET = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").encode("utf-8")
CONFIDENCE_THRESHOLD = 0.92


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")  # لدعم التوسع العالي والقراءة المتزامنة
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_eval_schema():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS agent_evaluations (
                eval_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                pi_uid TEXT NOT NULL,
                task_category TEXT NOT NULL,
                sanitized_prompt TEXT NOT NULL,
                agent_output TEXT NOT NULL,
                confidence_score REAL NOT NULL,
                lyo_fee_reserved REAL DEFAULT 0.0,
                status TEXT NOT NULL, -- AUTO_APPROVED | PENDING_HUMAN_REVIEW | FOUNDER_APPROVED | REJECTED
                reviewer_uid TEXT,
                quality_rating INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_status ON agent_evaluations(status);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_eval_agent ON agent_evaluations(agent_id);")


def verify_node_hmac(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not NODE_HMAC_SECRET:
            return jsonify({"error": "Node HMAC secret not configured"}), 500
        signature = request.headers.get("X-Omniverse-Signature", "")
        timestamp = request.headers.get("X-Omniverse-Timestamp", "")
        if not signature or not timestamp:
            return jsonify({"error": "Missing cryptographic headers"}), 401

        payload = f"{timestamp}.".encode("utf-8") + request.get_data()
        expected = hmac.new(NODE_HMAC_SECRET, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return jsonify({"error": "Invalid HMAC signature"}), 403
        return f(*args, **kwargs)
    return decorated


def mask_sensitive_data(text: str) -> str:
    """تنقية البيانات قبل عرضها في طابور المراجعة البشرية التزاماً بقوانين الخصوصية."""
    forbidden_markers = ["Bearer ", "sk-", "API_KEY", "SECRET", "PRIVATE_KEY"]
    cleaned = text
    for marker in forbidden_markers:
        if marker in cleaned:
            cleaned = cleaned.replace(marker, "[REDACTED]")
    return cleaned


@eval_bp.route("/submit", methods=["POST"])
@verify_node_hmac
def submit_agent_output():
    data = request.get_json(silent=True) or {}
    agent_id = str(data.get("agent_id", "")).strip()
    pi_uid = str(data.get("pi_uid", "")).strip()
    task_category = str(data.get("task_category", "general")).strip()
    prompt = str(data.get("prompt", "")).strip()
    output = str(data.get("output", "")).strip()
    confidence = float(data.get("confidence_score", 0.0))
    lyo_fee = float(data.get("lyo_fee", 0.0))
    is_sovereign_action = bool(data.get("is_sovereign_action", False))

    if not agent_id or not pi_uid or not output:
        return jsonify({"error": "Missing required fields"}), 400

    # قرار التوجيه: التوسع السريع للحالات الآمنة، والحجز للمراجعة عند انخفاض الثقة أو العمليات السيادية
    if is_sovereign_action or confidence < CONFIDENCE_THRESHOLD or lyo_fee >= 50.0:
        status = "PENDING_HUMAN_REVIEW"
    else:
        status = "AUTO_APPROVED"

    eval_id = f"EVAL-{uuid.uuid4().hex[:12].upper()}"
    now = datetime.now(timezone.utc).isoformat()

    with get_db() as conn:
        conn.execute("""
            INSERT INTO agent_evaluations (
                eval_id, agent_id, pi_uid, task_category, sanitized_prompt,
                agent_output, confidence_score, lyo_fee_reserved, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            eval_id, agent_id, pi_uid, task_category,
            mask_sensitive_data(prompt), mask_sensitive_data(output),
            confidence, lyo_fee, status, now, now
        ))

    return jsonify({
        "eval_id": eval_id,
        "status": status,
        "requires_founder_gate": is_sovereign_action,
        "timestamp": now
    }), 201


@eval_bp.route("/founder/decide", methods=["POST"])
@verify_node_hmac
def founder_sovereign_decision():
    """بوابة الاعتماد النهائية للمؤسس في عقدة طرابلس."""
    data = request.get_json(silent=True) or {}
    eval_id = str(data.get("eval_id", "")).strip()
    decision = str(data.get("decision", "")).strip().upper()  # FOUNDER_APPROVED | REJECTED
    rating = int(data.get("quality_rating", 5))

    if decision not in ("FOUNDER_APPROVED", "REJECTED"):
        return jsonify({"error": "Invalid decision"}), 400

    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        cur = conn.execute("""
            UPDATE agent_evaluations
            SET status = ?, reviewer_uid = 'FOUNDER_TRIPOLI_NODE', quality_rating = ?, updated_at = ?
            WHERE eval_id = ?
        """, (decision, rating, now, eval_id))
        if cur.rowcount == 0:
            return jsonify({"error": "Evaluation record not found"}), 404

    return jsonify({"eval_id": eval_id, "final_status": decision, "updated_at": now}), 200
import os
import hmac
import hashlib
from flask import Blueprint, request, jsonify

eval_gate_bp = Blueprint("eval_gate", __name__)

def _is_env_ready():
    return bool(os.getenv("OMNIVERSE_HMAC_SECRET")) and os.getenv("PI_ENV") in ("sandbox", "testnet", "mainnet")

def _verify_hmac(raw_body: bytes, signature: str) -> bool:
    secret = os.getenv("OMNIVERSE_HMAC_SECRET", "").encode("utf-8")
    if not secret or not signature:
        return False
    expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)

@eval_gate_bp.route("/api/v1/eval/submit", methods=["POST"])
def submit_eval_task():
    if not _is_env_ready():
        return jsonify({"status": "blocked", "reason": "ENV_NOT_CONFIGURED_FAIL_CLOSED"}), 503

    sig = request.headers.get("X-Omniverse-Signature", "")
    if not _verify_hmac(request.get_data(), sig):
        return jsonify({"status": "blocked", "reason": "INVALID_SIGNATURE"}), 401

    payload = request.get_json(silent=True) or {}
    pi_env = os.getenv("PI_ENV")
    kyc_verified = bool(payload.get("kyc_verified", False))
    human_approved = bool(payload.get("sovereign_human_approved", False))
    inside_official_channel = bool(payload.get("inside_pi_datalab", True))

    if not inside_official_channel:
        return jsonify({"status": "blocked", "reason": "POLICY_VIOLATION_EXTERNAL_TASK_NOT_ALLOWED"}), 403

    if pi_env == "mainnet" and not kyc_verified:
        return jsonify({
            "status": "restricted",
            "reason": "KYC_REQUIRED_FOR_MAINNET_VALUE_FLOW",
            "allowed_mode": "sandbox_or_developer_preview"
        }), 403

    if not human_approved:
        return jsonify({"status": "pending_human_gate", "reason": "SOVEREIGN_HUMAN_APPROVAL_REQUIRED"}), 202

    return jsonify({"status": "accepted", "mode": pi_env, "utility_token": "LYO", "human_gate": "verified"}), 200
