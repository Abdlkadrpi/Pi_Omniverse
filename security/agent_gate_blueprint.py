from __future__ import annotations

import os
from flask import Blueprint, jsonify, request
from .agent_execution_gate import ActionTier, ExecutionIntent, GateDecision, SovereignExecutionGate

agent_gate_bp = Blueprint("agent_gate", __name__, url_prefix="/api/v1/agent-gate")
_db_path = os.environ.get("OMNIVERSE_LEDGER_DB", "omniverse_tripoli_ledger.db")
_gate = SovereignExecutionGate(db_path=_db_path)


@agent_gate_bp.post("/submit")
def submit_agent_intent():
    data = request.get_json(silent=True) or {}
    try:
        intent = ExecutionIntent(
            intent_id=str(data["intent_id"]),
            agent_id=str(data["agent_id"]),
            pi_uid=str(data["pi_uid"]),
            kyc_verified=bool(data.get("kyc_verified", False)),
            tier=ActionTier(str(data["tier"])),
            action=str(data["action"]),
            payload=dict(data.get("payload") or {}),
            timestamp=int(data["timestamp"]),
            nonce=str(data["nonce"]),
            lyo_fee_estimate=float(data.get("lyo_fee_estimate", 0.0)),
        )
        signature = str(data["signature"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"ok": False, "error": "malformed_intent_schema"}), 400

    decision, reason = _gate.evaluate_and_route(intent, signature)
    status_code = (
        200
        if decision == GateDecision.ALLOW_DIRECT
        else (202 if decision == GateDecision.REQUIRE_HUMAN_APPROVAL else 403)
    )
    return jsonify({"ok": decision != GateDecision.DENY, "decision": decision.value, "reason": reason}), status_code
