import json, os, uuid
from tests.eval_hmac_helper import load_tripoli_hmac_secret, post_eval_submit, send_signed_request

BASE_URL = os.getenv("OMNIVERSE_BASE_URL", "http://127.0.0.1:10000")
SECRET = load_tripoli_hmac_secret() or os.getenv("SOVEREIGN_HMAC_SECRET", "").strip()
assert SECRET, "Missing HMAC secret"
s1, b1 = post_eval_submit(BASE_URL, {"agent_id": "gate-test", "pi_uid": "pi_gate_001", "task_category": "sovereign_action", "prompt": "gate", "output": "need_gate", "confidence_score": 0.99, "lyo_fee": 1.0, "is_sovereign_action": True}, SECRET, nonce=str(uuid.uuid4()), timeout=10)
print("SUBMIT:", s1, b1[:160])
eval_id = json.loads(b1).get("eval_id", "") if s1 in (200, 201) and b1.startswith("{") else ""
if eval_id:
    s2, b2 = send_signed_request(BASE_URL, "/api/v1/eval/founder/decide", SECRET, payload={"eval_id": eval_id, "decision": "FOUNDER_APPROVED", "quality_rating": 5}, nonce=str(uuid.uuid4()), timeout=10)
    print("DECIDE:", s2, b2[:160])
