import os, sys, uuid
from tests.eval_hmac_helper import load_tripoli_hmac_secret, send_signed_request

BASE_URL = os.getenv("OMNIVERSE_BASE_URL", "http://127.0.0.1:10000")
SECRET = load_tripoli_hmac_secret() or os.getenv("SOVEREIGN_HMAC_SECRET", "").strip()
eval_id = sys.argv[1].strip() if len(sys.argv) > 1 else os.getenv("EVAL_ID", "").strip()
decision = os.getenv("FOUNDER_DECISION", "FOUNDER_APPROVED").strip().upper()
rating = int(os.getenv("QUALITY_RATING", "5"))
assert SECRET and eval_id, "Missing SECRET or eval_id"
payload = {"eval_id": eval_id, "decision": decision, "quality_rating": rating}
status, body = send_signed_request(BASE_URL, "/api/v1/eval/founder/decide", SECRET, payload=payload, nonce=str(uuid.uuid4()), timeout=10)
print(f"HTTP {status}: {body}")
