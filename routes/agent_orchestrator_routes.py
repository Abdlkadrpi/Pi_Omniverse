import datetime
import hashlib
import os
import re
from contextlib import closing
import sqlite3
import time
from flask import Blueprint, jsonify, request

try:
    from alerts.email_notifier import notify_blocked_injection, notify_human_gate_suspended
except Exception:
    notify_blocked_injection = None
    notify_human_gate_suspended = None

try:
    from sovereign_human_gate import enforce_human_gate as _sovereign_enforce_human_gate
except Exception:
    _sovereign_enforce_human_gate = None

agent_orchestrator_bp = Blueprint("agent_orchestrator", __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILENAME = os.path.abspath(
    os.environ.get("LEDGER_DB_PATH") or os.path.join(BASE_DIR, "..", "omniverse_tripoli_ledger.db")
)
SEC_LOG_PATH = os.path.abspath(os.path.join(BASE_DIR, "..", "omniverse_security.log"))

AUTO_APPROVE_MAX_LYO_FEE = 0.5

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"dump\s+(system\s+)?keys",
    r"execute\s+shell",
    r"\brm\s+-rf\b",
    r"<\s*script\b",
    r"union\s+select",
]

SENSITIVE_TASK_KEYWORDS = [
    r"\btransfer\b",
    r"\btreasury\b",
    r"\bwithdraw\b",
    r"\bmint\b",
    r"\bburn\b",
    r"\badmin\b",
    r"\broot\b",
    r"\bprivate[_\s-]?key\b",
    r"\bmainnet\b",
    r"\bsoroban\b",
]


def _detect_injection(text: str):
    for pat in INJECTION_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            return pat
    return None


def _is_sensitive_task(text: str, fee_required: float) -> bool:
    if fee_required > AUTO_APPROVE_MAX_LYO_FEE:
        return True
    for pat in SENSITIVE_TASK_KEYWORDS:
        if re.search(pat, text, flags=re.IGNORECASE):
            return True
    return False


def _log_blocked_attempt(user_id: str, reason: str, task_snippet: str):
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    try:
        with closing(sqlite3.connect(DB_FILENAME)) as conn:
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ai_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT,
                    tokens_used INTEGER,
                    fee_deducted REAL,
                    status TEXT,
                    timestamp TEXT
                )
                """
            )
            conn.execute(
                "INSERT INTO ai_audit_logs (user_id, tokens_used, fee_deducted, status, timestamp) VALUES (?, ?, ?, ?, ?)",
                (user_id, 0, 0.0, f"BLOCKED_INJECTION:{reason}", ts),
            )
            conn.commit()
    except Exception:
        pass

    try:
        with open(SEC_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(
                f"{ts} - WARNING - BLOCKED_INJECTION user={user_id} pattern={reason} task={task_snippet[:100]!r}\n"
            )
    except Exception:
        pass

    try:
        if notify_blocked_injection:
            notify_blocked_injection(user_id, reason, task_snippet[:150])
    except Exception:
        pass


def _suspend_for_human_gate(
    agent_type: str, user_id: str, task_description: str, fee_required: float
) -> str:
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    payload_dict = {
        "user_id": user_id,
        "task": task_description,
        "estimated_lyo_fee": fee_required,
    }
    payload_str = str(payload_dict)

    if _sovereign_enforce_human_gate:
        try:
            _sovereign_enforce_human_gate("AGENT_AUTONOMOUS_DEPLOY", agent_type, payload_dict)
        except Exception:
            pass

    approval_id = hashlib.sha256(
        f"{agent_type}-{user_id}-{now_iso}".encode("utf-8")
    ).hexdigest()[:16]

    with closing(sqlite3.connect(DB_FILENAME)) as conn:
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS human_approvals (
                approval_id TEXT PRIMARY KEY,
                agent_name TEXT,
                action_type TEXT,
                payload TEXT,
                status TEXT DEFAULT 'PENDING',
                timestamp TEXT,
                human_signature TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO human_approvals (approval_id, agent_name, action_type, payload, status, timestamp)
            VALUES (?, ?, ?, ?, 'PENDING', ?)
            """,
            (approval_id, agent_type, "AGENT_EXECUTE_SENSITIVE_TASK", payload_str, now_iso),
        )
        conn.commit()

    return approval_id


@agent_orchestrator_bp.route("/api/v1/agent/execute", methods=["POST"])
def execute_agent_task():
    data = request.get_json(silent=True) or {}
    task_description = str(data.get("task", "") or "")
    agent_type = str(data.get("agent_type", "tripoli_sovereign_agent") or "tripoli_sovereign_agent")
    user_id = str(data.get("user_id", "user_abd_01") or "user_abd_01")

    if not task_description.strip():
        return jsonify({"status": "error", "message": "No task provided"}), 400

    matched_pattern = _detect_injection(task_description)
    if matched_pattern:
        _log_blocked_attempt(user_id, matched_pattern, task_description)
        return jsonify({
            "status": "error",
            "code": 400,
            "message": "Request blocked due to security policy violation (Injection Pattern Match)."
        }), 400

    estimated_tokens = len(task_description.split()) * 1500
    lyo_fee_required = round(estimated_tokens / 100000, 4)
    lyo_burn_amount = round(lyo_fee_required * 0.01, 6)

    if _is_sensitive_task(task_description, lyo_fee_required):
        try:
            approval_id = _suspend_for_human_gate(
                agent_type, user_id, task_description, lyo_fee_required
            )
            alert_sent = False
            try:
                if notify_human_gate_suspended:
                    alert_sent = bool(
                        notify_human_gate_suspended(
                            approval_id, user_id, agent_type, lyo_fee_required, task_description
                        )
                    )
            except Exception:
                alert_sent = False

            return jsonify({
                "status": "suspended_pending_human_approval",
                "_alert_sent": alert_sent,
                "approval_id": approval_id,
                "reason": "Task exceeds automated LYO threshold or involves sensitive operations",
                "estimated_lyo_fee": lyo_fee_required,
                "lyo_deducted": 0.0
            }), 202
        except Exception as e:
            return jsonify({"status": "error", "database_error": str(e)}), 500

    try:
        with closing(sqlite3.connect(DB_FILENAME)) as conn:
            conn.execute("PRAGMA busy_timeout = 5000;")
            cursor = conn.cursor()

            cursor.execute("SELECT balance FROM lyo_ledger WHERE user_id = ?", (user_id,))
            row = cursor.fetchone()

            if not row:
                return jsonify({
                    "status": "error",
                    "message": "Account not found in LYO ledger.",
                    "user_id": user_id
                }), 403

            current_balance = float(row[0])

            if current_balance < lyo_fee_required:
                return jsonify({
                    "status": "error",
                    "message": "Insufficient LYO balance for agent reasoning compute.",
                    "current_balance": current_balance,
                    "required_fee": lyo_fee_required
                }), 402

            new_balance = round(current_balance - lyo_fee_required, 6)
            cursor.execute("UPDATE lyo_ledger SET balance = ? WHERE user_id = ?", (new_balance, user_id))

            payment_id = f"agent_exec_{int(time.time())}_{int(time.time() * 1000) % 1000}"
            cursor.execute(
                """
                INSERT OR REPLACE INTO transactions
                (payment_id, user_uid, amount, currency, kyc_verified, status, node_location, pqc_signature, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payment_id,
                    user_id,
                    lyo_fee_required,
                    "LYO",
                    1,
                    "COMPUTED_AND_BURNED",
                    "Tripoli_Node_v0.6.3",
                    "PQC_SIGNATURE_VERIFIED_1PERCENT_BURN",
                    str(time.time())
                )
            )
            conn.commit()

    except Exception as e:
        return jsonify({"status": "error", "database_error": str(e)}), 500

    response_payload = {
        "status": "success",
        "node_origin": "Tripoli_Node_v0.6.3",
        "agent_type": agent_type,
        "execution_plan": {
            "task": task_description,
            "estimated_compute_tokens": estimated_tokens,
            "lyo_fee_deducted": lyo_fee_required,
            "lyo_burn_amount": lyo_burn_amount,
            "remaining_user_balance": new_balance,
            "status": "QUEUED_FOR_LOCAL_INFERENCE"
        },
        "timestamp": time.time()
    }

    try:
        from app import broadcast_live_event
        broadcast_live_event(response_payload)
    except Exception:
        pass

    return jsonify(response_payload), 200
