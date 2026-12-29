import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from contextlib import closing

DB_PATH = os.getenv("HITL_DB_PATH", "omniverse_tripoli_ledger.db")
AUDIT_LOG_PATH = os.getenv("SOVEREIGN_AUDIT_PATH", "logs/sovereign_audit.jsonl")
HITL_TTL_SECONDS = int(os.getenv("HITL_TTL_SECONDS", "900"))
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "migrations" / "002_hitl_approvals.sql"


def _conn():
    db_file = Path(DB_PATH)
    if str(db_file.parent) not in ("", "."):
        db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    if SCHEMA_PATH.exists():
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


def append_audit(event: dict):
    audit_file = Path(AUDIT_LOG_PATH)
    if str(audit_file.parent) not in ("", "."):
        audit_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {**event, "ts": int(time.time())}
    with open(audit_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")


def compute_payload_hash(data: dict) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def expire_stale_tickets(conn):
    now = int(time.time())
    conn.execute(
        """
        UPDATE hitl_approvals
        SET status = 'EXPIRED'
        WHERE status = 'PENDING_OWNER_APPROVAL' AND expires_at <= ?
        """,
        (now,),
    )


def create_hitl_ticket(ticket_id: str, data: dict, ttl_seconds: int | None = None) -> dict:
    now = int(time.time())
    ttl = HITL_TTL_SECONDS if ttl_seconds is None else int(ttl_seconds)
    expires_at = now + ttl
    payload_hash = compute_payload_hash(data)
    row = {
        "ticket_id": ticket_id,
        "pi_uid": str(data.get("pi_uid", "")),
        "agent_id": str(data.get("agent_id", "unknown-agent")),
        "scope": str(data.get("scope", "")),
        "severity": str(data.get("severity", "HIGH")),
        "lyo_cost": float(data.get("lyo_cost", 0.0)),
        "payload_hash": payload_hash,
        "status": "PENDING_OWNER_APPROVAL",
        "created_at": now,
        "expires_at": expires_at,
    }
    with closing(_conn()) as conn:
        with conn:
            expire_stale_tickets(conn)
            conn.execute(
                """
                INSERT INTO hitl_approvals (
                    ticket_id, pi_uid, agent_id, scope, severity, lyo_cost,
                    payload_hash, status, created_at, expires_at
                ) VALUES (
                    :ticket_id, :pi_uid, :agent_id, :scope, :severity, :lyo_cost,
                    :payload_hash, :status, :created_at, :expires_at
                )
                """,
                row,
            )
            conn.commit()
    append_audit({"event": "HITL_CREATED", "ticket_id": ticket_id, "expires_at": expires_at})
    return row


def list_pending_tickets() -> list[dict]:
    now = int(time.time())
    with closing(_conn()) as conn:
        with conn:
            expire_stale_tickets(conn)
            rows = conn.execute(
                """
                SELECT ticket_id, pi_uid, agent_id, scope, severity, lyo_cost,
                       status, created_at, expires_at
                FROM hitl_approvals
                WHERE status = 'PENDING_OWNER_APPROVAL' AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (now,),
            ).fetchall()
            conn.commit()
    return [dict(r) for r in rows]


def decide_hitl_ticket(ticket_id: str, decision: str, decided_by: str = "owner", reason: str = "") -> dict:
    decision = decision.upper().strip()
    if decision not in ("APPROVED", "REJECTED"):
        return {"ok": False, "code": 400, "error": "INVALID_DECISION"}
    now = int(time.time())
    with closing(_conn()) as conn:
        with conn:
            expire_stale_tickets(conn)
            row = conn.execute(
                "SELECT ticket_id, status, expires_at FROM hitl_approvals WHERE ticket_id = ?",
                (ticket_id,),
            ).fetchone()
            if not row:
                return {"ok": False, "code": 404, "error": "TICKET_NOT_FOUND"}
            if row["status"] == "EXPIRED" or row["expires_at"] <= now:
                conn.execute(
                    "UPDATE hitl_approvals SET status = 'EXPIRED' WHERE ticket_id = ?",
                    (ticket_id,),
                )
                conn.commit()
                return {"ok": False, "code": 410, "error": "TICKET_EXPIRED"}
            if row["status"] != "PENDING_OWNER_APPROVAL":
                return {"ok": False, "code": 409, "error": f"ALREADY_{row['status']}"}
            conn.execute(
                """
                UPDATE hitl_approvals
                SET status = ?, decided_at = ?, decided_by = ?, decision_reason = ?
                WHERE ticket_id = ? AND status = 'PENDING_OWNER_APPROVAL'
                """,
                (decision, now, decided_by, reason, ticket_id),
            )
            conn.commit()
    append_audit({"event": "HITL_DECISION", "ticket_id": ticket_id, "decision": decision, "by": decided_by})
    return {"ok": True, "code": 200, "ticket_id": ticket_id, "status": decision}


def consume_approved_ticket(ticket_id: str, payload: dict) -> dict:
    now = int(time.time())
    expected_hash = compute_payload_hash(payload)
    with closing(_conn()) as conn:
        with conn:
            expire_stale_tickets(conn)
            row = conn.execute(
                """
                SELECT ticket_id, status, expires_at, consumed_at, payload_hash
                FROM hitl_approvals
                WHERE ticket_id = ?
                """,
                (ticket_id,),
            ).fetchone()
            if not row:
                return {"ok": False, "code": 404, "error": "TICKET_NOT_FOUND"}
            if row["expires_at"] <= now:
                conn.execute(
                    "UPDATE hitl_approvals SET status = 'EXPIRED' WHERE ticket_id = ? AND consumed_at IS NULL",
                    (ticket_id,),
                )
                conn.commit()
                return {"ok": False, "code": 410, "error": "TICKET_EXPIRED"}
            if row["status"] != "APPROVED":
                return {"ok": False, "code": 409, "error": f"STATUS_{row['status']}"}
            if row["consumed_at"] is not None:
                return {"ok": False, "code": 409, "error": "TICKET_ALREADY_CONSUMED"}
            if row["payload_hash"] != expected_hash:
                append_audit({"event": "HITL_HASH_MISMATCH", "ticket_id": ticket_id})
                return {"ok": False, "code": 403, "error": "PAYLOAD_HASH_MISMATCH"}

            cur = conn.execute(
                """
                UPDATE hitl_approvals
                SET consumed_at = ?
                WHERE ticket_id = ? AND status = 'APPROVED' AND consumed_at IS NULL
                """,
                (now, ticket_id),
            )
            conn.commit()
            if cur.rowcount != 1:
                return {"ok": False, "code": 409, "error": "CONCURRENT_CONSUME_CONFLICT"}
    append_audit({"event": "HITL_CONSUMED", "ticket_id": ticket_id})
    return {"ok": True, "code": 200, "ticket_id": ticket_id, "consumed_at": now}
