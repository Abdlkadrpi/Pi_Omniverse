import os, uuid
from tests.eval_hmac_helper import load_tripoli_hmac_secret, send_signed_request

BASE_URL = os.getenv("OMNIVERSE_LYO_BASE_URL", "http://127.0.0.1:10000")
SECRET = load_tripoli_hmac_secret() or os.getenv("SECRET_GUARD_KEY", "").strip()
if SECRET:
    status, body = send_signed_request(BASE_URL, "/api/v1/lyo/execute-utility", SECRET, payload={"pi_uid": "pi_lyo_probe_uid", "action": "agent_compute_fuel", "amount": 1}, nonce=str(uuid.uuid4()), timeout=5)
    print(f"HTTP {status}: {body}")
