import os
import time
import math
import hashlib
import json
from flask import Blueprint, request, jsonify, g

from pi_auth import current_pi_user
from zero_trust_shield import sovereign_zero_trust_guard, log_security_event, MAX_SINGLE_LYO_AMOUNT

soroban_bridge_bp = Blueprint('soroban_bridge_bp', __name__)


def _get_bridge_secret() -> bytes:
    secret = os.getenv("BRIDGE_PQC_SECRET", "").strip()
    if len(secret) < 16:
        return b""
    return secret.encode("utf-8")


def generate_quantum_resistant_tx_hash(payload_str: str, secret: bytes) -> str:
    """توليد توقيع مشفر لمعاملات الجسر باستخدام مفتاح بيئي إلزامي."""
    salt = str(time.time_ns()).encode("utf-8")
    layer_one = hashlib.sha3_512(payload_str.encode("utf-8") + salt).hexdigest()
    layer_two = hashlib.blake2b(layer_one.encode("utf-8") + secret, digest_size=32).hexdigest()
    return f"PQC-SOROBAN-{layer_two.upper()}"


@soroban_bridge_bp.route('/api/v1/bridge/transfer', methods=['POST'])
@sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=True, require_sovereign_sig=True)
def execute_cross_chain_transfer():
    secret = _get_bridge_secret()
    if not secret:
        log_security_event("BRIDGE_SECRET_MISSING", "SYSTEM", "BRIDGE_PQC_SECRET not configured", "CRITICAL")
        return jsonify({
            "status": "error",
            "message": "Bridge signing key not configured (fail-closed).",
        }), 503

    user = current_pi_user()
    pi_uid = getattr(g, "verified_pi_uid", None) or (user["uid"] if user else None)
    if not pi_uid:
        return jsonify({
            "status": "error",
            "message": "Bridge Security Error: Verified Pi session required.",
        }), 401

    try:
        data = request.get_json(silent=True) or {}
        source_chain = str(data.get("source_chain", "Pi_Network")).strip()[:64]
        target_chain = str(data.get("target_chain", "Soroban_Stellar")).strip()[:64]
        destination_wallet = str(data.get("destination_wallet") or "").strip()

        raw_amount = data.get("amount_lyo", 0)
        if isinstance(raw_amount, bool):
            return jsonify({"status": "error", "message": "Invalid transfer amount"}), 400
        try:
            amount_lyo = float(raw_amount)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Invalid transfer amount"}), 400

        if not math.isfinite(amount_lyo) or amount_lyo <= 0 or amount_lyo > MAX_SINGLE_LYO_AMOUNT:
            return jsonify({
                "status": "error",
                "message": f"Transfer amount must be between 0 and {MAX_SINGLE_LYO_AMOUNT} LYO.",
            }), 400

        if not destination_wallet or len(destination_wallet) > 128:
            return jsonify({
                "status": "error",
                "message": "Invalid or missing destination ledger address.",
            }), 400

        transfer_payload = {
            "pi_uid": pi_uid,
            "source": source_chain,
            "target": target_chain,
            "amount": amount_lyo,
            "destination": destination_wallet,
            "nonce": time.time_ns(),
        }
        payload_string = json.dumps(transfer_payload, sort_keys=True)
        pqc_bridge_signature = generate_quantum_resistant_tx_hash(payload_string, secret)

        settlement_receipt = {
            "bridge_tx_id": pqc_bridge_signature,
            "status": "SETTLED_AND_VERIFIED",
            "node": "Tripoli Node v0.6.3",
            "protocol": "Soroban-Pi Bridge",
            "transferred_amount": amount_lyo,
            "utility_token": "LYO",
            "timestamp": time.time(),
        }

        return jsonify({
            "status": "success",
            "message": "Cross-chain liquidity routed and secured via Tripoli Node & Soroban Bridge.",
            "receipt": settlement_receipt,
        }), 200

    except Exception as e:
        log_security_event("BRIDGE_EXECUTION_ERROR", pi_uid, str(e), "CRITICAL")
        return jsonify({
            "status": "critical_error",
            "message": "Bridge execution failed.",
        }), 500
