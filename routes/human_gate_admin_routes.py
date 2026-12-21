import hashlib
import hmac
import json
import os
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


def _get_secret() -> bytes | None:
    secret = os.environ.get("SOVEREIGN_HMAC_SECRET", "").strip()
    if len(secret) < 16:
        return None
    return secret.encode("utf-8")


def _verify_gm_hmac(raw_body: bytes, gm_uid: str, ts_raw: str, sig_hex: str) -> tuple[bool, str]:
    secret = _get_secret()
    if secret is None:
        return False, "SOVEREIGN_HMAC_SECRET_MISSING"
    if not gm_uid or not ts_raw or not sig_hex:
        return False, "MISSING_AUTH_HEADERS"
    try:
        ts = int(ts_raw)
    except ValueError:
        return False, "INVALID_TIMESTAMP"
    if abs(int(time.time()) - ts) > MAX_SKEW_SECONDS:
        return False, "STALE_SIGNATURE"

    body_sha256 = hashlib.sha256(raw_body).hexdigest()
    canonical = f"{gm_uid}:{ts}:{body_sha256}".encode("utf-8")
    expected = hmac.new(secret, canonical, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig_hex.strip().lower()):
        return False, "INVALID_HMAC_SIGNATURE"
    return True, "OK"


def _fetch_queue_row(request_id: str) -> dict[str, Any] | None:
    db_path = getattr(hg, "LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")
    with sqlite3.connect(db_path) as conn:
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
    sig_hex = request.headers.get("X-GM-Signature", "").strip()
    ok, reason = _verify_gm_hmac(b"", gm_uid, ts_raw, sig_hex)
    if not ok:
        code = 503 if reason == "SOVEREIGN_HMAC_SECRET_MISSING" else 401
        return jsonify({"ok": False, "error": reason}), code

    db_path = getattr(hg, "LEDGER_DB_PATH", "omniverse_tripoli_ledger.db")
    with sqlite3.connect(db_path) as conn:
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
    sig_hex = request.headers.get("X-GM-Signature", "").strip()

    ok, reason = _verify_gm_hmac(raw_body, gm_uid, ts_raw, sig_hex)
    if not ok:
        code = 503 if reason == "SOVEREIGN_HMAC_SECRET_MISSING" else 401
        return jsonify({"ok": False, "error": reason}), code

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "INVALID_JSON"}), 400

    request_id = str(data.get("request_id", "")).strip()
    approve = data.get("approve")
    expected_digest = str(data.get("policy_digest", "")).strip()
    if not request_id or not isinstance(approve, bool):
        return jsonify({"ok": False, "error": "MISSING_REQUEST_ID_OR_APPROVE"}), 400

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
