import json
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, Optional


class SecurityThrottleOrLockdown(Exception):
    pass


class OmniverseRateAndKillSwitch:
    """
    وحدة حماية تشغيلية:
    1. تحديد معدل الطلبات لكل مصدر/مستخدم (Sliding Window Rate Limiter) لمنع إغراق الطلبات.
    2. مفتاح إيقاف طارئ (Kill-Switch) يقرأ حالة الطوارئ من ملف السياسات أو ملف حالة فوري.
    """

    def __init__(
        self,
        policy_file: Optional[str] = None,
        state_dir: Optional[str] = None,
        max_requests: int = 10,
        window_seconds: int = 60,
    ):
        base_dir = Path(__file__).resolve().parent
        self.policy_path = Path(policy_file) if policy_file else (base_dir / "agent_governance_policy.json")
        self.state_path = Path(state_dir) if state_dir else (base_dir / "security_state")
        self.state_path.mkdir(parents=True, exist_ok=True)
        self.killswitch_flag_file = self.state_path / "killswitch.json"

        self.max_requests = int(max_requests)
        self.window_seconds = int(window_seconds)
        self._buckets: Dict[str, Deque[int]] = {}

        if not self.killswitch_flag_file.exists():
            self.set_kill_switch(False, reason="initialized")

    def set_kill_switch(self, active: bool, reason: str = "manual_toggle") -> Dict[str, Any]:
        payload = {
            "active": bool(active),
            "reason": reason,
            "updated_at": int(time.time()),
        }
        with open(self.killswitch_flag_file, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return payload

    def is_kill_switch_active(self) -> bool:
        # فحص ملف الحالة الفوري أولاً
        if self.killswitch_flag_file.exists():
            try:
                with open(self.killswitch_flag_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if bool(data.get("active", False)):
                        return True
            except Exception:
                pass

        # فحص ملف السياسات أيضاً كطبقة احتياطية
        if self.policy_path.exists():
            try:
                with open(self.policy_path, "r", encoding="utf-8") as f:
                    pol = json.load(f)
                    if bool(pol.get("global_controls", {}).get("emergency_kill_switch", False)):
                        return True
            except Exception:
                pass

        return False

    def check_request(self, client_id: str, now: Optional[int] = None) -> Dict[str, Any]:
        if self.is_kill_switch_active():
            raise SecurityThrottleOrLockdown("LOCKDOWN: Emergency Kill-Switch is ACTIVE. All traffic blocked.")

        ts = int(time.time()) if now is None else int(now)
        key = client_id or "anonymous_client"
        bucket = self._buckets.setdefault(key, deque())

        # إزالة الطلبات القديمة خارج النافذة الزمنية
        while bucket and (ts - bucket[0]) > self.window_seconds:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            raise SecurityThrottleOrLockdown(
                f"RATE_LIMIT_EXCEEDED: Client '{key}' exceeded {self.max_requests} req/{self.window_seconds}s."
            )

        bucket.append(ts)
        return {
            "status": "ALLOWED",
            "client_id": key,
            "requests_in_window": len(bucket),
            "limit": self.max_requests,
        }
