import hashlib
import hmac
import json
import os
import re
from pathlib import Path

BASE_QUARANTINE = Path(os.getenv("OMNIVERSE_QUARANTINE_DIR", "./quarantine"))

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"system\s+prompt",
    r"transfer\s+funds|drain\s+wallet|export\s+env",
    r"<\s*script|union\s+select|drop\s+table",
]

def _get_hmac_secret() -> bytes:
    return os.getenv("DATALAB_INGEST_HMAC_SECRET", "").encode("utf-8")

def verify_signature(raw_body: bytes, signature_hex: str) -> bool:
    secret = _get_hmac_secret()
    if not secret or not signature_hex:
        return False
    expected = hmac.new(secret, raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_hex.strip().lower())

def scan_payload(payload: dict) -> tuple[bool, list[str]]:
    reasons = []
    serialized = json.dumps(payload, ensure_ascii=False)
    if len(serialized) > 250_000:
        reasons.append("payload_too_large")
    for pat in INJECTION_PATTERNS:
        if re.search(pat, serialized, flags=re.IGNORECASE):
            reasons.append(f"pattern_match:{pat}")
    if not payload.get("task_id") or not payload.get("domain"):
        reasons.append("missing_required_metadata")
    return (len(reasons) == 0), reasons

def stage_for_human_gate(raw_body: bytes, signature_hex: str, client_context: dict) -> dict:
    if client_context.get("is_public_terminal") is True:
        return {"status": "blocked", "reason": "public_computer_forbidden"}
    if not verify_signature(raw_body, signature_hex):
        return {"status": "rejected", "reason": "invalid_hmac_or_missing_secret"}

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"status": "rejected", "reason": "invalid_utf8_or_json"}

    if not isinstance(payload, dict):
        return {"status": "rejected", "reason": "payload_must_be_object"}

    ok, reasons = scan_payload(payload)
    digest = hashlib.sha256(raw_body).hexdigest()

    target_dir = BASE_QUARANTINE / ("audited" if ok else "rejected")
    target_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "sha256": digest,
        "accepted_for_review": ok,
        "reasons": reasons,
        "requires_sovereign_human_gate": True,
        "auto_apply_allowed": False,
        "payload": payload,
    }
    (target_dir / f"{digest}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "status": "queued_for_human_gate" if ok else "quarantined_rejected",
        "sha256": digest,
        "reasons": reasons,
    }
