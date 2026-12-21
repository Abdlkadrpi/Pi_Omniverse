import hashlib
import importlib
import json
import os
from typing import Any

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


def _parse_float_env(name: str, default: float) -> float:
    raw = os.environ.get(name, str(default)).strip()
    try:
        return float(raw)
    except ValueError:
        return default


def _resolve_high_risk_action_type(human_gate) -> str:
    high_risk = getattr(human_gate, "HIGH_RISK_ACTIONS", None)
    if isinstance(high_risk, (set, frozenset, list, tuple)) and high_risk:
        for preferred in (
            "POLICY_SPENDING_ESCALATION",
            "HIGH_VALUE_TRANSFER",
            "TREASURY_SPEND",
            "SOVEREIGN_PAYOUT",
        ):
            if preferred in high_risk:
                return preferred
        return sorted(high_risk)[0]
    return "POLICY_SPENDING_ESCALATION"


def _compute_policy_digest(payload: dict[str, Any], decision: dict[str, Any]) -> str:
    canonical = json.dumps(
        {
            "idempotency_key": payload.get("idempotency_key", ""),
            "agent_id": payload.get("agent_id", ""),
            "actor_pi_uid": payload.get("actor_pi_uid", ""),
            "asset": payload.get("asset", "OUSD"),
            "amount": payload.get("amount", 0.0),
            "compute_units": payload.get("compute_units", 0.0),
            "destination": payload.get("destination", ""),
            "decision": decision.get("decision", ""),
            "reason": decision.get("reason", ""),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    try:
        human_gate = importlib.import_module("sovereign_human_gate")
        if hasattr(human_gate, "compute_pq_resilient_digest"):
            return str(human_gate.compute_pq_resilient_digest(canonical))
    except Exception:
        pass

    return hashlib.sha256(canonical).hexdigest()


def _escalate_to_human_gate(
    payload: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    """يربط PENDING_HUMAN_APPROVAL بـ enforce_human_gate في sovereign_human_gate.py."""
    try:
        human_gate = importlib.import_module("sovereign_human_gate")
    except Exception as exc:
        raise RuntimeError("SovereignHumanGate module unavailable") from exc

    if not hasattr(human_gate, "enforce_human_gate"):
        raise RuntimeError("enforce_human_gate missing in sovereign_human_gate")

    if hasattr(human_gate, "init_sovereign_security_db"):
        human_gate.init_sovereign_security_db()

    action_type = _resolve_high_risk_action_type(human_gate)
    digest = _compute_policy_digest(payload, decision)
    agent_id = str(payload.get("agent_id", "")).strip() or "unknown-agent"
    human_payload = {
        "idempotency_key": payload.get("idempotency_key", ""),
        "actor_pi_uid": payload.get("actor_pi_uid", ""),
        "asset": payload.get("asset", "OUSD"),
        "amount": payload.get("amount", 0.0),
        "compute_units": payload.get("compute_units", 0.0),
        "destination": payload.get("destination", ""),
        "reason": decision.get("reason", "POLICY_THRESHOLD_EXCEEDED"),
        "policy_digest": digest,
        "status": "PENDING_HUMAN_APPROVAL",
        "gate_receipt_hmac": decision.get("receipt_hmac") or decision.get("hmac"),
    }

    record = human_gate.enforce_human_gate(action_type, agent_id, human_payload)
    if not isinstance(record, dict):
        raise RuntimeError("Invalid response from enforce_human_gate")

    if record.get("status") == "AUTO_APPROVED_LOW_RISK":
        raise RuntimeError("Action type rejected by HIGH_RISK_ACTIONS check")

    record.setdefault("action_type", action_type)
    record.setdefault("policy_digest", digest)
    return record


@policy_bp.post("/evaluate")
def evaluate_spend():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "INVALID_JSON_PAYLOAD"}), 400

    cfg = PolicyConfig(
        max_tx_amount=_parse_float_env("POLICY_MAX_TX_AMOUNT", 50.0),
        daily_limit=_parse_float_env("POLICY_DAILY_LIMIT", 250.0),
        lyo_burn_per_unit=_parse_float_env("POLICY_LYO_PER_UNIT", 0.01),
        require_kyc=os.environ.get("POLICY_REQUIRE_KYC", "true").strip().lower() == "true",
    )
    allowlist = tuple(
        x.strip()
        for x in os.environ.get("POLICY_ALLOWLIST", "").split(",")
        if x.strip()
    )

    try:
        gate = get_gate()
        amount = float(data.get("amount", 0.0))
        compute_units = float(data.get("compute_units", 0.0))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "INVALID_NUMERIC_FIELDS"}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503

    normalized_payload = {
        "idempotency_key": str(data.get("idempotency_key", "")).strip(),
        "agent_id": str(data.get("agent_id", "")).strip(),
        "actor_pi_uid": str(data.get("actor_pi_uid", "")).strip(),
        "kyc_verified": bool(data.get("kyc_verified", False)),
        "asset": str(data.get("asset", "OUSD")).strip(),
        "amount": amount,
        "compute_units": compute_units,
        "destination": str(data.get("destination", "")).strip(),
    }

    try:
        result = gate.evaluate_and_stage(
            idempotency_key=normalized_payload["idempotency_key"],
            agent_id=normalized_payload["agent_id"],
            actor_pi_uid=normalized_payload["actor_pi_uid"],
            kyc_verified=normalized_payload["kyc_verified"],
            asset=normalized_payload["asset"],
            amount=normalized_payload["amount"],
            compute_units=normalized_payload["compute_units"],
            destination=normalized_payload["destination"],
            allowlisted_destinations=allowlist,
            config=cfg,
        )
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503

    decision = result.get("decision")

    if decision == "DENIED":
        return jsonify({"ok": False, "policy": result}), 403

    if decision == "PENDING_HUMAN_APPROVAL":
        try:
            approval_record = _escalate_to_human_gate(normalized_payload, result)
        except Exception as exc:
            return jsonify({
                "ok": False,
                "policy": result,
                "error": "HUMAN_GATE_UNAVAILABLE",
                "detail": str(exc),
            }), 503

        return jsonify({
            "ok": False,
            "policy": result,
            "human_approval": approval_record,
        }), 202

    if decision == "APPROVED_EXECUTED":
        return jsonify({"ok": True, "policy": result}), 200

    # أي حالة غير متوقعة تُغلق بأمان (Fail-closed)
    return jsonify({
        "ok": False,
        "policy": result,
        "error": "UNEXPECTED_POLICY_DECISION",
    }), 409
