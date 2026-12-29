import hashlib
import hmac
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from flask import Blueprint, jsonify, request
from contextlib import closing

human_gate_invites_bp = Blueprint(
    "human_gate_invites", __name__, url_prefix="/api/v1/human-gate/invites"
)

HMAC_SECRET = os.environ.get("OMNIVERSE_INVITE_HMAC_KEY", "").encode("utf-8")


def _db_path() -> Path:
    env_db = os.environ.get("OMNIVERSE_LEDGER_DB")
    if env_db:
        return Path(env_db)
    root = Path(__file__).resolve().parent.parent
    for candidate in ("omniverse_tripoli_ledger.db", "assets.db"):
        p = root / candidate
        if p.exists():
            return p
    return root / "omniverse_tripoli_ledger.db"


def _valid_hmac(raw_body: bytes, sig: str) -> bool:
    secret = os.environ.get("OMNIVERSE_INVITE_HMAC_KEY", "").encode("utf-8") or HMAC_SECRET
    if not secret or not sig:
        return False
    expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


@human_gate_invites_bp.route("/pending", methods=["GET"])
def list_pending_invites():
    sig = request.headers.get("X-Omniverse-HMAC", "")
    if not _valid_hmac(b"", sig):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    db_file = _db_path()
    if not db_file.exists():
        return jsonify({"ok": True, "items": []}), 200

    try:
        with closing(sqlite3.connect(db_file)) as conn:
            with conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    """
                    SELECT id, inviter_pi_uid, invitee_pi_uid, mainnet_verified,
                           pqc_alg, nonce, status, risk_score, created_at
                    FROM invites_pqc_gate
                    WHERE status = 'PENDING_HUMAN_GATE'
                    ORDER BY id DESC
                    LIMIT 100
                    """
                ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return jsonify({"ok": True, "items": []}), 200
        raise

    return jsonify({"ok": True, "items": [dict(r) for r in rows]}), 200


@human_gate_invites_bp.route("/<int:invite_id>/decide", methods=["POST"])
def decide_invite(invite_id: int):
    raw_body = request.get_data()
    sig = request.headers.get("X-Omniverse-HMAC", "")
    if not _valid_hmac(raw_body, sig):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).upper().strip()
    approver = str(request.headers.get("X-Operator-Id") or data.get("approver_id") or "").strip()

    if decision not in {"APPROVED", "REJECTED"}:
        return jsonify({"ok": False, "error": "INVALID_DECISION"}), 400
    if not approver:
        return jsonify({"ok": False, "error": "APPROVER_REQUIRED"}), 400

    db_file = _db_path()
    now_iso = datetime.now(timezone.utc).isoformat()

    with closing(sqlite3.connect(db_file)) as conn:
        with conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, status, mainnet_verified FROM invites_pqc_gate WHERE id = ?",
                (invite_id,),
            ).fetchone()
            if not row:
                return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
            if row["status"] != "PENDING_HUMAN_GATE":
                return jsonify({"ok": False, "error": "ALREADY_FINALIZED", "status": row["status"]}), 409
            if decision == "APPROVED" and int(row["mainnet_verified"] or 0) != 1:
                return jsonify({"ok": False, "error": "MAINNET_NOT_VERIFIED"}), 412

            conn.execute(
                """
                UPDATE invites_pqc_gate
                SET status = ?, approved_by = ?, approved_at = ?
                WHERE id = ?
                """,
                (decision, approver, now_iso, invite_id),
            )
            conn.commit()

    return jsonify({
        "ok": True,
        "id": invite_id,
        "status": decision,
        "approved_by": approver,
        "approved_at": now_iso,
        "lyo_auto_settlement": False,
    }), 200
