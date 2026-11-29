import os
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any, Dict, Optional


class IntegrityShieldError(Exception):
    pass


class OmniverseIntegrityShield:
    """
    طبقة حماية وتحقق تشفيرية:
    1. تمنع إعادة إرسال نفس الأمر/الطلب (Replay Protection) ضمن نافذة زمنية محددة.
    2. تتحقق من صلاحية الطابع الزمني وتمنع تلاعب الحمولة (Payload Integrity / HMAC).
    3. تبني سلسلة تجزئة تدقيقية (Hash-Chained Audit Log) لكشف أي تعديل لاحق في السجل.
    """

    def __init__(
        self,
        state_dir: Optional[str] = None,
        secret_key: Optional[str] = None,
        max_age_seconds: int = 300,
    ):
        base_dir = Path(state_dir) if state_dir else Path(__file__).resolve().parent / "security_state"
        base_dir.mkdir(parents=True, exist_ok=True)

        self.nonces_file = base_dir / "used_nonces.json"
        self.audit_file = base_dir / "audit_chain.jsonl"
        self.max_age_seconds = max_age_seconds

        key_material = secret_key or os.environ.get("OMNIVERSE_SHIELD_KEY") or "tripoli_node_default_integrity_key_v1"
        self.secret_bytes = key_material.encode("utf-8")

        if not self.nonces_file.exists():
            self._save_nonces({})

    def _load_nonces(self) -> Dict[str, int]:
        try:
            with open(self.nonces_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {str(k): int(v) for k, v in data.items()}
        except Exception:
            return {}

    def _save_nonces(self, nonces: Dict[str, int]) -> None:
        with open(self.nonces_file, "w", encoding="utf-8") as f:
            json.dump(nonces, f, ensure_ascii=False, indent=2)

    @staticmethod
    def canonical_payload(data: Dict[str, Any]) -> str:
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def sign_request(self, payload: Dict[str, Any], nonce: str, timestamp: Optional[int] = None) -> str:
        ts = int(time.time()) if timestamp is None else int(timestamp)
        envelope = {
            "nonce": nonce,
            "timestamp": ts,
            "payload": payload,
        }
        raw = self.canonical_payload(envelope).encode("utf-8")
        return hmac.new(self.secret_bytes, raw, hashlib.sha256).hexdigest()

    def verify_request(
        self,
        payload: Dict[str, Any],
        nonce: str,
        timestamp: int,
        signature: str,
        now: Optional[int] = None,
    ) -> Dict[str, Any]:
        current_ts = int(time.time()) if now is None else int(now)

        if not nonce or not isinstance(nonce, str):
            raise IntegrityShieldError("BLOCKED: Missing or invalid nonce.")

        if abs(current_ts - int(timestamp)) > self.max_age_seconds:
            raise IntegrityShieldError("BLOCKED: Request timestamp expired or out of window.")

        # تنظيف النونسات المنتهية والاحتفاظ بالنشطة فقط
        nonces = self._load_nonces()
        active_nonces = {
            k: v for k, v in nonces.items() if abs(current_ts - int(v)) <= self.max_age_seconds
        }

        if nonce in active_nonces:
            raise IntegrityShieldError("BLOCKED: Replay attack detected (nonce already used).")

        envelope = {
            "nonce": nonce,
            "timestamp": int(timestamp),
            "payload": payload,
        }
        raw = self.canonical_payload(envelope).encode("utf-8")
        expected_sig = hmac.new(self.secret_bytes, raw, hashlib.sha256).hexdigest()

        if not hmac.compare_digest(expected_sig, signature or ""):
            raise IntegrityShieldError("BLOCKED: Payload tampered or invalid signature.")

        active_nonces[nonce] = int(timestamp)
        self._save_nonces(active_nonces)

        return {
            "status": "VERIFIED",
            "nonce": nonce,
            "timestamp": int(timestamp),
        }

    def _get_last_hash(self) -> str:
        if not self.audit_file.exists():
            return "GENESIS_HASH_TRIPOLI_OMNIVERSE"
        last_line = ""
        with open(self.audit_file, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last_line = line.strip()
        if not last_line:
            return "GENESIS_HASH_TRIPOLI_OMNIVERSE"
        try:
            record = json.loads(last_line)
            return str(record.get("entry_hash", "GENESIS_HASH_TRIPOLI_OMNIVERSE"))
        except Exception:
            return "GENESIS_HASH_TRIPOLI_OMNIVERSE"

    def append_audit_record(self, event_type: str, actor: str, details: Dict[str, Any]) -> Dict[str, Any]:
        prev_hash = self._get_last_hash()
        entry = {
            "timestamp": int(time.time()),
            "event_type": event_type,
            "actor": actor,
            "details": details,
            "prev_hash": prev_hash,
        }
        canonical = self.canonical_payload(entry).encode("utf-8")
        entry_hash = hashlib.sha256(canonical).hexdigest()
        entry["entry_hash"] = entry_hash

        with open(self.audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        return entry

    def verify_audit_chain(self) -> Dict[str, Any]:
        if not self.audit_file.exists():
            return {"valid": True, "entries": 0}

        expected_prev = "GENESIS_HASH_TRIPOLI_OMNIVERSE"
        count = 0

        with open(self.audit_file, "r", encoding="utf-8") as f:
            for idx, line in enumerate(f, start=1):
                raw_line = line.strip()
                if not raw_line:
                    continue
                count += 1
                record = json.loads(raw_line)
                stored_hash = record.get("entry_hash")
                prev_hash = record.get("prev_hash")

                if prev_hash != expected_prev:
                    return {
                        "valid": False,
                        "broken_at_line": idx,
                        "reason": "prev_hash mismatch",
                    }

                copy_rec = {k: v for k, v in record.items() if k != "entry_hash"}
                recomputed = hashlib.sha256(self.canonical_payload(copy_rec).encode("utf-8")).hexdigest()
                if recomputed != stored_hash:
                    return {
                        "valid": False,
                        "broken_at_line": idx,
                        "reason": "entry_hash tampered",
                    }

                expected_prev = stored_hash

        return {"valid": True, "entries": count}
