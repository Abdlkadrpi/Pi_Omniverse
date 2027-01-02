import hashlib
import hmac
import os
from flask import Blueprint, make_response, redirect, render_template, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

node_console_bp = Blueprint("node_console_bp", __name__)

COOKIE_NAME = "tripoli_node_auth"
MAX_AGE_SECONDS = 60 * 60 * 12  # 12 ساعة


def _serializer() -> URLSafeTimedSerializer:
    secret = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY") or ""
    return URLSafeTimedSerializer(secret_key=secret, salt="tripoli-node-pin-v1")


def has_valid_node_session(req) -> bool:
    secret = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")
    expected_hash = os.environ.get("TRIPOLI_NODE_PIN_SHA256", "").strip().lower()
    if not secret or not expected_hash:
        return False
    token = req.cookies.get(COOKIE_NAME, "")
    if not token:
        return False
    try:
        payload = _serializer().loads(token, max_age=MAX_AGE_SECONDS)
    except (BadSignature, SignatureExpired):
        return False
    return isinstance(payload, dict) and payload.get("node") == "tripoli"


@node_console_bp.route("/node/tripoli", methods=["GET", "POST"])
def tripoli_console():
    expected_hash = os.environ.get("TRIPOLI_NODE_PIN_SHA256", "").strip().lower()
    secret = os.environ.get("SECRET_KEY") or os.environ.get("FLASK_SECRET_KEY")

    if request.method == "POST":
        pin = (request.form.get("pin") or "").encode("utf-8")
        actual_hash = hashlib.sha256(pin).hexdigest().lower()
        if secret and expected_hash and hmac.compare_digest(actual_hash, expected_hash):
            token = _serializer().dumps({"node": "tripoli"})
            resp = make_response(redirect(url_for("node_console_bp.tripoli_console")))
            resp.set_cookie(
                COOKIE_NAME,
                token,
                max_age=MAX_AGE_SECONDS,
                httponly=True,
                secure=True,
                samesite="Strict",
            )
            return resp
        return render_template("node_pin_gate.html", error="الرقم السري غير صحيح."), 401

    if not has_valid_node_session(request):
        return render_template("node_pin_gate.html", error=None), 401

    return render_template("tripoli_ops.html")


@node_console_bp.route("/node/tripoli/logout", methods=["POST"])
def tripoli_logout():
    resp = make_response(redirect(url_for("node_console_bp.tripoli_console")))
    resp.delete_cookie(COOKIE_NAME)
    return resp
