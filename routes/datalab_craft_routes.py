import hashlib
import hmac
import os
import sqlite3
from contextlib import closing
import uuid
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request

datalab_craft_bp = Blueprint("datalab_craft", __name__, url_prefix="/api/v1/datalab")

DB_PATH = os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")

ALLOWED_CATEGORIES = {
    "locksmithing",
    "floral_arrangement",
    "engraving_signage",
    "optical_fitting",
    "specialty_coffee",
    "culinary_skills",
    "lab_protocols",
}

TEMP_CLOSED_CATEGORIES = {"hobbies_arts", "tech_computing"}


def _get_hmac_secret():
    secret = os.environ.get("OMNIVERSE_HMAC_SECRET", "").strip()
    if len(secret) < 32:
        return None
    return secret.encode("utf-8")


def _verify_hmac_sha3(raw_body: bytes, received_sig: str, secret: bytes) -> bool:
    expected = hmac.new(secret, raw_body, hashlib.sha3_256).hexdigest()
    return hmac.compare_digest(expected, received_sig or "")


def _get_last_ledger_hash(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT payload_sha3_256 FROM craft_task_sessions ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else "GENESIS_TRIPOLI_NODE_0000"


@datalab_craft_bp.route("/categories", methods=["GET"])
def list_active_categories():
    return jsonify({
        "active_categories": sorted(ALLOWED_CATEGORIES),
        "temporarily_closed": sorted(TEMP_CLOSED_CATEGORIES),
        "pqc_ready": True,
        "governance_mode": "HUMAN_IN_THE_LOOP_STRICT",
    }), 200


@datalab_craft_bp.route("/sessions", methods=["POST"])
def submit_craft_session():
    secret = _get_hmac_secret()
    if secret is None:
        return jsonify({"error": "SECURITY_CONFIG_MISSING", "detail": "Fail-closed active."}), 503

    raw_body = request.get_data(cache=True)
    sig_header = request.headers.get("X-Omniverse-Signature-SHA3", "")
    if not _verify_hmac_sha3(raw_body, sig_header, secret):
        return jsonify({"error": "INVALID_SIGNATURE"}), 401

    data = request.get_json(silent=True) or {}

    pi_user_hash = str(data.get("pi_user_hash", "")).strip()
    kyc_verified = data.get("kyc_verified") is True
    consent_granted = data.get("consent_granted") is True
    if not pi_user_hash or not kyc_verified or not consent_granted:
        return jsonify({
            "error": "COMPLIANCE_GATE_REJECTED",
            "detail": "Pi KYC verification and explicit data consent are mandatory.",
        }), 403

    category = str(data.get("category", "")).strip()
    if category in TEMP_CLOSED_CATEGORIES:
        return jsonify({
            "error": "CATEGORY_TEMPORARILY_CLOSED",
            "category": category,
        }), 409
    if category not in ALLOWED_CATEGORIES:
        return jsonify({
            "error": "CATEGORY_NOT_ALLOWED",
            "allowed": sorted(ALLOWED_CATEGORIES),
        }), 400

    payload_hash = hashlib.sha3_256(raw_body).hexdigest()
    pqc_alg = str(data.get("pqc_alg", "ML-DSA-65-PENDING")).strip()
    session_id = f"CRAFT-{uuid.uuid4().hex[:12].upper()}"
    created_at = datetime.now(timezone.utc).isoformat()

    with closing(sqlite3.connect(DB_PATH)) as conn:
        prev_hash = _get_last_ledger_hash(conn)
        conn.execute(
            """
            INSERT INTO craft_task_sessions (
                session_id, pi_user_hash, kyc_verified, consent_granted,
                category, payload_sha3_256, hmac_signature, pqc_alg,
                prev_ledger_hash, review_status, lyo_settlement_eligible, created_at
            ) VALUES (?, ?, 1, 1, ?, ?, ?, ?, ?, 'PENDING_HUMAN_REVIEW', 0, ?)
            """,
            (
                session_id,
                pi_user_hash,
                category,
                payload_hash,
                sig_header,
                pqc_alg,
                prev_hash,
                created_at,
            ),
        )
        conn.commit()

    return jsonify({
        "session_id": session_id,
        "status": "PENDING_HUMAN_REVIEW",
        "payload_sha3_256": payload_hash,
        "prev_ledger_hash": prev_hash,
        "lyo_settlement_eligible": False,
    }), 201
