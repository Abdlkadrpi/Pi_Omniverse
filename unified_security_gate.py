import time
from pathlib import Path
from typing import Any, Dict, Optional

from integrity_shield import IntegrityShieldError, OmniverseIntegrityShield
from policy_guard import AgentPolicyViolation, OmniversePolicyGuard
from rate_killswitch import OmniverseRateAndKillSwitch, SecurityThrottleOrLockdown


class SecurityGateDenied(Exception):
    def __init__(self, message: str, stage: str = "GATE", http_status: int = 403):
        super().__init__(message)
        self.message = message
        self.stage = stage
        self.http_status = http_status


class OmniverseUnifiedSecurityGate:
    def __init__(
        self,
        base_dir: Optional[str] = None,
        secret_key: Optional[str] = None,
        max_requests: int = 20,
        window_seconds: int = 60,
        max_age_seconds: int = 300,
    ):
        root = Path(base_dir) if base_dir else Path(__file__).resolve().parent
        state_dir = root / "security_state"
        policy_file = root / "agent_governance_policy.json"

        self.rate_guard = OmniverseRateAndKillSwitch(
            policy_file=str(policy_file),
            state_dir=str(state_dir),
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        self.integrity = OmniverseIntegrityShield(
            state_dir=str(state_dir),
            secret_key=secret_key,
            max_age_seconds=max_age_seconds,
        )
        self.policy = OmniversePolicyGuard(str(policy_file))

    def process_request(
        self,
        client_id: str,
        payload: Dict[str, Any],
        nonce: str,
        timestamp: int,
        signature: str,
        agent_tier: str,
        action: str,
        user_kyc_verified: bool = False,
        founder_approved: bool = False,
        pqc_signature_valid: bool = False,
        now: Optional[int] = None,
    ) -> Dict[str, Any]:
        ts_now = int(time.time()) if now is None else int(now)

        try:
            self.rate_guard.check_request(client_id=client_id, now=ts_now)
        except SecurityThrottleOrLockdown as exc:
            self.integrity.append_audit_record(
                "BLOCKED_RATE_OR_LOCKDOWN",
                client_id,
                {"action": action, "reason": str(exc)},
            )
            raise SecurityGateDenied(str(exc), stage="RATE_KILLSWITCH", http_status=429) from exc

        try:
            self.integrity.verify_request(
                payload=payload,
                nonce=nonce,
                timestamp=timestamp,
                signature=signature,
                now=ts_now,
            )
        except IntegrityShieldError as exc:
            self.integrity.append_audit_record(
                "BLOCKED_INTEGRITY",
                client_id,
                {"nonce": nonce, "action": action, "reason": str(exc)},
            )
            raise SecurityGateDenied(str(exc), stage="INTEGRITY_SHIELD", http_status=401) from exc

        payload_text = str(payload.get("text") or payload.get("prompt") or payload.get("note") or "")
        try:
            auth = self.policy.authorize_action(
                agent_tier=agent_tier,
                action=action,
                user_kyc_verified=user_kyc_verified,
                founder_approved=founder_approved,
                pqc_signature_valid=pqc_signature_valid,
                payload_text=payload_text,
            )
        except AgentPolicyViolation as exc:
            self.integrity.append_audit_record(
                "BLOCKED_POLICY",
                client_id,
                {"tier": agent_tier, "action": action, "reason": str(exc)},
            )
            raise SecurityGateDenied(str(exc), stage="POLICY_GUARD", http_status=403) from exc

        audit_entry = self.integrity.append_audit_record(
            "AUTHORIZED_EXECUTION",
            client_id,
            {
                "tier": agent_tier,
                "action": action,
                "nonce": nonce,
                "kyc": user_kyc_verified,
                "founder_approved": founder_approved,
                "pqc": pqc_signature_valid,
            },
        )

        return {
            "status": "AUTHORIZED",
            "timestamp": auth["timestamp"],
            "agent_tier": agent_tier,
            "action": action,
            "audit_hash": audit_entry["entry_hash"],
        }
