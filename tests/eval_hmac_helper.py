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
