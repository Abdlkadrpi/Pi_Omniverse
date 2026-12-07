"""Real Pi-verified login for Omniverse.

Flow:
  1. The browser calls Pi.authenticate() and gets an accessToken from Pi.
  2. It POSTs that accessToken to /api/auth/pi.
  3. The server asks Pi (GET /v2/me) who the token belongs to. Pi answers with
     the real uid/username, so the client cannot lie about identity.
  4. The server returns its own signed, expiring token. The browser sends it as
     "Authorization: Bearer <token>" on later requests.

Environment variables:
  OMNIVERSE_AUTH_SECRET   random string, at least 32 chars (required)
  ADMIN_PI_UIDS           comma separated Pi uids allowed to use admin routes
  OMNIVERSE_TOKEN_MAX_AGE token lifetime in seconds (default 3600)
  PI_API_BASE_URL         default https://api.minepi.com

Fails closed: without OMNIVERSE_AUTH_SECRET nobody can log in.
"""
import logging
import os

import requests
from flask import Blueprint, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

auth_bp = Blueprint("pi_auth", __name__)
log = logging.getLogger("omniverse.pi_auth")

PI_API_BASE = os.environ.get("PI_API_BASE_URL", "https://api.minepi.com").rstrip("/")
TOKEN_MAX_AGE = int(os.environ.get("OMNIVERSE_TOKEN_MAX_AGE", "3600"))
_SALT = "omniverse-pi-auth-v1"


def _validate_config():
    secret = os.environ.get("OMNIVERSE_AUTH_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError(
            "OMNIVERSE_AUTH_SECRET must be at least 32 characters long"
        )
    if len(set(secret)) < 20:
        raise RuntimeError(
            "OMNIVERSE_AUTH_SECRET must contain at least 20 distinct characters"
        )
    if TOKEN_MAX_AGE <= 0:
        raise RuntimeError("OMNIVERSE_TOKEN_MAX_AGE must be greater than 0")


_validate_config()


def _serializer():
    return URLSafeTimedSerializer(
        os.environ["OMNIVERSE_AUTH_SECRET"], salt=_SALT
    )


def admin_uids():
    raw = os.environ.get("ADMIN_PI_UIDS", "")
    return {u.strip() for u in raw.split(",") if u.strip()}


def current_pi_user():
    """Return {"uid", "username", "is_admin"} for a valid bearer token, else None."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        data = _serializer().loads(header[7:].strip(), max_age=TOKEN_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    uid = data.get("uid") if isinstance(data, dict) else None
    if not uid:
        return None
    return {
        "uid": str(uid),
        "username": str(data.get("u", "")),
        "is_admin": str(uid) in admin_uids(),
    }


@auth_bp.route("/api/auth/pi", methods=["POST"])
def pi_login():
    body = request.get_json(silent=True) or {}
    access_token = body.get("accessToken")
    if not isinstance(access_token, str) or not (10 <= len(access_token) <= 4096):
        return jsonify({"status": "error", "message": "invalid_access_token"}), 400

    try:
        resp = requests.get(
            f"{PI_API_BASE}/v2/me",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
    except requests.RequestException as exc:
        log.warning("Pi /v2/me unreachable: %s", exc)
        return jsonify({"status": "error", "message": "pi_unreachable"}), 502

    if resp.status_code != 200:
        return jsonify({"status": "error", "message": "pi_rejected_token"}), 401

    try:
        me = resp.json()
    except ValueError:
        me = {}
    uid = me.get("uid")
    username = str(me.get("username") or "")
    if not uid:
        return jsonify({"status": "error", "message": "pi_rejected_token"}), 401

    return jsonify({
        "status": "success",
        "token": _serializer().dumps({"uid": str(uid), "u": username}),
        "uid": str(uid),
        "username": username,
        "is_admin": str(uid) in admin_uids(),
        "expires_in": TOKEN_MAX_AGE,
    }), 200
