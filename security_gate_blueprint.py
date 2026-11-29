from flask import Blueprint, jsonify, request

from unified_security_gate import OmniverseUnifiedSecurityGate, SecurityGateDenied

security_gate_bp = Blueprint("security_gate", __name__)
gate = OmniverseUnifiedSecurityGate()


@security_gate_bp.route("/api/security/health", methods=["GET"])
def security_health():
    chain_status = gate.integrity.verify_audit_chain()
    return jsonify(
        {
            "status": "ok",
            "kill_switch_active": gate.rate_guard.is_kill_switch_active(),
            "audit_chain": chain_status,
        }
    )


@security_gate_bp.route("/api/security/authorize", methods=["POST"])
def authorize_endpoint():
    data = request.get_json(silent=True) or {}
    try:
        result = gate.process_request(
            client_id=str(data.get("client_id") or request.remote_addr or "unknown"),
            payload=data.get("payload") or {},
            nonce=str(data.get("nonce") or ""),
            timestamp=int(data.get("timestamp") or 0),
            signature=str(data.get("signature") or ""),
            agent_tier=str(data.get("agent_tier") or ""),
            action=str(data.get("action") or ""),
            user_kyc_verified=bool(data.get("user_kyc_verified", False)),
            founder_approved=bool(data.get("founder_approved", False)),
            pqc_signature_valid=bool(data.get("pqc_signature_valid", False)),
        )
        return jsonify(result), 200
    except SecurityGateDenied as exc:
        return jsonify({"status": "DENIED", "stage": exc.stage, "reason": exc.message}), exc.http_status
    except Exception as exc:
        return jsonify({"status": "ERROR", "reason": str(exc)}), 400
