import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
import uuid

BASE_URL = os.getenv("OMNIVERSE_LOCAL_URL", "http://127.0.0.1:5000")
SECRET = os.getenv("OMNIVERSE_HMAC_SECRET", "")  # ضع السر في البيئة محلياً فقط


def send_json(path: str, payload: dict, extra_headers: dict | None = None) -> tuple[int, str]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(f"{BASE_URL}{path}", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")[:300]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")[:300]
    except Exception as e:
        return -1, str(e)[:300]


def sign(ts: str, nonce: str, payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"))
    msg = f"{ts}.{nonce}.{raw}".encode("utf-8")
    return hmac.new(SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def main() -> None:
    report = {"base_url": BASE_URL, "timestamp_utc": int(time.time()), "checks": []}

    # 1) طلب غير موقع على /api/auth/pi
    status, body = send_json("/api/auth/pi", {})
    report["checks"].append({"name": "auth_pi_unsigned", "status": status, "pass": status in (400, 401, 403), "sample": body})

    # 2) طلب غير موقع على /api/v1/agent/execute
    status, body = send_json("/api/v1/agent/execute", {"task": "ping"})
    report["checks"].append({"name": "agent_execute_unsigned", "status": status, "pass": status in (400, 401, 403), "sample": body})

    # 3) اختبار Replay إذا توفر السر المحلي
    if SECRET:
        ts = str(int(time.time()))
        nonce = str(uuid.uuid4())
        payload = {"task": "health_probe", "dry_run": True}
        sig = sign(ts, nonce, payload)
        headers = {"X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": sig}

        s1, b1 = send_json("/api/v1/agent/execute", payload, headers)
        s2, b2 = send_json("/api/v1/agent/execute", payload, headers)
        report["checks"].append({
            "name": "replay_test",
            "first_status": s1,
            "second_status": s2,
            "pass": s2 in (400, 401, 403, 409, 429),
            "first_sample": b1,
            "second_sample": b2,
        })
    else:
        report["checks"].append({"name": "replay_test", "skipped": True, "reason": "OMNIVERSE_HMAC_SECRET not set"})

    out_path = "logs/replay_hmac_report.json"
    os.makedirs("logs", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
