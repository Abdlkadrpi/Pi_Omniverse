import os
import threading
import time
import hmac
import hashlib
from contextlib import closing
import sqlite3
import uuid
from datetime import datetime, timezone
from functools import wraps
from flask import Blueprint, request, jsonify

eval_bp = Blueprint("eval_pipeline", __name__, url_prefix="/api/v1/eval")

DB_PATH = os.getenv("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")
NODE_HMAC_SECRET = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").encode("utf-8")
ADMIN_READ_TOKEN = os.getenv("TRIPOLI_ADMIN_READ_TOKEN", "").strip()
CONFIDENCE_THRESHOLD = 0.92


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")  # لدعم التوسع العالي والقراءة المتزامنة
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_eval_schema():
    with closing(get_db()) as conn, conn:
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


MAX_TIMESTAMP_SKEW_SECONDS = int(os.getenv("OMNIVERSE_HMAC_MAX_SKEW", "300"))


NONCE_TTL_SECONDS = int(os.getenv("OMNIVERSE_HMAC_NONCE_TTL", str(MAX_TIMESTAMP_SKEW_SECONDS)))
_NONCE_LOCK = threading.Lock()
_NONCE_SCHEMA_READY = False


def _ensure_nonce_table(conn) -> None:
    global _NONCE_SCHEMA_READY
    if _NONCE_SCHEMA_READY:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS eval_used_nonces (
            nonce TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_eval_nonces_expires ON eval_used_nonces (expires_at)"
    )
    _NONCE_SCHEMA_READY = True


def _claim_nonce(nonce: str, now_ts: int) -> bool:
    clean_nonce = nonce.strip()
    if not clean_nonce or len(clean_nonce) > 128:
        return False
    expires_at = now_ts + NONCE_TTL_SECONDS
    with _NONCE_LOCK:
        with closing(get_db()) as conn:
            _ensure_nonce_table(conn)
            conn.execute("DELETE FROM eval_used_nonces WHERE expires_at <= ?", (now_ts,))
            cur = conn.execute(
                "INSERT OR IGNORE INTO eval_used_nonces (nonce, expires_at) VALUES (?, ?)",
                (clean_nonce, expires_at),
            )
            conn.commit()
            return cur.rowcount == 1


def verify_node_hmac(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not NODE_HMAC_SECRET:
            return jsonify({"error": "Node HMAC secret not configured"}), 503

        signature = request.headers.get("X-Omniverse-Signature", "").strip()
        timestamp = request.headers.get("X-Omniverse-Timestamp", "").strip()
        nonce = request.headers.get("X-Omniverse-Nonce", "").strip()
        if not signature or not timestamp or not nonce:
            return jsonify({"error": "Missing cryptographic headers"}), 401

        try:
            req_ts = int(timestamp)
        except ValueError:
            return jsonify({"error": "Invalid timestamp format"}), 401

        now_ts = int(time.time())
        if abs(now_ts - req_ts) > MAX_TIMESTAMP_SKEW_SECONDS:
            return jsonify({"error": "Expired or out-of-window timestamp"}), 401

        raw_body = request.get_data()
        payload = f"{timestamp}.{nonce}.".encode("utf-8") + raw_body if request.headers.get("X-Omniverse-Nonce-Signed", "0") == "1" else f"{timestamp}.".encode("utf-8") + raw_body
        expected = hmac.new(NODE_HMAC_SECRET, payload, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return jsonify({"error": "Invalid HMAC signature"}), 403

        if not _claim_nonce(nonce, now_ts):
            return jsonify({"error": "Replay nonce detected"}), 409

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

    with closing(get_db()) as conn, conn:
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


@eval_bp.route("/pending", methods=["GET"])
def get_pending_evaluations():
    """جلب التقييمات المعلّقة بحالة PENDING_HUMAN_REVIEW لعرضها في لوحة التحكم."""
    if not ADMIN_READ_TOKEN:
        return jsonify({"error": "Admin read token not configured"}), 503
    provided_token = request.headers.get("X-Omniverse-Admin-Token", "").strip()
    if not provided_token or not hmac.compare_digest(provided_token, ADMIN_READ_TOKEN):
        return jsonify({"error": "Unauthorized read access"}), 401

    try:
        limit = int(request.args.get("limit", 10))
    except ValueError:
        limit = 10
    limit = max(1, min(limit, 50))

    with closing(get_db()) as conn:
        cur = conn.cursor()
        pending_count = cur.execute(
            "SELECT COUNT(*) FROM agent_evaluations WHERE status = 'PENDING_HUMAN_REVIEW'"
        ).fetchone()[0]

        rows = cur.execute(
            """
            SELECT eval_id, agent_id, task_category, confidence_score, lyo_fee_reserved, created_at
            FROM agent_evaluations
            WHERE status = 'PENDING_HUMAN_REVIEW'
            ORDER BY rowid DESC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()

    return jsonify({
        "pending_count": pending_count,
        "items": [dict(row) for row in rows],
    }), 200


@eval_bp.route("/founder/decide", methods=["POST"])
@verify_node_hmac
def founder_sovereign_decision():
    """بوابة الاعتماد النهائية للمؤسس في عقدة طرابلس."""
    data = request.get_json(silent=True) or {}
    eval_id = str(data.get("eval_id", "")).strip()
    decision = str(data.get("decision", "")).strip().upper()  # FOUNDER_APPROVED | REJECTED
    rating = int(data.get("quality_rating", 5))

    if not eval_id:
        return jsonify({"error": "Missing eval_id"}), 400
    if decision not in ("FOUNDER_APPROVED", "REJECTED"):
        return jsonify({"error": "Invalid decision"}), 400
    if not (1 <= rating <= 5):
        return jsonify({"error": "quality_rating must be between 1 and 5"}), 400

    now = datetime.now(timezone.utc).isoformat()
    with closing(get_db()) as conn, conn:
        cur = conn.execute("""
            UPDATE agent_evaluations
            SET status = ?, reviewer_uid = 'FOUNDER_TRIPOLI_NODE', quality_rating = ?, updated_at = ?
            WHERE eval_id = ?
        """, (decision, rating, now, eval_id))
        if cur.rowcount == 0:
            return jsonify({"error": "Evaluation record not found"}), 404

    return jsonify({"eval_id": eval_id, "final_status": decision, "updated_at": now}), 200

@eval_bp.route("/datalab/ingest", methods=["POST"])
def ingest_datalab_sample():
    from guards.datalab_quarantine_guard import stage_for_human_gate

    raw_body = request.get_data()
    sig = request.headers.get("X-Omniverse-HMAC-SHA256", "")
    client_context = {
        "is_public_terminal": request.headers.get("X-Omniverse-Public-Terminal", "false").strip().lower() == "true",
        "ip": request.remote_addr,
    }

    result = stage_for_human_gate(raw_body, sig, client_context)
    status_code = 202 if result.get("status") == "queued_for_human_gate" else 403
    return jsonify(result), status_code
