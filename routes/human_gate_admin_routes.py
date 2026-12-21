import hashlib
import hmac
import json
import os
from contextlib import closing
import sqlite3
import time
from typing import Any

from flask import Blueprint, g, jsonify, request
import sovereign_human_gate as hg

human_gate_admin_bp = Blueprint(
    "human_gate_admin",
    __name__,
    url_prefix="/api/v1/admin/human-gate",
)

MAX_SKEW_SECONDS = 120
NONCE_TTL_SECONDS = 300


def _get_db_path() -> str:
    return getattr(hg, "LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")


def _get_secret() -> bytes | None:
    secret = os.environ.get("SOVEREIGN_HMAC_SECRET", "").strip()
    if len(secret) < 16:
        return None
    return secret.encode("utf-8")


def _ensure_nonce_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS human_gate_nonces (
            nonce_hash TEXT PRIMARY KEY,
            gm_uid TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )


def _consume_nonce(gm_uid: str, nonce: str, now_ts: int) -> bool:
    nonce_clean = nonce.strip()
    if len(nonce_clean) < 8 or len(nonce_clean) > 128:
        return False

    nonce_hash = hashlib.sha256(f"{gm_uid}:{nonce_clean}".encode("utf-8")).hexdigest()
    cutoff = now_ts - NONCE_TTL_SECONDS

    with closing(sqlite3.connect(_get_db_path())) as conn:
        _ensure_nonce_table(conn)
        conn.execute("DELETE FROM human_gate_nonces WHERE created_at < ?", (cutoff,))
        cur = conn.execute(
            "INSERT OR IGNORE INTO human_gate_nonces (nonce_hash, gm_uid, created_at) VALUES (?, ?, ?)",
            (nonce_hash, gm_uid, now_ts),
        )
        conn.commit()
        return cur.rowcount == 1


def _verify_gm_request(
    raw_body: bytes,
    gm_uid: str,
    ts_raw: str,
    nonce: str,
    sig_hex: str,
) -> tuple[bool, str, int]:
    secret = _get_secret()
    if secret is None:
        return False, "SOVEREIGN_HMAC_SECRET_MISSING", 503
    if not gm_uid or not ts_raw or not nonce or not sig_hex:
        return False, "MISSING_AUTH_HEADERS", 401
    try:
        ts = int(ts_raw)
    except ValueError:
        return False, "INVALID_TIMESTAMP", 401

    now_ts = int(time.time())
    if abs(now_ts - ts) > MAX_SKEW_SECONDS:
        return False, "STALE_SIGNATURE", 401

    body_sha256 = hashlib.sha256(raw_body).hexdigest()
    canonical = f"{gm_uid}:{ts}:{nonce}:{body_sha256}".encode("utf-8")
    expected = hmac.new(secret, canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig_hex.strip().lower()):
        return False, "INVALID_HMAC_SIGNATURE", 401

    if not _consume_nonce(gm_uid, nonce, now_ts):
        return False, "NONCE_REPLAY_DETECTED", 409

    return True, "OK", 200


def _ensure_ledger_ready() -> None:
    init_fn = getattr(hg, "init_sovereign_security_db", None)
    if callable(init_fn):
        init_fn()


def _fetch_queue_row(request_id: str) -> dict[str, Any] | None:
    with closing(sqlite3.connect(_get_db_path())) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT request_id, action_type, agent_id, payload_hash, payload_json, status "
            "FROM human_gate_queue WHERE request_id = ?",
            (request_id,),
        ).fetchone()
    return dict(row) if row else None


@human_gate_admin_bp.get("/queue")
def list_pending_queue():
    gm_uid = request.headers.get("X-GM-Pi-UID", "").strip()
    ts_raw = request.headers.get("X-GM-Timestamp", "").strip()
    nonce = request.headers.get("X-GM-Nonce", "").strip()
    sig_hex = request.headers.get("X-GM-Signature", "").strip()

    ok, reason, code = _verify_gm_request(b"", gm_uid, ts_raw, nonce, sig_hex)
    if not ok:
        return jsonify({"ok": False, "error": reason}), code

    _ensure_ledger_ready()
    with closing(sqlite3.connect(_get_db_path())) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT request_id, action_type, agent_id, payload_hash, status, created_at "
            "FROM human_gate_queue WHERE status = 'PENDING_GM_APPROVAL' "
            "ORDER BY created_at DESC LIMIT 50"
        ).fetchall()
    return jsonify({"ok": True, "items": [dict(r) for r in rows]}), 200


@human_gate_admin_bp.post("/decide")
def decide_human_gate():
    raw_body = request.get_data() or b""
    gm_uid = request.headers.get("X-GM-Pi-UID", "").strip()
    ts_raw = request.headers.get("X-GM-Timestamp", "").strip()
    nonce = request.headers.get("X-GM-Nonce", "").strip()
    sig_hex = request.headers.get("X-GM-Signature", "").strip()

    ok, reason, code = _verify_gm_request(raw_body, gm_uid, ts_raw, nonce, sig_hex)
    if not ok:
        return jsonify({"ok": False, "error": reason}), code

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "INVALID_JSON"}), 400

    request_id = str(data.get("request_id", "")).strip()
    approve = data.get("approve")
    expected_digest = str(data.get("policy_digest", "")).strip()
    if not request_id or not isinstance(approve, bool):
        return jsonify({"ok": False, "error": "MISSING_REQUEST_ID_OR_APPROVE"}), 400

    _ensure_ledger_ready()
    row = _fetch_queue_row(request_id)
    if not row:
        return jsonify({"ok": False, "error": "REQUEST_NOT_FOUND"}), 404
    if row.get("status") != "PENDING_GM_APPROVAL":
        return jsonify({"ok": False, "error": "REQUEST_ALREADY_DECIDED", "status": row.get("status")}), 409

    if expected_digest:
        try:
            payload_obj = json.loads(row.get("payload_json") or "{}")
        except json.JSONDecodeError:
            payload_obj = {}
        stored_digest = str(payload_obj.get("policy_digest", "")).strip()
        if stored_digest and not hmac.compare_digest(stored_digest, expected_digest):
            return jsonify({"ok": False, "error": "POLICY_DIGEST_MISMATCH"}), 409

    g.is_general_manager = True
    g.pi_uid = gm_uid
    decision_res = hg.gm_decide_human_gate(request_id, approve)

    if isinstance(decision_res, tuple) and len(decision_res) == 2:
        body, status_code = decision_res
        return jsonify({"ok": status_code == 200, "decision": body}), status_code
    return jsonify({"ok": True, "decision": decision_res}), 200
