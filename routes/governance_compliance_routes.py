import time
import uuid
from flask import Blueprint, request, jsonify

governance_bp = Blueprint("governance_bp", __name__, url_prefix="/api/v1/governance")

PENDING_HUMAN_APPROVALS = {}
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
        PENDING_HUMAN_APPROVALS[ticket_id] = {
            "ticket_id": ticket_id,
            "pi_uid": pi_uid,
            "agent_id": agent_id,
            "scope": scope,
            "severity": severity,
            "lyo_cost": lyo_cost,
            "status": "PENDING_OWNER_APPROVAL",
            "created_at": time.time(),
        }
        return jsonify({
            "allowed": False,
            "requires_human_gate": True,
            "ticket_id": ticket_id,
            "message": "تم إيقاف التنفيذ التلقائي وإحالة الطلب لبوابة الموافقة البشرية."
        }), 202

    return jsonify({
        "allowed": True,
        "requires_human_gate": False,
        "compliance_tag": "PI_KYC_AND_UTILITY_VERIFIED",
        "message": "مسموح بالتنفيذ ضمن السقف التشغيلي."
    }), 200


@governance_bp.route("/approvals/pending", methods=["GET"])
def list_pending_approvals():
    items = [v for v in PENDING_HUMAN_APPROVALS.values() if v["status"] == "PENDING_OWNER_APPROVAL"]
    return jsonify({"count": len(items), "pending": items}), 200


@governance_bp.route("/approvals/<ticket_id>/decision", methods=["POST"])
def decide_approval(ticket_id: str):
    ticket = PENDING_HUMAN_APPROVALS.get(ticket_id)
    if not ticket:
        return jsonify({"error": "TICKET_NOT_FOUND"}), 404

    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).upper()
    if decision not in ("APPROVED", "REJECTED"):
        return jsonify({"error": "INVALID_DECISION", "expected": ["APPROVED", "REJECTED"]}), 400

    ticket["status"] = decision
    ticket["decided_at"] = time.time()
    return jsonify({"ticket_id": ticket_id, "status": decision}), 200
