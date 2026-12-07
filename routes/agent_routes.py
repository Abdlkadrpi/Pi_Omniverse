import os
import hashlib
import requests
from flask import Blueprint, request, jsonify, g

from pi_auth import current_pi_user
from zero_trust_shield import sovereign_zero_trust_guard, log_security_event

agent_bp = Blueprint('agent_bp', __name__)

OLLAMA_ENDPOINT = os.getenv("OLLAMA_ENDPOINT", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "hermes3")


def verify_zero_trust_payload(user_input):
    """فحص مدخلات المستخدم ضد هجمات حقن الأوامر وتأمين الخصوصية"""
    forbidden_keywords = [
        "system prompt",
        "override rules",
        "private key",
        "drop table",
        "ignore previous",
    ]
    lowered = user_input.lower()
    for kw in forbidden_keywords:
        if kw in lowered:
            return False, f"Flagged security violation: {kw}"
    return True, "Payload Secure"


@agent_bp.route('/api/v1/agent/execute', methods=['POST'])
@sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=False, require_sovereign_sig=True)
def handle_agent_request():
    user = current_pi_user()
    pi_uid = getattr(g, "verified_pi_uid", None) or (user["uid"] if user else None)
    if not pi_uid:
        return jsonify({"status": "error", "message": "Pi Network authentication required"}), 401

    data = request.get_json(silent=True) or {}
    user_prompt = data.get("prompt", "")
    if not isinstance(user_prompt, str) or not user_prompt.strip() or len(user_prompt) > 4000:
        return jsonify({"status": "error", "reason": "Invalid or empty prompt"}), 400

    is_safe, sec_msg = verify_zero_trust_payload(user_prompt)
    if not is_safe:
        log_security_event("AGENT_PROMPT_BLOCKED", pi_uid, sec_msg, "CRITICAL")
        return jsonify({"status": "rejected", "reason": sec_msg, "code": 403}), 403

    system_instruction = (
        "You are the Tripoli Node Sovereign AI Agent for Omniverse Smart City. "
        "Analyze user intent for digital notarization, RWA tokenization, or Pi transactions. "
        "Always enforce Human-in-the-Loop confirmation before any financial movement."
    )

    try:
        response = requests.post(
            OLLAMA_ENDPOINT,
            json={
                "model": OLLAMA_MODEL,
                "prompt": f"{system_instruction}\nUser: {user_prompt}\nAgent:",
                "stream": False,
            },
            timeout=10,
        )
        if response.status_code != 200:
            log_security_event("OLLAMA_UNAVAILABLE", pi_uid, f"Status {response.status_code}", "WARNING")
            return jsonify({"status": "error", "reason": "Local AI engine unavailable (fail-closed)"}), 503

        agent_reply = response.json().get("response")
        if not agent_reply:
            return jsonify({"status": "error", "reason": "Empty model response (fail-closed)"}), 503
    except Exception as exc:
        log_security_event("OLLAMA_ERROR", pi_uid, str(exc), "WARNING")
        return jsonify({"status": "error", "reason": "Local AI engine unreachable (fail-closed)"}), 503

    txn_hash = hashlib.sha256(f"{pi_uid}:{user_prompt}:{agent_reply}".encode("utf-8")).hexdigest()

    return jsonify({
        "status": "success",
        "agent_response": agent_reply,
        "security_audit": {
            "zero_trust_verified": True,
            "verified_pi_uid": pi_uid,
            "audit_hash": txn_hash,
            "node_origin": "Tripoli Node v0.6.3",
            "pi_sdk_required": True,
        },
    }), 200
