import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

BASE_URL = "http://127.0.0.1:10000"
SUBMIT_URL = f"{BASE_URL}/api/v1/eval/submit"
DECIDE_URL = f"{BASE_URL}/api/v1/eval/founder/decide"

DB_PATH = os.environ.get(
    "OMNIVERSE_LEDGER_DB",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "omniverse_tripoli_ledger.db"),
)

SECRET = (
    os.environ.get("SOVEREIGN_HMAC_SECRET")
    or os.environ.get("TRIPOLI_NODE_HMAC_SECRET")
    or ""
)

if not SECRET:
    raise RuntimeError(
        "يجب ضبط SOVEREIGN_HMAC_SECRET أو TRIPOLI_NODE_HMAC_SECRET قبل تشغيل السكربت."
    )

# القرار الافتراضي يمكن تمريره من سطر الأوامر: FOUNDER_APPROVED أو REJECTED
DECISION = sys.argv[1].strip().upper() if len(sys.argv) > 1 else "REJECTED"
QUALITY_RATING = int(sys.argv[2]) if len(sys.argv) > 2 else 2

if DECISION not in ("FOUNDER_APPROVED", "REJECTED"):
    raise RuntimeError("القرار يجب أن يكون FOUNDER_APPROVED أو REJECTED.")


def signed_post(url: str, data_dict: dict) -> tuple[int, dict]:
    raw_body = json.dumps(data_dict, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    timestamp = str(int(time.time()))
    signing_input = f"{timestamp}.".encode("utf-8") + raw_body
    signature_hex = hmac.new(
        SECRET.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).hexdigest()

    headers = {
        "Content-Type": "application/json",
        "X-Omniverse-Timestamp": timestamp,
        "X-Omniverse-Signature": signature_hex,
    }
    req = urllib.request.Request(url, data=raw_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw_resp = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw_resp) if raw_resp else {}
    except urllib.error.HTTPError as e:
        raw_err = e.read().decode("utf-8", errors="replace")
        print(f"<- خطأ HTTP {e.code} من {url}: {raw_err}")
        raise SystemExit(1)


# 1) إرسال تقييم منخفض الثقة
low_conf_payload = {
    "agent_id": "tripoli_low_conf_agent",
    "pi_uid": "u_tripoli_01",
    "task_category": "sovereign_execution",
    "prompt": "Execute high-impact action with uncertain model confidence.",
    "output": "Uncertain output requiring founder review.",
    "confidence_score": 0.42,
}

print("1) إرسال تقييم منخفض الثقة (confidence_score=0.42)...")
status_code, submit_resp = signed_post(SUBMIT_URL, low_conf_payload)
print(f"   <- HTTP {status_code}: {submit_resp}")

eval_id = submit_resp.get("eval_id")
if not eval_id:
    raise RuntimeError("لم يُرجع الخادم eval_id في استجابة /submit.")

# 2) تمرير قرار المؤسس على التقييم
decide_payload = {
    "eval_id": eval_id,
    "decision": DECISION,
    "quality_rating": QUALITY_RATING,
}

print(f"\n2) تمرير قرار المؤسس [{DECISION}] للسجل [{eval_id}] (quality_rating={QUALITY_RATING})...")
decide_status, decide_resp = signed_post(DECIDE_URL, decide_payload)
print(f"   <- HTTP {decide_status}: {decide_resp}")

# 3) التحقق من الحالة النهائية في قاعدة البيانات
if os.path.exists(DB_PATH):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    row = cur.execute(
        """
        SELECT eval_id, agent_id, task_category, confidence_score,
               status, reviewer_uid, quality_rating, created_at, updated_at
        FROM agent_evaluations
        WHERE eval_id = ?
        """,
        (eval_id,),
    ).fetchone()
    conn.close()

    print("\n3) السجل النهائي في [agent_evaluations]:")
    print(dict(row) if row else "لم يُعثر على السجل.")
