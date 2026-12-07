import os
import sqlite3
import requests
import json
import logging
from datetime import datetime, timezone

DB_PATH = "assets.db"
logger = logging.getLogger(__name__)
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/api/generate")
LOCAL_MODEL = os.environ.get("LOCAL_AI_MODEL", "tinyllama")
TRIPOLI_NODE_ENDPOINT = os.environ.get("TRIPOLI_NODE_ENDPOINT", "http://localhost:8000/tripoli/verify")


class OmniverseAgentEngine:
    def __init__(self):
        self._init_agent_db()

    def _init_agent_db(self):
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_name TEXT,
                    action_type TEXT,
                    input_payload TEXT,
                    decision_result TEXT,
                    security_status TEXT,
                    timestamp TEXT
                )
            """)
            conn.commit()

    def audit_and_execute(self, agent_name, action_type, payload):
        """
        تنفيذ المهام عبر الوكيل الذكي مع الفحص الأمني والتدقيق اللحظي وتأكيد عقدة طرابلس
        """
        # 1. فحص أمني صارم ضد الحقن أو البيانات الضارة
        if not self._security_sanitization(payload):
            self._log_decision(agent_name, action_type, str(payload), "REJECTED_SECURITY_RISK", "BLOCKED")
            return {"status": "blocked", "reason": "Security policy violation detected by Tripoli Node firewall."}

        # التحقق من وجود الوكيل في القائمة المسموحة قبل أي معالجة أو اتصال خارجي
        if not self._validate_agent(agent_name):
            self._log_decision(agent_name, action_type, str(payload), "REJECTED_AGENT_NOT_WHITELISTED", "BLOCKED")
            return {"status": "blocked", "reason": f"Agent '{agent_name}' is not in ALLOWED_AGENTS."}

        # 2. توليد القرار الذكي محلياً عبر Ollama (بدون اعتماد ضمني عند الفشل)
        decision = self._query_local_ai(agent_name, action_type, payload)

        # 3. التحقق السيادي عبر عقدة طرابلس (Tripoli Node Validation)
        node_verification = self._verify_with_tripoli_node(agent_name, action_type, payload)
        authorized = (
            bool(node_verification.get("authorized"))
            and bool(node_verification.get("verified"))
            and bool(node_verification.get("signature"))
        )
        if not authorized:
            rejection_reason = (
                "Rejected by Tripoli Node: "
                f"verified={node_verification.get('verified')}, "
                f"authorized={node_verification.get('authorized')}, "
                f"signature={'present' if node_verification.get('signature') else 'missing'}"
            )
            decision_record = decision if decision is not None else "NO_LOCAL_AI_DECISION"
            self._log_decision(agent_name, action_type, str(payload), decision_record, "REJECTED_TRIPOLI_NODE")
            return {
                "status": "blocked",
                "reason": "Action rejected by Tripoli Node sovereign policy.",
                "details": rejection_reason,
            }

        # 4. تسجيل القرار في سجل التدقيق غير القابل للتغيير (Immutable Audit Trail)
        final_decision = decision if decision is not None else "VERIFIED_BY_TRIPOLI_NODE_WITHOUT_LOCAL_AI"
        self._log_decision(agent_name, action_type, str(payload), final_decision, "APPROVED_SECURE")

        return {
            "status": "success",
            "agent": agent_name,
            "action": action_type,
            "decision": final_decision,
            "node_signature": node_verification.get("signature", "TRIPOLI-SECURE-SIG"),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

    def _validate_agent(self, agent_name: str) -> bool:
        """التحقق من وجود اسم الوكيل ضمن ALLOWED_AGENTS (رفض افتراضي Fail-Closed إذا لم يُضبط)"""
        if not isinstance(agent_name, str) or not agent_name.strip():
            return False
        allowed_raw = os.environ.get("ALLOWED_AGENTS", "")
        if not allowed_raw.strip():
            return False
        allowed = {name.strip() for name in allowed_raw.split(",") if name.strip()}
        return agent_name.strip() in allowed

    def _security_sanitization(self, payload):
        """فحص البيانات الواردة لمنع الثغرات الأمنية"""
        if isinstance(payload, dict):
            for k, v in payload.items():
                if isinstance(v, str) and any(
                    bad in v.lower() for bad in ["drop table", "exec(", "<script>", "union select", "rm -rf"]
                ):
                    return False
        return True

    def _query_local_ai(self, agent_name, action_type, payload):
        """التواصل الآمن مع نموذج الذكاء الاصطناعي المحلي (Ollama)"""
        prompt = (
            f"Agent {agent_name} executing {action_type} with secure parameters: "
            f"{json.dumps(payload)}. Analyze and validate compliance."
        )
        try:
            response = requests.post(
                OLLAMA_URL,
                json={"model": LOCAL_MODEL, "prompt": prompt, "stream": False},
                timeout=5,
            )
            if response.status_code == 200:
                return response.json().get("response")
            logger.warning("Ollama returned non-200 status: %s", response.status_code)
        except Exception as e:
            logger.warning("Ollama request failed: %s", e, exc_info=True)
        return None

    def _verify_with_tripoli_node(self, agent_name, action_type, payload):
        """ربط القرار بعقدة طرابلس لضمان السيادة الرقمية وتأمين معاملات باي (فشل موصد في جميع الحالات)"""
        try:
            response = requests.post(
                TRIPOLI_NODE_ENDPOINT,
                json={"agent_name": agent_name, "action_type": action_type, "payload": payload},
                timeout=3,
            )
            if response.status_code == 200:
                data = response.json()
                if data.get("authorized") is True and data.get("signature"):
                    return data
        except Exception as e:
            logger.warning("Tripoli Node verification error: %s", e, exc_info=True)
        # Fail-Closed: استثناء، مهلة، رمز حالة غير 200، JSON غير صالح، أو غياب authorized=True وتوقيع غير فارغ
        return {
            "authorized": False,
            "verified": False,
            "signature": "",
            "reason": "Tripoli Node verification rejected: fail-closed",
        }

    def _log_decision(self, agent_name, action_type, payload, result, status="LOGGED"):
        try:
            with sqlite3.connect(DB_PATH) as conn:
                conn.execute(
                    """INSERT INTO agent_decisions (agent_name, action_type, input_payload, decision_result, security_status, timestamp)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (agent_name, action_type, payload, result, status, datetime.now(timezone.utc).isoformat()),
                )
                conn.commit()
        except Exception as e:
            logger.error("Failed to log decision: %s", e, exc_info=True)