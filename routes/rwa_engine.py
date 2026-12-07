import os
import math
import hashlib
import time
import json
from flask import Blueprint, request, jsonify, g

from pi_auth import current_pi_user
from zero_trust_shield import sovereign_zero_trust_guard, log_security_event, MAX_SINGLE_LYO_AMOUNT

rwa_bp = Blueprint('rwa_bp', __name__)


def _get_rwa_secret() -> bytes:
    secret = (os.getenv("RWA_PQC_SECRET") or os.getenv("SOVEREIGN_HMAC_SECRET") or "").strip()
    if len(secret) < 16:
        return b""
    return secret.encode("utf-8")


def simulate_post_quantum_hash(asset_data: str, secret: bytes) -> str:
    """توليد توقيع مشفر للأصول المرمزة باستخدام مفتاح بيئي إلزامي."""
    salt = str(time.time_ns()).encode("utf-8")
    first_layer = hashlib.blake2b(asset_data.encode("utf-8") + salt, digest_size=32).hexdigest()
    second_layer = hashlib.sha3_256(first_layer.encode("utf-8") + secret).hexdigest()
    return second_layer


@rwa_bp.route('/api/v1/rwa/mint', methods=['POST'])
@sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=True, require_sovereign_sig=True)
def mint_real_world_asset():
    """نقطة النهاية لترميز الأصول الحقيقية (RWA) داخل أومنيفيرس بنهج Fail-Closed."""
    secret = _get_rwa_secret()
    if not secret:
        log_security_event("RWA_SECRET_MISSING", "SYSTEM", "RWA signing secret not configured", "CRITICAL")
        return jsonify({
            "status": "error",
            "message": "RWA signing key not configured (fail-closed).",
        }), 503

    user = current_pi_user()
    pi_uid = getattr(g, "verified_pi_uid", None) or (user["uid"] if user else None)
    if not pi_uid:
        return jsonify({
            "status": "error",
            "message": "Access Denied: Verified Pi Network session is mandatory for RWA issuance.",
        }), 401

    try:
        data = request.get_json(silent=True) or {}

        asset_name = str(data.get('asset_name') or '').strip()
        legal_doc_hash = str(data.get('legal_doc_hash') or '').strip()
        raw_valuation = data.get('valuation_lyo')

        if isinstance(raw_valuation, bool):
            return jsonify({"status": "error", "message": "Invalid asset valuation."}), 400
        try:
            asset_valuation_lyo = float(raw_valuation)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Invalid asset valuation."}), 400

        if not asset_name or len(asset_name) > 160:
            return jsonify({"status": "error", "message": "Invalid or missing asset_name."}), 400

        if not math.isfinite(asset_valuation_lyo) or asset_valuation_lyo <= 0 or asset_valuation_lyo > MAX_SINGLE_LYO_AMOUNT:
            log_security_event("RWA_VALUATION_BLOCKED", pi_uid, f"Invalid valuation={asset_valuation_lyo}", "CRITICAL")
            return jsonify({
                "status": "error",
                "message": f"Asset valuation must be between 0 and {MAX_SINGLE_LYO_AMOUNT} LYO.",
            }), 400

        if not legal_doc_hash or len(legal_doc_hash) > 256:
            return jsonify({"status": "error", "message": "Missing or invalid legal_doc_hash."}), 400

        asset_payload = {
            "pi_uid": pi_uid,
            "asset_name": asset_name,
            "valuation_lyo": asset_valuation_lyo,
            "legal_doc_hash": legal_doc_hash,
            "timestamp": time.time(),
        }

        payload_str = json.dumps(asset_payload, sort_keys=True)
        pqc_signature = simulate_post_quantum_hash(payload_str, secret)
        asset_token_id = f"RWA-LYO-{hashlib.sha256(payload_str.encode('utf-8')).hexdigest()[:12].upper()}"

        audit_entry = {
            "token_id": asset_token_id,
            "owner_pi_uid": pi_uid,
            "asset": asset_name,
            "valuation": asset_valuation_lyo,
            "pqc_sig": pqc_signature,
            "status": "SECURED_AND_MINTED",
        }

        log_security_event("RWA_ASSET_MINTED", pi_uid, f"token_id={asset_token_id} valuation={asset_valuation_lyo}", "INFO")

        return jsonify({
            "status": "success",
            "message": "Real-World Asset successfully tokenized under Omniverse PQC & Pi Network compliance.",
            "data": audit_entry,
        }), 200

    except Exception as e:
        log_security_event("RWA_MINT_ERROR", pi_uid, str(e), "CRITICAL")
        return jsonify({
            "status": "critical_error",
            "message": "RWA issuance failed.",
        }), 500
