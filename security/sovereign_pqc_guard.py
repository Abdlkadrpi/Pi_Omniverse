import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass, asdict
from typing import Dict, Any, Tuple

# قراءة المفاتيح من متغيرات البيئة (Fail-Closed: إذا غاب المفتاح تتوقف العمليات الحساسة)
NODE_SIGNING_SECRET = os.getenv("TRIPOLI_NODE_HMAC_SECRET", "")
MAX_AGENT_LYO_PER_TASK = float(os.getenv("MAX_AGENT_LYO_PER_TASK", "25.0"))
DEGRADED_MODE = os.getenv("TRIPOLI_DEGRADED_MODE", "false").lower() == "true"
KILL_SWITCH_ACTIVE = os.getenv("TRIPOLI_KILL_SWITCH", "false").lower() == "true"


@dataclass
class AuditRecord:
    timestamp: float
    agent_id: str
    action: str
    lyo_cost: float
    pqc_alg: str
    status: str
    prev_hash: str
    record_hash: str = ""


class SovereignPQCGuard:
    """
    حارس السيادة والأمان لـ Tripoli-Node-v0.6.3:
    - يفرض وضع الفشل الآمن (Fail-Closed).
    - يهيئ الحزم لبروتوكولات التشفير ما بعد الكم (مثل ML-DSA / Protocol 30).
    - يراقب سقف الاستهلاك ومفتاح الإيقاف الفوري (Kill-Switch).
    """

    def __init__(self, audit_log_path: str = "logs/sovereign_audit.jsonl"):
        self.audit_log_path = audit_log_path
        os.makedirs(os.path.dirname(self.audit_log_path), exist_ok=True)
        self.last_hash = self._load_last_hash()

    def _load_last_hash(self) -> str:
        if not os.path.exists(self.audit_log_path):
            return "GENESIS_TRIPOLI_NODE_V063"
        try:
            with open(self.audit_log_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
                if not lines:
                    return "GENESIS_TRIPOLI_NODE_V063"
                last = json.loads(lines[-1])
                return last.get("record_hash", "GENESIS_TRIPOLI_NODE_V063")
        except Exception:
            return "GENESIS_RECOVERY_REQUIRED"

    def check_operational_gate(self, lyo_cost: float, action_severity: str = "LOW") -> Tuple[bool, str]:
        """بوابة التشغيل الأساسية قبل السماح لأي وكيل بالعمل."""
        if KILL_SWITCH_ACTIVE:
            return False, "BLOCKED: Kill-Switch مفعل يدوياً من مالك المنظومة."

        if not NODE_SIGNING_SECRET:
            return False, "FAIL_CLOSED: متغير TRIPOLI_NODE_HMAC_SECRET مفقود."

        if DEGRADED_MODE and action_severity.upper() in ("HIGH", "CRITICAL", "FINANCIAL"):
            return False, "BLOCKED: العقدة في وضع التدهور الآمن (Degraded Mode) للعمليات الحساسة."

        if lyo_cost > MAX_AGENT_LYO_PER_TASK:
            return False, f"BLOCKED: تكلفة المهمة ({lyo_cost} LYO) تتجاوز السقف المسموح ({MAX_AGENT_LYO_PER_TASK} LYO)."

        return True, "ALLOWED"

    def sign_envelope(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """توقيع الحزمة بتوقيع كلاسيكي قوي مع وسم خوارزمية PQC المستهدفة."""
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sig = hmac.new(NODE_SIGNING_SECRET.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
        return {
            "payload": payload,
            "integrity": {
                "hmac_sha256": sig,
                "pqc_ready_scheme": "ML-DSA-65",
                "pqc_signature_slot": None,  # يُفعّل فور اعتماد مكتبة liboqs / Stellar Protocol 30
                "signed_at": time.time(),
            },
        }

    def verify_envelope(self, envelope: Dict[str, Any]) -> bool:
        """التحقق من سلامة الحزمة قبل معالجتها."""
        if not NODE_SIGNING_SECRET:
            return False
        payload = envelope.get("payload")
        provided_sig = envelope.get("integrity", {}).get("hmac_sha256", "")
        if not payload or not provided_sig:
            return False
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        expected_sig = hmac.new(NODE_SIGNING_SECRET.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_sig, provided_sig)

    def log_audit(self, agent_id: str, action: str, lyo_cost: float, status: str) -> AuditRecord:
        """تسجيل العملية في سلسلة هاش مترابطة لمنع التعديل أو الإخفاء."""
        rec = AuditRecord(
            timestamp=time.time(),
            agent_id=agent_id,
            action=action,
            lyo_cost=lyo_cost,
            pqc_alg="HMAC-SHA256+ML-DSA-READY",
            status=status,
            prev_hash=self.last_hash,
        )
        raw = json.dumps(asdict(rec), sort_keys=True).encode("utf-8")
        rec.record_hash = hashlib.sha256(raw).hexdigest()
        self.last_hash = rec.record_hash

        with open(self.audit_log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(rec), ensure_ascii=False) + "\n")
        return rec
