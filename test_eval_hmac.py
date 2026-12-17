import hashlib
import hmac
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:10000/api/v1/eval/submit"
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

payload = {
    "agent_id": "tripoli_eval_tester",
    "pi_uid": "u_tripoli_01",
    "task_category": "governance_audit",
    "prompt": "Verify signed evaluation pipeline on Tripoli Node.",
    "output": "Evaluation payload signed and delivered securely.",
    "confidence_score": 0.97,
}

raw_body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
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

req = urllib.request.Request(URL, data=raw_body, headers=headers, method="POST")

print("-> إرسال الطلب الموقّع إلى:", URL)
try:
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        print(f"<- استجابة الخادم: HTTP {resp.status}")
        print("المحتوى:", body)
except urllib.error.HTTPError as e:
    body = e.read().decode("utf-8", errors="replace")
    print(f"<- رفض الطلب: HTTP {e.code}")
    print("التفاصيل:", body)
    raise SystemExit(1)

print("\n-> فحص قاعدة البيانات:", DB_PATH)
if not os.path.exists(DB_PATH):
    print("تنبيه: ملف قاعدة البيانات غير موجود في المسار المحدد.")
    raise SystemExit(0)

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

tables = [
    r[0]
    for r in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
]
print("الجداول المتاحة:", tables)

matched_rows = []
for tbl in tables:
    cols = [c[1] for c in cur.execute(f"PRAGMA table_info({tbl})").fetchall()]
    if "agent_id" in cols:
        rows = cur.execute(
            f"SELECT * FROM {tbl} WHERE agent_id = ? ORDER BY rowid DESC LIMIT 3",
            (payload["agent_id"],),
        ).fetchall()
        if rows:
            matched_rows.append((tbl, cols, rows))

conn.close()

if matched_rows:
    for tbl, cols, rows in matched_rows:
        print(f"\nتم العثور على سجلات في الجدول [{tbl}]:")
        for row in rows:
            print(dict(zip(cols, row)))
else:
    print("تم قبول الطلب ولكن لم يُعثر على صف بـ agent_id المحدد؛ راجع الجداول المتاحة أعلاه.")
