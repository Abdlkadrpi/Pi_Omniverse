"""Pi Network payments blueprint: server-side approve / complete / incomplete.

Design rule: never trust what the browser sends about a payment (amount, user,
service, txid). The only source of truth is the payment object fetched from
Pi's own API with the server key.

Optional environment variables:
  PI_SERVER_API_KEY / PI_API_KEY   server API key (required, fails closed)
  PI_API_BASE_URL                  default https://api.minepi.com
  PI_MAX_PAYMENT_AMOUNT            max Pi per payment, default 10
  PI_ALLOWED_SERVICES              comma list of allowed metadata.serviceType
                                   (empty = do not restrict)
  OMNIVERSE_DB_PATH                override path of assets.db
"""
import logging
import os
import re
import sqlite3
from pathlib import Path
from contextlib import closing

import requests
from flask import Blueprint, g, jsonify, request

from pi_auth import current_pi_user
from zero_trust_shield import log_security_event

pi_bp = Blueprint("pi_payments", __name__)
log = logging.getLogger("omniverse.pi_payments")

PI_API_BASE = os.environ.get("PI_API_BASE_URL", "https://api.minepi.com").rstrip("/")
# Same file app.py uses (this module lives in routes/, app.py in its parent).
BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ASSETS_DB = (
    Path('/tmp/assets.db')
    if (os.getenv('RENDER') or (os.name != 'nt' and Path('/tmp').is_dir()))
    else (BASE_DIR / 'assets.db')
)
DB_PATH = str(
    Path(
        os.environ.get('ASSETS_DB_PATH')
        or os.environ.get('OMNIVERSE_DB_PATH')
        or os.environ.get('OMNIVERSE_ASSETS_DB')
        or DEFAULT_ASSETS_DB
    )
)
MAX_PAYMENT_PI = float(os.environ.get("PI_MAX_PAYMENT_AMOUNT", "10"))
ALLOWED_SERVICES = {
    s.strip() for s in os.environ.get("PI_ALLOWED_SERVICES", "").split(",") if s.strip()
}

PAYMENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
TXID_RE = re.compile(r"^[A-Fa-f0-9]{64}$")


class PiApiError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def _api_key():
    raw = os.environ.get("PI_SERVER_API_KEY") or os.environ.get("PI_API_KEY") or ""
    return "".join(c for c in raw if ord(c) < 128 and not c.isspace())


def _pi_call(method, path, body=None):
    key = _api_key()
    if not key:
        raise PiApiError(503, "server_api_key_missing")
    try:
        resp = requests.request(
            method,
            f"{PI_API_BASE}{path}",
            json=body,
            headers={"Authorization": f"Key {key}"},
            timeout=20,
        )
    except requests.RequestException as exc:
        log.error("Pi API unreachable: %s", exc)
        raise PiApiError(502, "pi_api_unreachable")
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        log.warning("Pi API %s %s -> %s %s", method, path, resp.status_code, str(data)[:200])
        raise PiApiError(resp.status_code, "pi_api_error")
    return data


def _get_payment(payment_id):
    return _pi_call("GET", f"/v2/payments/{payment_id}")


def _err(code, message, http):
    return jsonify({"status": "error", "code": code, "message": message}), http


def _pi_error(exc):
    if exc.status == 404:
        http = 404
    elif exc.status in (401, 403, 503):
        http = 503 if exc.code == "server_api_key_missing" else 502
    elif 400 <= exc.status < 500:
        http = 400
    else:
        http = 502
    return _err(exc.code, "تعذّر إتمام الطلب مع Pi Platform", http)


def _require_pi_session(payment=None):
    user = current_pi_user()
    pi_uid = getattr(g, "verified_pi_uid", None) or (user.get("uid") if isinstance(user, dict) else None)
    if not pi_uid:
        return None, _err("pi_auth_required", "يلزم تسجيل الدخول بحساب Pi موثق", 401)
    if payment is not None:
        payment_uid = str(payment.get("user_uid") or "").strip()
        if payment_uid and payment_uid != str(pi_uid).strip():
            log_security_event("PI_PAYMENT_UID_MISMATCH", pi_uid, f"payment_uid={payment_uid}", "CRITICAL")
            return None, _err("payment_user_mismatch", "الدفعة لا تطابق هوية المستخدم الحالية", 403)
    return str(pi_uid).strip(), None


def _clean_payment_id(value):
    value = str(value or "").strip()
    return value if PAYMENT_ID_RE.match(value) else None


def _status(payment):
    return payment.get("status") or {}


def _is_cancelled(payment):
    st = _status(payment)
    return bool(st.get("cancelled") or st.get("user_cancelled"))


def _policy_violation(payment):
    try:
        amount = float(payment.get("amount"))
    except (TypeError, ValueError):
        return "amount_invalid"
    if not (0 < amount <= MAX_PAYMENT_PI):
        return "amount_out_of_range"
    if ALLOWED_SERVICES:
        service = (payment.get("metadata") or {}).get("serviceType")
        if service not in ALLOWED_SERVICES:
            return "service_not_allowed"
    return None


def _record_completed(payment, txid):
    """Upsert using Pi's data (uid, amount), never the client's."""
    user_uid = str(payment.get("user_uid") or "unknown")
    amount = float(payment.get("amount") or 0)
    service = str((payment.get("metadata") or {}).get("serviceType") or "unknown")
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DB_PATH, timeout=5)) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO transactions (payment_id, txid, user_uid, amount, service_type, status)
                VALUES (?, ?, ?, ?, ?, 'completed')
                ON CONFLICT(payment_id) DO UPDATE SET txid = excluded.txid, status = 'completed'
                """,
                (payment["identifier"], txid, user_uid, amount, service),
            )


@pi_bp.route("/api/pi/payment/approve", methods=["POST"])
def approve_pi_payment():
    pi_uid, auth_err = _require_pi_session()
    if auth_err:
        return auth_err
    data = request.get_json(silent=True) or {}
    payment_id = _clean_payment_id(data.get("paymentId"))
    if not payment_id:
        return _err("invalid_payment_id", "معرّف الدفعة paymentId غير صالح", 400)

    try:
        payment = _get_payment(payment_id)
        _, uid_err = _require_pi_session(payment)
        if uid_err:
            return uid_err
        if _is_cancelled(payment):
            return _err("payment_cancelled", "الدفعة ملغاة", 409)
        problem = _policy_violation(payment)
        if problem:
            log.warning("payment %s rejected: %s", payment_id, problem)
            return _err(problem, "الدفعة مرفوضة وفق سياسة الخادم", 403)
        if not _status(payment).get("developer_approved"):
            _pi_call("POST", f"/v2/payments/{payment_id}/approve", {})
    except PiApiError as exc:
        return _pi_error(exc)

    return jsonify({"status": "approved", "paymentId": payment_id}), 200


@pi_bp.route("/api/pi/payment/complete", methods=["POST"])
def complete_pi_payment():
    pi_uid, auth_err = _require_pi_session()
    if auth_err:
        return auth_err
    data = request.get_json(silent=True) or {}
    payment_id = _clean_payment_id(data.get("paymentId"))
    txid = str(data.get("txid") or "").strip()
    if not payment_id:
        return _err("invalid_payment_id", "معرّف الدفعة paymentId غير صالح", 400)
    if not TXID_RE.match(txid):
        return _err("invalid_txid", "txid غير صالح", 400)

    try:
        payment = _get_payment(payment_id)
        _, uid_err = _require_pi_session(payment)
        if uid_err:
            return uid_err
        problem = _policy_violation(payment)
        if problem:
            log_security_event("PI_COMPLETE_POLICY_REJECTED", pi_uid, f"payment={payment_id} reason={problem}", "CRITICAL")
            return _err(problem, "الدفعة مرفوضة وفق سياسة الخادم", 403)
        st = _status(payment)
        if _is_cancelled(payment):
            return _err("payment_cancelled", "الدفعة ملغاة", 409)
        if not st.get("developer_approved"):
            return _err("not_approved", "الدفعة لم تُعتمد من الخادم", 409)
        pi_txid = (payment.get("transaction") or {}).get("txid")
        if pi_txid and pi_txid.lower() != txid.lower():
            log.warning("txid mismatch for %s", payment_id)
            return _err("txid_mismatch", "txid لا يطابق سجل Pi", 400)
        if not st.get("developer_completed"):
            _pi_call("POST", f"/v2/payments/{payment_id}/complete", {"txid": txid})
    except PiApiError as exc:
        return _pi_error(exc)

    try:
        _record_completed(payment, txid)
    except Exception:
        # Pi already completed; a retry is safe (idempotent) and will re-record.
        log.exception("payment %s completed on Pi but DB write failed", payment_id)
        return _err("record_failed", "اكتملت الدفعة لكن تعذّر تسجيلها، أعد المحاولة", 500)

    return jsonify({"status": "completed", "paymentId": payment_id, "txid": txid}), 200


@pi_bp.route("/api/pi/payment/incomplete", methods=["POST"])
def incomplete_pi_payment_v2():
    pi_uid, auth_err = _require_pi_session()
    if auth_err:
        return auth_err
    data = request.get_json(silent=True) or {}
    payment_id = _clean_payment_id(data.get("paymentId"))
    if not payment_id:
        return _err("invalid_payment_id", "معرّف الدفعة paymentId غير صالح", 400)

    try:
        payment = _get_payment(payment_id)
        _, uid_err = _require_pi_session(payment)
        if uid_err:
            return uid_err
        st = _status(payment)

        if _is_cancelled(payment) or st.get("developer_completed"):
            return jsonify({"status": "resolved", "paymentId": payment_id}), 200

        pi_txid = (payment.get("transaction") or {}).get("txid")
        if pi_txid:
            if not st.get("transaction_verified"):
                return jsonify({"status": "pending_verification", "paymentId": payment_id}), 202
            _pi_call("POST", f"/v2/payments/{payment_id}/complete", {"txid": pi_txid})
            try:
                _record_completed(payment, pi_txid)
            except Exception:
                log.exception("payment %s completed on Pi but DB write failed", payment_id)
                return _err("record_failed", "اكتملت الدفعة لكن تعذّر تسجيلها، أعد المحاولة", 500)
            return jsonify({"status": "resolved", "paymentId": payment_id, "txid": pi_txid}), 200

        _pi_call("POST", f"/v2/payments/{payment_id}/cancel", {})
        return jsonify({"status": "resolved", "paymentId": payment_id, "cancelled": True}), 200
    except PiApiError as exc:
        return _pi_error(exc)