import os
import time
import math
import sqlite3
from pathlib import Path
from flask import Blueprint, jsonify, request, g

from pi_auth import current_pi_user
from zero_trust_shield import sovereign_zero_trust_guard, log_security_event, MAX_SINGLE_LYO_AMOUNT
from security.governance_gate import require_governance_gate

HMAC_SECRET = ""  # Resolved dynamically inside require_governance_gate from OMNIVERSE_HMAC_SECRET
AUTONOMY_ENABLED = os.getenv("OMNIVERSE_AUTONOMOUS_EXECUTION", "false").lower() == "true"

lyo_bp = Blueprint('lyo_bp', __name__, url_prefix='/api/v1/lyo')

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ASSETS_DB = (
    Path('/tmp/assets.db')
    if (os.getenv('RENDER') or (os.name != 'nt' and Path('/tmp').is_dir()))
    else (BASE_DIR / 'assets.db')
)
DB_PATH = str(
    Path(
        os.environ.get('ASSETS_DB_PATH')
        or os.environ.get('OMNIVERSE_DB_PATH')
        or os.environ.get('OMNIVERSE_ASSETS_DB')
        or DEFAULT_ASSETS_DB
    )
)


@lyo_bp.route('/execute-task', methods=['POST'])
@lyo_bp.route('/execute-utility', methods=['POST'])
@require_governance_gate("L3", HMAC_SECRET)
@sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=True, require_sovereign_sig=True)
def execute_utility_payment():
    if not AUTONOMY_ENABLED:
        return jsonify({"status": "halted", "reason": "kill_switch_active"}), 503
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


@lyo_bp.route("/eval-settlement", methods=["POST"])
def settle_lyo_eval_human_gated():
    import os
    from flask import jsonify, request
    from guards.quarantine_readonly_reader import get_audited_digest_manifest
    from guards.replay_guard import consume_approval_ref_once

    if request.headers.get("X-Omniverse-Quantum-Downgrade", "false").strip().lower() == "true":
        return jsonify({"error": "quantum_downgrade_forbidden", "settled": False}), 403

    data = request.get_json(silent=True) or {}
    if data.get("auto_apply") is True or data.get("agent_initiated") is True:
        return jsonify({"error": "autonomous_lyo_settlement_forbidden", "settled": False}), 403

    sha256_hex = str(data.get("sha256", "")).strip().lower()
    approval_ref = str(data.get("human_approval_ref", "")).strip()
    if not sha256_hex or not approval_ref:
        return jsonify({"error": "missing_sovereign_approval_credentials", "settled": False}), 403

    # 1) التحقق الثنائي (HMAC + ML-DSA-65) قبل أي فحص لحالة العينة أو استهلاك المرجع
    gate_err, gate_code = enforce_lyo_dual_gate(
        request,
        {"sha256": sha256_hex},
        approval_ref,
        lambda _ref, _sha: (True, "verified_pending_commit"),
    )
    if gate_code != 200:
        payload_err = dict(gate_err or {"error": "dual_gate_rejected"})
        payload_err["settled"] = False
        return jsonify(payload_err), gate_code

    if os.getenv("OMNIVERSE_REQUIRE_PQC", "true").strip().lower() == "true":
        pqc_scheme = request.headers.get("X-Omniverse-PQC-Scheme", "").strip().upper()
        if pqc_scheme not in {"ML-DSA-65"}:
            return jsonify({
                "error": "quantum_computer_threat_blocked",
                "reason": "unsupported_pqc_scheme",
                "settled": False,
            }), 403

    # 2) التحقق من وجود العينة في الحجر المدقق
    manifest = get_audited_digest_manifest(sha256_hex)
    if not manifest or not manifest.get("accepted_for_review"):
        return jsonify({"error": "sample_not_in_audited_quarantine", "settled": False}), 403

    # 3) استهلاك المرجع مرة واحدة (منع التكرار 409)
    consumed, replay_reason = consume_approval_ref_once(approval_ref, sha256_hex)
    if not consumed:
        return jsonify({"error": replay_reason, "settled": False}), 409

    return jsonify({
        "settled": True,
        "token": "LYO",
        "sha256": sha256_hex,
        "human_approval_ref": approval_ref,
        "mode": "human_gated_only",
    }), 200

def enforce_lyo_dual_gate(request, payload: dict, approval_ref: str, consume_approval_ref_once):
    import hashlib
    import hmac
    import os
    from guards.pqc_verifier import verify_mldsa_settlement_proof

    if request.headers.get("X-Omniverse-Public-Terminal", "false").strip().lower() == "true":
        return {"error": "public_computer_forbidden"}, 403

    secret = os.getenv("SOVEREIGN_HMAC_SECRET", "").strip().encode("utf-8")
    founder_sig = request.headers.get("X-Omniverse-Founder-Sig", "").strip().lower()
    sha256_hex = str(payload.get("sha256", "")).strip().lower()
    ref = (approval_ref or "").strip()

    expected_hmac = hmac.new(
        secret,
        f"{sha256_hex}:{ref}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest() if secret else ""

    if not secret or not founder_sig or not hmac.compare_digest(expected_hmac, founder_sig):
        return {"error": "founder_auth_required"}, 401

    require_pqc = os.getenv("OMNIVERSE_REQUIRE_PQC", "true").strip().lower() == "true"
    if require_pqc:
        pqc_res = verify_mldsa_settlement_proof(
            scheme=request.headers.get("X-Omniverse-PQC-Scheme", ""),
            proof_b64_or_hex=request.headers.get("X-Omniverse-PQC-Proof", ""),
            sha256_hex=sha256_hex,
            human_approval_ref=ref,
        )
        if not pqc_res.ok:
            return {"error": "pqc_verification_failed", "reason": pqc_res.reason}, 403

    consumed, replay_reason = consume_approval_ref_once(ref, sha256_hex)
    if not consumed:
        return {"error": replay_reason or "approval_ref_replayed"}, 409

    return None, 200
