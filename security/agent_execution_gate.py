from __future__ import annotations
from contextlib import closing

import hashlib
import hmac
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any


class ActionTier(str, Enum):
    READ_ONLY = "read_only"
    DRAFT_PREPARATION = "draft_preparation"
    SETTLEMENT_OR_RWA = "settlement_or_rwa"


class GateDecision(str, Enum):
    ALLOW_DIRECT = "allow_direct"
    REQUIRE_HUMAN_APPROVAL = "require_human_approval"
    DENY = "deny"


@dataclass(frozen=True)
class ExecutionIntent:
    intent_id: str
    agent_id: str
    pi_uid: str
    kyc_verified: bool
    tier: ActionTier
    action: str
    payload: dict[str, Any]
    timestamp: int
    nonce: str
    lyo_fee_estimate: float = 0.0


class SovereignExecutionGate:
    MAX_CLOCK_SKEW_SECONDS = 120

    def __init__(
        self,
        db_path: str = "omniverse_tripoli_ledger.db",
        hmac_env_var: str = "TRIPOLI_NODE_HMAC_SECRET",
        pqc_shared_secret_env_var: str = "TRIPOLI_PQC_HYBRID_SECRET",
    ) -> None:
        self.db_path = db_path
        raw_secret = os.environ.get(hmac_env_var, "").encode("utf-8")
        if len(raw_secret) < 32:
            raise RuntimeError(f"{hmac_env_var} must be set and at least 32 bytes.")

        pqc_secret = os.environ.get(pqc_shared_secret_env_var, "").encode("utf-8")
        self._signing_key = self._derive_hybrid_key(
            classical_ikm=raw_secret,
            pqc_ikm=pqc_secret,
            info=b"omniverse-tripoli-agent-gate-v1",
        )
        self._init_db()

    @staticmethod
    def _hkdf_sha3_512(ikm: bytes, salt: bytes, info: bytes, length: int = 64) -> bytes:
        prk = hmac.new(salt, ikm, hashlib.sha3_512).digest()
        okm = bytearray()
        prev = b""
        counter = 1
        while len(okm) < length:
            block = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha3_512).digest()
            okm.extend(block)
            prev = block
            counter += 1
        return bytes(okm[:length])

    @classmethod
    def _derive_hybrid_key(cls, classical_ikm: bytes, pqc_ikm: bytes, info: bytes) -> bytes:
        combined_ikm = classical_ikm + b"||" + pqc_ikm
        salt = hashlib.sha3_512(b"pi-omniverse-tripoli-hybrid-salt").digest()
        return cls._hkdf_sha3_512(ikm=combined_ikm, salt=salt, info=info, length=64)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=FULL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_used_nonces (
                    nonce TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS agent_approval_queue (
                    intent_id TEXT PRIMARY KEY,
                    agent_id TEXT NOT NULL,
                    pi_uid TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    lyo_fee_estimate REAL NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXECUTED')),
                    created_at INTEGER NOT NULL,
                    decided_at INTEGER,
                    decided_by TEXT
                );
                """
            )

    @staticmethod
    def canonical_payload_hash(payload: dict[str, Any]) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha3_256(canonical.encode("utf-8")).hexdigest()

    def sign_intent(self, intent: ExecutionIntent) -> str:
        payload_hash = self.canonical_payload_hash(intent.payload)
        message = "|".join(
            [
                intent.intent_id,
                intent.agent_id,
                intent.pi_uid,
                intent.tier.value,
                intent.action,
                payload_hash,
                str(intent.timestamp),
                intent.nonce,
                f"{intent.lyo_fee_estimate:.8f}",
            ]
        ).encode("utf-8")
        return hmac.new(self._signing_key, message, hashlib.sha3_512).hexdigest()

    def verify_signature(self, intent: ExecutionIntent, signature_hex: str) -> bool:
        expected = self.sign_intent(intent)
        return hmac.compare_digest(expected, signature_hex)

    def _consume_nonce_atomic(self, agent_id: str, nonce: str, now: int) -> bool:
        expires_at = now + self.MAX_CLOCK_SKEW_SECONDS * 2
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("DELETE FROM agent_used_nonces WHERE expires_at < ?;", (now,))
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO agent_used_nonces (nonce, agent_id, expires_at)
                VALUES (?, ?, ?);
                """,
                (nonce, agent_id, expires_at),
            )
            conn.execute("COMMIT;")
            return cur.rowcount == 1

    def evaluate_and_route(
        self,
        intent: ExecutionIntent,
        signature_hex: str,
        now: int | None = None,
    ) -> tuple[GateDecision, str]:
        current_ts = int(time.time()) if now is None else now

        if abs(current_ts - intent.timestamp) > self.MAX_CLOCK_SKEW_SECONDS:
            return GateDecision.DENY, "stale_or_future_timestamp"

        if not self.verify_signature(intent, signature_hex):
            return GateDecision.DENY, "invalid_hybrid_signature"

        if not intent.nonce or not self._consume_nonce_atomic(intent.agent_id, intent.nonce, current_ts):
            return GateDecision.DENY, "nonce_replay_or_missing"

        if not intent.pi_uid.strip():
            return GateDecision.DENY, "missing_pi_uid"
        if intent.tier != ActionTier.READ_ONLY and not intent.kyc_verified:
            return GateDecision.DENY, "pi_kyc_required"

        if intent.lyo_fee_estimate < 0:
            return GateDecision.DENY, "invalid_lyo_fee"

        if intent.tier == ActionTier.READ_ONLY:
            return GateDecision.ALLOW_DIRECT, "read_only_permitted"

        payload_hash = self.canonical_payload_hash(intent.payload)
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO agent_approval_queue (
                    intent_id, agent_id, pi_uid, tier, action, payload_hash,
                    lyo_fee_estimate, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING', ?);
                """,
                (
                    intent.intent_id,
                    intent.agent_id,
                    intent.pi_uid,
                    intent.tier.value,
                    intent.action,
                    payload_hash,
                    intent.lyo_fee_estimate,
                    current_ts,
                ),
            )

        return GateDecision.REQUIRE_HUMAN_APPROVAL, "queued_for_sovereign_human_gate"

    def decide_human_approval(
        self,
        intent_id: str,
        approve: bool,
        approver_id: str,
        now: int | None = None,
    ) -> str:
        if not approver_id.strip():
            raise ValueError("approver_id is required")
        current_ts = int(time.time()) if now is None else now
        new_status = "APPROVED" if approve else "REJECTED"

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                """
                UPDATE agent_approval_queue
                SET status = ?, decided_at = ?, decided_by = ?
                WHERE intent_id = ? AND status = 'PENDING';
                """,
                (new_status, current_ts, approver_id, intent_id),
            )
            if cur.rowcount > 0:
                self._append_audit_log(
                    conn,
                    intent_id=intent_id,
                    from_status="PENDING",
                    to_status=new_status,
                    actor=approver_id,
                    detail="human_gate_decision",
                    created_at=int(time.time()),
                )
            conn.execute("COMMIT;")
            if cur.rowcount == 0:
                return "not_found_or_already_decided"
        return new_status


    @staticmethod
    def _ensure_audit_table(conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                intent_id TEXT NOT NULL,
                from_status TEXT,
                to_status TEXT NOT NULL,
                actor TEXT NOT NULL,
                detail TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_audit_intent ON agent_audit_log(intent_id, id);"
        )

    @classmethod
    def _append_audit_log(
        cls,
        conn: sqlite3.Connection,
        intent_id: str,
        from_status: str | None,
        to_status: str,
        actor: str,
        detail: str,
        created_at: int,
    ) -> str:
        cls._ensure_audit_table(conn)
        last = conn.execute(
            "SELECT entry_hash FROM agent_audit_log ORDER BY id DESC LIMIT 1;"
        ).fetchone()
        prev_hash = last[0] if last else ("0" * 64)
        canonical = "|".join(
            [
                prev_hash,
                intent_id.strip(),
                from_status or "",
                to_status.strip(),
                actor.strip(),
                detail.strip(),
                str(int(created_at)),
            ]
        ).encode("utf-8")
        entry_hash = hashlib.sha3_256(canonical).hexdigest()
        conn.execute(
            """
            INSERT INTO agent_audit_log (
                intent_id, from_status, to_status, actor, detail, created_at, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                intent_id.strip(),
                from_status,
                to_status.strip(),
                actor.strip(),
                detail.strip(),
                int(created_at),
                prev_hash,
                entry_hash,
            ),
        )
        return entry_hash

    def verify_audit_chain(self) -> tuple[bool, int, str]:
        with closing(self._connect()) as conn:
            self._ensure_audit_table(conn)
            rows = conn.execute(
                """
                SELECT id, intent_id, from_status, to_status, actor, detail, created_at, prev_hash, entry_hash
                FROM agent_audit_log
                ORDER BY id ASC;
                """
            ).fetchall()

        expected_prev = "0" * 64
        for row in rows:
            row_id, intent_id, from_status, to_status, actor, detail, created_at, prev_hash, entry_hash = row
            if prev_hash != expected_prev:
                return False, len(rows), f"broken_prev_hash_at_id_{row_id}"
            canonical = "|".join(
                [
                    prev_hash,
                    intent_id,
                    from_status or "",
                    to_status,
                    actor,
                    detail,
                    str(int(created_at)),
                ]
            ).encode("utf-8")
            computed = hashlib.sha3_256(canonical).hexdigest()
            if computed != entry_hash:
                return False, len(rows), f"tampered_entry_hash_at_id_{row_id}"
            expected_prev = entry_hash
        return True, len(rows), "OK"

    @staticmethod
    def _ensure_execution_columns(conn: sqlite3.Connection) -> None:
        cols = {
            row[1]
            for row in conn.execute("PRAGMA table_info(agent_approval_queue);").fetchall()
        }
        if "executed_at" not in cols:
            conn.execute("ALTER TABLE agent_approval_queue ADD COLUMN executed_at INTEGER;")
        if "execution_ref" not in cols:
            conn.execute("ALTER TABLE agent_approval_queue ADD COLUMN execution_ref TEXT;")

    def mark_executed(
        self,
        intent_id: str,
        execution_ref: str,
        now: int | None = None,
    ) -> str:
        if not intent_id.strip():
            raise ValueError("intent_id is required")
        if not execution_ref.strip():
            raise ValueError("execution_ref is required")

        current_ts = int(time.time()) if now is None else now
        with closing(self._connect()) as conn:
            self._ensure_execution_columns(conn)
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                """
                UPDATE agent_approval_queue
                SET status = 'EXECUTED', executed_at = ?, execution_ref = ?
                WHERE intent_id = ? AND status = 'APPROVED';
                """,
                (current_ts, execution_ref.strip(), intent_id.strip()),
            )
            if cur.rowcount > 0:
                self._append_audit_log(
                    conn,
                    intent_id=intent_id,
                    from_status="APPROVED",
                    to_status="EXECUTED",
                    actor="exec_gate",
                    detail=f"ref={execution_ref.strip()}",
                    created_at=current_ts,
                )
            conn.execute("COMMIT;")
            if cur.rowcount == 0:
                return "not_found_or_not_approved"
        return "EXECUTED"


def build_intent_id() -> str:
    return f"intent_{uuid.uuid4().hex}"
