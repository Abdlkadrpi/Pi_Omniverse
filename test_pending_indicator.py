import json, os, uuid
from tests.eval_hmac_helper import load_tripoli_hmac_secret, post_eval_submit, send_signed_request

BASE_URL = os.getenv("OMNIVERSE_EVAL_BASE_URL", "https://desktop-78jjbvm.tail40411b.ts.net")
SECRET = load_tripoli_hmac_secret()
assert SECRET, "Missing TRIPOLI_NODE_HMAC_SECRET"
s1, b1 = post_eval_submit(BASE_URL, {"agent_id": "pending-probe", "pi_uid": "pi_pending_001", "task_category": "pending_check", "prompt": "p", "output": "o", "confidence_score": 0.9, "lyo_fee": 0.0, "is_sovereign_action": False}, SECRET, nonce=str(uuid.uuid4()), timeout=10)
print("SUBMIT:", s1, b1[:140])
s2, b2 = send_signed_request(BASE_URL, "/api/v1/eval/pending", SECRET, method="GET", nonce=str(uuid.uuid4()), timeout=10)
print("PENDING:", s2, json.dumps(json.loads(b2), ensure_ascii=False)[:240] if b2.startswith("{") else b2[:140])
