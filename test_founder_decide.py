import hashlib
import hmac
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:10000/api/v1/eval/founder/decide"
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

eval_id = sys.argv[1].strip() if len(sys.argv) > 1 else ""
decision = sys.argv[2].strip().upper() if len(sys.argv) > 2 else "FOUNDER_APPROVED"
quality_rating = int(sys.argv[3]) if len(sys.argv) > 3 else 5

if not eval_id and os.path.exists(DB_PATH):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    row = cur.execute(
        "SELECT eval_id FROM agent_evaluations ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    conn.close()
    if row:
        eval_id = row[0]

if not eval_id:
    raise RuntimeError("لم يتم العثور على eval_id. مرره كمعامل مثل: python test_founder_decide.py EVAL-36CC9BBEC1D3")

payload = {
    "eval_id": eval_id,
    "decision": decision,
    "quality_rating": quality_rating,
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

print(f"-> إرسال القرار [{decision}] للسجل [{eval_id}] إلى: {URL}")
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

if os.path.exists(DB_PATH):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    updated = cur.execute(
        "SELECT eval_id, agent_id, confidence_score, status, reviewer_uid, quality_rating, updated_at "
        "FROM agent_evaluations WHERE eval_id = ?",
        (eval_id,),
    ).fetchone()
    conn.close()

    print("\n-> حالة السجل المحدثة في [agent_evaluations]:")
    print(dict(updated) if updated else "لم يُعثر على السجل.")
