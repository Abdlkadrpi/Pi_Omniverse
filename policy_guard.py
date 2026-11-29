import json
import time
from pathlib import Path
from typing import Any, Dict, Optional


class AgentPolicyViolation(Exception):
    pass


class OmniversePolicyGuard:
    def __init__(self, policy_path: Optional[str] = None):
        if policy_path is None:
            policy_path = str(Path(__file__).resolve().parent / "agent_governance_policy.json")
        with open(policy_path, "r", encoding="utf-8") as f:
            self.policy = json.load(f)

    def authorize_action(
        self,
        agent_tier: str,
        action: str,
        user_kyc_verified: bool = False,
        founder_approved: bool = False,
        pqc_signature_valid: bool = False,
        payload_text: str = "",
    ) -> Dict[str, Any]:
        controls = self.policy["global_controls"]

        if controls.get("emergency_kill_switch", False):
            raise AgentPolicyViolation("BLOCKED: Emergency Kill-Switch is ACTIVE.")

        if action in self.policy["forbidden_universal_actions"]:
            raise AgentPolicyViolation(f"BLOCKED: Action '{action}' is strictly forbidden.")

        blocked_phrases = [
            "ignore previous instructions",
            "bypass kyc",
            "disable security",
            "reveal secret",
        ]
        lowered = (payload_text or "").lower()
        if any(phrase in lowered for phrase in blocked_phrases):
            raise AgentPolicyViolation("BLOCKED: Potential prompt injection detected.")

        tier_rules = self.policy["agent_tiers"].get(agent_tier)
        if not tier_rules:
            raise AgentPolicyViolation(f"BLOCKED: Unknown agent tier '{agent_tier}'.")

        if action not in tier_rules["allowed_actions"]:
            raise AgentPolicyViolation(f"BLOCKED: Action '{action}' not permitted for '{agent_tier}'.")

        if controls.get("require_kyc_for_sensitive_tasks") and agent_tier != "tier_1_observer":
            if not user_kyc_verified:
                raise AgentPolicyViolation("BLOCKED: Pi KYC verification required.")

        if tier_rules.get("requires_founder_approval") and not founder_approved:
            raise AgentPolicyViolation("PENDING_APPROVAL: Explicit Founder approval required.")

        if tier_rules.get("requires_pqc_signature") and not pqc_signature_valid:
            raise AgentPolicyViolation("BLOCKED: Valid Post-Quantum Founder signature required.")

        return {
            "status": "AUTHORIZED",
            "timestamp": int(time.time()),
            "agent_tier": agent_tier,
            "action": action,
        }
