import os
from flask import Blueprint, jsonify, request
from services.policy_spending_gate import PolicyConfig, PolicySpendingGate

policy_bp = Blueprint("policy_gate", __name__, url_prefix="/api/v1/policy")

_gate: PolicySpendingGate | None = None


def get_gate() -> PolicySpendingGate:
    global _gate
    if _gate is None:
        db_path = os.environ.get(
            "OMNIVERSE_LEDGER_DB",
            "omniverse_tripoli_ledger.db",
        )
        _gate = PolicySpendingGate(db_path=db_path)
    return _gate


@policy_bp.post("/evaluate")
def evaluate_spend():
    data = request.get_json(silent=True) or {}
    cfg = PolicyConfig(
        max_tx_amount=float(os.environ.get("POLICY_MAX_TX_AMOUNT", "50.0")),
        daily_limit=float(os.environ.get("POLICY_DAILY_LIMIT", "250.0")),
        lyo_burn_per_unit=float(os.environ.get("POLICY_LYO_PER_UNIT", "0.01")),
        require_kyc=os.environ.get("POLICY_REQUIRE_KYC", "true").lower() == "true",
    )
    allowlist = tuple(
        x.strip()
        for x in os.environ.get("POLICY_ALLOWLIST", "").split(",")
        if x.strip()
    )
    try:
        gate = get_gate()
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503

    result = gate.evaluate_and_stage(
        idempotency_key=str(data.get("idempotency_key", "")).strip(),
        agent_id=str(data.get("agent_id", "")).strip(),
        actor_pi_uid=str(data.get("actor_pi_uid", "")).strip(),
        kyc_verified=bool(data.get("kyc_verified", False)),
        asset=str(data.get("asset", "OUSD")).strip(),
        amount=float(data.get("amount", 0.0)),
        compute_units=float(data.get("compute_units", 0.0)),
        destination=str(data.get("destination", "")).strip(),
        allowlisted_destinations=allowlist,
        config=cfg,
    )
    status_code = 200 if result.get("decision") == "APPROVED_EXECUTED" else 202
    if result.get("decision") == "DENIED":
        status_code = 403
    return jsonify({"ok": status_code == 200, "policy": result}), status_code
