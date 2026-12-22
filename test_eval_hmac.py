import os
import pathlib
import time
import uuid
from tests.eval_hmac_helper import post_eval_submit


def _load_secret() -> str:
    if os.getenv("OMNIVERSE_USE_OS_SECRET", "").strip() == "1":
        secret = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").strip()
        if secret:
            return secret
    env_path = pathlib.Path(".env.sovereign")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                if k.strip() == "TRIPOLI_NODE_HMAC_SECRET":
                    return v.strip().strip('"').strip("'")
    return os.getenv("TRIPOLI_NODE_HMAC_SECRET", "").strip()


def main() -> None:
    secret = _load_secret()
    assert secret, "TRIPOLI_NODE_HMAC_SECRET is required"

    base_url = os.getenv("OMNIVERSE_EVAL_BASE_URL", "https://desktop-78jjbvm.tail40411b.ts.net")
    payload = {
        "agent_id": "tripoli-node-probe",
        "pi_uid": "pi_probe_uid_001",
        "task_category": "security_nonce_test",
        "prompt": "eval_hmac_helper_check",
        "output": "once_only",
        "confidence_score": 1.0,
        "lyo_fee": 0.0,
        "is_sovereign_action": False,
    }

    nonce = str(uuid.uuid4())
    status_ok, body_ok = post_eval_submit(base_url, payload, secret, nonce=nonce)
    print("FRESH:", status_ok, body_ok[:140])
    assert status_ok == 201, f"Expected 201, got {status_ok}: {body_ok}"

    status_replay, body_replay = post_eval_submit(base_url, payload, secret, nonce=nonce)
    print("REPLAY:", status_replay, body_replay[:140])
    assert status_replay == 409, f"Expected 409, got {status_replay}: {body_replay}"

    status_stale, body_stale = post_eval_submit(
        base_url,
        payload,
        secret,
        timestamp=int(time.time()) - 3600,
    )
    print("STALE:", status_stale, body_stale[:140])
    assert status_stale == 401, f"Expected 401, got {status_stale}: {body_stale}"


if __name__ == "__main__":
    main()
