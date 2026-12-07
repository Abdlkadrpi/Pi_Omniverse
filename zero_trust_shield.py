import os
import re
import time
import hmac
import math
import hashlib
import sqlite3
import logging
from functools import wraps
from collections import defaultdict
from flask import request, jsonify, g

from pi_auth import current_pi_user

# Security audit log: written to a file when possible and also propagated to the
# application's root logger, so events show up in Render's Logs as well.
_audit = logging.getLogger("omniverse.security_audit")
_audit.setLevel(logging.INFO)
if not any(getattr(h, "_omni_audit", False) for h in _audit.handlers):
    try:
        _fh = logging.FileHandler("security_audit_immutable.log", encoding="utf-8")
        _fh.setFormatter(logging.Formatter("%(asctime)s | %(levelname)s | %(message)s"))
        _fh._omni_audit = True
        _audit.addHandler(_fh)
    except OSError:
        pass

# Hard switches (read only from environment variables, never written in code)
MASTER_KILL_SWITCH = os.getenv("OMNIVERSE_EMERGENCY_LOCKDOWN", "false").lower() == "true"
SOVEREIGN_HMAC_SECRET = os.getenv("SOVEREIGN_HMAC_SECRET")
if not SOVEREIGN_HMAC_SECRET:
    raise RuntimeError("FATAL: SOVEREIGN_HMAC_SECRET environment variable is not set.")
SOVEREIGN_HMAC_SECRET = SOVEREIGN_HMAC_SECRET.encode("utf-8")

# Rate limits (in-memory, per process)
RATE_LIMIT_WINDOW = 60  # seconds
MAX_REQUESTS_PER_IP = 30
MAX_LYO_TX_PER_USER = 5
ip_request_log = defaultdict(list)
user_tx_log = defaultdict(list)

# Circuit breaker for a single LYO operation
MAX_SINGLE_LYO_AMOUNT = float(os.getenv("MAX_SINGLE_LYO_AMOUNT", "500.0"))

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _safe(value, limit=200):
    """Strip control characters so request data cannot forge log lines."""
    return _CONTROL_CHARS.sub(" ", str(value))[:limit]


def _clean_old_timestamps(records, window):
    now = time.time()
    return [t for t in records if now - t < window]


def log_security_event(event_type, actor_id, details, severity="WARNING"):
    ip = request.headers.get("X-Forwarded-For", request.remote_addr)
    entry = (
        f"EVENT={_safe(event_type)} | ACTOR={_safe(actor_id)} | IP={_safe(ip)} | "
        f"PATH={_safe(request.path)} | DETAILS={_safe(details)}"
    )
    if severity == "CRITICAL":
        _audit.critical(entry)
    else:
        _audit.warning(entry)


def verify_hmac_signature(payload_bytes, provided_signature):
    """Cryptographic check that the request body was not modified in transit."""
    if not SOVEREIGN_HMAC_SECRET or not provided_signature:
        return False
    expected = hmac.new(SOVEREIGN_HMAC_SECRET, payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided_signature)


def sovereign_zero_trust_guard(require_kyc=True, is_lyo_financial=False,
                               require_sovereign_sig=False, require_admin=False):
    """
    Zero-trust guard.

    Identity now comes ONLY from a server-signed token issued after Pi itself
    confirmed the user (see pi_auth.py). Client headers such as X-Pi-UID or
    X-Pi-KYC-Verified are ignored.

    require_kyc  -> a verified Pi session is required. Pi's API does not expose
                    the user's KYC status to apps, so true KYC enforcement needs
                    a server-side allow-list that you maintain.
    require_admin -> the session's uid must be listed in ADMIN_PI_UIDS.
    """
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            # 1. Emergency lockdown
            if MASTER_KILL_SWITCH:
                log_security_event("EMERGENCY_LOCKDOWN_BLOCK", "SYSTEM", "Blocked during lockdown", "CRITICAL")
                return jsonify({"status": "locked", "error": "System in sovereign maintenance lockdown"}), 503

            ip = request.headers.get("X-Forwarded-For", request.remote_addr)
            now = time.time()

            # 2. IP rate limiting
            ip_request_log[ip] = _clean_old_timestamps(ip_request_log[ip], RATE_LIMIT_WINDOW)
            if len(ip_request_log[ip]) >= MAX_REQUESTS_PER_IP:
                log_security_event("AI_FLOOD_DETECTED", "ANONYMOUS", f"Exceeded {MAX_REQUESTS_PER_IP} req/min")
                return jsonify({"error": "Rate limit exceeded. Automated behavior blocked."}), 429
            ip_request_log[ip].append(now)

            # 3. Identity (verified by Pi, signed by this server)
            user = current_pi_user()
            pi_uid = user["uid"] if user else None

            if (require_kyc or require_admin or is_lyo_financial) and not user:
                log_security_event("UNAUTHENTICATED_ACCESS", "NONE", "Missing or invalid session token")
                return jsonify({"error": "Pi Network authentication required"}), 401

            if require_admin and not user["is_admin"]:
                log_security_event("ADMIN_ACCESS_DENIED", pi_uid, "Non-admin user hit an admin route", "CRITICAL")
                return jsonify({"error": "Administrator access required"}), 403

            # 4. Cryptographic signature for sovereign / agent operations
            if require_sovereign_sig:
                sig = request.headers.get("X-Sovereign-Signature", "")
                if not verify_hmac_signature(request.get_data(), sig):
                    log_security_event("INVALID_HMAC_SIGNATURE", pi_uid or "UNKNOWN", "Tampered or unsigned payload", "CRITICAL")
                    return jsonify({"error": "Invalid cryptographic signature"}), 401

            # 5. Financial circuit breaker for LYO
            if is_lyo_financial:
                if not pi_uid:
                    log_security_event("UNAUTHENTICATED_LYO_TX", "NONE", "Missing verified pi_uid for LYO transaction", "CRITICAL")
                    return jsonify({"error": "Verified Pi identity required for LYO financial operations"}), 401
                user_tx_log[pi_uid] = _clean_old_timestamps(user_tx_log[pi_uid], RATE_LIMIT_WINDOW)
                if len(user_tx_log[pi_uid]) >= MAX_LYO_TX_PER_USER:
                    log_security_event("LYO_VELOCITY_BREACH", pi_uid, "Too many LYO transactions/min", "CRITICAL")
                    return jsonify({"error": "Transaction velocity limit exceeded"}), 429

                data = request.get_json(silent=True) or {}
                try:
                    amount = float(data.get("amount", 0))
                except (TypeError, ValueError):
                    amount = 0.0
                if not math.isfinite(amount) or amount <= 0 or amount > MAX_SINGLE_LYO_AMOUNT:
                    log_security_event("LYO_CIRCUIT_BREAKER", pi_uid, f"Blocked abnormal amount: {amount}", "CRITICAL")
                    return jsonify({"error": f"Amount violates single-transaction safety cap ({MAX_SINGLE_LYO_AMOUNT} LYO)"}), 400

                user_tx_log[pi_uid].append(now)

            g.verified_pi_uid = pi_uid
            g.verified_pi_username = user["username"] if user else None
            g.is_admin = bool(user and user["is_admin"])
            return f(*args, **kwargs)
        return wrapped
    return decorator
