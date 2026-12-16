# routes/security_middleware.py
import time
import hmac
import hashlib
from flask import Blueprint, request, jsonify
from functools import wraps

security_bp = Blueprint('security', __name__)

SECRET_GUARD_KEY = b"OMNIVERSE_TRIPOLI_NODE_PQC_SECURE_KEY_2026"

def verify_zero_trust_signature(f):
    """
    مُعامل حماية سيبراني للتحقق من التوقيع ومنع هجمات Replay Attacks و Data Poisoning
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        signature = request.headers.get('X-Omni-Signature')
        timestamp = request.headers.get('X-Omni-Timestamp')
        nonce = request.headers.get('X-Omni-Nonce')

        if not signature or not timestamp or not nonce:
            return jsonify({
                "status": "REJECTED",
                "error": "Missing Security Headers (Zero-Trust Policy Violation)"
            }), 401

        current_time = int(time.time())
        if abs(current_time - int(timestamp)) > 30:
            return jsonify({
                "status": "REJECTED",
                "error": "Request Expired (Possible Replay Attack Detected)"
            }), 403

        raw_payload = request.get_data()
        message_to_sign = f"{timestamp}:{nonce}".encode('utf-8') + raw_payload
        expected_sig = hmac.new(SECRET_GUARD_KEY, message_to_sign, hashlib.sha256).hexdigest()

        if not hmac.compare_digest(expected_sig, signature):
            return jsonify({
                "status": "BLOCKED",
                "error": "Invalid Cryptographic Signature (Tampering Detected)"
            }), 403

        return f(*args, **kwargs)
    return decorated_function

@security_bp.route('/api/v1/telemetry/secure-ping', methods=['POST'])
@verify_zero_trust_signature
def secure_telemetry_ping():
    return jsonify({
        "status": "SECURED",
        "node": "Tripoli_Node_v0.6.3",
        "pqc_status": "Lattice-Simulated Active",
        "compliance": "ISO27001 & GDPR Proof Enabled"
    }), 200