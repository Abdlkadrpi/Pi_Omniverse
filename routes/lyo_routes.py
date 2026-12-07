import os
import time
import math
import sqlite3
from flask import Blueprint, jsonify, request, g

from pi_auth import current_pi_user
from zero_trust_shield import sovereign_zero_trust_guard, log_security_event, MAX_SINGLE_LYO_AMOUNT

lyo_bp = Blueprint('lyo_bp', __name__, url_prefix='/api/v1/lyo')

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "assets.db")


@lyo_bp.route('/execute-task', methods=['POST'])
@lyo_bp.route('/execute-utility', methods=['POST'])
@sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=True, require_sovereign_sig=True)
def execute_utility_payment():
    user = current_pi_user()
    pi_uid = getattr(g, "verified_pi_uid", None) or (user["uid"] if user else None)
    if not pi_uid:
        return jsonify({
            "status": "error",
            "compliance_error": "PI_AUTH_REQUIRED",
            "message": "Verified Pi session required for LYO utility operations.",
        }), 401

    data = request.get_json(silent=True) or {}
    raw_amount = data.get("amount", 0)
    if isinstance(raw_amount, bool):
        return jsonify({"status": "error", "message": "Invalid LYO amount"}), 400
    try:
        amount = float(raw_amount)
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Invalid LYO amount"}), 400

    if not math.isfinite(amount) or amount <= 0 or amount > MAX_SINGLE_LYO_AMOUNT:
        log_security_event("LYO_ROUTE_AMOUNT_REJECTED", pi_uid, f"Invalid amount={amount}", "CRITICAL")
        return jsonify({
            "status": "error",
            "message": f"LYO amount must be between 0 and {MAX_SINGLE_LYO_AMOUNT}",
        }), 400

    action_name = str(data.get("action") or data.get("task") or "utility_execution").strip()[:100]
    if not action_name:
        return jsonify({"status": "error", "message": "Missing action specification"}), 400

    log_security_event("LYO_UTILITY_REQUEST", pi_uid, f"action={action_name} amount={amount}", "INFO")
    return jsonify({
        "status": "accepted",
        "pi_uid": pi_uid,
        "action": action_name,
        "amount_lyo": amount,
        "token": "LYO",
        "timestamp": time.time(),
    }), 200
