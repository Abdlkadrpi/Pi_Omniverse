import uuid
from flask import Blueprint, request, jsonify
from security.hitl_store import (
    create_hitl_ticket,
    list_pending_tickets,
    decide_hitl_ticket,
    consume_approved_ticket,
    append_audit,
)

governance_bp = Blueprint("governance_bp", __name__, url_prefix="/api/v1/governance")

ALLOWED_UTILITY_SCOPES = {"AGENT_TASK", "DATA_NOTARIZATION", "SMART_CITY_QUERY"}


@governance_bp.route("/policy-check", methods=["POST"])
def policy_check():
    data = request.get_json(silent=True) or {}
    pi_uid = data.get("pi_uid")
    kyc_verified = bool(data.get("kyc_verified", False))
    scope = str(data.get("scope", "")).upper()
    severity = str(data.get("severity", "LOW")).upper()
    lyo_cost = float(data.get("lyo_cost", 0.0))
    agent_id = data.get("agent_id", "unknown-agent")

    if not pi_uid or not kyc_verified:
        return jsonify({
            "allowed": False,
            "reason": "KYC_REQUIRED",
            "message": "الوصول لمهام الوكلاء واستخدام LYO متاح فقط لمستخدمي شبكة Pi الموثقين."
        }), 403

    if scope not in ALLOWED_UTILITY_SCOPES:
        return jsonify({
            "allowed": False,
            "reason": "INVALID_UTILITY_SCOPE",
            "message": "الإجراء خارج نطاق المنفعة الداخلية المصرّح بها لعملة LYO."
        }), 400

    if severity in ("HIGH", "CRITICAL", "FINANCIAL"):
        ticket_id = f"HITL-{uuid.uuid4().hex[:10].upper()}"
        ticket_payload = {
            "pi_uid": pi_uid,
            "agent_id": agent_id,
            "scope": scope,
            "severity": severity,
            "lyo_cost": lyo_cost,
        }
        ticket = create_hitl_ticket(ticket_id, ticket_payload)
        return jsonify({
            "allowed": False,
            "requires_human_gate": True,
            "ticket_id": ticket_id,
            "expires_at": ticket["expires_at"],
            "message": "تم إيقاف التنفيذ التلقائي وإحالة الطلب لبوابة الموافقة البشرية."
        }), 202

    append_audit({"event": "POLICY_ALLOWED", "pi_uid": pi_uid, "agent_id": agent_id, "scope": scope, "lyo_cost": lyo_cost})
    return jsonify({
        "allowed": True,
        "requires_human_gate": False,
        "compliance_tag": "PI_KYC_AND_UTILITY_VERIFIED",
        "message": "مسموح بالتنفيذ ضمن السقف التشغيلي."
    }), 200


@governance_bp.route("/approvals/pending", methods=["GET"])
def list_pending_approvals():
    items = list_pending_tickets()
    return jsonify({"count": len(items), "pending": items}), 200


@governance_bp.route("/approvals/<ticket_id>/decision", methods=["POST"])
def decide_approval(ticket_id: str):
    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).upper()
    if decision not in ("APPROVED", "REJECTED"):
        return jsonify({"error": "INVALID_DECISION", "expected": ["APPROVED", "REJECTED"]}), 400

    decided_by = str(data.get("decided_by", "owner"))
    reason = str(data.get("reason", ""))
    result = decide_hitl_ticket(ticket_id, decision, decided_by=decided_by, reason=reason)
    if not result.get("ok"):
        return jsonify({"error": result.get("error", "DECISION_FAILED"), "ticket_id": ticket_id}), result.get("code", 400)

    return jsonify({"ticket_id": ticket_id, "status": result["status"]}), 200


@governance_bp.route("/approvals/<ticket_id>/consume", methods=["POST"])
def consume_approval(ticket_id: str):
    data = request.get_json(silent=True) or {}
    payload = {
        "pi_uid": data.get("pi_uid", ""),
        "agent_id": data.get("agent_id", "unknown-agent"),
        "scope": str(data.get("scope", "")).upper(),
        "severity": str(data.get("severity", "HIGH")).upper(),
        "lyo_cost": float(data.get("lyo_cost", 0.0)),
    }
    result = consume_approved_ticket(ticket_id, payload)
    if not result.get("ok"):
        return jsonify({"error": result.get("error", "CONSUME_FAILED"), "ticket_id": ticket_id}), result.get("code", 409)

    return jsonify({"ticket_id": ticket_id, "consumed": True, "consumed_at": result["consumed_at"]}), 200
