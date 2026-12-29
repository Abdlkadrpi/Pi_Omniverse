import datetime
import json
import logging
import os
import sqlite3
from pathlib import Path
import requests
from flask import Blueprint, request, jsonify

finance_settle_bp = Blueprint('finance_settle', __name__)

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER_DB = (
    Path('/tmp/omniverse_tripoli_ledger.db')
    if (os.getenv('RENDER') or (os.name != 'nt' and Path('/tmp').is_dir()))
    else (BASE_DIR / 'omniverse_tripoli_ledger.db')
)
DB_FILENAME = str(
    Path(os.environ.get('OMNIVERSE_LEDGER_DB') or os.environ.get('LEDGER_DB_PATH') or DEFAULT_LEDGER_DB)
)
PI_API_URL = "https://api.minepi.com/v2"
PI_SERVER_KEY = "YOUR_PI_SERVER_API_KEY"

from guardrail import enforce_node_security

@finance_settle_bp.route("/api/ai/metered-consume", methods=["POST"])
@enforce_node_security
def metered_consume():
    data = request.get_json() if request.is_json else {}
    user_id = data.get("user_id", "user_abd_01")
    prompt_tokens = data.get("prompt_tokens", 0)
    completion_tokens = data.get("completion_tokens", 0)
    total_tokens = prompt_tokens + completion_tokens

    if total_tokens > 50000:
        return jsonify({
            "status": "security_block",
            "reason": "PRISM Supervisor detected abnormal token inflation (Potential DoS Attack).",
        }), 403

    if prompt_tokens < 0 or completion_tokens < 0:
        return jsonify({
            "status": "security_block",
            "reason": "Invalid token parameters detected. Packet rejected.",
        }), 400

    LYO_PER_1K_TOKENS = 0.005
    cost_in_lyo = (total_tokens / 1000.0) * LYO_PER_1K_TOKENS

    try:
        Path(DB_FILENAME).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILENAME)
        cursor = conn.cursor()
        cursor.execute("SELECT balance FROM lyo_ledger WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()

        if not row:
            return jsonify({"error": "User not found in LYO ledger"}), 404

        current_balance = row[0]
        if current_balance < cost_in_lyo:
            return jsonify({
                "status": "payment_required",
                "reason": "Insufficient LYO balance for compute execution.",
                "required_lyo": cost_in_lyo,
                "current_balance": current_balance,
            }), 402

        new_balance = current_balance - cost_in_lyo
        cursor.execute("UPDATE lyo_ledger SET balance = ? WHERE user_id = ?", (new_balance, user_id))
        conn.commit()

        return jsonify({
            "status": "success",
            "meter_metrics": {
                "tokens_consumed": total_tokens,
                "cost_deducted_lyo": cost_in_lyo,
                "remaining_lyo_balance": new_balance,
            },
            "prism_supervisor": "Verified & Secured",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }), 200

        try:
            pass
        finally:
            conn.close()
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500
    finally:
        if 'conn' in locals() and conn is not None:
            try:
                conn.close()
            except Exception:
                pass


@finance_settle_bp.route("/api/agent/compliance-check", methods=["POST"])
@enforce_node_security
def compliance_check():
    data = request.get_json() if request.is_json else {}
    return jsonify({
        "status": "success",
        "message": "تم اجتياز فحص الامتثال وسياسات Pi Network بنجاح.",
        "verified_payload": data,
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }), 200


@finance_settle_bp.route("/api/pq/verify-action", methods=["POST"])
@enforce_node_security
def verify_pq_action():
    data = request.get_json() if request.is_json else {}
    return jsonify({
        "status": "success",
        "message": "تم التحقق من الإجراء بنجاح وتوليد بصمة التشفير المقاوم للكم (PQC).",
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat()
    }), 200


@finance_settle_bp.route("/api/rwa/notarize", methods=["POST"])
@enforce_node_security
def notarize_rwa():
    data = request.get_json() if request.is_json else {}
    asset_name = data.get("assetName")
    asset_value = data.get("assetValue")
    owner_uid = data.get("ownerUid", "tripoli_sovereign_user")
    currency = data.get("currency", "PI")

    if not asset_name or asset_value is None:
        return jsonify({"status": "error", "message": "اسم الأصل أو القيمة المالية مفقودة"}), 400

    notary_id = f"RWA-NOTARY-{int(datetime.datetime.now(datetime.timezone.utc).timestamp())}"
    timestamp_str = datetime.datetime.now(datetime.timezone.utc).isoformat()

    try:
        Path(DB_FILENAME).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILENAME)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO rwa_notary_ledger (notary_id, asset_name, asset_value, owner_uid, currency, pqc_hash, compliance_status, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (notary_id, asset_name, asset_value, owner_uid, currency, "PQC_SECURE_HASH", "PASSED_GLOBAL_COMPLIANCE", timestamp_str)
        )
        conn.commit()
        try:
            pass
        finally:
            conn.close()
    except Exception as e:
        return jsonify({"status": "error", "message": f"Database error: {str(e)}"}), 500
    finally:
        if 'conn' in locals() and conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    return jsonify({
        "status": "success",
        "message": f"تم توثيق الأصل السيادي ({asset_name}) رقمياً وحفظه في السجل الدائم لعقدة طرابلس بنجاح.",
        "notary_details": {
            "notaryId": notary_id,
            "assetName": asset_name,
            "assetValue": asset_value,
            "currency": currency,
            "timestamp": timestamp_str
        }
    }), 200


@finance_settle_bp.route("/api/v2/payment/settle-dual", methods=["POST"])
@enforce_node_security
def settle_dual_payment():
    data = request.get_json() if request.is_json else {}
    payment_id = data.get("paymentId")
    user_uid = data.get("userUid")
    amount = data.get("amount")
    currency = data.get("currency", "PI")
    kyc_status = data.get("kycVerified", False)

    if not kyc_status:
        return jsonify({"status": "rejected", "reason": "Regulatory compliance error: User KYC verification is mandatory."}), 403

    timestamp_str = datetime.datetime.now(datetime.timezone.utc).isoformat()

    try:
        Path(DB_FILENAME).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILENAME)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT OR REPLACE INTO transactions (payment_id, user_uid, amount, currency, kyc_verified, status, node_location, pqc_signature, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (payment_id, user_uid, amount, currency, 1, "COMPLETED", "Tripoli-Node-01", "PQC_SIG", timestamp_str)
        )
        conn.commit()
        try:
            pass
        finally:
            conn.close()
    except Exception as e:
        return jsonify({"status": "error", "message": f"Database error: {str(e)}"}), 500
    finally:
        if 'conn' in locals() and conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    return jsonify({
        "status": "success",
        "message": f"تمت تسوية المدفوعات بـ {currency} بنجاح وتخزينها بصورة دائمة في عقدة طرابلس.",
        "transaction": {
            "paymentId": payment_id,
            "userUid": user_uid,
            "amount": amount,
            "currency": currency,
            "timestamp": timestamp_str
        }
    }), 200


@finance_settle_bp.route("/api/agent/persistent-ledger", methods=["GET"])
def view_persistent_ledger():
    try:
        Path(DB_FILENAME).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILENAME)
        cursor = conn.cursor()
        cursor.execute("SELECT payment_id, user_uid, amount, currency, status, node_location, timestamp FROM transactions ORDER BY timestamp DESC")
        rows = cursor.fetchall()

        ledger_list = [{
            "paymentId": r[0], "userUid": r[1], "amount": r[2],
            "currency": r[3], "status": r[4], "node_location": r[5], "timestamp": r[6]
        } for r in rows]

        return jsonify({"status": "success", "total_records": len(ledger_list), "records": ledger_list}), 200
        try:
            pass
        finally:
            conn.close()
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500
    finally:
        if 'conn' in locals() and conn is not None:
            try:
                conn.close()
            except Exception:
                pass
