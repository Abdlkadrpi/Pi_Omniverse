import hashlib
import hmac
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple


@dataclass(frozen=True)
class PolicyConfig:
    max_tx_amount: float
    daily_limit: float
    lyo_burn_per_unit: float
    require_kyc: bool = True
    pqc_profile: str = "ML-DSA-ready-envelope-v1"


class PolicySpendingGate:
    """بوابة تفويض وحدود صرف للوكلاء - Fail-closed مع ربط LYO و PQC."""

    def __init__(self, db_path: str, hmac_secret: Optional[str] = None) -> None:
        if not hmac_secret:
            hmac_secret = os.environ.get("OMNIVERSE_GATE_HMAC_SECRET", "").strip()
        if not hmac_secret:
            raise RuntimeError("FAIL_CLOSED: OMNIVERSE_GATE_HMAC_SECRET is missing.")
        self.db_path = db_path
        self._secret = hmac_secret.encode("utf-8")
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_spend_ledger (
                    idempotency_key TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    actor_pi_uid TEXT NOT NULL,
                    kyc_verified INTEGER NOT NULL,
                    asset TEXT NOT NULL,
                    amount REAL NOT NULL,
                    lyo_metered REAL NOT NULL,
                    destination TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    pqc_profile TEXT NOT NULL,
                    receipt_hmac TEXT NOT NULL,
                    day_bucket TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_spend_day_agent
                ON agent_spend_ledger (day_bucket, agent_id, status);
                """
            )

    @staticmethod
    def _day_bucket(ts: Optional[int] = None) -> str:
        t = ts if ts is not None else int(time.time())
        return time.strftime("%Y-%m-%d", time.gmtime(t))

    def _sign_receipt(self, payload: Dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hmac.new(self._secret, canonical, hashlib.sha256).hexdigest()

    def _daily_spent(self, conn: sqlite3.Connection, agent_id: str, day_bucket: str) -> float:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(amount), 0.0)
            FROM agent_spend_ledger
            WHERE agent_id = ? AND day_bucket = ? AND status = 'APPROVED_EXECUTED'
            """,
            (agent_id, day_bucket),
        ).fetchone()
        return float(row[0] if row else 0.0)

    def evaluate_and_stage(
        self,
        *,
        idempotency_key: str,
        agent_id: str,
        actor_pi_uid: str,
        kyc_verified: bool,
        asset: str,
        amount: float,
        compute_units: float,
        destination: str,
        allowlisted_destinations: Tuple[str, ...],
        config: PolicyConfig,
    ) -> Dict[str, Any]:
        now = int(time.time())
        day_bucket = self._day_bucket(now)

        if not idempotency_key or amount <= 0 or compute_units < 0:
            return {"decision": "DENIED", "reason": "INVALID_PARAMETERS"}

        if config.require_kyc and not kyc_verified:
            return {"decision": "DENIED", "reason": "PI_KYC_REQUIRED"}

        if destination not in allowlisted_destinations:
            return {"decision": "PENDING_HUMAN_APPROVAL", "reason": "DESTINATION_NOT_ALLOWLISTED"}

        lyo_metered = round(compute_units * config.lyo_burn_per_unit, 6)

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT status, reason, receipt_hmac, lyo_metered FROM agent_spend_ledger WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return {
                    "decision": existing[0],
                    "reason": existing[1],
                    "lyo_metered": existing[3],
                    "receipt_hmac": existing[2],
                    "idempotent_replay": True,
                }

            spent_today = self._daily_spent(conn, agent_id, day_bucket)
            if amount > config.max_tx_amount:
                status, reason = "PENDING_HUMAN_APPROVAL", "EXCEEDS_PER_TX_CAP"
            elif (spent_today + amount) > config.daily_limit:
                status, reason = "PENDING_HUMAN_APPROVAL", "EXCEEDS_DAILY_CAP"
            else:
                status, reason = "APPROVED_EXECUTED", "WITHIN_POLICY"

            receipt_payload = {
                "idempotency_key": idempotency_key,
                "agent_id": agent_id,
                "actor_pi_uid": actor_pi_uid,
                "asset": asset,
                "amount": amount,
                "lyo_metered": lyo_metered,
                "destination": destination,
                "status": status,
                "pqc_profile": config.pqc_profile,
                "ts": now,
            }
            receipt_hmac = self._sign_receipt(receipt_payload)

            conn.execute(
                """
                INSERT INTO agent_spend_ledger (
                    idempotency_key, agent_id, actor_pi_uid, kyc_verified,
                    asset, amount, lyo_metered, destination, status, reason,
                    pqc_profile, receipt_hmac, day_bucket, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    agent_id,
                    actor_pi_uid,
                    1 if kyc_verified else 0,
                    asset,
                    amount,
                    lyo_metered,
                    destination,
                    status,
                    reason,
                    config.pqc_profile,
                    receipt_hmac,
                    day_bucket,
                    now,
                ),
            )

        return {
            "decision": status,
            "reason": reason,
            "lyo_metered": lyo_metered,
            "receipt_hmac": receipt_hmac,
            "pqc_profile": config.pqc_profile,
            "idempotent_replay": False,
        }
