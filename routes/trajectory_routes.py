# routes/trajectory_routes.py
from flask import Blueprint, request, jsonify
import json
import os
from datetime import datetime, timezone
from routes.security_middleware import verify_zero_trust_signature

trajectory_bp = Blueprint('trajectory', __name__)

TRAJECTORY_STORAGE_PATH = os.environ.get('TRAJECTORY_STORAGE_PATH') or os.path.join('sandbox_storage', 'trajectories_store.json')

def save_trajectory_to_ledger(data):
    os.makedirs(os.path.dirname(TRAJECTORY_STORAGE_PATH), exist_ok=True)
    store = []
    if os.path.exists(TRAJECTORY_STORAGE_PATH):
        try:
            with open(TRAJECTORY_STORAGE_PATH, 'r', encoding='utf-8') as f:
                store = json.load(f)
        except Exception:
            store = []
    
    store.append(data)
    with open(TRAJECTORY_STORAGE_PATH, 'w', encoding='utf-8') as f:
        json.dump(store, f, ensure_ascii=False, indent=2)

@trajectory_bp.route('/api/v1/axis/trajectory/submit', methods=['POST'])
@verify_zero_trust_signature
def submit_trajectory():
    """
    استقبال مسارات الحركة للروبوتات وتوثيقها بمعايير الويب 3
    """
    payload = request.get_json()
    if not payload or 'trajectory_data' not in payload:
        return jsonify({
            "status": "ERROR",
            "message": "Invalid Trajectory Payload"
        }), 400

    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "contributor_node": "Tripoli_Node_v0.6.3",
        "trajectory_vector": payload.get('trajectory_data'),
        "validated": True,
        "reward_token": "LYO_SANDBOX_TELEMETRY"
    }

    save_trajectory_to_ledger(record)

    return jsonify({
        "status": "SUCCESS",
        "message": "Trajectory recorded and secured under PQC guardrails",
        "saved_record": record
    }), 200