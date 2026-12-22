import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
import uuid


def build_eval_submit_headers(
    payload,
    hmac_secret: str,
    *,
    timestamp=None,
    nonce=None,
    include_nonce_in_sig: bool = False,
    extra_headers=None,
):
    """يبني الحمولة المضغوطة وترويسات HMAC-SHA256 لـ /api/v1/eval/submit."""
    if not hmac_secret:
        raise ValueError("Missing TRIPOLI_NODE_HMAC_SECRET")

    if isinstance(payload, bytes):
        body_bytes = payload
    elif isinstance(payload, str):
        body_bytes = payload.encode("utf-8")
    else:
        body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    ts_str = str(int(time.time()) if timestamp is None else timestamp)
    nonce_str = (nonce or str(uuid.uuid4())).strip()

    signing_input = (
        f"{ts_str}.{nonce_str}.".encode("utf-8") + body_bytes
        if include_nonce_in_sig
        else f"{ts_str}.".encode("utf-8") + body_bytes
    )
    signature = hmac.new(
        hmac_secret.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).hexdigest()

    headers = {
        "Content-Type": "application/json",
        "X-Omniverse-Timestamp": ts_str,
        "X-Omniverse-Nonce": nonce_str,
        "X-Omniverse-Signature": signature,
    }
    if include_nonce_in_sig:
        headers["X-Omniverse-Nonce-Signed"] = "1"
    if extra_headers:
        headers.update(extra_headers)

    return body_bytes, headers


def post_eval_submit(
    base_url: str,
    payload: dict,
    hmac_secret: str,
    *,
    timeout: int = 30,
    timestamp=None,
    nonce=None,
    include_nonce_in_sig: bool = False,
):
    """يرسل طلباً موقعاً إلى /api/v1/eval/submit ويعيد (status_code, response_text)."""
    body_bytes, headers = build_eval_submit_headers(
        payload,
        hmac_secret,
        timestamp=timestamp,
        nonce=nonce,
        include_nonce_in_sig=include_nonce_in_sig,
    )
    url = f"{base_url.rstrip('/')}/api/v1/eval/submit"
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def load_tripoli_hmac_secret(env_file: str = ".env.sovereign") -> str:
    """يقرأ TRIPOLI_NODE_HMAC_SECRET من .env.sovereign أولاً لتفادي بقايا بيئة النظام."""
    import os
    import pathlib

    if os.getenv("OMNIVERSE_USE_OS_SECRET", "").strip() == "1":
        val = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").strip()
        if val:
            return val

    p = pathlib.Path(env_file)
    if p.exists():
        for line in p.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == "TRIPOLI_NODE_HMAC_SECRET":
                    return v.strip().strip('"').strip("'")
    return os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").strip()


def build_hmac_headers(
    payload,
    hmac_secret: str,
    *,
    timestamp=None,
    nonce=None,
    include_nonce_in_sig: bool = False,
    extra_headers=None,
):
    """يبني الحمولة وترويسات HMAC-SHA256 لأي مسار يعتمد بروتوكول العقدة."""
    return build_eval_submit_headers(
        payload,
        hmac_secret,
        timestamp=timestamp,
        nonce=nonce,
        include_nonce_in_sig=include_nonce_in_sig,
        extra_headers=extra_headers,
    )


def send_signed_request(
    base_url: str,
    path: str,
    hmac_secret: str,
    *,
    method: str = "POST",
    payload=None,
    timeout: int = 30,
    timestamp=None,
    nonce=None,
    include_nonce_in_sig: bool = False,
    extra_headers=None,
):
    """يرسل طلباً موقعاً إلى أي مسار على العقدة ويعيد (status_code, response_text)."""
    body_bytes = b"" if payload is None else None
    if payload is None:
        _, headers = build_hmac_headers(
            b"",
            hmac_secret,
            timestamp=timestamp,
            nonce=nonce,
            include_nonce_in_sig=include_nonce_in_sig,
            extra_headers=extra_headers,
        )
    else:
        body_bytes, headers = build_hmac_headers(
            payload,
            hmac_secret,
            timestamp=timestamp,
            nonce=nonce,
            include_nonce_in_sig=include_nonce_in_sig,
            extra_headers=extra_headers,
        )

    url = f"{base_url.rstrip('/')}/{path.lstrip('/')}"
    data = body_bytes if method.upper() in ("POST", "PUT", "PATCH") else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
