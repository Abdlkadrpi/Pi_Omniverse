import os
import hmac
import hashlib
import json
import time
import urllib.request
import urllib.error

BASE_URL = os.getenv("TRIPOLI_NODE_URL", "http://127.0.0.1:10000").rstrip("/")
SECRET = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").encode("utf-8")

if not SECRET:
    raise SystemExit("خطأ: متغير البيئة TRIPOLI_NODE_HMAC_SECRET غير مضبوط.")

payload_obj = {
    "agent_id": "tripoli_indicator_test_agent",
    "pi_uid": "u_tripoli_01",
    "task_category": "grid_telemetry_check",
    "prompt": "Verify temporary indicator behavior for pending evaluations",
    "output": "Low-confidence sample output requiring human review",
    "confidence_score": 0.38,
    "lyo_fee": 0.0,
    "is_sovereign_action": False,
}

raw_body = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")
timestamp = str(int(time.time()))
signing_input = f"{timestamp}.".encode("utf-8") + raw_body
signature = hmac.new(SECRET, signing_input, hashlib.sha256).hexdigest()

req = urllib.request.Request(
    f"{BASE_URL}/api/v1/eval/submit",
    data=raw_body,
    method="POST",
    headers={
        "Content-Type": "application/json",
        "X-Omniverse-Timestamp": timestamp,
        "X-Omniverse-Signature": signature,
    },
)

try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        created = json.loads(resp.read().decode("utf-8"))
        print("تم إنشاء التقييم المعلّق:")
        print(json.dumps(created, indent=2, ensure_ascii=False))
        eval_id = created.get("eval_id", "")
except urllib.error.HTTPError as e:
    print(f"فشل الإرسال (HTTP {e.code}):", e.read().decode("utf-8"))
    raise SystemExit(1)

with urllib.request.urlopen(f"{BASE_URL}/api/v1/eval/pending", timeout=10) as resp:
    pending_data = json.loads(resp.read().decode("utf-8"))
    print("\nاستجابة /api/v1/eval/pending الآن:")
    print(json.dumps(pending_data, indent=2, ensure_ascii=False))

if eval_id:
    with open(".last_test_eval_id", "w", encoding="utf-8") as f:
        f.write(eval_id)
    print(f"\nتم حفظ المعرّف {eval_id} في .last_test_eval_id لتسهيل التنظيف لاحقاً.")
