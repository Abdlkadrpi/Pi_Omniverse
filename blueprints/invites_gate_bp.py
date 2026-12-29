import hashlib
import hmac
import os
import sqlite3
from pathlib import Path
from flask import Blueprint, jsonify, request
from contextlib import closing

invites_gate_bp = Blueprint("invites_gate", __name__, url_prefix="/api/v1/invites")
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


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS invites_pqc_gate (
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
        );
    """)
    conn.commit()


def verify_hmac(payload_bytes: bytes, provided_sig: str) -> bool:
    if not HMAC_SECRET or not provided_sig:
        return False
    expected = hmac.new(HMAC_SECRET, payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided_sig)


def verify_pqc_ml_dsa_stub(message: bytes, sig_b64: str, pubkey_b64: str) -> bool:
    # اربط مكتبة ML-DSA الفعلية في الإنتاج؛ الرفض الافتراضي إلزامي
    return bool(message and sig_b64 and pubkey_b64 and os.environ.get("PQC_VERIFIER_READY") == "1")


@invites_gate_bp.route("/ingest", methods=["POST"])
def ingest_invite():
    data = request.get_json(silent=True) or {}
    sig_hmac = request.headers.get("X-Omniverse-HMAC", "")
    raw_body = request.get_data()

    if not verify_hmac(raw_body, sig_hmac):
        return jsonify({"ok": False, "error": "HMAC_INVALID"}), 401

    required = ["inviter_pi_uid", "invitee_pi_uid", "nonce", "pqc_sig_b64", "pqc_pubkey_b64"]
    if not all(data.get(k) for k in required):
        return jsonify({"ok": False, "error": "MISSING_REQUIRED_FIELDS"}), 400

    msg = f"{data['inviter_pi_uid']}:{data['invitee_pi_uid']}:{data['nonce']}".encode("utf-8")
    if not verify_pqc_ml_dsa_stub(msg, data["pqc_sig_b64"], data["pqc_pubkey_b64"]):
        return jsonify({"ok": False, "error": "PQC_VERIFICATION_FAILED"}), 403

    mainnet_verified = 1 if data.get("mainnet_verified") else 0
    db_file = _db_path()
    db_file.parent.mkdir(parents=True, exist_ok=True)

    try:
        with closing(sqlite3.connect(db_file)) as conn:
            with conn:
                _ensure_table(conn)
                conn.execute(
                    """
                    INSERT INTO invites_pqc_gate (
                        inviter_pi_uid, invitee_pi_uid, mainnet_verified,
                        pqc_alg, pqc_sig_b64, hmac_digest, nonce, status
                    ) VALUES (?, ?, ?, 'ML-DSA', ?, ?, ?, 'PENDING_HUMAN_GATE')
                    """,
                    (
                        str(data["inviter_pi_uid"]),
                        str(data["invitee_pi_uid"]),
                        mainnet_verified,
                        str(data["pqc_sig_b64"]),
                        sig_hmac,
                        str(data["nonce"]),
                    ),
                )
                conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({"ok": False, "error": "DUPLICATE_NONCE"}), 409

    return jsonify({
        "ok": True,
        "status": "PENDING_HUMAN_GATE",
        "human_approval_required": True,
        "lyo_auto_settlement": False,
    }), 202
