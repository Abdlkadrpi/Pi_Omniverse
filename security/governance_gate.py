import hashlib
import hmac
import os
import sqlite3
import time
from contextlib import closing
from functools import wraps
from flask import jsonify, request

DEFAULT_DB_PATH = os.getenv("OMNIVERSE_GOVERNANCE_DB", "C:/Users/الريادة للحاسبات/Desktop/Omniverse_Agent_System/assets.db")
MAX_SKEW_SECONDS = int(os.getenv("OMNIVERSE_HMAC_MAX_SKEW", "60"))
NONCE_TTL_SECONDS = int(os.getenv("OMNIVERSE_NONCE_TTL", "300"))


def _init_nonce_table(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS governance_nonces (
            nonce TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL,
            created_at INTEGER NOT NULL
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_governance_nonces_exp ON governance_nonces(expires_at)"
    )


def _claim_nonce_atomic(nonce: str, now_ts: int) -> bool:
    """
    يسجل الـ Nonce ذرّياً في SQLite لمنع هجمات Replay عبر خيوط Waitress.
    يرجع True فقط إذا كان الـ Nonce جديداً وتم تسجيله؛ وإلا False (Fail-Closed).
    """
    if not nonce or len(nonce) > 128:
        return False
    expires_at = now_ts + NONCE_TTL_SECONDS
    try:
        with closing(sqlite3.connect(DEFAULT_DB_PATH, timeout=5.0)) as conn:
            _init_nonce_table(conn)
            with conn:
                conn.execute("DELETE FROM governance_nonces WHERE expires_at <= ?", (now_ts,))
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO governance_nonces (nonce, expires_at, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (nonce, expires_at, now_ts),
                )
                return cur.rowcount == 1
    except sqlite3.Error:
        return False


def _verify_hmac(raw_body: bytes, ts: str, nonce: str, signature: str, secret: str) -> bool:
    if not secret or not signature:
        return False
    msg = ts.encode("utf-8") + b"." + nonce.encode("utf-8") + b"." + raw_body
    expected = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def require_governance_gate(level: str, hmac_secret: str):
    """
    حاجز حوكمة Fail-Closed:
    - يرفض الطلب فوراً عند غياب أو انتهاء Timestamp أو تكرار Nonce أو فشل HMAC.
    """
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            ts = request.headers.get("X-Omniverse-Timestamp", "").strip()
            nonce = request.headers.get("X-Omniverse-Nonce", "").strip()
            sig = request.headers.get("X-Omniverse-Signature", "").strip()

            try:
                ts_int = int(ts)
            except (TypeError, ValueError):
                return jsonify({"status": "denied", "reason": "invalid_timestamp"}), 403

            now_ts = int(time.time())
            if abs(now_ts - ts_int) > MAX_SKEW_SECONDS:
                return jsonify({"status": "denied", "reason": "expired_request"}), 403

            raw_body = request.get_data(cache=True) or b""
            secret = hmac_secret or os.getenv("OMNIVERSE_HMAC_SECRET", "")
            if not _verify_hmac(raw_body, ts, nonce, sig, secret):
                return jsonify({"status": "denied", "reason": "invalid_hmac"}), 403

            if not _claim_nonce_atomic(nonce, now_ts):
                return jsonify({"status": "denied", "reason": "replay_detected"}), 403

            return fn(*args, **kwargs)
        return wrapper
    return decorator
