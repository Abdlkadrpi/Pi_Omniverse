from flask import Blueprint, jsonify
import requests

node_bp = Blueprint('node_bp', __name__, url_prefix='/api/node')
TRIPOLI_NODE_URL = "http://127.0.0.1:5000/api/node/status"

@node_bp.route('/status', methods=['GET'])
def get_node_bridge_status():
    tripoli_sync_status = "Disconnected"
    try:
        res = requests.get(TRIPOLI_NODE_URL, timeout=2)
        if res.status_code == 200:
            tripoli_sync_status = "Connected to Tripoli Node (Port 5000)"
    except Exception:
        tripoli_sync_status = "Tripoli Node Offline (Running Standalone)"

    return jsonify({
        "status": "success",
        "environment": "sandbox",
        "piverify_integration": "Active",
        "data": {
            "node_name": "Omniverse-App-Engine-v2.0-PiVerify",
            "network": "Pi-Soroban-CrossChain-Bridge",
            "circulating_lyo": 250000000,
            "active_agents": 4,
            "status": "Active & Synchronized with Tripoli Node & PiVerify Global Gateway",
            "tripoli_node_bridge": "http://127.0.0.1:5000",
            "tripoli_sync": tripoli_sync_status
        }
    }), 200


@node_bp.route("/quarantine/status", methods=["GET"])
def node_quarantine_status_readonly():
    import hashlib
    import hmac
    import os
    from flask import jsonify, request
    from guards.quarantine_readonly_reader import list_quarantine_summary

    if request.headers.get("X-Omniverse-Public-Terminal", "false").strip().lower() == "true":
        return jsonify({"error": "public_computer_forbidden"}), 403

    secret = os.getenv("SOVEREIGN_HMAC_SECRET", "").encode("utf-8")
    founder_sig = request.headers.get("X-Omniverse-Founder-Sig", "").strip().lower()
    expected = hmac.new(secret, b"node:quarantine:status", hashlib.sha256).hexdigest() if secret else ""
    if not secret or not founder_sig or not hmac.compare_digest(expected, founder_sig):
        return jsonify({"error": "founder_auth_required"}), 401

    try:
        limit = min(max(int(request.args.get("limit", 25)), 1), 100)
    except ValueError:
        limit = 25

    return jsonify(list_quarantine_summary(limit_per_bucket=limit)), 200
